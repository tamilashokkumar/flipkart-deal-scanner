# Deal Scanner

Scans Flipkart and Amazon.in **listing/search pages** (not banner or "today's deals" pages) across whatever
categories you give it, then flags products that look like a real steal:

1. **Huge drop rule** — selling price is ≥70% below the listed MRP (you can change this threshold).
2. **Price anomaly rule** — a product priced far below other items found in the same category search,
   using a statistical outlier check (z-score). This is what catches likely *pricing errors*, not just
   marked-down sale items, even when the listing's own "% off" doesn't look unusual.

Output is a CSV of everything scanned, a JSON of flagged items, and a self-contained HTML dashboard you
open in a browser to filter/sort the results.

## Setup

```bash
pip install -r requirements.txt
```

Requires Python 3.10+ (uses the `str | None` type hint syntax).

## Run it

```bash
# default: scans flipkart + amazon across 8 broad categories, 2 pages each
python deal_scanner.py

# pick your own categories
python deal_scanner.py --categories "smart watches" "air fryers" "running shoes"

# flipkart only, deeper crawl, lower discount threshold
python deal_scanner.py --platforms flipkart --pages 4 --min-discount 60
```

Results land in `output/`:
- `all_products_<timestamp>.csv` — every product scanned, for your own filtering in Excel/Sheets
- `flagged_deals_<timestamp>.json` — just the flagged items, with the reason(s) each was flagged
- `dashboard_<timestamp>.html` — open this one. Filter by platform, minimum discount, or keyword.

## Things to know before you rely on this

**Amazon will probably block it.** Amazon.in serves a CAPTCHA to most non-browser traffic almost
immediately — this script detects that and skips cleanly rather than retrying or trying to defeat it.
If you genuinely need Amazon price data at scale, the realistic option is the **Amazon Product
Advertising API** through an approved Associates (affiliate) account — it gives you structured price/MRP
data without scraping at all, but requires the account to have recent qualifying sales to stay active.

**Flipkart's HTML will drift.** Its CSS class names (`_4rR01T`, `_30jeq3`, etc.) are short, generated, and
change periodically. If a run logs `0 product cards`, open a Flipkart search page in your browser, right-click
→ Inspect on a product title/price, and update the selectors near the top of `scrape_flipkart_category()`
in `deal_scanner.py`. This is normal maintenance for any site scraper, not a sign something is broken.

**This is for personal, occasional use.** Scraping these sites isn't something their Terms of Service
permit, and the script is written to behave politely (randomized delays, backs off on errors, no attempts
to spoof past blocks) rather than to maximize throughput. Don't run it on a tight schedule or against many
categories back-to-back — that's both more likely to get your IP rate-limited and the kind of load these
protections exist to prevent in the first place.

**"Flagged" ≠ "confirmed error."** Genuine MRP errors do happen (a real outlier you should jump on), but a
big discount can also just be clearance, an older model, a refurb listing, or a bait listing. Always open
the actual product page and check seller rating, reviews, and stock before buying — the dashboard is a
shortlist, not a guarantee.

## Adding Ajio, Myntra, or Meesho

The script is structured so each platform is one function (`scrape_<platform>_category`) registered in the
`SCRAPERS` dict — that's the pattern to copy for a new site. Worth doing one at a time: get Flipkart/Amazon
working reliably first, since you already know what "working" looks like for those, before adding sites
whose listing-page structure you haven't inspected yet. Happy to help write the next one whenever you're
ready — it'll go faster now that the scraping → analysis → dashboard pipeline is already built.
