"""Product-research analysis: quick stats + Claude 'why it sells' breakdown."""
import json
import os
import statistics
from collections import Counter
from typing import List, Optional

from .models import Product


def heuristic_product_patterns(products: List[Product]) -> str:
    if not products:
        return "_No products to analyze._"
    prices = [p.price for p in products if p.price]
    sold = [p.sold_count for p in products if p.sold_count]
    cats = Counter(p.category for p in products if p.category)
    lines = ["### Market snapshot (top sellers)", ""]
    if sold:
        lines.append(f"- **Units sold (in-batch):** {min(sold):,}–{max(sold):,} "
                     f"(median {int(statistics.median(sold)):,})")
    if prices:
        lines.append(f"- **Price band:** {min(prices):.2f}–{max(prices):.2f} "
                     f"(median {statistics.median(prices):.2f})")
    rev = [p.revenue_proxy for p in products if p.revenue_proxy]
    if rev:
        lines.append(f"- **Revenue proxy (price × sold):** up to {max(rev):,.0f} "
                     f"for the top item")
    if cats:
        top = ", ".join(f"{c} ({n})" for c, n in cats.most_common(6))
        lines.append(f"- **Categories represented:** {top}")
    return "\n".join(lines)


PRODUCT_PROMPT = """You are an e-commerce product researcher who finds winning \
TikTok Shop products and explains how to sell them.

Below is scraped TikTok Shop data for the query "{keyword}" in region "{country}", \
ranked by units sold and a revenue proxy (price × units sold). Units sold are real \
on-platform figures; revenue is an estimate (TikTok does not expose true GMV).

<products>
{products_json}
</products>

Produce a markdown analysis with EXACTLY these sections:

## Winning Products — Why They Sell
For the top items (use `Product name — units sold, price` as the sub-heading): the \
buyer psychology, the problem it solves, why it's a fit for TikTok's impulse-buy \
format, and price positioning. One tight paragraph each.

## Market Patterns
The repeatable patterns across these winners: price sweet spot, dominant categories, \
common product traits (problem-solving vs novelty vs restock-able consumable), and \
what the demand signal suggests. Be specific and cite products.

## How To Sell These — Action Plan
Concrete, actionable guidance:
1. **3 products worth testing** — and why, with target buyer for each.
2. **Ad angle bank** — 6 short-form video hooks/angles that would sell these products.
3. **Pricing & offer** — price points, bundle ideas, and margin considerations.
4. **Sourcing note** — realistic sourcing channels for products like these.

Ground every claim in the data. Treat revenue figures as estimates. Do not invent \
statistics beyond what the data supports."""


def _products_payload(products: List[Product]) -> str:
    payload = []
    for rank, p in enumerate(products, 1):
        d = p.to_dict()
        d["rank"] = rank
        d.pop("image", None)
        payload.append(d)
    return json.dumps(payload, indent=1, ensure_ascii=False)


def claude_product_analysis(products: List[Product], keyword: str,
                            country: str) -> Optional[str]:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("  ! ANTHROPIC_API_KEY not set — skipping Claude analysis.")
        return None
    import anthropic  # lazy import

    client = anthropic.Anthropic()
    prompt = PRODUCT_PROMPT.format(
        keyword=keyword or "top sellers", country=country,
        products_json=_products_payload(products))
    with client.messages.stream(
        model="claude-opus-4-8",
        max_tokens=14000,
        thinking={"type": "adaptive"},
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        message = stream.get_final_message()
    return next((b.text for b in message.content if b.type == "text"), None)
