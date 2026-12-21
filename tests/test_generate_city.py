import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from scripts.generate_city import (
    ContributionDay,
    _building_height,
    _tier_for_count,
    compute_stats,
    fetch_contributions,
    parse_calendar_html,
    parse_graphql_response,
    render_city_svg,
)


class TestParsers(unittest.TestCase):
    def test_parse_graphql_response_happy_path(self):
        payload = {
            "data": {
                "user": {
                    "contributionsCollection": {
                        "contributionCalendar": {
                            "totalContributions": 7,
                            "weeks": [
                                {
                                    "contributionDays": [
                                        {"date": "2026-01-04", "contributionCount": 2, "weekday": 0},
                                        {"date": "2026-01-05", "contributionCount": 5, "weekday": 1},
                                    ]
                                }
                            ],
                        }
                    }
                }
            }
        }
        weeks = parse_graphql_response(payload)
        self.assertEqual(len(weeks), 1)
        self.assertEqual(weeks[0][0], ContributionDay("2026-01-04", 2, 0))
        self.assertEqual(weeks[0][1], ContributionDay("2026-01-05", 5, 1))

    def test_parse_graphql_response_errors_and_missing_user(self):
        with self.assertRaises(ValueError):
            parse_graphql_response({"errors": [{"message": "Bad credentials"}]})
        with self.assertRaises(ValueError):
            parse_graphql_response({"data": {"user": None}})
        with self.assertRaises(ValueError):
            parse_graphql_response("not-a-dict")  # type: ignore[arg-type]

    def test_parse_calendar_html_with_tooltips_and_commas(self):
        html = """
        <table>
          <td id="c0" data-date="2026-01-04" data-level="0"></td>
          <td id="c1" data-date="2026-01-05" data-level="4"></td>
          <td id="c2" data-date="2026-01-11" data-level="2"></td>
        </table>
        <tool-tip for="c0">No contributions on January 4th.</tool-tip>
        <tool-tip for="c1">1,024 contributions on January 5th.</tool-tip>
        <tool-tip for="c2">3 contributions on January 11th.</tool-tip>
        """
        weeks = parse_calendar_html(html)
        self.assertEqual(len(weeks), 2)
        self.assertEqual(weeks[0][0], ContributionDay("2026-01-04", 0, 0))
        self.assertEqual(weeks[0][1], ContributionDay("2026-01-05", 1024, 1))
        self.assertEqual(weeks[1][0], ContributionDay("2026-01-11", 3, 0))

    def test_parse_calendar_html_empty_and_malformed(self):
        self.assertEqual(parse_calendar_html(""), [])
        self.assertEqual(parse_calendar_html("<div>no calendar</div>"), [])
        self.assertEqual(parse_calendar_html(None), [])  # type: ignore[arg-type]

    def test_fetch_contributions_rejects_invalid_username(self):
        for bad in ("", "   ", "bad/user", "user?foo=1", "../etc"):
            with self.assertRaises(ValueError):
                fetch_contributions(bad)


class TestStatsAndScaling(unittest.TestCase):
    def test_compute_stats_empty(self):
        stats = compute_stats([])
        self.assertEqual(stats.total, 0)
        self.assertEqual(stats.active_days, 0)
        self.assertEqual(stats.longest_streak, 0)
        self.assertEqual(stats.current_streak, 0)
        self.assertEqual(stats.busiest_count, 0)
        self.assertEqual(stats.busiest_date, "—")

    def test_compute_stats_streaks_and_busiest(self):
        weeks = [
            [
                ContributionDay("2026-01-01", 2, 4),
                ContributionDay("2026-01-02", 5, 5),
                ContributionDay("2026-01-03", 1, 6),
                ContributionDay("2026-01-04", 0, 0),
                ContributionDay("2026-01-05", 12, 1),
                ContributionDay("2026-01-06", 12, 2),
                ContributionDay("2026-01-07", 0, 3),  # today = 0, yesterday active -> streak 2
            ]
        ]
        stats = compute_stats(weeks)
        self.assertEqual(stats.total, 32)
        self.assertEqual(stats.active_days, 5)
        self.assertEqual(stats.longest_streak, 3)
        self.assertEqual(stats.current_streak, 2)
        self.assertEqual(stats.busiest_count, 12)
        self.assertEqual(stats.busiest_date, "2026-01-06")

    def test_tier_and_height_bounds(self):
        self.assertEqual(_tier_for_count(0, 30), 0)
        self.assertEqual(_tier_for_count(30, 30), 4)
        self.assertEqual(_tier_for_count(1, 1), 2)
        self.assertEqual(_building_height(0, 30), 3.0)
        self.assertAlmostEqual(_building_height(30, 30, max_height=82.0), 82.0)
        self.assertGreater(_building_height(15, 30), _building_height(2, 30))


class TestSvgRendering(unittest.TestCase):
    def test_render_city_svg_valid_xml_and_stats(self):
        weeks = [
            [
                ContributionDay(f"2026-01-{day:02d}", day * 2 if day % 2 else 0, (day - 1) % 7)
                for day in range(1, 15)
            ]
        ]
        svg = render_city_svg("Nafis71", weeks, updated_at="2026-12-16 UTC")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("@Nafis71", svg)
        self.assertIn("CONTRIBUTION CITY", svg)
        self.assertIn("SYNCED 2026-12-16 UTC", svg)
        self.assertIn('attributeName="points"', svg)
        self.assertIn('dur="9s"', svg)
        self.assertIn('repeatCount="indefinite"', svg)
        self.assertNotIn("GitSkins", svg)

    def test_render_city_svg_zero_contributions_and_escaping(self):
        weeks = [[ContributionDay("2026-01-01", 0, 4)]]
        svg = render_city_svg("user<script>&", weeks, updated_at="2026-12-16")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("user&lt;script&gt;&amp;", svg)
        self.assertNotIn("<script>", svg)
        self.assertNotIn('attributeName="points"', svg)

    def test_render_city_svg_trims_to_53_weeks_and_bounds(self):
        import re

        weeks = [
            [ContributionDay(f"2025-01-{(w % 28) + 1:02d}", 30 if w in (0, 52) else 3, d) for d in range(7)]
            for w in range(60)
        ]
        svg = render_city_svg("Nafis71", weeks, updated_at="2026-12-16")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        pts = [(float(x), float(y)) for x, y in re.findall(r"(-?\d+\.\d+),(-?\d+\.\d+)", svg)]
        self.assertTrue(pts)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertGreaterEqual(min(xs), 30.0)
        self.assertLessEqual(max(xs), 810.0)
        self.assertGreaterEqual(min(ys), 64.0)
        self.assertLessEqual(max(ys), 340.0)

    def test_render_city_svg_light_theme(self):
        weeks = [[ContributionDay("2026-01-04", 5, 0)]]
        svg = render_city_svg("Nafis71", weeks, updated_at="2026-12-20 UTC", theme="light")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("#FFFFFF", svg)
        self.assertIn("#1F2328", svg)


if __name__ == "__main__":
    unittest.main()
