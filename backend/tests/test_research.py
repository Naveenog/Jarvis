"""Tests for research intent parsing, source extraction, and report prompts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.research import (
    _parse_brave,
    _parse_ddg,
    build_calculation_appendix,
    build_data_report,
    build_data_report_messages,
    build_research_messages,
    is_delegation_request,
    extract_data_path,
    extract_format,
    extract_html_text,
    extract_topic,
    is_local_data_request,
    is_research_request,
    profile_local_data,
    replace_data_appendix,
    spoken_summary,
    with_source_links,
)


class ResearchIntentTests(unittest.TestCase):
    def test_rd_request_is_research(self) -> None:
        text = "do an R&D analysis on local-first AI assistants and write a report in PDF"
        self.assertTrue(is_research_request(text))
        self.assertEqual(extract_topic(text), "local-first AI assistants")
        self.assertEqual(extract_format(text), "pdf")

    def test_plain_report_is_not_research(self) -> None:
        self.assertFalse(is_research_request("write a report about my holiday"))
        self.assertFalse(is_research_request("play some music"))
        self.assertFalse(is_research_request("open the browser"))

    def test_local_data_is_not_web_research(self) -> None:
        text = "analyze this CSV and write a report"
        self.assertTrue(is_local_data_request(text))
        self.assertFalse(is_research_request(text))

    def test_explicit_web_research_overrides_local_data(self) -> None:
        text = "do web research on this CSV tool and write a report"
        self.assertTrue(is_research_request(text))

    def test_explicit_delegation_is_detected(self) -> None:
        self.assertTrue(
            is_delegation_request(
                "use delegate_task with agent data to inspect the sales table"
            )
        )
        self.assertTrue(
            is_delegation_request("ask the research agent to check this claim")
        )
        self.assertFalse(is_delegation_request("the data is in the report"))

    def test_topic_extraction_variants(self) -> None:
        self.assertEqual(
            extract_topic("research the impact of AI on jobs"),
            "impact of AI on jobs",
        )
        self.assertEqual(
            extract_topic("conduct a competitive analysis of note apps in markdown"),
            "note apps",
        )

    def test_topic_drops_save_delivery_clauses(self) -> None:
        self.assertEqual(
            extract_topic(
                "Do a short R&D analysis on local-first AI assistant architectures "
                "and save the report as a PDF."
            ),
            "local-first AI assistant architectures",
        )
        self.assertEqual(
            extract_topic("research the impact of AI on jobs and save it as a PDF"),
            "impact of AI on jobs",
        )
        self.assertEqual(
            extract_topic("analyze the local-first AI market and email me the report"),
            "local-first AI market",
        )
        self.assertEqual(
            extract_topic("research the effects of AI and automation on jobs"),
            "effects of AI and automation on jobs",
        )

    def test_format_defaults_to_docx(self) -> None:
        self.assertEqual(extract_format("write a research report on batteries"), "docx")
        self.assertEqual(extract_format("write a research report on batteries in md"), "md")


class HtmlExtractionTests(unittest.TestCase):
    def test_extracts_readable_content_and_ignores_navigation(self) -> None:
        markup = """
        <html>
          <head>
            <title>Battery Research</title>
            <meta name="description" content="A short description.">
            <style>.x { color: red; }</style>
            <script>alert('noise')</script>
          </head>
          <body>
            <nav>Home | About</nav>
            <article>
              <h1>Solid-state batteries</h1>
              <p>Solid electrolytes may improve safety.</p>
              <p>Manufacturing cost remains a challenge.</p>
            </article>
            <footer>Copyright noise</footer>
          </body>
        </html>
        """
        title, text = extract_html_text(markup)
        self.assertEqual(title, "Battery Research")
        self.assertIn("Solid-state batteries", text)
        self.assertIn("Solid electrolytes", text)
        self.assertNotIn("Home | About", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("Copyright noise", text)
        self.assertTrue(text.startswith("A short description."))


class SearchParserTests(unittest.TestCase):
    def test_brave_parser(self) -> None:
        markup = """
        <a href="https://example.com/a">
          <div class="title search-snippet-title" title="Example result">Example</div>
          <cite class="snippet-url">https://example.com/a</cite>
        </a>
        <div class="content desktop-default-regular">A useful snippet about example.</div>
        """
        results = _parse_brave(markup, "example", limit=3)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Example result")
        self.assertEqual(results[0]["url"], "https://example.com/a")

    def test_duckduckgo_parser_decodes_redirect(self) -> None:
        markup = """
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage">
          Example page
        </a>
        <div class="result__snippet">A snippet about the example page.</div>
        """
        results = _parse_ddg(markup, "example", limit=3)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://example.com/page")


class PromptAndSummaryTests(unittest.TestCase):
    def test_prompt_contains_citations_and_sources(self) -> None:
        messages = build_research_messages(
            "solid-state batteries",
            [
                {
                    "title": "Battery review",
                    "url": "https://example.com/battery",
                    "text": "Evidence about batteries.",
                }
            ],
        )
        user = messages[-1]["content"]
        self.assertIn("References", user)
        self.assertIn("[1]", user)
        self.assertIn("https://example.com/battery", user)
        self.assertIn("solid-state batteries", user)

    def test_spoken_summary_prefers_executive_summary(self) -> None:
        report = """
        # Battery report

        ## Executive summary
        Solid-state cells are promising. Costs remain high. Pilot lines are growing. This fourth sentence is extra.

        ## Key findings
        - More detail here.
        """
        summary = spoken_summary(report, "batteries")
        self.assertIn("Solid-state cells are promising.", summary)
        self.assertIn("Pilot lines are growing.", summary)
        self.assertNotIn("More detail here", summary)

    def test_source_links_are_added_when_model_omits_urls(self) -> None:
        report = "# Report\n\n## References\n\n[1] A source\n[2] Another source\n"
        sources = [
            {"title": "A source", "url": "https://example.com/a"},
            {"title": "Another source", "url": "https://example.com/b"},
        ]
        linked = with_source_links(report, sources)
        self.assertIn("## Source links", linked)
        self.assertIn("https://example.com/a", linked)
        self.assertIn("https://example.com/b", linked)

    def test_source_links_skip_urls_already_present(self) -> None:
        report = "# Report\n\nSee https://example.com/a for details.\n"
        sources = [
            {"title": "A source", "url": "https://example.com/a"},
            {"title": "Another source", "url": "https://example.com/b"},
        ]
        linked = with_source_links(report, sources)
        self.assertIn("https://example.com/b", linked)
        self.assertEqual(linked.count("https://example.com/a"), 1)


class LocalDataReportTests(unittest.TestCase):
    def test_extract_path_prefers_source_over_output(self) -> None:
        text = "analyse sales.csv and save the report as report.pdf"
        self.assertTrue(extract_data_path(text).endswith("sales.csv"))

    def test_profile_reports_numeric_totals_and_groups(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-profile-") as tmp:
            path = Path(tmp) / "sales.csv"
            path.write_text(
                "region,quarter,revenue,units\n"
                "North,Q1,125000,420\n"
                "South,Q1,98000,310\n"
                "East,Q1,143500,505\n"
                "West,Q1,87000,280\n"
                "North,Q2,138000,460\n"
                "South,Q2,105000,340\n"
                "East,Q2,151000,530\n"
                "West,Q2,93000,300\n",
                encoding="utf-8",
            )
            profile = profile_local_data(path)
            self.assertIn("Rows profiled: 8", profile)
            self.assertIn("revenue (numeric)", profile)
            self.assertIn("missing=0", profile)
            self.assertIn("sum=940,500", profile)
            self.assertIn("revenue by region: East=294,500", profile)
            self.assertIn("revenue by quarter: Q2=487,000", profile)

    def test_deterministic_data_report_uses_correct_extremes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-profile-") as tmp:
            path = Path(tmp) / "sales.csv"
            path.write_text(
                "region,quarter,revenue,units\n"
                "North,Q1,125000,420\n"
                "South,Q1,98000,310\n"
                "East,Q1,143500,505\n"
                "West,Q1,87000,280\n"
                "North,Q2,138000,460\n"
                "South,Q2,105000,340\n"
                "East,Q2,151000,530\n"
                "West,Q2,93000,300\n",
                encoding="utf-8",
            )
            report = build_data_report(
                profile_local_data(path), path, request="write a short report"
            )
            self.assertIn("# Sales Analysis Report", report)
            self.assertIn("Total revenue is 940,500", report)
            self.assertIn(
                "Revenue is highest for East (294,500) and lowest for West (180,000)",
                report,
            )
            self.assertIn(
                "Units is highest for East (1,035) and lowest for West (580)", report
            )
            self.assertIn("East has the highest revenue and units", report)
            self.assertIn("Q2 has the highest revenue and units", report)
            self.assertNotIn("North region had the highest units", report)
            self.assertNotIn("past year", report.lower())
            self.assertEqual(report.count("## Appendix: calculations"), 1)

    def test_deterministic_data_report_reports_missing_values(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-profile-") as tmp:
            path = Path(tmp) / "amounts.csv"
            path.write_text(
                "name,amount\nA,10\nB,20\nC,\nD,30\nE,40\n",
                encoding="utf-8",
            )
            report = build_data_report(profile_local_data(path), path)
            self.assertIn("Missing values were found in: amount (1)", report)
            self.assertNotIn("No missing values were found", report)

    def test_appendix_uses_only_profiled_figures(self) -> None:
        profile = (
            "- revenue (numeric): count=8, sum=940,500, mean=117,562.50\n"
            "- revenue by region: East=294,500; North=263,000\n"
        )
        report = (
            "# Sales\n\n## Key findings\n\nEast leads.\n\n"
            "## Appendix: Calculations\n\n"
            "* Q2 revenue = 151,000 + 105,000 + 230,000 (not present in the data)\n"
        )
        appendix = build_calculation_appendix(profile)
        self.assertIn("sum=940,500", appendix)
        self.assertIn("East=294,500", appendix)
        replaced = replace_data_appendix(report, profile)
        self.assertIn("East leads.", replaced)
        self.assertNotIn("230,000", replaced)
        self.assertIn("Deterministic totals", replaced)
        self.assertEqual(replaced.count("## Appendix: calculations"), 1)

    def test_model_named_appendix_is_replaced_not_duplicated(self) -> None:
        profile = "- revenue (numeric): count=2, sum=30, mean=15\n"
        report = (
            "# Report\n\n## Findings\n\nBody.\n\n"
            "## Deterministic Calculations Appendix\n\n"
            "* Total revenue: 30 = 10 + 20\n"
        )
        replaced = replace_data_appendix(report, profile)
        self.assertEqual(replaced.count("Appendix"), 1)
        self.assertNotIn("10 + 20", replaced)
        self.assertIn("sum=30", replaced)

    def test_setext_appendix_is_replaced_not_duplicated(self) -> None:
        profile = "- revenue (numeric): count=2, sum=30, mean=15\n"
        report = (
            "# Report\n\n## Findings\n\nBody.\n\n"
            "Deterministic Calculations Appendix\n"
            "================================\n\n"
            "* SELECT SUM(revenue) FROM sales\n"
        )
        replaced = replace_data_appendix(report, profile)
        self.assertEqual(replaced.count("Appendix"), 1)
        self.assertNotIn("SELECT SUM", replaced)
        self.assertIn("sum=30", replaced)

    def test_appendix_is_appended_when_model_omits_it(self) -> None:
        profile = "- revenue (numeric): count=2, sum=30, mean=15\n"
        replaced = replace_data_appendix("# Report\n\nBody.\n", profile)
        self.assertIn("## Appendix: calculations", replaced)
        self.assertIn("sum=30", replaced)

    def test_data_report_prompt_includes_profile_and_request(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-profile-") as tmp:
            path = Path(tmp) / "sales.csv"
            path.write_text("region,revenue\nNorth,10\nSouth,20\n", encoding="utf-8")
            messages = build_data_report_messages(
                path,
                "write a PDF report",
                "Columns (2): region, revenue\nNorth 10\nSouth 20",
                profile_local_data(path),
            )
            user = messages[-1]["content"]
            self.assertIn(str(path), user)
            self.assertIn("write a PDF report", user)
            self.assertIn("revenue (numeric)", user)
            self.assertIn("Data preview", user)


if __name__ == "__main__":
    unittest.main()
