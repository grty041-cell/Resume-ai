import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as api
from main import JobDescription, JobMatch, Resume


class ChatStreamingApiTests(unittest.TestCase):
    def test_load_endpoint_does_not_accept_legacy_grok_key(self) -> None:
        with patch.dict(os.environ, {"GROK_API_KEY": "legacy-test-key"}, clear=True):
            response = TestClient(api.app).post("/api/load")

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.json()["detail"],
            "Set GROQ_API_KEY in the project .env file or environment.",
        )

    def test_chat_endpoint_returns_ndjson_tokens_and_saves_completed_answer(self) -> None:
        session_id = "streaming-test-session"
        context = api.ChatContext(
            resume=Resume(
                name="Alex",
                email="",
                phone="",
                education=[],
                experience=["Built APIs"],
                skills=["Python"],
                projects=[],
            ),
            job_description=JobDescription(
                job_title="Software Engineer",
                skills=["Python"],
            ),
            comparison=JobMatch(
                overall_summary="Python is supported.",
                matching_requirements=["Python"],
                requirements_not_found_in_resume=[],
                candidate_response="I have used Python.",
            ),
            job_source_type="uploaded_pdf",
            job_sources=["job.pdf"],
        )
        api.sessions[session_id] = context

        try:
            with (
                patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}),
                patch.object(api, "Groq", return_value=object()),
                patch.object(
                    api,
                    "stream_answer_question",
                    return_value=iter(["I have ", "used Python."]),
                ),
            ):
                response = TestClient(api.app).post(
                    "/api/chat",
                    json={
                        "session_id": session_id,
                        "question": "What skill matches?",
                    },
                )

            self.assertEqual(response.status_code, 200)
            self.assertIn("application/x-ndjson", response.headers["content-type"])
            events = [json.loads(line) for line in response.text.splitlines()]
            self.assertEqual(
                [event["content"] for event in events if event["type"] == "token"],
                ["I have ", "used Python."],
            )
            self.assertEqual(events[-1], {"type": "done"})
            self.assertEqual(context.chat_history[-1]["content"], "I have used Python.")
        finally:
            api.sessions.pop(session_id, None)


if __name__ == "__main__":
    unittest.main()
