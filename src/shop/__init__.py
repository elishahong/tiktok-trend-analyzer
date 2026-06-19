"""TikTok Shop product-research providers (top-selling product finder)."""


def get_product_provider(name: str):
    """Resolve a product provider by name.

    * ``tiktok_shop`` — live scrape using the user's saved TikTok session
    * ``mock``        — bundled sample products, for offline pipeline testing
    """
    if name in ("auto", "tiktok_shop"):
        from .tiktok_shop_provider import TikTokShopProvider
        return TikTokShopProvider()
    if name == "mock":
        from .mock_provider import MockProductProvider
        return MockProductProvider()
    raise SystemExit(f"Unknown product provider: {name}")
