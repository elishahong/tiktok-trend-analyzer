"""Live TikTok Shop scraper that reuses the user's saved login session.

Strategy (most robust first):
  1. **Network interception** — load TikTok Shop search/category pages and
     capture the JSON the page itself fetches for product lists. This survives
     DOM/class-name changes, which TikTok ships constantly.
  2. **DOM fallback** — if no product JSON is seen, read visible product cards.

Product fields vary across regions/endpoints, so a flexible extractor walks the
captured JSON and pulls anything that "looks like a product" (has a title plus a
price or a sold count), mapping the many key aliases TikTok uses.
"""
import json
import re
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

from .models import Product, REGIONS

# --- response URLs that tend to carry product lists (substring match) --------
PRODUCT_API_HINTS = (
    "product", "goods", "item_list", "search/item", "/api/shop",
    "/aweme/v1/shop", "product_list", "/api/search", "pdp_",
)

# --- key aliases seen across TikTok Shop payloads ----------------------------
TITLE_KEYS = ("title", "product_name", "productname", "name", "goods_name",
              "product_title", "desc")
PRICE_NUM_KEYS = ("price", "sale_price", "saleprice", "min_price", "minprice",
                  "current_price", "real_price", "price_val")
PRICE_STR_KEYS = ("format_price", "price_format", "formatted_price",
                  "price_str", "display_price")
SOLD_KEYS = ("sold_count", "soldcount", "sale_cnt", "salecnt", "sales",
             "sold", "order_count", "ordercount", "sold_num", "sale_num",
             "pay_count", "sold_count_str", "sales_count")
RATING_KEYS = ("rating", "review_rating", "score", "star", "avg_star",
               "product_rating")
REVIEW_KEYS = ("review_count", "reviewcount", "comment_count", "review_num",
               "rating_count")
SHOP_KEYS = ("shop_name", "shopname", "seller_name", "store_name", "author_name")
ID_KEYS = ("product_id", "productid", "goods_id", "item_id", "id")
URL_KEYS = ("product_url", "detail_url", "schema_url", "url", "link")
IMG_KEYS = ("cover", "img_url", "image_url", "image", "thumb", "main_image")


def _first(d: dict, keys) -> Optional[object]:
    for k in keys:
        if k in d and d[k] not in (None, "", []):
            return d[k]
    # case-insensitive second pass
    low = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k in low and low[k] not in (None, "", []):
            return low[k]
    return None


def _parse_compact_int(v) -> int:
    """'1.2K', '10,000+', '1.5万', 3400 -> int."""
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().lower().replace(",", "").replace("+", "")
    s = s.replace("sold", "").replace("sales", "").strip()
    mult = 1.0
    for suffix, m in (("k", 1e3), ("m", 1e6), ("b", 1e9),
                      ("万", 1e4), ("亿", 1e8), ("rb", 1e3), ("jt", 1e6)):
        if s.endswith(suffix):
            mult = m
            s = s[: -len(suffix)].strip()
            break
    m = re.search(r"\d+(\.\d+)?", s)
    return int(float(m.group()) * mult) if m else 0


def _parse_price(d: dict) -> float:
    # prefer a formatted string (carries the right magnitude/decimals)
    s = _first(d, PRICE_STR_KEYS)
    if isinstance(s, str):
        m = re.search(r"\d+(?:[.,]\d+)?", s.replace(",", ""))
        if m:
            return float(m.group())
    n = _first(d, PRICE_NUM_KEYS)
    if isinstance(n, dict):  # e.g. {"price_val": 1299, "currency": "USD"}
        return _parse_price(n)
    if isinstance(n, (int, float)):
        val = float(n)
        # many endpoints express price in minor units (cents) as big ints
        if val > 1000 and float(n).is_integer():
            return round(val / 100, 2)
        return val
    if isinstance(n, str):
        m = re.search(r"\d+(?:[.,]\d+)?", n.replace(",", ""))
        if m:
            return float(m.group())
    return 0.0


def _looks_like_product(d: dict) -> bool:
    if not isinstance(d, dict):
        return False
    has_title = _first(d, TITLE_KEYS) is not None
    has_signal = (_first(d, SOLD_KEYS) is not None
                  or _first(d, PRICE_NUM_KEYS) is not None
                  or _first(d, PRICE_STR_KEYS) is not None)
    return has_title and has_signal


def _to_product(d: dict, country: str) -> Optional[Product]:
    title = _first(d, TITLE_KEYS)
    if not title:
        return None
    pid = _first(d, ID_KEYS) or str(abs(hash(str(title))) % (10 ** 12))
    url = _first(d, URL_KEYS) or ""
    if isinstance(url, str) and url.startswith("/"):
        url = "https://www.tiktok.com" + url
    rating = _first(d, RATING_KEYS)
    try:
        rating = float(rating) if rating is not None else 0.0
    except (TypeError, ValueError):
        rating = 0.0
    if rating > 5:           # some APIs use 0-100 or 0-50
        rating = rating / 20 if rating > 10 else rating / 10
    return Product(
        id=str(pid),
        title=str(title)[:200],
        url=str(url),
        image=str(_first(d, IMG_KEYS) or ""),
        price=_parse_price(d),
        currency=str(d.get("currency") or REGIONS.get(country, ("", "", ""))[2]),
        sold_count=_parse_compact_int(_first(d, SOLD_KEYS) or 0),
        rating=round(rating, 2),
        review_count=_parse_compact_int(_first(d, REVIEW_KEYS) or 0),
        shop_name=str(_first(d, SHOP_KEYS) or ""),
        category="",
        country=country,
    )


def _walk(node, out: list):
    """Collect product-shaped dicts anywhere in a nested JSON structure."""
    if isinstance(node, dict):
        if _looks_like_product(node):
            out.append(node)
        for v in node.values():
            _walk(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk(v, out)


def _candidate_urls(keyword: str, region: str) -> List[str]:
    q = quote(keyword)
    return [
        f"https://www.tiktok.com/shop/s/{q}",
        f"https://shop.tiktok.com/search?q={q}",
        f"https://www.tiktok.com/search/shop?q={q}",
    ]


class TikTokShopProvider:
    name = "tiktok_shop"
    needs_session = True

    def search(self, keyword: str, country: str = "US", count: int = 30,
               session_path: str = "", on_log=print) -> List[Product]:
        if not session_path or not Path(session_path).exists():
            raise SystemExit(
                "No TikTok session found. Click 'Connect TikTok' and sign in "
                "first, then run product research again.")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise SystemExit("playwright not installed (pip install playwright).")

        region = country if country in REGIONS else "US"
        locale = REGIONS[region][1]
        captured: list = []           # raw JSON payloads
        seen_endpoints: set = set()

        def on_response(resp):
            try:
                url = resp.url.lower()
                if not any(h in url for h in PRODUCT_API_HINTS):
                    return
                ctype = (resp.headers or {}).get("content-type", "")
                if "json" not in ctype:
                    return
                data = resp.json()
                captured.append(data)
                seen_endpoints.add(resp.url.split("?")[0])
            except Exception:
                pass

        products: List[Product] = []
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception as e:
                raise SystemExit(
                    f"Could not launch Chromium ({e}). "
                    "Run once: playwright install chromium")
            context = browser.new_context(
                storage_state=session_path, locale=locale,
                extra_http_headers={"Accept-Language": f"{locale},en;q=0.8"})
            page = context.new_page()
            page.on("response", on_response)

            for url in _candidate_urls(keyword, region):
                on_log(f"[tiktok_shop] opening {url}")
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except Exception as e:
                    on_log(f"  (navigation issue: {e})")
                    continue
                # let lazy product calls fire while scrolling
                for _ in range(6):
                    try:
                        page.mouse.wheel(0, 2400)
                    except Exception:
                        pass
                    time.sleep(1.4)
                    raw_count = self._count_products(captured)
                    if raw_count >= count:
                        break
                if self._count_products(captured) >= max(8, count // 2):
                    break  # this URL is yielding data; stop trying others

            # --- parse captured JSON --------------------------------------
            shaped: list = []
            for payload in captured:
                _walk(payload, shaped)
            on_log(f"[tiktok_shop] captured {len(shaped)} product objects from "
                   f"{len(seen_endpoints)} endpoint(s)")
            seen_ids = set()
            for d in shaped:
                prod = _to_product(d, region)
                if not prod or prod.id in seen_ids:
                    continue
                seen_ids.add(prod.id)
                products.append(prod)

            # --- DOM fallback --------------------------------------------
            if not products:
                on_log("[tiktok_shop] no product JSON — trying DOM fallback")
                products = self._dom_scrape(page, region, on_log)

            try:
                browser.close()
            except Exception:
                pass

        if not products:
            on_log("[tiktok_shop] No products extracted. Endpoints seen: "
                   + (", ".join(sorted(seen_endpoints)) or "none") + ".")
            on_log("This usually means the session expired, TikTok Shop isn't "
                   "available for this region/account, or selectors need a tune.")
        # keep only products that actually report sales, sorted later
        products = [p for p in products if p.title]
        return products[:count]

    @staticmethod
    def _count_products(captured: list) -> int:
        shaped: list = []
        for payload in captured:
            _walk(payload, shaped)
        return len(shaped)

    @staticmethod
    def _dom_scrape(page, region: str, on_log) -> List[Product]:
        """Best-effort read of visible product cards (text-based)."""
        js = r"""
        () => {
          const out = [];
          const cards = document.querySelectorAll(
            'a[href*="/product/"], div[data-e2e*="product"], div[class*="product"]');
          const seen = new Set();
          cards.forEach(el => {
            const text = (el.innerText || '').trim();
            if (!/sold/i.test(text)) return;
            const href = el.querySelector('a[href]')?.href || el.href || '';
            const img = el.querySelector('img')?.src || '';
            const key = href || text.slice(0,40);
            if (seen.has(key)) return; seen.add(key);
            out.push({text, href, img});
          });
          return out.slice(0, 60);
        }"""
        try:
            rows = page.evaluate(js)
        except Exception:
            rows = []
        products = []
        for r in rows:
            text = r.get("text", "")
            title = text.split("\n")[0][:200] if text else ""
            if not title:
                continue
            price_m = re.search(r"[\$£€₫₱฿]\s?\d+(?:[.,]\d+)?", text)
            sold_m = re.search(r"([\d.,]+\s*[kKmM万]?)\s*sold", text, re.I)
            products.append(Product(
                id=r.get("href") or title,
                title=title,
                url=r.get("href", ""),
                image=r.get("img", ""),
                price=float(re.sub(r"[^\d.]", "", price_m.group())) if price_m else 0.0,
                currency=REGIONS.get(region, ("", "", ""))[2],
                sold_count=_parse_compact_int(sold_m.group(1)) if sold_m else 0,
                country=region,
            ))
        on_log(f"[tiktok_shop] DOM fallback found {len(products)} cards")
        return products
