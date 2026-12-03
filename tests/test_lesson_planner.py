"""Request safety checks for AI draft generation."""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from lesson_planner import LessonDraft, create_draft


class LessonPlannerRequestTests(unittest.TestCase):
    def test_responses_request_disables_application_state_storage(self) -> None:
        client = Mock()
        draft = LessonDraft(
            lesson_summary="Õpilane õppis C-duuri.",
            practice_suggestions=[],
            teacher_tasks=[],
            questions_for_teacher=[],
        )
        client.responses.parse.return_value.output_parsed = draft

        result = create_draft(client, "Tunnis õpiti C-duuri.")

        self.assertIs(result, draft)
        self.assertIs(client.responses.parse.call_args.kwargs["store"], False)

    def test_api_usage_callback_receives_model_and_token_counts(self) -> None:
        client = Mock()
        draft = LessonDraft(
            lesson_summary="Õpilane õppis C-duuri.",
            practice_suggestions=[], teacher_tasks=[], questions_for_teacher=[],
        )
        response = client.responses.parse.return_value
        response.output_parsed = draft
        response.model = "gpt-test"
        response.usage.input_tokens = 123
        response.usage.output_tokens = 45
        callback = Mock()

        create_draft(client, "Tunnis õpiti C-duuri.", usage_callback=callback)

        callback.assert_called_once_with("gpt-test", 123, 45)


if __name__ == "__main__":
    unittest.main()
