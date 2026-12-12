import unittest

from app.agent import needs_tools, system_prompt


class NeedsToolsTests(unittest.TestCase):
    def test_greeting_is_conversational(self) -> None:
        self.assertFalse(needs_tools("Hello Jarvis, how are you?", []))

    def test_math_question_is_conversational(self) -> None:
        self.assertFalse(needs_tools("What is 2 plus 2?", []))

    def test_thanks_is_conversational(self) -> None:
        self.assertFalse(needs_tools("Thanks, that was helpful.", []))

    def test_play_request_needs_tools(self) -> None:
        self.assertTrue(needs_tools("Play some music.", []))

    def test_open_request_needs_tools(self) -> None:
        self.assertTrue(needs_tools("Open the browser.", []))

    def test_weather_needs_live_tools(self) -> None:
        self.assertTrue(needs_tools("What is the weather today?", []))

    def test_yes_to_a_question_needs_tools(self) -> None:
        history = [{"role": "assistant", "content": "Should I add it to the playlist?"}]
        self.assertTrue(needs_tools("Yes please.", history))

    def test_system_prompt_hides_tools_for_conversation(self) -> None:
        prompt = system_prompt("Hello", tools_enabled=False)
        self.assertNotIn("Available tools:", prompt)
        self.assertIn("No tools are available for this turn", prompt)

    def test_system_prompt_lists_tools_for_actions(self) -> None:
        prompt = system_prompt("Play music", tools_enabled=True)
        self.assertIn("Available tools:", prompt)
        self.assertIn("Never call notify", prompt)


class ActionClaimTests(unittest.TestCase):
    def test_success_claim_is_detected(self) -> None:
        from app.agent import _ACTION_CLAIM

        self.assertTrue(_ACTION_CLAIM.search("I've added all the tracks."))
        self.assertTrue(_ACTION_CLAIM.search("I called the notify tool."))
        self.assertTrue(_ACTION_CLAIM.search("The music is now playing."))

    def test_offer_is_not_a_success_claim(self) -> None:
        from app.agent import _ACTION_CLAIM

        self.assertFalse(_ACTION_CLAIM.search("I can add that for you."))
        self.assertFalse(_ACTION_CLAIM.search("Would you like me to play it?"))


if __name__ == "__main__":
    unittest.main()
