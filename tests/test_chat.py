import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main
from main import (
    OUT_OF_SCOPE_RESPONSE,
    JobDescription,
    JobMatch,
    Resume,
    answer_question,
    stream_answer_question,
)


class FakeCompletions:
    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        content = self.responses.pop(0)
        if kwargs.get("stream"):
            middle = max(1, len(content) // 2)
            return iter(
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content=part))
                    ]
                )
                for part in (content[:middle], content[middle:])
                if part
            )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=content))
            ]
        )


class AnswerQuestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.resume = Resume(
            name="Alex",
            email="",
            phone="",
            education=[],
            experience=["Built Python APIs"],
            skills=["Python"],
            projects=[],
        )
        self.job_description = JobDescription(
            job_title="Software Engineer",
            skills=["Python", "testing"],
        )
        self.comparison = JobMatch(
            overall_summary="Python is supported by the resume.",
            matching_requirements=["Python"],
            requirements_not_found_in_resume=["testing"],
            candidate_response="I have built Python APIs.",
        )

    def test_answers_in_scope_question_using_context_and_history(self) -> None:
        completions = FakeCompletions(
            [
                json.dumps({"is_in_scope": True}),
                "I have built Python APIs, and my resume lists Python.",
            ]
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        history = [{"role": "user", "content": "What role is this for?"}]

        answer = answer_question(
            client,
            self.resume,
            self.job_description,
            self.comparison,
            "uploaded_pdf",
            ["job.pdf"],
            "What experience supports my fit?",
            history,
        )

        self.assertIn("Python APIs", answer)
        self.assertEqual(len(completions.calls), 2)
        answer_prompt = completions.calls[1]["messages"][1]["content"]
        self.assertIn("Software Engineer", answer_prompt)
        self.assertIn("What role is this for?", answer_prompt)
        self.assertIn(
            "natural, conversational text rather than JSON",
            completions.calls[1]["messages"][0]["content"],
        )
        self.assertIs(completions.calls[1]["stream"], True)

    def test_streams_answer_chunks_for_in_scope_question(self) -> None:
        expected_answer = "I have built Python APIs."
        completions = FakeCompletions(
            [
                json.dumps({"is_in_scope": True}),
                expected_answer,
            ]
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

        answer_chunks = list(
            stream_answer_question(
                client,
                self.resume,
                self.job_description,
                self.comparison,
                "uploaded_pdf",
                ["job.pdf"],
                "What experience supports my fit?",
            )
        )

        self.assertGreater(len(answer_chunks), 1)
        self.assertEqual("".join(answer_chunks), expected_answer)
        self.assertIs(completions.calls[1]["stream"], True)

    def test_main_requires_groq_environment_variable(self) -> None:
        with (
            patch.dict(os.environ, {"GROK_API_KEY": "legacy-test-key"}, clear=True),
            patch.object(main, "load_dotenv"),
            self.assertRaisesRegex(
                ValueError, "GROQ_API_KEY environment variable is missing"
            ),
        ):
            main.main()

    def test_rejects_out_of_scope_question_without_generating_an_answer(self) -> None:
        completions = FakeCompletions([json.dumps({"is_in_scope": False})])
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

        answer = answer_question(
            client,
            self.resume,
            self.job_description,
            self.comparison,
            "uploaded_pdf",
            ["job.pdf"],
            "Tell me a joke.",
        )

        self.assertEqual(answer, OUT_OF_SCOPE_RESPONSE)
        self.assertEqual(len(completions.calls), 1)


if __name__ == "__main__":
    unittest.main()
