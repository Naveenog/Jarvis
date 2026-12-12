import unittest

from app.toolcalls import extract_text_tool_call


ALLOWED = {"delegate_task", "open_app", "create_playlist", "research_report"}


class ExtractTextToolCallTests(unittest.TestCase):
    def test_sibling_arguments(self) -> None:
        found = extract_text_tool_call(
            '{"name": "delegate_task", "agent": "media", "task": "play music"}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.name, "delegate_task")
        self.assertEqual(found.call.arguments, {"agent": "media", "task": "play music"})
        self.assertEqual(found.text, "")

    def test_arguments_object(self) -> None:
        found = extract_text_tool_call(
            'Sure. {"name": "delegate_task", "arguments": {"agent": "data", "task": "profile it"}}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.arguments, {"agent": "data", "task": "profile it"})
        self.assertEqual(found.text, "Sure.")

    def test_fenced_json(self) -> None:
        found = extract_text_tool_call(
            'I will do that.\n```json\n{"tool": "open_app", "app": "brave"}\n```',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.name, "open_app")
        self.assertEqual(found.call.arguments, {"name": "brave"})
        self.assertEqual(found.text, "I will do that.")

    def test_function_wrapper(self) -> None:
        found = extract_text_tool_call(
            '{"function": {"name": "research_report", "arguments": {"query": "fusion"}}}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.name, "research_report")
        self.assertEqual(found.call.arguments, {"topic": "fusion"})

    def test_string_arguments(self) -> None:
        found = extract_text_tool_call(
            '{"name": "create_playlist", "arguments": "{\\"playlist\\": \\"Mix\\", \\"tracks\\": [\\"a\\"]}"}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.arguments, {"name": "Mix", "tracks": ["a"]})

    def test_ordinary_json_is_ignored(self) -> None:
        self.assertIsNone(
            extract_text_tool_call('{"status": "success", "count": 3}', ALLOWED)
        )

    def test_unknown_tool_is_ignored(self) -> None:
        self.assertIsNone(
            extract_text_tool_call('{"name": "delete_everything", "path": "/"}', ALLOWED)
        )

    def test_plain_text_is_ignored(self) -> None:
        self.assertIsNone(extract_text_tool_call("The pump is offline.", ALLOWED))

    def test_nested_json_does_not_confuse_the_parser(self) -> None:
        found = extract_text_tool_call(
            '{"name": "delegate_task", "agent": "media", "task": "play", "meta": {"x": 1}}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(
            found.call.arguments,
            {"agent": "media", "task": "play", "meta": {"x": 1}},
        )

    def test_missing_colon_after_parameters_is_repaired(self) -> None:
        found = extract_text_tool_call(
            '{"type":"function","name":"delegate_task","parameters{"agent":"media","task":"play music"}}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.name, "delegate_task")
        self.assertEqual(found.call.arguments, {"agent": "media", "task": "play music"})
        self.assertEqual(found.text, "")

    def test_trailing_comma_is_repaired(self) -> None:
        found = extract_text_tool_call(
            '{"name": "delegate_task", "agent": "media", "task": "play",}',
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.arguments, {"agent": "media", "task": "play"})

    def test_python_style_dict_is_recovered(self) -> None:
        found = extract_text_tool_call(
            "{'name': 'delegate_task', 'agent': 'media', 'task': 'play music'}",
            ALLOWED,
        )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.call.name, "delegate_task")
        self.assertEqual(found.call.arguments, {"agent": "media", "task": "play music"})


class CleanHistoryTests(unittest.TestCase):
    def test_raw_tool_call_turn_is_removed(self) -> None:
        from app.toolcalls import clean_history

        history = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": '{"name": "delegate_task", "agent": "media", "task": "play"}'},
            {"role": "user", "content": "thanks"},
        ]
        cleaned = clean_history(history, ALLOWED)
        self.assertEqual([m["role"] for m in cleaned], ["user", "user"])

    def test_prose_around_tool_call_is_kept(self) -> None:
        from app.toolcalls import clean_history

        history = [
            {"role": "assistant", "content": 'Working on it. {"name": "delegate_task", "agent": "media", "task": "play"}'},
        ]
        cleaned = clean_history(history, ALLOWED)
        self.assertEqual(cleaned[0]["content"], "Working on it.")

    def test_normal_assistant_turn_is_kept(self) -> None:
        from app.toolcalls import clean_history

        history = [{"role": "assistant", "content": "The pump is offline."}]
        self.assertEqual(clean_history(history, ALLOWED), history)


if __name__ == "__main__":
    unittest.main()
