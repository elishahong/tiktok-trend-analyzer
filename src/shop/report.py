"""Assemble the top-selling-products markdown report."""
from datetime import datetime
from typing import List, Optional

from .models import Product, REGIONS


def _fmt_int(n: int) -> str:
    return f"{n:,}"


def build_product_report(keyword: str, country: str, products: List[Product],
                         heuristics: str,
                         claude_md: Optional[str]) -> str:
    region_label = REGIONS.get(country, (country, "", ""))[0]
    title = keyword.strip() or "Top sellers"
    sym = REGIONS.get(country, ("", "", ""))[2]

    out = [
        f"# TikTok Shop — Top Selling: {title}",
        f"_Region: **{region_label}** · {len(products)} products · "
        f"generated {datetime.now():%Y-%m-%d %H:%M}_",
        "",
        "> Ranked by **units sold** with a **revenue proxy** (price × units sold). "
        "Units sold are real on-platform figures; revenue is an estimate — TikTok "
        "does not expose verified GMV.",
        "",
        "## Ranked Products",
        "",
        "| # | Product | Price | Units sold | Est. revenue | Rating | Shop |",
        "|--:|---------|------:|-----------:|-------------:|:------:|------|",
    ]
    for i, p in enumerate(products, 1):
        name = p.title if not p.url else f"[{p.title}]({p.url})"
        rating = f"{p.rating:.1f}★" if p.rating else "—"
        out.append(
            f"| {i} | {name} | {sym}{p.price:,.2f} | {_fmt_int(p.sold_count)} | "
            f"{sym}{p.revenue_proxy:,.0f} | {rating} | {p.shop_name or '—'} |")
    out.append("")
    out.append(heuristics)
    out.append("")

    if claude_md:
        out.append(claude_md)
    else:
        out += [
            "## Analysis",
            "_Claude analysis was skipped (no ANTHROPIC_API_KEY). The ranked "
            "table above still reflects real units-sold data._",
        ]

    out += [
        "",
        "---",
        "### Method & caveats",
        "- **Units sold** are scraped from TikTok Shop product listings via your "
        "logged-in session.",
        "- **Est. revenue** = listed price × units sold — a proxy, not verified GMV.",
        "- Sold counts are cumulative (lifetime), not a fixed time window. Cross-check "
        "recency before committing to a product.",
    ]
    return "\n".join(out)
