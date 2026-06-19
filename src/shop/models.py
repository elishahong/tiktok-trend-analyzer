"""Data model for a TikTok Shop product (top-selling research)."""
from dataclasses import dataclass, field, asdict
from typing import List, Optional


# region code -> (label, locale, currency symbol/code used for display)
REGIONS = {
    "US": ("United States", "en-US", "$"),
    "GB": ("United Kingdom", "en-GB", "£"),
    "IE": ("Ireland", "en-IE", "€"),
    "FR": ("France", "fr-FR", "€"),
    "DE": ("Germany", "de-DE", "€"),
    "IT": ("Italy", "it-IT", "€"),
    "ES": ("Spain", "es-ES", "€"),
    "AT": ("Austria", "de-AT", "€"),
    "BE": ("Belgium", "nl-BE", "€"),
    "NL": ("Netherlands", "nl-NL", "€"),
    "PL": ("Poland", "pl-PL", "zł"),
    "ID": ("Indonesia", "id-ID", "Rp"),
    "MY": ("Malaysia", "ms-MY", "RM"),
    "TH": ("Thailand", "th-TH", "฿"),
    "VN": ("Vietnam", "vi-VN", "₫"),
    "PH": ("Philippines", "en-PH", "₱"),
    "SG": ("Singapore", "en-SG", "S$"),
}


@dataclass
class Product:
    id: str
    title: str
    url: str = ""
    image: str = ""
    price: float = 0.0
    currency: str = ""
    sold_count: int = 0          # real on-platform "X sold" figure
    rating: float = 0.0          # 0-5
    review_count: int = 0
    shop_name: str = ""
    category: str = ""
    country: str = ""

    @property
    def revenue_proxy(self) -> float:
        """Best available revenue estimate: price x units sold.

        This is a *proxy*, not verified GMV — TikTok exposes units sold, not
        revenue, so we multiply by the listed price.
        """
        return round(self.price * self.sold_count, 2)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["revenue_proxy"] = self.revenue_proxy
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Product":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**d)


def product_score(p: Product, max_sold: int, max_rev: float) -> float:
    """Rank by units sold + revenue proxy, nudged by rating.

    Units sold is the strongest "is it actually selling" signal; the revenue
    proxy rewards higher-ticket winners; rating is a light tie-breaker.
    """
    sold_part = (p.sold_count / max_sold) if max_sold else 0.0
    rev_part = (p.revenue_proxy / max_rev) if max_rev else 0.0
    rating_part = (p.rating / 5.0) if p.rating else 0.6
    return 0.55 * sold_part + 0.35 * rev_part + 0.10 * rating_part


def rank_products(products: List[Product]) -> List[Product]:
    max_sold = max((p.sold_count for p in products), default=0)
    max_rev = max((p.revenue_proxy for p in products), default=0.0)
    return sorted(products,
                  key=lambda p: product_score(p, max_sold, max_rev),
                  reverse=True)
