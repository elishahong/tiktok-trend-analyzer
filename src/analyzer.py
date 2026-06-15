"""Pattern analysis: fast heuristic stats + Claude-powered creative breakdown."""
import json
import os
import statistics
from collections import Counter
from datetime import datetime
from typing import List, Optional

from .models import Video


# ---------------------------------------------------------------- heuristics

def heuristic_patterns(videos: List[Video]) -> str:
    """Quantitative patterns across the top performers — no API key required."""
    if not videos:
        return "_No videos to analyze._"

    durations = [v.duration_sec for v in videos if v.duration_sec]
    ers = [v.engagement_rate for v in videos if v.views]
    caption_lens = [len(v.description) for v in videos]
    all_tags = Counter(t.lower() for v in videos for t in v.hashtags)
    original_sound = sum(1 for v in videos if v.music_original)

    hours = []
    for v in videos:
        ts = v.created_at
        try:
            if ts and ts.isdigit():
                hours.append(datetime.fromtimestamp(int(ts)).hour)
            elif ts:
                hours.append(datetime.fromisoformat(ts.replace("Z", "+00:00")).hour)
        except ValueError:
            pass

    lines = ["### Quantitative patterns (top performers)", ""]
    if durations:
        lines.append(f"- **Length:** {min(durations)}–{max(durations)}s "
                     f"(median {int(statistics.median(durations))}s)")
    if ers:
        lines.append(f"- **Engagement rate:** median "
                     f"{statistics.median(ers) * 100:.1f}% "
                     f"(top: {max(ers) * 100:.1f}%)")
    if caption_lens:
        lines.append(f"- **Caption length:** median {int(statistics.median(caption_lens))} chars")
    if all_tags:
        top = ", ".join(f"#{t} ({n}x)" for t, n in all_tags.most_common(8))
        lines.append(f"- **Recurring hashtags:** {top}")
    lines.append(f"- **Original sound:** {original_sound}/{len(videos)} videos "
                 f"use original audio (vs trending sounds)")
    if hours:
        common_hour = Counter(hours).most_common(1)[0][0]
        lines.append(f"- **Most common posting hour:** ~{common_hour}:00")

    hooks = [v.transcript.split(".")[0].strip()[:140]
             for v in videos if v.transcript]
    if hooks:
        lines += ["", "**Opening lines (first sentence of each script):**", ""]
        lines += [f"> {h}" for h in hooks[:8]]
    return "\n".join(lines)


# ------------------------------------------------------------- Claude engine

ANALYSIS_PROMPT = """You are a short-form video strategist who reverse-engineers viral TikTok content.

Below is scraped data for the top-performing TikTok videos for the keyword "{keyword}",
ranked by a blend of views and engagement rate. Each entry includes metadata and, where
available, the full spoken transcript.

<videos>
{videos_json}
</videos>

Produce a markdown analysis with EXACTLY these sections:

## Per-Video Breakdown
For each video (use `@author — views, ER%` as the sub-heading): what the creator did —
hook type and the exact hook used, content structure (beat-by-beat), pacing, CTA,
caption/hashtag strategy, sound choice, and a one-line "why this worked".

## Cross-Video Patterns
The repeatable patterns across these winners: hook formulas, structure templates,
length sweet spot, tone/POV, visual style cues inferable from the scripts, caption
formulas, hashtag strategy, sound strategy. Be specific and evidence-based — cite
which videos exhibit each pattern.

## Replication Playbook
Exact, actionable hacks to duplicate the success:
1. **Hook bank** — 8 ready-to-use hook lines adapted to "{keyword}", modeled on the winners.
2. **Structure template** — a second-by-second shooting template (0-3s, 3-10s, etc.).
3. **Three complete scripts** — word-for-word scripts (including [visual direction] in
   brackets) a creator could shoot today, each using a different winning pattern.
4. **Caption + hashtag formula** — with 3 example captions.
5. **Publishing checklist** — length, sound, posting time, first-hour tactics.

Ground every claim in the data. Where transcripts are missing, infer carefully from
captions/stats and say so. Do not invent statistics."""


def _videos_payload(videos: List[Video], transcript_chars: int = 4000) -> str:
    payload = []
    for rank, v in enumerate(videos, 1):
        d = v.to_dict()
        d["rank"] = rank
        d.pop("local_path", None)
        if d.get("transcript"):
            d["transcript"] = d["transcript"][:transcript_chars]
        payload.append(d)
    return json.dumps(payload, indent=1, ensure_ascii=False)


def claude_analysis(videos: List[Video], keyword: str) -> Optional[str]:
    """Deep creative analysis via the Claude API. Returns markdown or None."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("  ! ANTHROPIC_API_KEY not set — skipping Claude analysis "
              "(heuristic patterns still included).")
        return None

    import anthropic  # lazy import

    client = anthropic.Anthropic()
    prompt = ANALYSIS_PROMPT.format(
        keyword=keyword, videos_json=_videos_payload(videos)
    )
    with client.messages.stream(
        model="claude-opus-4-8",
        max_tokens=16000,
        thinking={"type": "adaptive"},
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        message = stream.get_final_message()
    return next((b.text for b in message.content if b.type == "text"), None)
