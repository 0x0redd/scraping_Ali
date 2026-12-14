# Alibaba Sale Automation Pipeline

Automation pipeline for Alibaba sale category products. **Stage 1 (scrape)** pulls every product from the configured categories via the site’s JSON gateway and saves them for later stages.

## Pipeline overview

```text
[1 scrape] → products + manifest  →  [2 enrich]  →  [3 export]
   (done)                              (stub)         (stub)
```

| Stage | Status | What it does |
|-------|--------|----------------|
| `scrape` | Implemented | Fetch all products for root + subcategory IDs, save JSON/CSV + manifest |
| `enrich` | Stub | Future: clean / score / detail enrichment |
| `export` | Stub | Future: Sheets / DB / CRM |

Downstream steps should read `data/latest_run.json` (or a run’s `manifest.json`).

## How scraping works

The sale page loads more products on scroll by calling:

```text
GET https://insights.alibaba.com/openservice/gatewayService
  modelId=10260
  appName=asinHomePage
  categoryIds=<id>
  pageNo=<n>
  pageSize=<n>
```

Stage 1 calls that API directly (`curl_cffi` Chrome TLS), pages until `isEnd`, and dedupes by `productId`.

- Default `pageSize=50` (UI uses 12).
- Each `categoryIds` value is capped at ~**1000** products (`totalNum`).
- Default mode `all` = `BASE_URL` root **plus** every category in `sub-categor.html` (max coverage).

## Setup

```powershell
pip install -r requirements.txt
```

`.env`:

```env
BASE_URL=https://sale.alibaba.com/category/products/index.html?...&categoryIds=3
```

## Run the pipeline (Stage 1 — all products)

```powershell
# Full scrape: root + all categories from sub-categor.html
python pipeline.py

# Debug: 1 category, 1 page
python pipeline.py --limit-categories 1 --max-pages 1

# Root category only
python pipeline.py --mode root

# Level-2 / leaf only
python pipeline.py --mode level2
python pipeline.py --mode leaf

# Run scrape + future stubs
python pipeline.py --stages scrape enrich export
```

### Pipeline flags

| Flag | Description |
|------|-------------|
| `--mode all\|root\|level2\|leaf\|html` | Category set (default `all`) |
| `--limit-categories N` | Cap number of categories |
| `--max-pages N` | Cap pages per category (omit for full) |
| `--page-size` | Default `50` |
| `--delay` | Pause between requests (default `0.35`) |
| `--out` | Custom run folder (default `data/runs/<run_id>`) |
| `--no-per-category` | Skip `by_category/*`, only merged files |
| `--stages` | Stage list (default: `scrape`) |

Low-level scraper (same engine, no pipeline wrapper):

```powershell
python scrape_products.py --mode all --out output
python categories.py
```

## Artifacts (per run)

```text
data/
  latest_run.json              # pointer for the next automation step
  runs/
    <run_id>/
      pipeline.json            # pipeline log
      manifest.json            # stage-1 contract for downstream jobs
      categories.json          # categories scraped this run
      products.json            # all products (deduped)
      products.csv
      by_category/
        products_<id>.json
        products_<id>.csv
```

`data/latest_run.json` example fields used by later stages:

- `run_dir`, `manifest`, `products_json`, `products_csv`, `product_count`

## Project layout

```text
pipeline.py            # automation entrypoint
scrape_products.py     # stage 1 implementation
categories.py          # parse sub-categor.html
.env                   # BASE_URL
sub-categor.html       # category panel dump
cards.html / json payload   # reference captures
requirements.txt
```

## Notes

- Browser slider captcha (Baxia) only affects the website UI; the scraper hits the gateway directly.
- If requests get blocked, raise `--delay` and retry; failed categories are recorded in `manifest.json`.
- Use responsibly and respect Alibaba’s terms / rate limits.
