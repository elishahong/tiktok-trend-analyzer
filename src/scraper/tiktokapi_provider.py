"""Free/unofficial TikTok keyword scraper via the TikTokApi library.

Heads-up: this drives a real browser (playwright) against TikTok's private web
API. It breaks whenever TikTok changes things and may show captchas. When it
fails, switch to the Apify provider. Requires TIKTOK_MS_TOKEN (the msToken
cookie from a logged-in tiktok.com browser session).
"""
import asyncio
import os
from typing import List

from ..models import Video


class TikTokApiProvider:
    name = "tiktokapi"

    def __init__(self):
        self.ms_token = os.environ.get("TIKTOK_MS_TOKEN")
        if not self.ms_token:
            raise SystemExit("TIKTOK_MS_TOKEN not set — add it to .env (see README).")

    def search(self, keyword: str, count: int = 30) -> List[Video]:
        return asyncio.run(self._search(keyword, count))

    async def _search(self, keyword: str, count: int) -> List[Video]:
        from TikTokApi import TikTokApi  # lazy import: heavy dependency

        videos: List[Video] = []
        async with TikTokApi() as api:
            await api.create_sessions(
                ms_tokens=[self.ms_token],
                num_sessions=1,
                sleep_after=3,
                browser=os.environ.get("TIKTOK_BROWSER", "chromium"),
            )
            async for v in api.search.videos(keyword, count=count):
                d = v.as_dict
                stats = d.get("stats") or {}
                author = d.get("author") or {}
                author_stats = d.get("authorStats") or {}
                music = d.get("music") or {}
                uid = author.get("uniqueId", "")
                vid = str(d.get("id", ""))
                videos.append(Video(
                    id=vid,
                    url=f"https://www.tiktok.com/@{uid}/video/{vid}",
                    description=d.get("desc", ""),
                    author=uid,
                    author_followers=author_stats.get("followerCount", 0) or 0,
                    views=stats.get("playCount", 0) or 0,
                    likes=stats.get("diggCount", 0) or 0,
                    comments=stats.get("commentCount", 0) or 0,
                    shares=stats.get("shareCount", 0) or 0,
                    saves=stats.get("collectCount", 0) or 0,
                    duration_sec=(d.get("video") or {}).get("duration", 0) or 0,
                    created_at=str(d.get("createTime", "")),
                    music_title=music.get("title", ""),
                    music_original=bool(music.get("original", False)),
                    hashtags=[
                        t.get("hashtagName", "")
                        for t in (d.get("textExtra") or [])
                        if t.get("hashtagName")
                    ],
                ))
        return [v for v in videos if v.id]
