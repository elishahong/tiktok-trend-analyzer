import os
from typing import List

from ..models import Video


def get_provider(name: str):
    """Resolve a scraper provider by name, or auto-detect from env."""
    if name == "auto":
        if os.environ.get("APIFY_TOKEN"):
            name = "apify"
        elif os.environ.get("TIKTOK_MS_TOKEN"):
            name = "tiktokapi"
        else:
            raise SystemExit(
                "No scraping provider configured. Set APIFY_TOKEN (recommended) or "
                "TIKTOK_MS_TOKEN in .env — see README.md. Or use --provider mock to test."
            )
    if name == "apify":
        from .apify_provider import ApifyProvider
        return ApifyProvider()
    if name == "tiktokapi":
        from .tiktokapi_provider import TikTokApiProvider
        return TikTokApiProvider()
    if name == "mock":
        from .mock_provider import MockProvider
        return MockProvider()
    raise SystemExit(f"Unknown provider: {name}")
