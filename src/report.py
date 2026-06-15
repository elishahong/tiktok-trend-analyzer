"""Assemble the final markdown report."""
from datetime import date
from typing import List, Optional

from .models import Video


def _fmt(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def build_report(keyword: str, videos: List[Video],
                 heuristics_md: str, claude_md: Optional[str]) -> str:
    lines = [
        f"# TikTok Pattern Report — “{keyword}”",
        f"_{date.today().isoformat()} · {len(videos)} top videos analyzed_",
        "",
        "## Ranked Top Performers",
        "",
        "| # | Creator | Views | Likes | Comments | Shares | ER | Length | Link |",
        "|---|---------|-------|-------|----------|--------|----|--------|------|",
    ]
    for i, v in enumerate(videos, 1):
        lines.append(
            f"| {i} | @{v.author} | {_fmt(v.views)} | {_fmt(v.likes)} | "
            f"{_fmt(v.comments)} | {_fmt(v.shares)} | "
            f"{v.engagement_rate * 100:.1f}% | {v.duration_sec}s | "
            f"[open]({v.url}) |"
        )
    lines += ["", heuristics_md, ""]

    if claude_md:
        lines += ["---", "", claude_md, ""]
    else:
        lines += ["---", "",
                  "_Claude analysis skipped (no ANTHROPIC_API_KEY or --no-llm). "
                  "Set the key in .env for the full per-video breakdown, pattern "
                  "analysis and replication scripts._", ""]

    lines += ["---", "", "## Appendix: Raw Captions & Transcripts", ""]
    for i, v in enumerate(videos, 1):
        lines += [f"### {i}. @{v.author} — {_fmt(v.views)} views",
                  f"**Caption:** {v.description or '_none_'}",
                  f"**Sound:** {v.music_title or '_unknown_'}"
                  f"{' (original)' if v.music_original else ''}", ""]
        if v.transcript:
            lines += ["**Transcript:**", "", f"> {v.transcript}", ""]
        else:
            lines += ["_No transcript available._", ""]
    return "\n".join(lines)
