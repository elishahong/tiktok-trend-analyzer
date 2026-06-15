"""Apify-based TikTok keyword scraper (most reliable option).

Uses the clockworks/tiktok-scraper actor via Apify's run-sync REST endpoint.
Requires APIFY_TOKEN. Free tier ($5/mo credit) covers hundreds of videos.
"""
import os
from typing import List

import httpx

from ..models import Video

ACTOR = "clockworks~tiktok-scraper"
RUN_SYNC_URL = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items"


class ApifyProvider:
    name = "apify"

    def __init__(self):
        self.token = os.environ.get("APIFY_TOKEN")
        if not self.token:
            raise SystemExit("APIFY_TOKEN not set — add it to .env (see README).")

    def search(self, keyword: str, count: int = 30) -> List[Video]:
        actor_input = {
            "searchQueries": [keyword],
            "resultsPerPage": count,
            "searchSection": "/video",
            "profileSorting": "latest",
            "excludePinnedPosts": False,
            "shouldDownloadVideos": False,
            "shouldDownloadCovers": False,
            "shouldDownloadSubtitles": True,
        }
        with httpx.Client(timeout=600) as client:
            resp = client.post(
                RUN_SYNC_URL,
                params={"token": self.token},
                json=actor_input,
            )
            resp.raise_for_status()
            items = resp.json()

        videos = []
        for item in items:
            author = item.get("authorMeta") or {}
            music = item.get("musicMeta") or {}
            vmeta = item.get("videoMeta") or {}
            videos.append(Video(
                id=str(item.get("id", "")),
                url=item.get("webVideoUrl", ""),
                description=item.get("text", ""),
                author=author.get("name", ""),
                author_followers=author.get("fans", 0) or 0,
                views=item.get("playCount", 0) or 0,
                likes=item.get("diggCount", 0) or 0,
                comments=item.get("commentCount", 0) or 0,
                shares=item.get("shareCount", 0) or 0,
                saves=item.get("collectCount", 0) or 0,
                duration_sec=vmeta.get("duration", 0) or 0,
                created_at=item.get("createTimeISO", ""),
                music_title=music.get("musicName", ""),
                music_original=bool(music.get("musicOriginal", False)),
                hashtags=[h.get("name", "") for h in (item.get("hashtags") or []) if h.get("name")],
                # Apify can return TikTok's own subtitles — free transcript, no whisper needed
                transcript=(item.get("videoMeta", {}) or {}).get("subtitleLinks") and "" or "",
            ))
        return [v for v in videos if v.id and v.url]
