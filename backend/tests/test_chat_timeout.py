import asyncio
import unittest

from app.agent import ChatManager
from app.config import config


class FakeApprovals:
    def __init__(self) -> None:
        self.cancelled = False

    async def cancel_all(self) -> None:
        self.cancelled = True


class SlowAgent:
    provider_name = "ollama"
    model = "test"

    def __init__(self) -> None:
        self.approvals = FakeApprovals()
        self.finished: tuple | None = None

    def set_model(self, provider, model) -> None:
        pass

    async def respond(self, text: str) -> None:
        await asyncio.sleep(5)

    async def _finish_job(self, status: str, **kwargs) -> None:
        self.finished = (status, kwargs)


class FakeTTS:
    is_busy = False

    def __init__(self) -> None:
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


class FakeHub:
    def __init__(self) -> None:
        self.state = "thinking"
        self.events: list[dict] = []

    async def set_state(self, state: str) -> None:
        self.state = state

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)


class ChatTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_hung_turn_times_out_and_resets_state(self) -> None:
        llm = config["llm"]
        old = llm.get("turn_timeout_seconds")
        llm["turn_timeout_seconds"] = 0.05
        try:
            agent = SlowAgent()
            tts = FakeTTS()
            hub = FakeHub()
            chat = ChatManager(agent, hub, tts)
            await asyncio.wait_for(chat._run("do something slow"), timeout=1)
        finally:
            if old is None:
                llm.pop("turn_timeout_seconds", None)
            else:
                llm["turn_timeout_seconds"] = old

        self.assertEqual(hub.state, "idle")
        self.assertTrue(tts.stopped)
        self.assertTrue(agent.approvals.cancelled)
        self.assertIsNotNone(agent.finished)
        assert agent.finished is not None
        self.assertEqual(agent.finished[0], "error")
        self.assertTrue(
            any(event.get("type") == "error" for event in hub.events),
            hub.events,
        )


if __name__ == "__main__":
    unittest.main()
