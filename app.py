import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from groq import APIError, Groq
from pydantic import BaseModel
from pypdf.errors import PdfReadError

from main import (
    JobDescription,
    JobMatch,
    Resume,
    compare_resume_to_job,
    extract_pdf_text,
    extract_structured_data,
    parse_job_description,
    search_job_role_facts,
    stream_answer_question,
    UPLOAD_DIR,
)


ROOT_DIR = Path(__file__).resolve().parent
RESUME_DIR = ROOT_DIR / "candidate resume folder"
JOB_DESCRIPTION_DIR = UPLOAD_DIR
STATIC_DIR = ROOT_DIR / "static"

load_dotenv(ROOT_DIR / ".env")

app = FastAPI(title="Resume Portfolio Chatbot")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@dataclass
class ChatContext:
    resume: Resume
    job_description: JobDescription
    comparison: JobMatch
    job_source_type: str
    job_sources: list[str]
    job_pdf_path: Path | None = None
    chat_history: list[dict[str, str]] = field(default_factory=list)


class LoadContextResponse(BaseModel):
    session_id: str
    candidate_name: str
    job_title: str
    job_source_type: str
    job_sources: list[str]
    comparison: JobMatch
    job_pdf_path: str | None = None


class ChatRequest(BaseModel):
    session_id: str
    question: str


class ClearChatRequest(BaseModel):
    session_id: str


sessions: dict[str, ChatContext] = {}


def remove_session_job_pdf(pdf_path: Path | None) -> None:
    if pdf_path is None:
        return
    try:
        pdf_path.unlink(missing_ok=True)
    except FileNotFoundError:
        return
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not remove the session job PDF: {error}",
        ) from error
    try:
        pdf_path.parent.rmdir()
    except FileNotFoundError:
        return
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not remove the session upload directory: {error}",
        ) from error


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/load", response_model=LoadContextResponse)
def load_context(
    job_pdf: UploadFile | None = File(default=None),
    job_title: str = Form(default=""),
) -> LoadContextResponse:
    api_key = os.getenv("GROQ_API_KEY") or os.getenv("GROK_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="Set GROQ_API_KEY in the project .env file or environment.",
        )

    resume_pdfs = sorted(RESUME_DIR.glob("*.pdf")) if RESUME_DIR.is_dir() else []
    if not resume_pdfs:
        raise HTTPException(
            status_code=404,
            detail=f"No candidate resume PDF found in: {RESUME_DIR}",
        )

    JOB_DESCRIPTION_DIR.mkdir(parents=True, exist_ok=True)
    local_job_pdfs = (
        sorted(JOB_DESCRIPTION_DIR.glob("*.pdf"))
        if JOB_DESCRIPTION_DIR.is_dir()
        else []
    )
    session_id = uuid4().hex
    uploaded_job_pdf_path: Path | None = None
    load_succeeded = False
    try:
        if job_pdf is not None and job_pdf.filename:
            job_filename = Path(job_pdf.filename).name
            session_upload_dir = JOB_DESCRIPTION_DIR / session_id
            session_upload_dir.mkdir(parents=True, exist_ok=False)
            uploaded_job_pdf_path = session_upload_dir / "job_description.pdf"
            uploaded_job_pdf_path.write_bytes(job_pdf.file.read())
            job_text = extract_pdf_text(uploaded_job_pdf_path)
            job_source_type = "uploaded_pdf"
            job_sources = [job_filename]
            role_title = ""
        elif local_job_pdfs:
            job_text = extract_pdf_text(local_job_pdfs[0])
            job_source_type = "uploaded_pdf"
            job_sources = [local_job_pdfs[0].name]
            role_title = ""
        else:
            role_title = job_title.strip()
            if not role_title:
                raise HTTPException(
                    status_code=400,
                    detail="Upload a job description PDF or enter a job title.",
                )
            job_text, job_sources = search_job_role_facts(role_title)
            job_text = f"Requested role title: {role_title}\n\n{job_text}"
            job_source_type = "web_search"

        client = Groq(api_key=api_key)
        resume = extract_structured_data(
            client,
            extract_pdf_text(resume_pdfs[0]),
            Resume,
            "candidate resume",
        )
        job_description = parse_job_description(
            client,
            job_text,
            job_source_type,
            role_title,
        )
        comparison = compare_resume_to_job(
            client,
            resume,
            job_description,
            job_source_type,
            job_sources,
        )
        sessions[session_id] = ChatContext(
            resume=resume,
            job_description=job_description,
            comparison=comparison,
            job_source_type=job_source_type,
            job_sources=job_sources,
            job_pdf_path=None,
        )
        response = LoadContextResponse(
            session_id=session_id,
            candidate_name=resume.name,
            job_title=job_description.job_title,
            job_source_type=job_source_type,
            job_sources=job_sources,
            job_pdf_path=None,
            comparison=comparison,
        )
        load_succeeded = True
        return response
    except HTTPException:
        raise
    except APIError as error:
        raise HTTPException(
            status_code=502,
            detail=f"Groq request failed: {error}",
        ) from error
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except (OSError, PdfReadError, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    finally:
        if not load_succeeded:
            sessions.pop(session_id, None)
        remove_session_job_pdf(uploaded_job_pdf_path)


@app.post("/api/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    context = sessions.get(request.session_id)
    if context is None:
        raise HTTPException(
            status_code=404,
            detail="Chat session not found. Load the resume and job information again.",
        )
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="Enter a question.")

    api_key = os.getenv("GROQ_API_KEY") or os.getenv("GROK_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="Set GROQ_API_KEY in the project .env file or environment.",
        )

    client = Groq(api_key=api_key)

    def answer_stream():
        answer_parts = []
        try:
            for token in stream_answer_question(
                client,
                context.resume,
                context.job_description,
                context.comparison,
                context.job_source_type,
                context.job_sources,
                request.question,
                context.chat_history,
            ):
                answer_parts.append(token)
                yield json.dumps(
                    {"type": "token", "content": token},
                    ensure_ascii=False,
                ) + "\n"
        except APIError as error:
            yield json.dumps(
                {"type": "error", "message": f"Groq request failed: {error}"},
                ensure_ascii=False,
            ) + "\n"
        except (RuntimeError, ValueError) as error:
            yield json.dumps(
                {"type": "error", "message": str(error)},
                ensure_ascii=False,
            ) + "\n"
        else:
            answer = "".join(answer_parts)
            context.chat_history.extend(
                [
                    {"role": "user", "content": request.question},
                    {"role": "assistant", "content": answer},
                ]
            )
            context.chat_history = context.chat_history[-12:]
            yield json.dumps({"type": "done"}) + "\n"

    return StreamingResponse(
        answer_stream(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.delete("/api/session/{session_id}")
def new_session(session_id: str) -> dict[str, str]:
    context = sessions.get(session_id)
    if context is not None:
        uploaded_pdf_path = context.job_pdf_path
    else:
        if len(session_id) != 32 or any(
            character not in "0123456789abcdef" for character in session_id
        ):
            raise HTTPException(status_code=404, detail="Chat session not found.")
        uploaded_pdf_path = (
            JOB_DESCRIPTION_DIR / session_id / "job_description.pdf"
        )
        if not uploaded_pdf_path.is_file():
            raise HTTPException(status_code=404, detail="Chat session not found.")

    remove_session_job_pdf(uploaded_pdf_path)
    sessions.pop(session_id, None)
    return {"status": "new_session"}


@app.post("/api/chat/clear")
def clear_chat(request: ClearChatRequest) -> dict[str, str]:
    context = sessions.get(request.session_id)
    if context is None:
        raise HTTPException(
            status_code=404,
            detail="Chat session not found. Load the resume and job information again.",
        )
    context.chat_history.clear()
    return {"status": "cleared"}
