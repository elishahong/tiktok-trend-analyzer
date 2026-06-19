"""Offline product provider — bundled sample data for testing the pipeline."""
import json
from pathlib import Path
from typing import List

from .models import Product

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "sample_products.json"


class MockProductProvider:
    name = "mock"
    needs_session = False

    def search(self, keyword: str, country: str = "US", count: int = 30,
               session_path: str = "", on_log=print) -> List[Product]:
        data = json.loads(SAMPLE.read_text())
        products = [Product.from_dict(d) for d in data]
        if keyword:
            kw = keyword.lower()
            filtered = [p for p in products
                        if kw in p.title.lower() or kw in p.category.lower()]
            products = filtered or products  # fall back to all if no match
        for p in products:
            p.country = country
        on_log(f"[mock] returning {min(len(products), count)} sample products")
        return products[:count]
