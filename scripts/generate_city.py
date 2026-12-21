#!/usr/bin/env python3
"""Generate a self-hosted isometric Contribution City SVG from GitHub activity.

Uses only the Python standard library so GitHub Actions runs in ~2 seconds with
zero package installs. Fetches data via GitHub GraphQL API when GITHUB_TOKEN is
present, falling back to GitHub's public contributions calendar endpoint.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape

GRAPHQL_URL = "https://api.github.com/graphql"
CALENDAR_URL = "https://github.com/users/{username}/contributions"
USER_AGENT = "nafis71-contribution-city/1.0"

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            weekday
          }
        }
      }
    }
  }
}
"""

# Palette aligned with unified github-dark architectural theme (#0D1117 / #161B22 / #30363D)
TIER_COLORS: dict[int, tuple[str, str, str]] = {
    # tier: (top_face, left_face, right_face)
    0: ("#1C2330", "#141A24", "#0E131B"),
    1: ("#26A641", "#1B7A30", "#115320"),
    2: ("#39D353", "#26A641", "#196C2E"),
    3: ("#58A6FF", "#1F6FEB", "#1158C7"),
    4: ("#A371F7", "#8957E5", "#6E40C9"),
}

TIER_COLORS_LIGHT: dict[int, tuple[str, str, str]] = {
    0: ("#EAECEF", "#D8DEE4", "#D0D7DE"),
    1: ("#4AC26B", "#2DA44E", "#1A7F37"),
    2: ("#2DA44E", "#1A7F37", "#116329"),
    3: ("#218BFF", "#0969DA", "#0550AE"),
    4: ("#A475F9", "#8250DF", "#6639BA"),
}

CITY_THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg0": "#0D1117", "bg1": "#101620", "border": "#30363D",
        "pill_bg": "#161B22", "divider": "#21262D",
        "text_main": "#F0F6FC", "text_sub": "#9CA3AF", "text_muted": "#8B949E", "text_pill": "#E6EDF3",
        "month_fill": "#6E7681", "base0": "#161B22", "base1": "#0D1117",
        "base_left": "#161B22", "base_right": "#0B0F14",
        "road": "#1B222C", "road_dash": "#6E7681",
        "river0": "#0A2E4D", "river1": "#0F4C81", "river_stroke": "#1F6FEB", "river_shimmer": "#79C0FF",
        "bridge": "#30363D", "bridge_stroke": "#58A6FF",
        "shadow_op": "0.55", "star_fill": "#94A3B8", "star_mult": "1.0",
        "lamp_pole": "#484F58", "lamp_glow": "#FDE68A",
        "kpi_total": "#F0F6FC", "kpi_active": "#3FB950", "kpi_streak": "#F78166", "kpi_long": "#58A6FF", "kpi_busiest": "#D2A8FF",
        "accent_blue": "#58A6FF", "accent_green": "#3FB950", "accent_purple": "#D2A8FF",
        "legend_0": "#1C2330", "legend_1": "#26A641", "legend_2": "#39D353", "legend_3": "#58A6FF", "legend_4": "#A371F7",
    },
    "light": {
        "bg0": "#FFFFFF", "bg1": "#F6F8FA", "border": "#D0D7DE",
        "pill_bg": "#F6F8FA", "divider": "#D8DEE4",
        "text_main": "#1F2328", "text_sub": "#57606A", "text_muted": "#6E7781", "text_pill": "#1F2328",
        "month_fill": "#57606A", "base0": "#F6F8FA", "base1": "#EAECEF",
        "base_left": "#D0D7DE", "base_right": "#AFB8C1",
        "road": "#E6EBF1", "road_dash": "#8C959F",
        "river0": "#B6E3FF", "river1": "#54AEFF", "river_stroke": "#0969DA", "river_shimmer": "#FFFFFF",
        "bridge": "#D0D7DE", "bridge_stroke": "#0969DA",
        "shadow_op": "0.18", "star_fill": "#8C959F", "star_mult": "0.45",
        "lamp_pole": "#8C959F", "lamp_glow": "#BF8700",
        "kpi_total": "#1F2328", "kpi_active": "#1A7F37", "kpi_streak": "#BC4C00", "kpi_long": "#0969DA", "kpi_busiest": "#8250DF",
        "accent_blue": "#0969DA", "accent_green": "#1A7F37", "accent_purple": "#8250DF",
        "legend_0": "#EAECEF", "legend_1": "#4AC26B", "legend_2": "#2DA44E", "legend_3": "#218BFF", "legend_4": "#8250DF",
    },
}


@dataclass(frozen=True)
class ContributionDay:
    date: str
    count: int
    weekday: int  # 0 = Sunday .. 6 = Saturday


@dataclass(frozen=True)
class CityStats:
    total: int
    active_days: int
    longest_streak: int
    current_streak: int
    busiest_count: int
    busiest_date: str


def parse_graphql_response(payload: dict) -> list[list[ContributionDay]]:
    """Extract weekly grid of ContributionDay objects from GitHub GraphQL JSON."""
    if not isinstance(payload, dict):
        raise ValueError("GraphQL payload must be a JSON object")
    if payload.get("errors"):
        messages = ", ".join(str(e.get("message", e)) for e in payload["errors"])
        raise ValueError(f"GitHub GraphQL error: {messages}")

    user = (payload.get("data") or {}).get("user")
    if not user:
        raise ValueError("GitHub user not found in GraphQL response")

    calendar = (
        user.get("contributionsCollection", {}).get("contributionCalendar") or {}
    )
    raw_weeks = calendar.get("weeks") or []
    weeks: list[list[ContributionDay]] = []
    for week in raw_weeks:
        days: list[ContributionDay] = []
        for idx, day in enumerate(week.get("contributionDays") or []):
            date_str = str(day.get("date", "")).strip()
            count = max(0, int(day.get("contributionCount", 0)))
            weekday = int(day.get("weekday", idx))
            if date_str:
                days.append(ContributionDay(date=date_str, count=count, weekday=weekday))
        if days:
            weeks.append(days)
    return weeks


_TD_TAG_RE = re.compile(r"<td\b([^>]*\bdata-date=\"\d{4}-\d{2}-\d{2}\"[^>]*)>", re.IGNORECASE)
_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')
_TOOLTIP_RE = re.compile(
    r'<tool-tip\b[^>]*\bfor="([^"]+)"[^>]*>([^<]+)</tool-tip>', re.IGNORECASE
)
_COUNT_RE = re.compile(r"(\d[\d,]*)\s+contribution", re.IGNORECASE)


def parse_calendar_html(html: str) -> list[list[ContributionDay]]:
    """Parse GitHub's public /users/<user>/contributions HTML fragment into weeks."""
    if not html or not isinstance(html, str):
        return []

    tooltip_counts: dict[str, int] = {}
    for cell_id, text in _TOOLTIP_RE.findall(html):
        match = _COUNT_RE.search(text)
        tooltip_counts[cell_id] = int(match.group(1).replace(",", "")) if match else 0

    by_date: dict[str, ContributionDay] = {}
    for attr_blob in _TD_TAG_RE.findall(html):
        attrs = dict(_ATTR_RE.findall(attr_blob))
        date_str = attrs.get("data-date", "").strip()
        if not date_str:
            continue
        cell_id = attrs.get("id", "")
        if "data-count" in attrs and attrs["data-count"].isdigit():
            count = int(attrs["data-count"])
        elif cell_id in tooltip_counts:
            count = tooltip_counts[cell_id]
        else:
            # Fallback to data-level approximation if tooltip missing
            level = int(attrs.get("data-level", "0") or 0)
            count = (0, 1, 4, 8, 14)[min(max(level, 0), 4)]
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            # Convert Python weekday (Mon=0..Sun=6) to GitHub weekday (Sun=0..Sat=6)
            weekday = (dt.weekday() + 1) % 7
        except ValueError:
            continue
        by_date[date_str] = ContributionDay(date=date_str, count=max(0, count), weekday=weekday)

    if not by_date:
        return []

    sorted_days = [by_date[d] for d in sorted(by_date)]
    weeks: list[list[ContributionDay]] = []
    current_week: list[ContributionDay] = []
    for day in sorted_days:
        if day.weekday == 0 and current_week:
            weeks.append(current_week)
            current_week = []
        current_week.append(day)
    if current_week:
        weeks.append(current_week)
    return weeks


def fetch_contributions(username: str, token: str | None = None, timeout: int = 20) -> list[list[ContributionDay]]:
    """Fetch contribution weeks from GitHub GraphQL (with token) or public HTML."""
    clean_user = username.strip()
    if not clean_user or not re.fullmatch(r"[A-Za-z0-9-]+", clean_user):
        raise ValueError(f"Invalid GitHub username: {username!r}")

    if token:
        body = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": clean_user}}).encode("utf-8")
        req = urllib.request.Request(
            GRAPHQL_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return parse_graphql_response(payload)

    req = urllib.request.Request(
        CALENDAR_URL.format(username=clean_user),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    weeks = parse_calendar_html(html)
    if not weeks:
        raise ValueError(f"No contribution calendar data found for user {clean_user!r}")
    return weeks


def compute_stats(weeks: Iterable[Iterable[ContributionDay]]) -> CityStats:
    """Compute totals, streaks, and busiest day across chronological contribution days."""
    days = sorted((d for week in weeks for d in week), key=lambda d: d.date)
    if not days:
        return CityStats(0, 0, 0, 0, 0, "—")

    total = 0
    active_days = 0
    longest_streak = 0
    running_streak = 0
    busiest_count = 0
    busiest_date = "—"

    for day in days:
        total += day.count
        if day.count > 0:
            active_days += 1
            running_streak += 1
            if running_streak > longest_streak:
                longest_streak = running_streak
            if day.count >= busiest_count:
                busiest_count = day.count
                busiest_date = day.date
        else:
            running_streak = 0

    # Current streak: trailing active days, allowing today (last entry) to be 0 if yesterday was active
    current_streak = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx].count == 0:
        idx -= 1
    while idx >= 0 and days[idx].count > 0:
        current_streak += 1
        idx -= 1

    return CityStats(
        total=total,
        active_days=active_days,
        longest_streak=longest_streak,
        current_streak=current_streak,
        busiest_count=busiest_count,
        busiest_date=busiest_date,
    )


def _tier_for_count(count: int, max_count: int) -> int:
    if count <= 0:
        return 0
    if max_count <= 1:
        return 2
    ratio = math.log1p(count) / math.log1p(max_count)
    if ratio < 0.30:
        return 1
    if ratio < 0.58:
        return 2
    if ratio < 0.82:
        return 3
    return 4


def _building_height(count: int, max_count: int, max_height: float = 82.0) -> float:
    if count <= 0:
        return 3.0
    if max_count <= 0:
        return 10.0
    # Smooth log+linear blend so medium days look architectural while peak days tower
    norm = (0.55 * (math.log1p(count) / math.log1p(max_count))) + (0.45 * (count / max_count))
    return round(10.0 + norm * (max_height - 10.0), 2)


def _format_short_date(iso_date: str) -> str:
    if not iso_date or iso_date == "—":
        return "—"
    try:
        return datetime.strptime(iso_date, "%Y-%m-%d").strftime("%b %d, %Y")
    except ValueError:
        return iso_date


def _iso_project(col: int, row: int, origin_x: float, origin_y: float, dx: float, dy: float) -> tuple[float, float]:
    """Project (week_col, day_row) onto 2D isometric coordinates."""
    x = origin_x + (col - row) * dx
    y = origin_y + (col + row) * dy
    return x, y


def _render_tree(cx: float, cy: float, scale: float = 1.0) -> str:
    """Render a compact low-poly 3D isometric tree (trunk + 2-tone canopy)."""
    tw = 1.2 * scale
    th = 4.0 * scale
    cw = 4.2 * scale
    ch = 2.4 * scale
    # Trunk
    trunk = f'<rect x="{cx - tw / 2:.1f}" y="{cy - th:.1f}" width="{tw:.1f}" height="{th:.1f}" fill="#6E4E37" />'
    # Lower canopy diamond/cone + upper crown
    ty = cy - th
    left_c = f"{cx - cw:.1f},{ty - 1.5 * scale:.1f} {cx:.1f},{ty + ch - 1.5 * scale:.1f} {cx:.1f},{ty - 7.5 * scale:.1f}"
    right_c = f"{cx + cw:.1f},{ty - 1.5 * scale:.1f} {cx:.1f},{ty + ch - 1.5 * scale:.1f} {cx:.1f},{ty - 7.5 * scale:.1f}"
    return (
        f"{trunk}"
        f'<polygon points="{left_c}" fill="#2EA043" />'
        f'<polygon points="{right_c}" fill="#196C2E" />'
    )


def _render_building(
    cx: float,
    cy: float,
    dx: float,
    dy: float,
    height: float,
    tier: int,
    animate_beacon: bool,
    progress: float = 0.0,
    peak_label: str = "",
    tier_palette: dict[int, tuple[str, str, str]] | None = None,
) -> str:
    """Render one isometric 3D building prism with a continuous 9s build/rebuild SMIL loop."""
    palette = tier_palette or TIER_COLORS
    top_color, left_color, right_color = palette[tier]
    # Slightly inset footprint so streets appear cleanly between buildings
    s = 0.84
    w = dx * s
    h = dy * s

    # Base diamond corners: N, E, S, W
    bx_n, by_n = cx, cy - h
    bx_e, by_e = cx + w, cy
    bx_s, by_s = cx, cy + h
    bx_w, by_w = cx - w, cy

    # Roof diamond corners shifted up by `height`
    tx_n, ty_n = bx_n, by_n - height
    tx_e, ty_e = bx_e, by_e - height
    tx_s, ty_s = bx_s, by_s - height
    tx_w, ty_w = bx_w, by_w - height

    full_left = f"{tx_w:.1f},{ty_w:.1f} {tx_s:.1f},{ty_s:.1f} {bx_s:.1f},{by_s:.1f} {bx_w:.1f},{by_w:.1f}"
    full_right = f"{tx_s:.1f},{ty_s:.1f} {tx_e:.1f},{ty_e:.1f} {bx_e:.1f},{by_e:.1f} {bx_s:.1f},{by_s:.1f}"
    full_top = f"{tx_n:.1f},{ty_n:.1f} {tx_e:.1f},{ty_e:.1f} {tx_s:.1f},{ty_s:.1f} {tx_w:.1f},{ty_w:.1f}"

    if tier <= 2:
        return (
            f'<polygon points="{full_left}" fill="{left_color}" />'
            f'<polygon points="{full_right}" fill="{right_color}" />'
            f'<polygon points="{full_top}" fill="{top_color}" />'
        )

    flat_left = f"{bx_w:.1f},{by_w:.1f} {bx_s:.1f},{by_s:.1f} {bx_s:.1f},{by_s:.1f} {bx_w:.1f},{by_w:.1f}"
    flat_right = f"{bx_s:.1f},{by_s:.1f} {bx_e:.1f},{by_e:.1f} {bx_e:.1f},{by_e:.1f} {bx_s:.1f},{by_s:.1f}"
    flat_top = f"{bx_n:.1f},{by_n:.1f} {bx_e:.1f},{by_e:.1f} {bx_s:.1f},{by_s:.1f} {bx_w:.1f},{by_w:.1f}"

    # 9s continuous construction loop: flat -> smooth rise -> hold skyline -> fold down
    p = min(max(progress, 0.0), 1.0)
    t_start = round(0.02 + p * 0.22, 3)
    t_peak = round(t_start + 0.11, 3)
    t_hold = round(0.78 + p * 0.07, 3)
    t_end = round(t_hold + 0.08, 3)
    key_times = f"0;{t_peak};{t_hold};1"
    splines = "0.22 1 0.36 1;0 0 1 1;0.4 0 0.8 1"
    loop_dur = "9s"

    parts = [
        f'<polygon points="{flat_left}" fill="{left_color}">'
        f'<animate attributeName="points" values="{flat_left};{full_left};{full_left};{flat_left}" '
        f'keyTimes="{key_times}" calcMode="spline" keySplines="{splines}" dur="{loop_dur}" repeatCount="indefinite" />'
        "</polygon>",
        f'<polygon points="{flat_right}" fill="{right_color}">'
        f'<animate attributeName="points" values="{flat_right};{full_right};{full_right};{flat_right}" '
        f'keyTimes="{key_times}" calcMode="spline" keySplines="{splines}" dur="{loop_dur}" repeatCount="indefinite" />'
        "</polygon>",
        f'<polygon points="{flat_top}" fill="{top_color}">'
        f'<animate attributeName="points" values="{flat_top};{full_top};{full_top};{flat_top}" '
        f'keyTimes="{key_times}" calcMode="spline" keySplines="{splines}" dur="{loop_dur}" repeatCount="indefinite" />'
        "</polygon>",
    ]

    # Stepped architectural crown on tall peak towers
    crown_h = 0.0
    if tier == 4 and height >= 40.0:
        crown_h = 9.0
        cw = w * 0.56
        ch = h * 0.56
        cbx_n, cby_n = cx, ty_n + (h - ch)
        cbx_e, cby_e = cx + cw, ty_e
        cbx_s, cby_s = cx, ty_s - (h - ch)
        cbx_w, cby_w = cx - cw, ty_w
        ctx_n, cty_n = cbx_n, cby_n - crown_h
        ctx_e, cty_e = cbx_e, cby_e - crown_h
        ctx_s, cty_s = cbx_s, cby_s - crown_h
        ctx_w, cty_w = cbx_w, cby_w - crown_h
        c_left = f"{ctx_w:.1f},{cty_w:.1f} {ctx_s:.1f},{cty_s:.1f} {cbx_s:.1f},{cby_s:.1f} {cbx_w:.1f},{cby_w:.1f}"
        c_right = f"{ctx_s:.1f},{cty_s:.1f} {ctx_e:.1f},{cty_e:.1f} {cbx_e:.1f},{cby_e:.1f} {cbx_s:.1f},{cby_s:.1f}"
        c_top = f"{ctx_n:.1f},{cty_n:.1f} {ctx_e:.1f},{cty_e:.1f} {ctx_s:.1f},{cty_s:.1f} {ctx_w:.1f},{cty_w:.1f}"
        c_on = round(min(t_peak + 0.02, t_hold - 0.02), 3)
        c_times = f"0;{t_peak};{c_on};{t_hold};{t_end};1"
        parts.extend([
            f'<polygon points="{c_left}" fill="{left_color}" opacity="0"><animate attributeName="opacity" values="0;0;1;1;0;0" keyTimes="{c_times}" dur="{loop_dur}" repeatCount="indefinite" /></polygon>',
            f'<polygon points="{c_right}" fill="{right_color}" opacity="0"><animate attributeName="opacity" values="0;0;1;1;0;0" keyTimes="{c_times}" dur="{loop_dur}" repeatCount="indefinite" /></polygon>',
            f'<polygon points="{c_top}" fill="#C084FC" opacity="0"><animate attributeName="opacity" values="0;0;1;1;0;0" keyTimes="{c_times}" dur="{loop_dur}" repeatCount="indefinite" /></polygon>',
        ])

    # Lit skyscraper windows + vertical glass facade highlights
    if tier >= 3 and height >= 36.0:
        win_color = "#F8FAFC" if tier == 4 else "#E0F2FE"
        win_on = round(min(t_peak + 0.02, t_hold - 0.02), 3)
        win_times = f"0;{t_peak};{win_on};{t_hold};{t_end};1"
        glass_h = max(8.0, height - 10.0)
        parts.append(
            f'<rect x="{cx - w * 0.22:.1f}" y="{ty_s + 4.0:.1f}" width="1.4" height="{glass_h:.1f}" fill="{win_color}" fill-opacity="0">'
            f'<animate attributeName="fill-opacity" values="0;0;0.20;0.20;0;0" keyTimes="{win_times}" dur="{loop_dur}" repeatCount="indefinite" />'
            "</rect>"
        )
        floors = min(4, int((height - 14) // 14))
        for f_idx in range(floors):
            wy = ty_s + 10.0 + f_idx * 13.0
            wx_l = cx - w * 0.45
            wx_r = cx + w * 0.45
            parts.append(
                f'<rect x="{wx_l:.1f}" y="{wy:.1f}" width="2.8" height="3.2" rx="0.6" fill="{win_color}" fill-opacity="0">'
                f'<animate attributeName="fill-opacity" values="0;0;0.78;0.78;0;0" keyTimes="{win_times}" dur="{loop_dur}" repeatCount="indefinite" />'
                "</rect>"
            )
            parts.append(
                f'<rect x="{wx_r - 2.8:.1f}" y="{wy:.1f}" width="2.8" height="3.2" rx="0.6" fill="{win_color}" fill-opacity="0">'
                f'<animate attributeName="fill-opacity" values="0;0;0.55;0.55;0;0" keyTimes="{win_times}" dur="{loop_dur}" repeatCount="indefinite" />'
                "</rect>"
            )

    # Rooftop beacon + subtle holographic build spire on peak towers
    if animate_beacon and tier == 4:
        spire_base = ty_n - crown_h + h * 0.4
        spire_top = ty_n - crown_h - 9.0
        b_on = round(min(t_peak + 0.02, t_hold - 0.02), 3)
        b_times = f"0;{t_peak};{b_on};{t_hold};{t_end};1"
        parts.append(
            f'<line x1="{cx:.1f}" y1="{spire_base:.1f}" x2="{cx:.1f}" y2="{spire_top:.1f}" stroke="#D2A8FF" stroke-width="1.2" stroke-opacity="0">'
            f'<animate attributeName="stroke-opacity" values="0;0;0.85;0.85;0;0" keyTimes="{b_times}" dur="{loop_dur}" repeatCount="indefinite" />'
            "</line>"
        )
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{spire_top:.1f}" r="2.2" fill="#D2A8FF" opacity="0">'
            f'<animate attributeName="opacity" values="0;0;1;0.3;1;0;0" keyTimes="0;{t_peak};{b_on};{round((b_on + t_hold) / 2, 3)};{t_hold};{t_end};1" dur="{loop_dur}" repeatCount="indefinite" />'
            "</circle>"
        )

    if peak_label:
        tag_y = ty_n - crown_h - 17.0
        p_on = round(min(t_peak + 0.02, t_hold - 0.02), 3)
        p_times = f"0;{t_peak};{p_on};{t_hold};{t_end};1"
        parts.append(
            f'<g opacity="0">'
            f'<rect x="{cx - 24:.1f}" y="{tag_y - 10:.1f}" width="48" height="14" rx="4" fill="#161B22" stroke="#A371F7" stroke-width="0.8" />'
            f'<text x="{cx:.1f}" y="{tag_y:.1f}" text-anchor="middle" font-family="\'Cascadia Code\', Consolas, monospace" font-size="8" font-weight="700" fill="#D2A8FF">{peak_label}</text>'
            f'<animate attributeName="opacity" values="0;0;0.95;0.95;0;0" keyTimes="{p_times}" dur="{loop_dur}" repeatCount="indefinite" />'
            "</g>"
        )

    return "".join(parts)


def render_city_svg(
    username: str,
    weeks: list[list[ContributionDay]],
    *,
    updated_at: str | None = None,
    theme: str = "dark",
) -> str:
    """Render the complete isometric Contribution City SVG string."""
    t = CITY_THEMES.get(theme, CITY_THEMES["dark"])
    tier_palette = TIER_COLORS_LIGHT if theme == "light" else TIER_COLORS
    safe_user = escape(username.strip() or "developer")
    stats = compute_stats(weeks)
    all_days = [d for week in weeks for d in week]
    max_count = max((d.count for d in all_days), default=0)

    # Zoom into the most recent 26 weeks (6 months) so towers render ~1.8x larger & dramatic
    # while footer KPIs still reflect the full 1-year contribution totals.
    trimmed_weeks = weeks[-26:]
    num_weeks = max(len(trimmed_weeks), 1)

    width, height = 840, 420
    dx = 17.0
    dy = 4.7
    # Center the 26x7 diamond grid horizontally around width/2 and leave room for boulevard + river
    origin_x = (width / 2.0) - ((num_weeks - 1 - 6) / 2.0) * dx
    origin_y = 136.0

    # Baseplate diamond corners surrounding the full city + boulevard + riverfront
    pad_w, pad_e = 1.0, 1.0
    pad_n, pad_s = 0.85, 2.35
    bp_n = _iso_project(-pad_w, -pad_n, origin_x, origin_y, dx, dy)
    bp_e = _iso_project(num_weeks - 1 + pad_e, -pad_n, origin_x, origin_y, dx, dy)
    bp_s = _iso_project(num_weeks - 1 + pad_e, 6 + pad_s, origin_x, origin_y, dx, dy)
    bp_w = _iso_project(-pad_w, 6 + pad_s, origin_x, origin_y, dx, dy)
    base_depth = 14.0

    # Isometric Boulevard Road (row 6.7 .. 7.45) & Canal/River (row 7.55 .. 8.35)
    rd_nw = _iso_project(-pad_w, 6.65, origin_x, origin_y, dx, dy)
    rd_ne = _iso_project(num_weeks - 1 + pad_e, 6.65, origin_x, origin_y, dx, dy)
    rd_se = _iso_project(num_weeks - 1 + pad_e, 7.45, origin_x, origin_y, dx, dy)
    rd_sw = _iso_project(-pad_w, 7.45, origin_x, origin_y, dx, dy)
    rd_mid_w = _iso_project(-pad_w + 0.3, 7.05, origin_x, origin_y, dx, dy)
    rd_mid_e = _iso_project(num_weeks - 1 + pad_e - 0.3, 7.05, origin_x, origin_y, dx, dy)

    rv_nw = _iso_project(-pad_w, 7.58, origin_x, origin_y, dx, dy)
    rv_ne = _iso_project(num_weeks - 1 + pad_e, 7.58, origin_x, origin_y, dx, dy)
    rv_se = _iso_project(num_weeks - 1 + pad_e, 8.32, origin_x, origin_y, dx, dy)
    rv_sw = _iso_project(-pad_w, 8.32, origin_x, origin_y, dx, dy)
    rv_mid_w = _iso_project(-pad_w + 0.4, 7.95, origin_x, origin_y, dx, dy)
    rv_mid_e = _iso_project(num_weeks - 1 + pad_e - 0.4, 7.95, origin_x, origin_y, dx, dy)

    # Two isometric bridges across the canal
    bridges_svg: list[str] = []
    for b_col in (7.0, 18.0):
        bw_n = _iso_project(b_col - 0.6, 7.48, origin_x, origin_y, dx, dy)
        be_n = _iso_project(b_col + 0.6, 7.48, origin_x, origin_y, dx, dy)
        be_s = _iso_project(b_col + 0.6, 8.38, origin_x, origin_y, dx, dy)
        bw_s = _iso_project(b_col - 0.6, 8.38, origin_x, origin_y, dx, dy)
        bridges_svg.append(
            f'<polygon points="{bw_n[0]:.1f},{bw_n[1]:.1f} {be_n[0]:.1f},{be_n[1]:.1f} {be_s[0]:.1f},{be_s[1]:.1f} {bw_s[0]:.1f},{bw_s[1]:.1f}" fill="{t["bridge"]}" stroke="{t["bridge_stroke"]}" stroke-width="0.6" stroke-opacity="0.55" />'
        )

    # Build depth-sorted cells (painter's algorithm: smaller col + row drawn first)
    cells: list[tuple[int, int, ContributionDay]] = []
    for col, week in enumerate(trimmed_weeks):
        for day in week:
            cells.append((col, day.weekday, day))
    cells.sort(key=lambda item: (item[0] + item[1], item[0]))

    # Compute wave progress across active columns so the city builds smoothly left-to-right
    active_cols = [col for col, _, day in cells if day.count > 0]
    min_active_col = min(active_cols) if active_cols else 0
    max_active_col = max(active_cols) if active_cols else max(num_weeks - 1, 1)
    active_span = max(max_active_col - min_active_col, 1)

    buildings_svg: list[str] = []
    trees_svg: list[str] = []
    beacon_idx = 0
    for col, row, day in cells:
        cx, cy = _iso_project(col, row, origin_x, origin_y, dx, dy)
        tier = _tier_for_count(day.count, max_count)
        b_height = _building_height(day.count, max_count)
        animate = tier == 4 and beacon_idx < 14
        if animate:
            beacon_idx += 1
        col_progress = (col - min_active_col) / active_span
        progress = min(1.0, max(0.0, col_progress * 0.88 + (row / 6.0) * 0.12))
        peak_tag = (
            f"PEAK {day.count}"
            if stats.busiest_count > 0 and day.date == stats.busiest_date and day.count == stats.busiest_count
            else ""
        )
        buildings_svg.append(
            _render_building(
                cx,
                cy,
                dx,
                dy,
                b_height,
                tier,
                animate,
                progress=progress,
                peak_label=peak_tag,
                tier_palette=tier_palette,
            )
        )
        # Plant deterministic park trees on select inactive plots for urban greenery
        if tier == 0 and (col * 7 + row) % 5 == 0 and row in (0, 2, 4, 6):
            trees_svg.append(_render_tree(cx, cy - 2.0, scale=0.85))

    # Roadside boulevard trees & streetlights along row 6.55
    streetlights_svg: list[str] = []
    for t_col in range(0, num_weeks, 2):
        tx, ty = _iso_project(t_col + 0.3, 6.52, origin_x, origin_y, dx, dy)
        if t_col % 4 == 0:
            streetlights_svg.append(
                f'<line x1="{tx:.1f}" y1="{ty:.1f}" x2="{tx:.1f}" y2="{ty - 6.0:.1f}" stroke="{t["lamp_pole"]}" stroke-width="0.9" />'
                f'<circle cx="{tx:.1f}" cy="{ty - 6.5:.1f}" r="1.4" fill="{t["lamp_glow"]}" opacity="0.85" />'
            )
        else:
            trees_svg.append(_render_tree(tx, ty, scale=0.95))

    # Subtle isometric street grid lines & dynamic month labels along front-left edge
    grid_lines_svg: list[str] = []
    month_labels_svg: list[str] = []
    seen_months: set[str] = set()
    month_names = ("", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    for col, week in enumerate(trimmed_weeks):
        if col % 4 == 0:
            gs = _iso_project(col - 0.5, -0.5, origin_x, origin_y, dx, dy)
            ge = _iso_project(col - 0.5, 6.5, origin_x, origin_y, dx, dy)
            grid_lines_svg.append(
                f'<line x1="{gs[0]:.1f}" y1="{gs[1]:.1f}" x2="{ge[0]:.1f}" y2="{ge[1]:.1f}" stroke="{t["divider"]}" stroke-width="0.7" opacity="0.75" />'
            )
        if week:
            parts_d = week[0].date.split("-")
            if len(parts_d) >= 2 and parts_d[1].isdigit():
                m_idx = int(parts_d[1])
                ym_key = f"{parts_d[0]}-{parts_d[1]}"
                if 1 <= m_idx <= 12 and ym_key not in seen_months:
                    seen_months.add(ym_key)
                    mx, my = _iso_project(col, 8.95, origin_x, origin_y, dx, dy)
                    month_labels_svg.append(
                        f'<text x="{mx:.1f}" y="{my + 10:.1f}" text-anchor="middle" font-family="\'Cascadia Code\', Consolas, monospace" font-size="9.5" font-weight="600" fill="{t["month_fill"]}">{month_names[m_idx]}</text>'
                    )

    # Subtle deterministic starfield in the dark sky
    stars = [
        (72, 88, 1.1, 0.35), (138, 76, 1.4, 0.5), (210, 102, 1.0, 0.3),
        (300, 80, 1.2, 0.4), (410, 72, 1.5, 0.55), (520, 84, 1.1, 0.35),
        (620, 74, 1.3, 0.45), (710, 92, 1.0, 0.35), (776, 80, 1.4, 0.5),
        (104, 126, 1.0, 0.25), (748, 130, 1.2, 0.35), (672, 112, 1.0, 0.3),
    ]
    stars_svg = "".join(
        f'<circle cx="{sx}" cy="{sy}" r="{sr}" fill="{t["star_fill"]}" fill-opacity="{so * float(t["star_mult"]):.2f}" />'
        for sx, sy, sr, so in stars
    )

    updated_label = escape(
        updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d UTC")
    )
    busiest_label = (
        f"{stats.busiest_count} ({_format_short_date(stats.busiest_date)})"
        if stats.busiest_count > 0
        else "0"
    )

    return f'''<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Contribution City for @{safe_user}">
  <defs>
    <linearGradient id="cityBg" x1="0" y1="0" x2="{width}" y2="{height}" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{t["bg0"]}" />
      <stop offset="52%" stop-color="{t["bg1"]}" />
      <stop offset="100%" stop-color="{t["bg0"]}" />
    </linearGradient>
    <radialGradient id="cityGlow" cx="50%" cy="54%" r="44%">
      <stop offset="0%" stop-color="{t["accent_blue"]}" stop-opacity="0.14">
        <animate attributeName="stop-opacity" values="0.09;0.18;0.09" dur="5.2s" repeatCount="indefinite" />
      </stop>
      <stop offset="55%" stop-color="{t["accent_green"]}" stop-opacity="0.06">
        <animate attributeName="stop-opacity" values="0.03;0.09;0.03" dur="5.2s" repeatCount="indefinite" />
      </stop>
      <stop offset="100%" stop-color="{t["bg0"]}" stop-opacity="0" />
    </radialGradient>
    <linearGradient id="baseTop" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t["base0"]}" />
      <stop offset="100%" stop-color="{t["base1"]}" />
    </linearGradient>
    <linearGradient id="riverGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t["river0"]}" />
      <stop offset="50%" stop-color="{t["river1"]}" />
      <stop offset="100%" stop-color="{t["river0"]}" />
    </linearGradient>
    <radialGradient id="islandShadow" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#000000" stop-opacity="{t["shadow_op"]}" />
      <stop offset="100%" stop-color="#000000" stop-opacity="0" />
    </radialGradient>
  </defs>

  <!-- Outer Card -->
  <rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="16" fill="url(#cityBg)" stroke="{t["border"]}" stroke-width="1.5" />
  <rect x="2" y="2" width="{width - 4}" height="{height - 4}" rx="15" fill="url(#cityGlow)" />

  <!-- Sky Stars -->
  <g>{stars_svg}</g>

  <!-- Header -->
  <g>
    <text x="28" y="40" font-family="'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif" font-size="19" font-weight="700" fill="{t["text_main"]}" letter-spacing="0.3">CONTRIBUTION CITY</text>
    <rect x="234" y="21" width="104" height="24" rx="6" fill="{t["pill_bg"]}" stroke="{t["border"]}" />
    <text x="286" y="37" text-anchor="middle" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="12" font-weight="700" fill="{t["accent_blue"]}">@{safe_user}</text>
    <text x="28" y="61" font-family="'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif" font-size="13" fill="{t["text_sub"]}">26-week live skyline — towers rise with daily commit intensity</text>

    <!-- Live Sync Pill -->
    <rect x="598" y="21" width="214" height="28" rx="14" fill="{t["pill_bg"]}" stroke="{t["border"]}" />
    <circle cx="614" cy="35" r="3.8" fill="{t["accent_green"]}">
      <animate attributeName="opacity" values="1;0.35;1" dur="2.2s" repeatCount="indefinite" />
    </circle>
    <text x="626" y="39" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="11.5" font-weight="600" fill="{t["text_pill"]}">SYNCED {updated_label}</text>
  </g>

  <!-- Floating Island Drop Shadow -->
  <ellipse cx="420" cy="252" rx="340" ry="72" fill="url(#islandShadow)" />

  <!-- Isometric Baseplate, Boulevard & Riverfront -->
  <g>
    <polygon points="{bp_w[0]:.1f},{bp_w[1]:.1f} {bp_s[0]:.1f},{bp_s[1]:.1f} {bp_s[0]:.1f},{bp_s[1] + base_depth:.1f} {bp_w[0]:.1f},{bp_w[1] + base_depth:.1f}" fill="{t["base_left"]}" />
    <polygon points="{bp_s[0]:.1f},{bp_s[1]:.1f} {bp_e[0]:.1f},{bp_e[1]:.1f} {bp_e[0]:.1f},{bp_e[1] + base_depth:.1f} {bp_s[0]:.1f},{bp_s[1] + base_depth:.1f}" fill="{t["base_right"]}" />
    <polygon points="{bp_n[0]:.1f},{bp_n[1]:.1f} {bp_e[0]:.1f},{bp_e[1]:.1f} {bp_s[0]:.1f},{bp_s[1]:.1f} {bp_w[0]:.1f},{bp_w[1]:.1f}" fill="url(#baseTop)" stroke="{t["border"]}" stroke-width="1" />
    {"".join(grid_lines_svg)}
    <!-- Asphalt Boulevard Road -->
    <polygon points="{rd_nw[0]:.1f},{rd_nw[1]:.1f} {rd_ne[0]:.1f},{rd_ne[1]:.1f} {rd_se[0]:.1f},{rd_se[1]:.1f} {rd_sw[0]:.1f},{rd_sw[1]:.1f}" fill="{t["road"]}" stroke="{t["border"]}" stroke-width="0.6" />
    <line x1="{rd_mid_w[0]:.1f}" y1="{rd_mid_w[1]:.1f}" x2="{rd_mid_e[0]:.1f}" y2="{rd_mid_e[1]:.1f}" stroke="{t["road_dash"]}" stroke-width="0.8" stroke-dasharray="4 4" opacity="0.7" />
    <!-- Glowing City Canal / River + Neon Reflections + Boat -->
    <polygon points="{rv_nw[0]:.1f},{rv_nw[1]:.1f} {rv_ne[0]:.1f},{rv_ne[1]:.1f} {rv_se[0]:.1f},{rv_se[1]:.1f} {rv_sw[0]:.1f},{rv_sw[1]:.1f}" fill="url(#riverGrad)" stroke="{t["river_stroke"]}" stroke-width="0.6" stroke-opacity="0.55" />
    <line x1="{rv_mid_w[0]:.1f}" y1="{rv_mid_w[1]:.1f}" x2="{rv_mid_e[0]:.1f}" y2="{rv_mid_e[1]:.1f}" stroke="{t["river_shimmer"]}" stroke-width="0.8" stroke-dasharray="6 10" opacity="0.55">
      <animate attributeName="stroke-dashoffset" values="0;-32" dur="3.5s" repeatCount="indefinite" />
    </line>
    <line x1="{rv_mid_e[0] - 110:.1f}" y1="{rv_mid_e[1] - 30:.1f}" x2="{rv_mid_e[0] - 60:.1f}" y2="{rv_mid_e[1] - 16:.1f}" stroke="{t["accent_purple"]}" stroke-width="1.4" opacity="0.28" />
    <line x1="{rv_mid_e[0] - 190:.1f}" y1="{rv_mid_e[1] - 52:.1f}" x2="{rv_mid_e[0] - 140:.1f}" y2="{rv_mid_e[1] - 38:.1f}" stroke="{t["accent_blue"]}" stroke-width="1.4" opacity="0.28" />
    <circle cx="{rv_mid_w[0]:.1f}" cy="{rv_mid_w[1]:.1f}" r="2.0" fill="{t["river_shimmer"]}">
      <animate attributeName="cx" values="{rv_mid_w[0]:.1f};{rv_mid_e[0]:.1f}" dur="13s" repeatCount="indefinite" />
      <animate attributeName="cy" values="{rv_mid_w[1]:.1f};{rv_mid_e[1]:.1f}" dur="13s" repeatCount="indefinite" />
    </circle>
    {"".join(bridges_svg)}
  </g>
  <g>{"".join(month_labels_svg)}</g>

  <!-- Isometric Skyline, Parks & Streetlights -->
  <g>{"".join(buildings_svg)}</g>
  <g>{"".join(trees_svg)}{"".join(streetlights_svg)}</g>

  <!-- Moving Boulevard Traffic Lights -->
  <g>
    <circle cx="{rd_mid_w[0]:.1f}" cy="{rd_mid_w[1]:.1f}" r="1.6" fill="#FDE68A">
      <animate attributeName="cx" values="{rd_mid_w[0]:.1f};{rd_mid_e[0]:.1f}" dur="6.5s" repeatCount="indefinite" />
      <animate attributeName="cy" values="{rd_mid_w[1]:.1f};{rd_mid_e[1]:.1f}" dur="6.5s" repeatCount="indefinite" />
    </circle>
    <circle cx="{rd_mid_e[0]:.1f}" cy="{rd_mid_e[1]:.1f}" r="1.5" fill="#F85149">
      <animate attributeName="cx" values="{rd_mid_e[0]:.1f};{rd_mid_w[0]:.1f}" dur="8s" repeatCount="indefinite" />
      <animate attributeName="cy" values="{rd_mid_e[1]:.1f};{rd_mid_w[1]:.1f}" dur="8s" repeatCount="indefinite" />
    </circle>
  </g>

  <!-- Ambient Sky Data Drones -->
  <g opacity="0.85">
    <circle cx="180" cy="112" r="1.8" fill="#58A6FF">
      <animate attributeName="cx" values="140;700" dur="8.5s" repeatCount="indefinite" />
      <animate attributeName="cy" values="118;92" dur="8.5s" repeatCount="indefinite" />
      <animate attributeName="opacity" values="0;0.9;0.9;0" keyTimes="0;0.15;0.85;1" dur="8.5s" repeatCount="indefinite" />
    </circle>
    <circle cx="660" cy="136" r="1.6" fill="#A371F7">
      <animate attributeName="cx" values="690;180" dur="11s" repeatCount="indefinite" />
      <animate attributeName="cy" values="128;102" dur="11s" repeatCount="indefinite" />
      <animate attributeName="opacity" values="0;0.85;0.85;0" keyTimes="0;0.15;0.85;1" dur="11s" repeatCount="indefinite" />
    </circle>
  </g>

  <!-- Legend -->
  <g font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="11" fill="{t["text_muted"]}">
    <text x="604" y="328">LOW</text>
    <rect x="634" y="319" width="13" height="11" rx="2" fill="{t["legend_0"]}" stroke="{t["border"]}" />
    <rect x="652" y="319" width="13" height="11" rx="2" fill="{t["legend_1"]}" />
    <rect x="670" y="319" width="13" height="11" rx="2" fill="{t["legend_2"]}" />
    <rect x="688" y="319" width="13" height="11" rx="2" fill="{t["legend_3"]}" />
    <rect x="706" y="319" width="13" height="11" rx="2" fill="{t["legend_4"]}" />
    <text x="726" y="328">PEAK</text>
  </g>

  <!-- Footer KPI Strip -->
  <line x1="28" y1="344" x2="{width - 28}" y2="344" stroke="{t["divider"]}" stroke-width="1" />
  <g font-family="'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif">
    <text x="28" y="368" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="10.5" font-weight="700" fill="{t["text_muted"]}" letter-spacing="0.5">CONTRIBUTIONS (1Y)</text>
    <text x="28" y="396" font-size="23" font-weight="700" fill="{t["kpi_total"]}">{stats.total:,}</text>

    <text x="198" y="368" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="10.5" font-weight="700" fill="{t["text_muted"]}" letter-spacing="0.5">ACTIVE DAYS</text>
    <text x="198" y="396" font-size="23" font-weight="700" fill="{t["kpi_active"]}">{stats.active_days}</text>

    <text x="334" y="368" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="10.5" font-weight="700" fill="{t["text_muted"]}" letter-spacing="0.5">CURRENT STREAK</text>
    <text x="334" y="396" font-size="23" font-weight="700" fill="{t["kpi_streak"]}">{stats.current_streak}d</text>

    <text x="488" y="368" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="10.5" font-weight="700" fill="{t["text_muted"]}" letter-spacing="0.5">LONGEST STREAK</text>
    <text x="488" y="396" font-size="23" font-weight="700" fill="{t["kpi_long"]}">{stats.longest_streak}d</text>

    <text x="642" y="368" font-family="'Cascadia Code', Consolas, 'Liberation Mono', monospace" font-size="10.5" font-weight="700" fill="{t["text_muted"]}" letter-spacing="0.5">BUSIEST DAY</text>
    <text x="642" y="396" font-size="19" font-weight="700" fill="{t["kpi_busiest"]}">{escape(busiest_label)}</text>
  </g>
</svg>
'''


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate isometric Contribution City SVG.")
    parser.add_argument("--username", required=True, help="GitHub username")
    parser.add_argument("--output", default="assets/contribution-city.svg", help="Output SVG path")
    parser.add_argument("--theme", choices=("dark", "light"), default="dark", help="Color theme")
    parser.add_argument("--light-output", default=None, help="Optional second output path for light theme SVG")
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    try:
        weeks = fetch_contributions(args.username, token=token)
    except (urllib.error.URLError, ValueError) as exc:
        print(f"Error fetching contributions for {args.username}: {exc}", file=sys.stderr)
        return 1

    svg = render_city_svg(args.username, weeks, theme=args.theme)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    if args.light_output:
        light_path = Path(args.light_output)
        light_path.parent.mkdir(parents=True, exist_ok=True)
        light_path.write_text(render_city_svg(args.username, weeks, theme="light"), encoding="utf-8")
    stats = compute_stats(weeks)
    print(
        f"Generated {out_path} for @{args.username}: "
        f"{stats.total} contributions, {stats.active_days} active days, "
        f"longest streak {stats.longest_streak}d, busiest {stats.busiest_count} ({stats.busiest_date})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
