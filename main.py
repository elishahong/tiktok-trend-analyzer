#!/usr/bin/env python3
"""TikTok Trend Analyzer — scrape by keyword, find what wins, learn how to copy it.

Usage:
  python main.py run --keyword "skincare routine" --count 30 --top 10
  python main.py run --provider mock --keyword demo --no-transcribe   # offline test
"""
import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

from src.models import Video, composite_score              # noqa: E402
from src.scraper import get_provider                        # noqa: E402
from src import downloader, transcriber, analyzer, report  # noqa: E402


def slugify(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")[:60]


def cmd_run(args):
    keyword = args.keyword
    out_root = Path(args.out_dir) / slugify(keyword)
    out_root.mkdir(parents=True, exist_ok=True)

    # 1. Scrape ------------------------------------------------------------
    provider = get_provider(args.provider)
    print(f"[1/5] Scraping up to {args.count} videos for '{keyword}' "
          f"via {provider.name}...")
    videos = provider.search(keyword, count=args.count)
    if not videos:
        sys.exit("No videos returned — try another keyword or provider.")
    print(f"      got {len(videos)} videos")

    # 2. Rank --------------------------------------------------------------
    max_views = max(v.views for v in videos) or 1
    videos.sort(key=lambda v: composite_score(v, max_views), reverse=True)
    top = videos[: args.top]
    print(f"[2/5] Ranked by views + engagement; analyzing top {len(top)}")

    raw_path = out_root / "videos_raw.json"
    raw_path.write_text(json.dumps([v.to_dict() for v in videos],
                                   indent=2, ensure_ascii=False))

    # 3. Download ----------------------------------------------------------
    if args.transcribe:
        print("[3/5] Downloading top videos (yt-dlp)...")
        for v in top:
            if not v.local_path and v.url.startswith("http"):
                downloader.download(v, str(out_root / "videos"))
    else:
        print("[3/5] Skipping download (--no-transcribe)")

    # 4. Transcribe ----------------------------------------------------------
    if args.transcribe:
        print("[4/5] Transcribing scripts (faster-whisper, first run downloads "
              "the model)...")
        for v in top:
            if v.local_path and not v.transcript:
                t = transcriber.transcribe(v.local_path, args.whisper_model)
                if t:
                    v.transcript = t
                    print(f"      ✓ @{v.author}: {t[:60]}...")
    else:
        print("[4/5] Skipping transcription")

    # 5. Analyze + report ----------------------------------------------------
    print("[5/5] Analyzing patterns...")
    heur = analyzer.heuristic_patterns(top)
    claude_md = None
    if args.llm:
        claude_md = analyzer.claude_analysis(top, keyword)

    md = report.build_report(keyword, top, heur, claude_md)
    report_path = out_root / "report.md"
    report_path.write_text(md)

    print(f"\nDone. Report: {report_path}")
    print(f"Raw data:    {raw_path}")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="scrape + analyze a keyword")
    r.add_argument("--keyword", required=True, help='e.g. "skincare routine"')
    r.add_argument("--count", type=int, default=30,
                   help="videos to scrape before ranking (default 30)")
    r.add_argument("--top", type=int, default=10,
                   help="top videos to deep-analyze (default 10)")
    r.add_argument("--provider", default="auto",
                   choices=["auto", "apify", "tiktokapi", "mock"])
    r.add_argument("--no-transcribe", dest="transcribe", action="store_false",
                   help="skip video download + whisper transcription")
    r.add_argument("--no-llm", dest="llm", action="store_false",
                   help="skip the Claude analysis (heuristics only)")
    r.add_argument("--whisper-model", default="base",
                   help="faster-whisper model size (tiny/base/small/medium)")
    r.add_argument("--out-dir", default=str(ROOT / "output"),
                   help="base output directory (default ./output)")
    r.set_defaults(func=cmd_run)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
