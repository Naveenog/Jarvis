"""Tests for document planning, local-data reads, and read-only SQLite."""

from __future__ import annotations

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import tools
from app.documents import (
    extract_path,
    normalize_format,
    plan_named_document,
)


class DocumentPlanTests(unittest.TestCase):
    def test_format_aliases(self) -> None:
        self.assertEqual(normalize_format("Word"), "docx")
        self.assertEqual(normalize_format("markdown"), "md")
        self.assertEqual(normalize_format("plain text"), "txt")
        self.assertEqual(normalize_format("pdf"), "pdf")
        self.assertEqual(normalize_format("nonsense"), "docx")

    def test_extract_path(self) -> None:
        self.assertEqual(
            extract_path('Save the report as "/home/user/Reports/q4.pdf"'),
            "/home/user/Reports/q4.pdf",
        )

    def test_named_plan_uses_requested_format(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-doc-test-", dir=Path.home()) as tmp:
            target = Path(tmp) / "quarterly.pdf"
            plan = plan_named_document("Quarterly review", "pdf", str(target))
            self.assertEqual(plan.format, "pdf")
            self.assertEqual(plan.final_path.suffix, ".pdf")
            self.assertEqual(plan.source_path.suffix, ".md")
            self.assertEqual(plan.final_path.parent, target.parent)
            self.assertFalse(plan.note)

    def test_unsupported_suffix_is_not_used_for_export(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-doc-test-", dir=Path.home()) as tmp:
            target = Path(tmp) / "report.csv"
            plan = plan_named_document("Report", "docx", str(target))
            self.assertEqual(plan.format, "docx")
            self.assertEqual(plan.final_path.suffix, ".docx")


class DataToolTests(unittest.TestCase):
    def test_track_list_accepts_array_and_text(self) -> None:
        self.assertEqual(tools._track_list(["A", " B "]), ["A", "B"])
        self.assertEqual(tools._track_list("A\nB; C"), ["A", "B", "C"])
        self.assertEqual(tools._track_list("A, B"), ["A", "B"])
        self.assertEqual(
            tools._track_list(["Header\n1. Song A\n2. Song B"]),
            ["Song A", "Song B"],
        )
        self.assertEqual(tools._track_list(None), [])

    def test_track_list_parses_json_objects_from_models(self) -> None:
        raw = '[{"artist": "A R Rahman", "name": "Kun Faya Kun"}, {"name": "Tere Bina"}]'
        self.assertEqual(
            tools._track_list(raw),
            ["Kun Faya Kun A R Rahman", "Tere Bina"],
        )
        self.assertEqual(
            tools._track_list([{"title": "Song", "artist": "Artist"}]),
            ["Song Artist"],
        )
        self.assertEqual(
            tools._track_list({"tracks": [{"url": "https://example.com/a"}]}),
            ["https://example.com/a"],
        )

    def test_csv_preview_reports_columns_and_limit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-csv-test-") as tmp:
            path = Path(tmp) / "data.csv"
            path.write_text("name,score\nAda,10\nGrace,20\nLinus,30\n", encoding="utf-8")
            preview = tools._csv_preview(path, 2)
            self.assertIn("Columns (2): name, score", preview)
            self.assertIn("Ada", preview)
            self.assertIn("Grace", preview)
            self.assertNotIn("Linus", preview)
            self.assertIn("showing at most 2", preview)


class ReadDataTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_csv_under_home(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-read-test-", dir=Path.home()) as tmp:
            path = Path(tmp) / "people.csv"
            path.write_text("name,age\nAda,36\nGrace,45\n", encoding="utf-8")
            result = await tools.tool_read_data({"path": str(path)})
            self.assertIn("Columns (2): name, age", result)
            self.assertIn("Ada", result)
            self.assertIn("Grace", result)
            self.assertIn("Deterministic profile", result)
            self.assertIn("sum=81", result)

    async def test_reads_json_under_home(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-read-test-", dir=Path.home()) as tmp:
            path = Path(tmp) / "items.json"
            path.write_text('{"items": [1, 2, 3]}', encoding="utf-8")
            result = await tools.tool_read_data({"path": str(path)})
            self.assertIn("JSON object", result)
            self.assertIn('"items"', result)
            self.assertIn("Deterministic profile", result)
            self.assertIn("sum=6", result)


class SqliteToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_select_query(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-sql-test-", dir=Path.home()) as tmp:
            path = Path(tmp) / "sample.db"
            conn = sqlite3.connect(path)
            try:
                conn.execute("CREATE TABLE people (name TEXT, age INTEGER)")
                conn.executemany(
                    "INSERT INTO people(name, age) VALUES (?, ?)",
                    [("Ada", 36), ("Grace", 45)],
                )
                conn.commit()
            finally:
                conn.close()

            result = await tools.tool_query_sqlite(
                {"path": str(path), "query": "SELECT name, age FROM people ORDER BY name"}
            )
            self.assertIn("Ada", result)
            self.assertIn("Grace", result)
            self.assertIn("2 row(s)", result)

            overview = await tools.tool_read_data({"path": str(path)})
            self.assertIn("people: 2 row(s)", overview)

    async def test_research_report_refuses_local_dataset(self) -> None:
        result = await tools.tool_research_report({"topic": "quarterly-sales.csv"})
        self.assertIn("local file", result)
        self.assertIn("read_data", result)

    async def test_write_query_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-sql-test-", dir=Path.home()) as tmp:
            path = Path(tmp) / "sample.db"
            conn = sqlite3.connect(path)
            try:
                conn.execute("CREATE TABLE people (name TEXT)")
                conn.commit()
            finally:
                conn.close()
            with self.assertRaises(ValueError):
                await tools.tool_query_sqlite(
                    {"path": str(path), "query": "DELETE FROM people"}
                )


if __name__ == "__main__":
    unittest.main()
