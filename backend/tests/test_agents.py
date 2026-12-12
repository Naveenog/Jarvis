"""Tests for specialist roles and per-agent tool restrictions."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.agents import ROLES, list_roles
from app.tools import execute, tools_schema


class RoleTests(unittest.TestCase):
    def test_expected_roles_exist(self) -> None:
        self.assertEqual(
            set(ROLES),
            {"research", "document", "media", "app", "data"},
        )
        descriptor = list_roles()
        self.assertEqual(len(descriptor), 5)
        self.assertTrue(all(item["description"] for item in descriptor))

    def test_sub_agents_cannot_delegate(self) -> None:
        for role in ROLES.values():
            self.assertNotIn("delegate_task", role.tools, role.name)

    def test_only_research_agent_gets_research_report(self) -> None:
        self.assertIn("research_report", ROLES["research"].tools)
        for name in {"document", "media", "app", "data"}:
            self.assertNotIn("research_report", ROLES[name].tools)

    def test_media_agent_gets_playlist_tools(self) -> None:
        for name in {
            "create_playlist",
            "add_to_playlist",
            "list_playlists",
            "play_playlist",
            "delete_playlist",
        }:
            self.assertIn(name, ROLES["media"].tools)


class SchemaFilteringTests(unittest.TestCase):
    def test_tools_schema_only_returns_requested_tools(self) -> None:
        names = [item["function"]["name"] for item in tools_schema(["fetch_url", "read_data"])]
        self.assertEqual(set(names), {"fetch_url", "read_data"})

    def test_all_schemas_are_returned_without_filter(self) -> None:
        names = {item["function"]["name"] for item in tools_schema()}
        self.assertIn("research_report", names)
        self.assertIn("play_playlist", names)
        self.assertIn("app_task", names)
        self.assertIn("delegate_task", names)


class ToolExecutionRestrictionTests(unittest.IsolatedAsyncioTestCase):
    async def test_disallowed_tool_is_rejected_before_execution(self) -> None:
        call = SimpleNamespace(name="run_command", arguments={"command": "echo hi"})
        result, ok = await execute(call, approvals=None, allowed={"fetch_url"})
        self.assertFalse(ok)
        self.assertIn("not available", result)

    async def test_unknown_tool_is_reported(self) -> None:
        call = SimpleNamespace(name="not_a_real_tool", arguments={})
        result, ok = await execute(call, approvals=None, allowed=None)
        self.assertFalse(ok)
        self.assertIn("Unknown tool", result)


if __name__ == "__main__":
    unittest.main()
