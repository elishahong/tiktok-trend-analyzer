"""Render a markdown report to a styled PDF via headless Chromium (playwright)."""
import markdown

PRINT_CSS = """
  @page { size: A4; }
  body { font: 11pt/1.55 -apple-system, "Helvetica Neue", Arial, sans-serif;
         color: #1a1d26; margin: 0; }
  h1 { font-size: 21pt; margin: 0 0 2pt; }
  h1 + p em, em:first-of-type { color: #6b7186; }
  h2 { font-size: 14pt; color: #c41f44; border-bottom: 1.5pt solid #e3e5ec;
       padding-bottom: 4pt; margin-top: 22pt; page-break-after: avoid; }
  h3 { font-size: 11.5pt; margin-top: 14pt; page-break-after: avoid; }
  table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin: 10pt 0; }
  th, td { border: 0.75pt solid #c9cdd9; padding: 4pt 6pt; text-align: left; }
  th { background: #f1f2f7; }
  tr { page-break-inside: avoid; }
  blockquote { border-left: 2.5pt solid #c41f44; margin: 6pt 0; padding: 3pt 10pt;
               color: #4a4f63; background: #f7f7fa; page-break-inside: avoid; }
  code { background: #f1f2f7; padding: 0.5pt 3pt; border-radius: 3pt;
         font-size: 9.5pt; }
  a { color: #0b66c3; text-decoration: none; }
  li { margin-bottom: 3pt; }
  hr { border: 0; border-top: 0.75pt solid #e3e5ec; margin: 16pt 0; }
"""


def report_to_pdf(md_text: str) -> bytes:
    """Convert report markdown to PDF bytes. Raises on failure."""
    from playwright.sync_api import sync_playwright  # lazy import

    body = markdown.markdown(md_text, extensions=["tables", "fenced_code"])
    html = (f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<style>{PRINT_CSS}</style></head><body>{body}</body></html>")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(
                format="A4", print_background=True,
                margin={"top": "16mm", "bottom": "16mm",
                        "left": "14mm", "right": "14mm"},
            )
        finally:
            browser.close()
