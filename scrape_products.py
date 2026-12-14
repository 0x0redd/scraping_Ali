"""
Stage 1 building block: scrape Alibaba sale products via the JSON gateway.

GET https://insights.alibaba.com/openservice/gatewayService
  modelId=10260  appName=asinHomePage  categoryIds  pageNo  pageSize
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from curl_cffi import requests
from dotenv import load_dotenv

from categories import Category, parse_categories

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "output"
API_URL = "https://insights.alibaba.com/openservice/gatewayService"
APP_KEY = "vee8meczxjj3hugfjlmg0t4zh4skimd3"
MODEL_ID = "10260"
JSONP_RE = re.compile(r"^[^(]+\((.*)\)\s*;?\s*$", re.S)
IMPERSONATE = "chrome131"


@dataclass
class CategoryResult:
    category_id: str
    category_name: str
    level: str
    product_count: int
    pages: int
    status: str  # ok | failed | skipped
    error: str | None = None
    json_path: str | None = None
    csv_path: str | None = None


@dataclass
class ScrapeResult:
    run_id: str
    started_at: str
    finished_at: str
    out_dir: str
    products_json: str
    products_csv: str
    categories_json: str
    manifest_json: str
    product_count: int
    category_results: list[CategoryResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "out_dir": self.out_dir,
            "products_json": self.products_json,
            "products_csv": self.products_csv,
            "categories_json": self.categories_json,
            "manifest_json": self.manifest_json,
            "product_count": self.product_count,
            "category_results": [asdict(c) for c in self.category_results],
        }


def load_base_url() -> str:
    load_dotenv(ROOT / ".env")
    import os

    url = os.getenv("BASE_URL", "").strip()
    if not url:
        raise SystemExit("BASE_URL missing in .env")
    return url


def category_id_from_base(base_url: str) -> str:
    qs = parse_qs(urlparse(base_url).query)
    values = qs.get("categoryIds") or qs.get("categoryId")
    if values:
        return values[0]
    m = re.search(r"/category/products/(\d+)/", base_url)
    return m.group(1) if m else "3"


def parse_jsonp(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("{") or text.startswith("["):
        return json.loads(text)
    m = JSONP_RE.match(text)
    if not m:
        raise ValueError(f"Not JSONP/JSON (starts with {text[:120]!r})")
    return json.loads(m.group(1))


def normalize_product(item: dict[str, Any], category_id: str, category_name: str) -> dict[str, Any]:
    detail = item.get("detail") or ""
    if detail.startswith("//"):
        detail = "https:" + detail
    image = item.get("image") or ""
    if image.startswith("//"):
        image = "https:" + image
    images = []
    for img in item.get("images") or []:
        images.append("https:" + img if str(img).startswith("//") else img)
    return {
        "productId": item.get("productId"),
        "subject": item.get("subject"),
        "price": item.get("price"),
        "minPrice": item.get("minPrice"),
        "maxPrice": item.get("maxPrice"),
        "moq": item.get("moq"),
        "companyName": item.get("companyName"),
        "companyId": item.get("companyId"),
        "goldSupplier": item.get("goldSupplier"),
        "goldSupplierYears": item.get("goldSupplierYears"),
        "tradeAssurance": item.get("tradeAssurance"),
        "customization": item.get("customization"),
        "image": image,
        "images": images,
        "detail": detail,
        "detailWap": item.get("detailWap"),
        "firstCategoryId": item.get("firstCategoryId") or category_id,
        "scrapedCategoryId": category_id,
        "scrapedCategoryName": category_name,
        "transactionCount6Months": item.get("transactionCount6Months"),
        "transactionGmv6Months": item.get("transactionGmv6Months"),
        "responseRate": item.get("responseRate"),
        "shippingTime": item.get("shippingTime"),
        "freeShipping": item.get("freeShipping"),
        "views": item.get("views"),
    }


def referer_for(category_id: str) -> str:
    return (
        "https://sale.alibaba.com/category/products/index.html"
        f"?wx_navbar_transparent=true&path=/category/products/{category_id}/index.html"
        f"&ncms_spm=a27aq.cp_{category_id}&prefetchKey=allcategoriesv2"
        f"&categoryIds={category_id}"
    )


def fetch_page(
    session: requests.Session,
    category_id: str,
    page_no: int,
    page_size: int,
    retries: int = 3,
) -> dict[str, Any]:
    callback = f"jsonp_{int(time.time() * 1000)}_{page_no}_{random.randint(1000, 99999)}"
    params = {
        "callback": callback,
        "ctoken": "undefined",
        "_tb_token_": "undefined",
        "mtop": "false",
        "modelId": MODEL_ID,
        "deliveryId": "undefined",
        "cardId": "",
        "deliveryBomId": "",
        "categoryIds": category_id,
        "topOfferIds": "",
        "pageSize": str(page_size),
        "pageNo": str(page_no),
        "offerLimit": "",
        "appKey": APP_KEY,
        "appNameCarry": "asinHomePage",
        "appName": "asinHomePage",
        "endpoint": "pc",
    }
    headers = {
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer_for(category_id),
        "Sec-Fetch-Dest": "script",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "same-site",
    }

    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(API_URL, params=params, headers=headers, timeout=45)
            text = resp.text
            if "punish" in text or "__baxia__" in text:
                raise RuntimeError("Baxia blocked this request")
            return parse_jsonp(text)
        except Exception as exc:
            last_error = exc
            wait = min(2 ** attempt, 20) + random.uniform(0, 1)
            print(f"    retry {attempt}/{retries} after error: {exc} (sleep {wait:.1f}s)")
            time.sleep(wait)
    raise RuntimeError(f"fetch_page failed after {retries} retries: {last_error}")


def scrape_category(
    session: requests.Session,
    category_id: str,
    category_name: str,
    page_size: int,
    max_pages: int | None,
    delay_s: float,
) -> tuple[list[dict[str, Any]], int]:
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    page_no = 1

    while True:
        if max_pages is not None and page_no > max_pages:
            break

        payload = fetch_page(session, category_id, page_no, page_size)
        if payload.get("code") not in (200, "200", None):
            raise RuntimeError(f"API code={payload.get('code')} msg={payload.get('msg')}")

        data = payload.get("data") or {}
        page_meta = data.get("page") or {}
        items = data.get("list") or []
        is_end = bool(page_meta.get("isEnd")) or not items

        for item in items:
            pid = str(item.get("productId") or "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            products.append(normalize_product(item, category_id, category_name))

        print(
            f"  [{category_name}|{category_id}] page {page_no} "
            f"+{len(items)} unique={len(products)} "
            f"totalNum={page_meta.get('totalNum')} isEnd={is_end}"
        )

        if is_end:
            break
        page_no += 1
        if delay_s > 0:
            time.sleep(delay_s + random.uniform(0, delay_s * 0.3))

    return products, page_no


def write_products(products: list[dict[str, Any]], out_dir: Path, stem: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{stem}.json"
    csv_path = out_dir / f"{stem}.csv"

    json_path.write_text(json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8")

    serializable = []
    for p in products:
        row = dict(p)
        if isinstance(row.get("images"), list):
            row["images"] = "|".join(str(x) for x in row["images"])
        serializable.append(row)

    if serializable:
        fields = list(serializable[0].keys())
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(serializable)
    else:
        csv_path.write_text("", encoding="utf-8-sig")

    return json_path, csv_path


def resolve_categories(
    *,
    base_url: str,
    categories_html: str | Path | None,
    mode: str = "all",
    category_ids: str = "",
    limit_categories: int = 0,
    include_root: bool = True,
) -> list[Category]:
    """
    mode:
      all      — root + every category in the HTML dump (default for pipeline)
      root     — BASE_URL category only
      level2   — level-2 panel only
      leaf     — leaf nav only
      html     — all ids from HTML (no root unless include_root)
    """
    root_cid = category_id_from_base(base_url)
    root = Category(
        name=f"root-{root_cid}",
        category_id=root_cid,
        level="root",
        search_url=base_url,
    )

    html_cats: list[Category] = []
    if categories_html and Path(categories_html).exists():
        html_cats = parse_categories(categories_html)

    if mode == "root":
        categories = [root]
    elif mode == "level2":
        categories = [c for c in html_cats if c.level == "level2"]
    elif mode == "leaf":
        categories = [c for c in html_cats if c.level == "leaf"]
    elif mode == "html":
        categories = list(html_cats)
        if include_root:
            categories = [root] + categories
    else:  # all
        categories = [root] + html_cats

    if category_ids:
        id_set = {x.strip() for x in category_ids.split(",") if x.strip()}
        filtered = [c for c in categories if c.category_id in id_set]
        missing = id_set - {c.category_id for c in filtered}
        for cid in sorted(missing):
            filtered.append(Category(name=cid, category_id=cid, level="custom", search_url=""))
        categories = filtered

    # Dedupe by category_id, keep first (root preferred when prepended)
    seen: set[str] = set()
    unique: list[Category] = []
    for cat in categories:
        if cat.category_id in seen:
            continue
        seen.add(cat.category_id)
        unique.append(cat)

    if limit_categories:
        unique = unique[:limit_categories]
    return unique


def run_scrape(
    *,
    out_dir: Path,
    mode: str = "all",
    categories_html: str | Path | None = None,
    category_ids: str = "",
    limit_categories: int = 0,
    page_size: int = 50,
    max_pages: int | None = None,
    delay: float = 0.35,
    run_id: str | None = None,
    save_per_category: bool = True,
) -> ScrapeResult:
    base_url = load_base_url()
    categories_html = categories_html or (ROOT / "sub-categor.html")
    categories = resolve_categories(
        base_url=base_url,
        categories_html=categories_html,
        mode=mode,
        category_ids=category_ids,
        limit_categories=limit_categories,
    )

    started = datetime.now(timezone.utc)
    run_id = run_id or started.strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    per_cat_dir = out_dir / "by_category"
    if save_per_category:
        per_cat_dir.mkdir(parents=True, exist_ok=True)

    print(
        f"[scrape] run={run_id} categories={len(categories)} "
        f"pageSize={page_size} max_pages={max_pages or 'until isEnd'}"
    )

    session = requests.Session(impersonate=IMPERSONATE)
    all_products: list[dict[str, Any]] = []
    category_results: list[CategoryResult] = []

    for idx, cat in enumerate(categories, start=1):
        print(f"[scrape] ({idx}/{len(categories)}) {cat.name} [{cat.category_id}]")
        try:
            products, pages = scrape_category(
                session,
                cat.category_id,
                cat.name,
                page_size=page_size,
                max_pages=max_pages,
                delay_s=delay,
            )
            json_path = csv_path = None
            if save_per_category:
                json_path, csv_path = write_products(
                    products, per_cat_dir, f"products_{cat.category_id}"
                )
            category_results.append(
                CategoryResult(
                    category_id=cat.category_id,
                    category_name=cat.name,
                    level=cat.level,
                    product_count=len(products),
                    pages=pages,
                    status="ok",
                    json_path=str(json_path) if json_path else None,
                    csv_path=str(csv_path) if csv_path else None,
                )
            )
            all_products.extend(products)
        except Exception as exc:
            print(f"  FAILED {cat.name} ({cat.category_id}): {exc}")
            category_results.append(
                CategoryResult(
                    category_id=cat.category_id,
                    category_name=cat.name,
                    level=cat.level,
                    product_count=0,
                    pages=0,
                    status="failed",
                    error=str(exc),
                )
            )

    by_id: dict[str, dict[str, Any]] = {}
    for prod in all_products:
        by_id[str(prod["productId"])] = prod
    merged = list(by_id.values())

    products_json, products_csv = write_products(merged, out_dir, "products")
    categories_path = out_dir / "categories.json"
    categories_path.write_text(
        json.dumps(
            [
                {
                    "name": c.name,
                    "category_id": c.category_id,
                    "level": c.level,
                    "search_url": c.search_url,
                }
                for c in categories
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    finished = datetime.now(timezone.utc)
    result = ScrapeResult(
        run_id=run_id,
        started_at=started.isoformat(),
        finished_at=finished.isoformat(),
        out_dir=str(out_dir.resolve()),
        products_json=str(products_json.resolve()),
        products_csv=str(products_csv.resolve()),
        categories_json=str(categories_path.resolve()),
        manifest_json=str((out_dir / "manifest.json").resolve()),
        product_count=len(merged),
        category_results=category_results,
    )

    manifest = {
        "stage": "scrape",
        "status": "ok" if any(c.status == "ok" for c in category_results) else "failed",
        **result.to_dict(),
        "failed_categories": [asdict(c) for c in category_results if c.status == "failed"],
        "ok_categories": sum(1 for c in category_results if c.status == "ok"),
        "failed_count": sum(1 for c in category_results if c.status == "failed"),
    }
    Path(result.manifest_json).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        f"[scrape] done products={len(merged)} "
        f"ok_categories={manifest['ok_categories']} failed={manifest['failed_count']}"
    )
    print(f"[scrape] saved → {products_json}")
    return result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Scrape Alibaba sale products via JSON gateway")
    p.add_argument(
        "--categories-html",
        default=str(ROOT / "sub-categor.html"),
        help="HTML dump of the category panel",
    )
    p.add_argument(
        "--mode",
        choices=("all", "root", "level2", "leaf", "html"),
        default="all",
        help="Which categories to scrape (default: all = root + HTML)",
    )
    p.add_argument("--root-only", action="store_true", help="Alias for --mode root")
    p.add_argument("--level2-only", action="store_true", help="Alias for --mode level2")
    p.add_argument("--leaf-only", action="store_true", help="Alias for --mode leaf")
    p.add_argument("--category-ids", default="", help="Comma-separated categoryIds override")
    p.add_argument("--limit-categories", type=int, default=0, help="Stop after N categories (0=all)")
    p.add_argument("--page-size", type=int, default=50)
    p.add_argument("--max-pages", type=int, default=None)
    p.add_argument("--delay", type=float, default=0.35)
    p.add_argument("--out", default=str(DEFAULT_OUT), help="Output directory")
    return p


def _mode_from_args(args: argparse.Namespace) -> str:
    if args.root_only:
        return "root"
    if args.level2_only:
        return "level2"
    if args.leaf_only:
        return "leaf"
    return args.mode


if __name__ == "__main__":
    args = build_parser().parse_args()
    run_scrape(
        out_dir=Path(args.out),
        mode=_mode_from_args(args),
        categories_html=args.categories_html,
        category_ids=args.category_ids,
        limit_categories=args.limit_categories,
        page_size=args.page_size,
        max_pages=args.max_pages,
        delay=args.delay,
    )
