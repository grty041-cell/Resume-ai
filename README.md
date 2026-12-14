# Resume Portfolio Chatbot

A local FastAPI application that reads a candidate resume and job information,
compares them, and streams grounded answers through a plain HTML/CSS/JavaScript
chat interface.

## Features

- Reads the candidate resume PDF from `candidate resume folder`.
- Accepts a job-description PDF or a job title. For a title, it looks up
  general role information; this is not an employer-specific job posting.
- Compares the resume and job information, then answers questions based on
  those documents. It is designed to avoid inventing candidate details and
  declines unrelated questions.
- Streams chat answers to the browser.
- Saves an uploaded job PDF under its session folder in `upload folder`. Use
  **New session** to remove that session's uploaded PDF.

## Requirements

- Python 3.10 or newer
- A Groq API key

## Run locally (Windows PowerShell)

From the project root:

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and replace the placeholder with your key:

```dotenv
GROQ_API_KEY=your_real_key_here
```

Keep the real key in `.env` or in a server-side environment variable. Do not
put it in frontend files, paste it into chat, or commit `.env`. The application
also accepts the legacy `GROK_API_KEY` variable, but `GROQ_API_KEY` is
recommended.

Place the candidate's PDF in `candidate resume folder`. Then start the server:

```powershell
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/> in your browser. The health endpoint is
<http://127.0.0.1:8000/api/health>.

## API endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Health check |
| `POST` | `/api/load` | Load the resume and a job PDF or job title |
| `POST` | `/api/chat` | Stream an answer as newline-delimited JSON |
| `POST` | `/api/chat/clear` | Clear chat history for a session |
| `DELETE` | `/api/session/{session_id}` | End a session and remove its uploaded job PDF |

Interactive API documentation is available at `/docs` while the server is
running.

## Tests

With the virtual environment activated:

```powershell
python -m unittest discover -s tests -v
```

## Data and deployment notes

The API key is used by the backend and is not required in the browser. Resume
and job text is sent to the configured Groq API for extraction and answer
generation. Job-title lookup uses publicly available role information.
Session state is held in server memory, so a server restart clears active chat
sessions. Keep secrets in the deployment platform's secret/environment
settings, use HTTPS for public deployments, and never commit real credentials.

If a real key is ever committed or shared, revoke it with the provider and
create a replacement immediately. Removing a file from the latest version does
not remove it from earlier Git commits; coordinate a history cleanup if the
repository was pushed.
