"""Tests for approval memory and request resolution."""

from __future__ import annotations

import asyncio
import json
import unittest

from app.approvals import ALWAYS_SETTING, Approvals, approval_key


class FakeDB:
    def __init__(self) -> None:
        self.settings: dict[str, str] = {}

    def get_setting(self, key: str) -> str | None:
        return self.settings.get(key)

    def set_setting(self, key: str, value: str) -> None:
        self.settings[key] = value


class FakeHub:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)


class FakeOverlay:
    def __init__(self) -> None:
        self.approval: dict | None = None

    def set_approval(self, **fields) -> None:
        self.approval = dict(fields)

    def clear_approval(self, call_id: str | None = None) -> None:
        self.approval = None


class ApprovalKeyTests(unittest.TestCase):
    def test_argument_order_is_stable(self) -> None:
        self.assertEqual(
            approval_key("run_command", {"command": "echo hi", "cwd": "/tmp"}),
            approval_key("run_command", {"cwd": "/tmp", "command": "echo hi"}),
        )

    def test_tool_and_arguments_both_matter(self) -> None:
        self.assertNotEqual(
            approval_key("run_command", {"command": "echo hi"}),
            approval_key("type_text", {"text": "echo hi"}),
        )
        self.assertNotEqual(
            approval_key("run_command", {"command": "echo hi"}),
            approval_key("run_command", {"command": "echo bye"}),
        )


class AlwaysApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = FakeDB()
        self.hub = FakeHub()
        self.overlay = FakeOverlay()
        self.approvals = Approvals(
            self.hub, timeout=1, state=self.overlay, database=self.db
        )

    async def _start(self, args: dict | None = None):
        args = args or {"command": "echo hi"}
        return asyncio.create_task(
            self.approvals.request("run_command", args, "$ echo hi", "confirm")
        )

    async def test_always_approve_remembers_exact_call(self) -> None:
        task = await self._start()
        await asyncio.sleep(0)
        call_id = next(iter(self.approvals.pending))
        self.assertTrue(self.approvals.resolve(call_id, True, always=True))
        self.assertTrue(await task)

        self.assertTrue(
            self.approvals.is_always_approved("run_command", {"command": "echo hi"})
        )
        self.assertTrue(
            await self.approvals.request(
                "run_command", {"command": "echo hi"}, "$ echo hi", "confirm"
            )
        )
        self.assertFalse(
            self.approvals.is_always_approved("run_command", {"command": "echo bye"})
        )

    async def test_deny_is_not_remembered(self) -> None:
        task = await self._start()
        await asyncio.sleep(0)
        call_id = next(iter(self.approvals.pending))
        self.assertTrue(self.approvals.resolve(call_id, False, always=True))
        self.assertFalse(await task)
        self.assertFalse(
            self.approvals.is_always_approved("run_command", {"command": "echo hi"})
        )

    async def test_remembered_approvals_persist_and_can_be_forgotten(self) -> None:
        task = await self._start()
        await asyncio.sleep(0)
        call_id = next(iter(self.approvals.pending))
        self.approvals.resolve(call_id, True, always=True)
        await task

        restored = Approvals(
            self.hub, timeout=1, state=self.overlay, database=self.db
        )
        self.assertTrue(
            restored.is_always_approved("run_command", {"command": "echo hi"})
        )
        self.assertEqual(len(restored.always_snapshot()), 1)
        self.assertEqual(restored.forget_always(), 1)
        self.assertEqual(restored.always_snapshot(), [])
        value = json.loads(self.db.settings[ALWAYS_SETTING])
        self.assertEqual(value, {})


if __name__ == "__main__":
    unittest.main()
