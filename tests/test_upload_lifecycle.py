import os
import tempfile
import unittest
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile
from fastapi.testclient import TestClient

import app as api
from main import JobDescription, JobMatch, Resume


class UploadedJobPdfLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        api.sessions.clear()
        self.resume = Resume(
            name="Alex",
            email="",
            phone="",
            education=[],
            experience=["Built APIs"],
            skills=["Python"],
            projects=[],
        )
        self.job_description = JobDescription(
            job_title="Software Engineer",
            skills=["Python"],
        )
        self.comparison = JobMatch(
            overall_summary="Python is supported.",
            matching_requirements=["Python"],
            requirements_not_found_in_resume=[],
            candidate_response="I have used Python.",
        )

    def test_uploaded_pdf_uses_unique_temp_path_and_is_removed_after_load(self) -> None:
        pdf_content = b"uploaded job PDF bytes"
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            resume_dir = root / "resumes"
            upload_dir = root / "tmp" / "upload_folder"
            resume_dir.mkdir()
            resume_path = resume_dir / "candidate.pdf"
            resume_path.write_bytes(b"candidate PDF bytes")
            uploaded_paths: list[Path] = []

            def read_pdf(path: Path) -> str:
                if path == resume_path:
                    return "candidate resume text"
                self.assertEqual(path.parent.parent, upload_dir)
                self.assertEqual(path.name, "job_description.pdf")
                self.assertRegex(path.parent.name, r"^[0-9a-f]{32}$")
                self.assertEqual(path.read_bytes(), pdf_content)
                uploaded_paths.append(path)
                return "job description text"

            with ExitStack() as stack:
                stack.enter_context(
                    patch.dict(os.environ, {"GROQ_API_KEY": "test-key"})
                )
                stack.enter_context(patch.object(api, "ROOT_DIR", root))
                stack.enter_context(patch.object(api, "RESUME_DIR", resume_dir))
                stack.enter_context(patch.object(api, "JOB_DESCRIPTION_DIR", upload_dir))
                stack.enter_context(patch.object(api, "Groq", return_value=object()))
                stack.enter_context(patch.object(api, "extract_pdf_text", side_effect=read_pdf))
                stack.enter_context(
                    patch.object(api, "extract_structured_data", return_value=self.resume)
                )
                stack.enter_context(
                    patch.object(
                        api,
                        "parse_job_description",
                        return_value=self.job_description,
                    )
                )
                stack.enter_context(
                    patch.object(
                        api,
                        "compare_resume_to_job",
                        return_value=self.comparison,
                    )
                )
                client = stack.enter_context(TestClient(api.app))
                response = client.post(
                    "/api/load",
                    data={"job_title": ""},
                    files={
                        "job_pdf": (
                            "../../software-engineer.pdf",
                            pdf_content,
                            "application/pdf",
                        )
                    },
                )
                self.assertEqual(response.status_code, 200)
                loaded = response.json()
                session = api.sessions[loaded["session_id"]]
                result = client.delete(
                    f"/api/session/{loaded['session_id']}"
                ).json()

            self.assertIsNone(session.job_pdf_path)
            self.assertIsNone(loaded["job_pdf_path"])
            self.assertEqual(len(uploaded_paths), 1)
            self.assertFalse(uploaded_paths[0].exists())
            self.assertTrue(upload_dir.is_dir())
            self.assertEqual(list(upload_dir.iterdir()), [])

            self.assertEqual(result, {"status": "new_session"})
            self.assertNotIn(loaded["session_id"], api.sessions)

    def test_new_session_does_not_delete_manually_stored_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            manual_pdf = Path(temporary_directory) / "existing-job.pdf"
            manual_pdf.write_bytes(b"manual job PDF")
            session_id = "manual-pdf-session"
            api.sessions[session_id] = api.ChatContext(
                resume=self.resume,
                job_description=self.job_description,
                comparison=self.comparison,
                job_source_type="uploaded_pdf",
                job_sources=[manual_pdf.name],
            )

            api.new_session(session_id)

            self.assertTrue(manual_pdf.is_file())
            self.assertNotIn(session_id, api.sessions)

    def test_new_session_cleans_up_its_saved_pdf_after_server_restart(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            upload_root = Path(temporary_directory)
            session_id = "a" * 32
            session_dir = upload_root / session_id
            session_dir.mkdir()
            pdf_path = session_dir / "job_description.pdf"
            pdf_path.write_bytes(b"session job PDF")
            with patch.object(api, "JOB_DESCRIPTION_DIR", upload_root):
                result = api.new_session(session_id)

            self.assertEqual(result, {"status": "new_session"})
            self.assertFalse(pdf_path.exists())
            self.assertFalse(session_dir.exists())

    def test_failed_load_removes_its_temporary_upload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            resume_dir = root / "resumes"
            upload_dir = root / "tmp" / "upload_folder"
            resume_dir.mkdir()
            resume_path = resume_dir / "candidate.pdf"
            resume_path.write_bytes(b"candidate PDF bytes")
            upload = UploadFile(
                filename="software-engineer.pdf",
                file=BytesIO(b"invalid job PDF"),
            )

            def read_pdf(path: Path) -> str:
                if path == resume_path:
                    return "candidate resume text"
                raise RuntimeError("job PDF parsing failed")

            with ExitStack() as stack:
                stack.enter_context(
                    patch.dict(os.environ, {"GROQ_API_KEY": "test-key"})
                )
                stack.enter_context(patch.object(api, "ROOT_DIR", root))
                stack.enter_context(patch.object(api, "RESUME_DIR", resume_dir))
                stack.enter_context(
                    patch.object(api, "JOB_DESCRIPTION_DIR", upload_dir)
                )
                stack.enter_context(patch.object(api, "Groq", return_value=object()))
                stack.enter_context(
                    patch.object(api, "extract_pdf_text", side_effect=read_pdf)
                )

                with self.assertRaises(api.HTTPException):
                    api.load_context(upload, "")

            self.assertEqual(list(upload_dir.iterdir()), [])
            self.assertEqual(api.sessions, {})


if __name__ == "__main__":
    unittest.main()
