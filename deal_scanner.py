#!/usr/bin/env python3
"""
Deal Scanner
============
Crawls product *listing* pages (not banner/offer pages) across Indian
e-commerce sites, compares each item's selling price to its MRP and to
similar items in the same category, and flags anything that looks like a
genuine steal: deep MRP discounts and statistical price outliers that
could be pricing errors.

USAGE
    python deal_scanner.py
    python deal_scanner.py --platforms flipkart --categories "smart watches" "bluetooth speakers"
    python deal_scanner.py --min-discount 60 --pages 3

OUTPUT
    output/all_products_<timestamp>.csv      every product scanned
    output/flagged_deals_<timestamp>.json    items that tripped a rule
    output/dashboard_<timestamp>.html        visual report -> open in a browser

IMPORTANT - READ BEFORE RUNNING AT SCALE
    - This scrapes public listing pages. It does not log in, does not
      bypass paywalls/CAPTCHAs, and backs off automatically when a site
      blocks it. Run it occasionally for personal use, not on a tight
      schedule against many categories - that's what gets IPs blocked
      and is the kind of load these sites' ToS exist to prevent.
    - Amazon.in in particular serves a CAPTCHA to most non-browser
      traffic almost immediately. This script detects that and skips
      cleanly rather than fighting it. If you need Amazon reliably,
      the realistic path is the Amazon Product Advertising API via an
      approved Associates account, not scraping.
    - Flipkart's listing HTML uses short, regularly-changing class names
      (e.g. "_4rR01T"). If FLIPKART results come back empty, open a
      search page in your browser, inspect a product card, and update
      the selectors in `scrape_flipkart_category()`. That's expected
      maintenance for any site scraper, not a bug.
    - "MRP error" detection here is a heuristic (see detect_steals): it
      flags candidates for you to manually verify before buying anything
      - it is not proof a price is actually wrong.
"""

import argparse
import csv
import json
import random
import re
import statistics
import time
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

# --------------------------------------------------------------------------
# CONFIG - edit these to taste
# --------------------------------------------------------------------------

DEFAULT_CATEGORIES = [
    "mobile phones",
    "laptops",
    "headphones",
    "smart watches",
    "bluetooth speakers",
    "shoes",
    "backpacks",
    "kitchen appliances",
]

MIN_DISCOUNT_PCT = 70          # "huge drop" flag threshold
OUTLIER_Z_THRESHOLD = -2.0     # how far below the category's avg price counts as an anomaly
PAGES_PER_CATEGORY = 2
REQUEST_DELAY_RANGE = (2.0, 5.0)   # polite random delay between requests, seconds
REQUEST_TIMEOUT = 15
OUTPUT_DIR = Path(__file__).parent / "output"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}


@dataclass
class Product:
    platform: str
    title: str
    price: float
    mrp: float
    discount_pct: float
    url: str
    category: str
    scraped_at: str


# --------------------------------------------------------------------------
# HTTP helper
# --------------------------------------------------------------------------

def polite_get(url: str, session: requests.Session) -> tuple[str | None, int]:
    time.sleep(random.uniform(*REQUEST_DELAY_RANGE))
    try:
        resp = session.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            print(f"    [skip] HTTP {resp.status_code} -> {url}")
            return resp.text, resp.status_code
        return resp.text, 200
    except requests.RequestException as exc:
        print(f"    [error] {exc} -> {url}")
        return None, 0


def parse_price(text: str | None) -> float:
    if not text:
        return 0.0
    digits = re.sub(r"[^\d]", "", text)
    return float(digits) if digits else 0.0


DEBUG_DIR = OUTPUT_DIR / "debug"


def save_debug_html(platform: str, category: str, page: int, html: str) -> None:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    safe_cat = re.sub(r"[^\w]+", "_", category)[:40]
    path = DEBUG_DIR / f"{platform}_{safe_cat}_p{page}.html"
    path.write_text(html, encoding="utf-8")
    print(f"    [debug] saved raw response -> {path}")


# --------------------------------------------------------------------------
# FLIPKART
# --------------------------------------------------------------------------

def scrape_flipkart_category(category: str, session: requests.Session, pages: int, debug: bool = False) -> list[Product]:
    products: list[Product] = []
    for page in range(1, pages + 1):
        url = f"https://www.flipkart.com/search?q={quote_plus(category)}&page={page}"
        html, status = polite_get(url, session)
        if status != 200:
            if html:
                save_debug_html("flipkart_error", category, page, html)
            continue
        soup = BeautifulSoup(html, "lxml")

        cards = soup.select("div[data-id]")
        unmatched = 0
        for card in cards:
            title_el = card.select_one("div._4rR01T, a.s1Q9rs, div.KzDlHZ, a.IRpwTa")
            price_el = card.select_one("div._30jeq3")
            mrp_el = card.select_one("div._3I9_wc")
            link_el = card.select_one("a")
            if not (title_el and price_el and link_el):
                unmatched += 1
                continue

            price = parse_price(price_el.get_text())
            mrp = parse_price(mrp_el.get_text()) if mrp_el else price
            if price <= 0:
                continue
            discount = round((mrp - price) / mrp * 100, 1) if mrp > 0 else 0.0
            href = link_el.get("href", "")
            full_url = href if href.startswith("http") else f"https://www.flipkart.com{href}"

            products.append(Product(
                platform="Flipkart",
                title=title_el.get_text(strip=True),
                price=price,
                mrp=mrp,
                discount_pct=discount,
                url=full_url,
                category=category,
                scraped_at=datetime.now().isoformat(timespec="seconds"),
            ))

        matched = len(cards) - unmatched
        if matched == 0:
            page_title = soup.title.get_text(strip=True) if soup.title else "(no <title>)"
            looks_blocked = any(k in html.lower() for k in ("captcha", "are you a human", "access denied"))
            print(f"    [warn] Flipkart: 0 usable products on '{category}' p{page} "
                  f"({len(cards)} candidate cards found, page title: \"{page_title}\""
                  f"{', looks like a bot-block page' if looks_blocked else ''})")
            save_debug_html("flipkart", category, page, html)
    return products


# --------------------------------------------------------------------------
# AMAZON
# --------------------------------------------------------------------------

def scrape_amazon_category(category: str, session: requests.Session, pages: int) -> list[Product]:
    products: list[Product] = []
    for page in range(1, pages + 1):
        url = f"https://www.amazon.in/s?k={quote_plus(category)}&page={page}"
        html, status = polite_get(url, session)
        if status != 200:
            if status == 503:
                print(f"    [blocked] Amazon returned 503 for '{category}' p{page} - this is its "
                      f"anti-bot wall rejecting the request outright, not a temporary glitch. "
                      f"Plain-request scraping doesn't work reliably against Amazon.in; see README.")
            if html:
                save_debug_html("amazon_error", category, page, html)
            continue

        if "captcha" in html.lower() or "Robot Check" in html:
            print(f"    [blocked] Amazon served a CAPTCHA for '{category}' p{page} - skipping. "
                  f"Plain-request scraping rarely works reliably against Amazon; see file header.")
            save_debug_html("amazon_captcha", category, page, html)
            continue

        soup = BeautifulSoup(html, "lxml")
        cards = soup.select("div[data-component-type='s-search-result']")
        for card in cards:
            title_el = card.select_one("h2 span")
            price_el = card.select_one("span.a-price > span.a-offscreen")
            mrp_el = card.select_one("span.a-price.a-text-price > span.a-offscreen")
            link_el = card.select_one("h2 a")
            if not (title_el and price_el and link_el):
                continue

            price = parse_price(price_el.get_text())
            mrp = parse_price(mrp_el.get_text()) if mrp_el else price
            if price <= 0:
                continue
            discount = round((mrp - price) / mrp * 100, 1) if mrp > 0 else 0.0
            href = link_el.get("href", "")
            full_url = href if href.startswith("http") else f"https://www.amazon.in{href}"

            products.append(Product(
                platform="Amazon",
                title=title_el.get_text(strip=True),
                price=price,
                mrp=mrp,
                discount_pct=discount,
                url=full_url,
                category=category,
                scraped_at=datetime.now().isoformat(timespec="seconds"),
            ))

        if not cards:
            print(f"    [warn] Amazon returned 0 product cards for '{category}' p{page}.")
            save_debug_html("amazon_nocards", category, page, html)
    return products


SCRAPERS = {
    "flipkart": scrape_flipkart_category,
    "amazon": scrape_amazon_category,
}


# --------------------------------------------------------------------------
# ANALYSIS
# --------------------------------------------------------------------------

def detect_steals(products: list[Product]) -> list[dict]:
    """
    Flags a product if either is true:
      1. Its MRP discount is >= MIN_DISCOUNT_PCT (the explicit "huge drop" rule).
      2. Its price is a strong statistical outlier (z-score <= OUTLIER_Z_THRESHOLD)
         versus other items scraped in the *same category* - i.e. priced well
         below what similar products are going for, independent of whatever
         discount the listing claims. This is what catches mispriced/MRP-error
         items even when the displayed "% off" looks unremarkable.
    Outlier comparison needs at least 3 same-category items to be meaningful.
    """
    flagged = []
    by_category: dict[str, list[Product]] = {}
    for p in products:
        by_category.setdefault(p.category, []).append(p)

    for category, items in by_category.items():
        prices = [p.price for p in items if p.price > 0]
        if len(prices) < 3:
            mean = stdev = None
        else:
            mean = statistics.mean(prices)
            stdev = statistics.pstdev(prices) or 1.0

        for p in items:
            if p.price <= 0:
                continue
            reasons = []
            z_score = None
            if p.discount_pct >= MIN_DISCOUNT_PCT:
                reasons.append(f"{p.discount_pct:.0f}% off stated MRP")
            if mean is not None:
                z_score = round((p.price - mean) / stdev, 2)
                if z_score <= OUTLIER_Z_THRESHOLD:
                    reasons.append(
                        f"priced {abs(z_score):.1f}x std-dev below similar '{category}' listings"
                    )
            if reasons:
                flagged.append({**asdict(p), "reasons": reasons, "z_score": z_score})

    flagged.sort(key=lambda x: x["discount_pct"], reverse=True)
    return flagged


# --------------------------------------------------------------------------
# DASHBOARD
# --------------------------------------------------------------------------

def generate_dashboard(flagged: list[dict], all_count: int, path: Path) -> None:
    rows_json = json.dumps(flagged, ensure_ascii=False)
    platforms = sorted({d["platform"] for d in flagged}) or ["Flipkart", "Amazon"]
    platform_options = "".join(f'<option value="{p}">{p}</option>' for p in platforms)
    scanned_at = datetime.now().strftime("%d %b %Y, %I:%M %p")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Deal Scanner — Scan Report</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Archivo+Black&family=IBM+Plex+Mono:wght@400;500;600&family=Barlow+Condensed:wght@600;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --paper: #F4F0E6;
    --ink: #1B1B18;
    --ink-soft: #6B655C;
    --rule: #D8D0BE;
    --stamp-red: #B5232B;
    --stamp-red-soft: #E7C9C9;
    --flag-amber: #C8841A;
    --card-bg: #FBF9F3;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--paper);
    background-image:
      repeating-linear-gradient(transparent, transparent 27px, rgba(27,27,24,0.035) 28px);
    color: var(--ink);
    font-family: "IBM Plex Mono", monospace;
    padding: 0 0 80px;
  }}
  header {{
    border-bottom: 3px solid var(--ink);
    padding: 28px 24px 18px;
    max-width: 980px;
    margin: 0 auto;
  }}
  .masthead {{
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }}
  h1 {{
    font-family: "Barlow Condensed", sans-serif;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    font-size: 38px;
    margin: 0;
  }}
  .meta {{
    font-size: 12px;
    color: var(--ink-soft);
    text-align: right;
    line-height: 1.5;
  }}
  .barcode {{
    margin-top: 14px;
    height: 18px;
    background: repeating-linear-gradient(90deg, var(--ink) 0 2px, transparent 2px 5px,
      var(--ink) 5px 6px, transparent 6px 11px, var(--ink) 11px 14px, transparent 14px 18px);
    opacity: 0.85;
  }}
  .summary {{
    max-width: 980px;
    margin: 18px auto 0;
    padding: 0 24px;
    display: flex;
    gap: 28px;
    flex-wrap: wrap;
    font-size: 13px;
    color: var(--ink-soft);
  }}
  .summary b {{ color: var(--ink); font-size: 16px; }}
  .controls {{
    max-width: 980px;
    margin: 22px auto 0;
    padding: 0 24px;
    display: flex;
    gap: 14px;
    flex-wrap: wrap;
    align-items: center;
  }}
  .controls input[type="text"], .controls select {{
    font-family: "IBM Plex Mono", monospace;
    font-size: 13px;
    padding: 8px 10px;
    border: 1.5px solid var(--ink);
    background: var(--card-bg);
    color: var(--ink);
  }}
  .controls label {{ font-size: 12px; color: var(--ink-soft); display: flex; align-items: center; gap: 6px; }}
  .controls input[type="range"] {{ width: 120px; }}
  #minDiscountVal {{ font-weight: 600; }}
  .list {{
    max-width: 980px;
    margin: 26px auto 0;
    padding: 0 24px;
  }}
  .deal {{
    display: grid;
    grid-template-columns: 86px 1fr auto;
    gap: 18px;
    align-items: center;
    padding: 16px 4px;
    border-bottom: 1px dashed var(--rule);
  }}
  .deal:hover {{ background: rgba(181,35,43,0.04); }}
  .stamp {{
    width: 72px;
    height: 72px;
    border-radius: 50%;
    border: 3px solid var(--stamp-red);
    color: var(--stamp-red);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    transform: rotate(-9deg);
    font-family: "Barlow Condensed", sans-serif;
    font-weight: 700;
    line-height: 1;
    flex-shrink: 0;
  }}
  .stamp .pct {{ font-size: 21px; }}
  .stamp .off {{ font-size: 10px; letter-spacing: 0.08em; }}
  .info .title {{
    font-family: "Barlow Condensed", sans-serif;
    font-weight: 600;
    font-size: 17px;
    margin: 0 0 4px;
  }}
  .info a {{ color: var(--ink); text-decoration: none; }}
  .info a:hover {{ text-decoration: underline; }}
  .tag {{
    display: inline-block;
    font-size: 10px;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    padding: 2px 7px;
    border: 1px solid var(--ink);
    margin-right: 6px;
  }}
  .reasons {{
    font-size: 12px;
    color: var(--flag-amber);
    margin-top: 6px;
  }}
  .price-block {{
    text-align: right;
    white-space: nowrap;
  }}
  .price {{ font-size: 19px; font-weight: 600; }}
  .mrp {{ font-size: 12px; color: var(--ink-soft); text-decoration: line-through; }}
  .empty {{
    text-align: center;
    padding: 60px 20px;
    color: var(--ink-soft);
    font-size: 14px;
  }}
  footer {{
    max-width: 980px;
    margin: 40px auto 0;
    padding: 18px 24px 0;
    border-top: 1px solid var(--rule);
    font-size: 11px;
    color: var(--ink-soft);
  }}
</style>
</head>
<body>

<header>
  <div class="masthead">
    <h1>Deal Scanner</h1>
    <div class="meta">SCAN REPORT<br>{scanned_at}</div>
  </div>
  <div class="barcode"></div>
</header>

<div class="summary">
  <div><b id="flaggedCount">{len(flagged)}</b> flagged deals</div>
  <div><b>{all_count}</b> products scanned</div>
  <div>verify before buying — these are candidates, not confirmed errors</div>
</div>

<div class="controls">
  <label>Platform
    <select id="platformFilter">
      <option value="">All</option>
      {platform_options}
    </select>
  </label>
  <label>Min. discount <span id="minDiscountVal">0</span>%
    <input type="range" id="minDiscount" min="0" max="95" value="0">
  </label>
  <label>Search <input type="text" id="search" placeholder="keyword..."></label>
</div>

<div class="list" id="list"></div>

<footer>
  Generated by deal_scanner.py · "Reasons" are heuristic flags (MRP discount threshold and/or
  category price-outlier detection) — always open the listing and check seller, reviews, and
  stock before purchasing.
</footer>

<script>
  const deals = {rows_json};

  function fmtINR(n) {{
    return "₹" + Math.round(n).toLocaleString("en-IN");
  }}

  function render() {{
    const platform = document.getElementById('platformFilter').value;
    const minDiscount = parseInt(document.getElementById('minDiscount').value, 10);
    const q = document.getElementById('search').value.trim().toLowerCase();

    const filtered = deals.filter(d =>
      (!platform || d.platform === platform) &&
      d.discount_pct >= minDiscount &&
      (!q || d.title.toLowerCase().includes(q))
    );

    document.getElementById('flaggedCount').textContent = filtered.length;
    const list = document.getElementById('list');

    if (filtered.length === 0) {{
      list.innerHTML = '<div class="empty">No deals match these filters. Try lowering the minimum discount.</div>';
      return;
    }}

    list.innerHTML = filtered.map(d => `
      <div class="deal">
        <div class="stamp">
          <div class="pct">${{Math.round(d.discount_pct)}}%</div>
          <div class="off">OFF</div>
        </div>
        <div class="info">
          <p class="title"><a href="${{d.url}}" target="_blank" rel="noopener">${{d.title}}</a></p>
          <span class="tag">${{d.platform}}</span><span class="tag">${{d.category}}</span>
          <div class="reasons">${{d.reasons.join(' · ')}}</div>
        </div>
        <div class="price-block">
          <div class="price">${{fmtINR(d.price)}}</div>
          <div class="mrp">${{fmtINR(d.mrp)}}</div>
        </div>
      </div>
    `).join('');
  }}

  document.getElementById('platformFilter').addEventListener('change', render);
  document.getElementById('search').addEventListener('input', render);
  document.getElementById('minDiscount').addEventListener('input', (e) => {{
    document.getElementById('minDiscountVal').textContent = e.target.value;
    render();
  }});

  render();
</script>
</body>
</html>"""

    path.write_text(html, encoding="utf-8")


# --------------------------------------------------------------------------
# MAIN
# --------------------------------------------------------------------------

def run(platforms: list[str], categories: list[str], pages: int, min_discount: int) -> None:
    global MIN_DISCOUNT_PCT
    MIN_DISCOUNT_PCT = min_discount

    OUTPUT_DIR.mkdir(exist_ok=True)
    session = requests.Session()
    all_products: list[Product] = []

    for category in categories:
        print(f"\n[scan] category: {category}")
        for platform in platforms:
            print(f"  -> {platform}")
            scraper = SCRAPERS[platform]
            found = scraper(category, session, pages)
            print(f"     {len(found)} products parsed")
            all_products.extend(found)

    flagged = detect_steals(all_products)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = OUTPUT_DIR / f"all_products_{ts}.csv"
    json_path = OUTPUT_DIR / f"flagged_deals_{ts}.json"
    html_path = OUTPUT_DIR / f"dashboard_{ts}.html"

    if all_products:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(asdict(all_products[0]).keys()))
            writer.writeheader()
            for p in all_products:
                writer.writerow(asdict(p))

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(flagged, f, indent=2, ensure_ascii=False)

    generate_dashboard(flagged, len(all_products), html_path)

    print(f"\n{'='*60}")
    print(f"Scanned: {len(all_products)} products across {len(categories)} categories")
    print(f"Flagged: {len(flagged)} possible steal deals")
    print(f"Dashboard: {html_path}")
    print(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(description="Scan e-commerce listing pages for steep discounts / pricing errors.")
    parser.add_argument("--platforms", nargs="+", choices=list(SCRAPERS.keys()), default=["flipkart", "amazon"])
    parser.add_argument("--categories", nargs="+", default=DEFAULT_CATEGORIES)
    parser.add_argument("--pages", type=int, default=PAGES_PER_CATEGORY, help="listing pages to crawl per category")
    parser.add_argument("--min-discount", type=int, default=MIN_DISCOUNT_PCT, help="%% off MRP to count as a 'huge drop'")
    args = parser.parse_args()

    run(args.platforms, args.categories, args.pages, args.min_discount)


if __name__ == "__main__":
    main()
