"""
Automation pipeline entrypoint.

Stage 1 (implemented): scrape — fetch all products for configured categories and save artifacts.
Later stages can read data/runs/<run_id>/manifest.json and products.json.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from scrape_products import ROOT, run_scrape

RUNS_DIR = ROOT / "data" / "runs"
LATEST_POINTER = ROOT / "data" / "latest_run.json"


StageFn = Callable[[dict[str, Any]], dict[str, Any]]


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_latest(run_dir: Path, manifest: dict[str, Any]) -> None:
    LATEST_POINTER.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": manifest.get("run_id"),
        "run_dir": str(run_dir.resolve()),
        "manifest": str((run_dir / "manifest.json").resolve()),
        "products_json": manifest.get("products_json"),
        "products_csv": manifest.get("products_csv"),
        "product_count": manifest.get("product_count"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    LATEST_POINTER.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def stage_scrape(ctx: dict[str, Any]) -> dict[str, Any]:
    """Stage 1: pull every product for the selected category set and persist them."""
    run_dir: Path = ctx["run_dir"]
    result = run_scrape(
        out_dir=run_dir,
        mode=ctx.get("mode", "all"),
        categories_html=ctx.get("categories_html"),
        category_ids=ctx.get("category_ids", ""),
        limit_categories=ctx.get("limit_categories", 0),
        page_size=ctx.get("page_size", 50),
        max_pages=ctx.get("max_pages"),
        delay=ctx.get("delay", 0.35),
        run_id=ctx["run_id"],
        save_per_category=ctx.get("save_per_category", True),
    )
    manifest = json.loads(Path(result.manifest_json).read_text(encoding="utf-8"))
    ctx["scrape"] = manifest
    ctx["products_json"] = result.products_json
    ctx["products_csv"] = result.products_csv
    ctx["product_count"] = result.product_count
    return ctx


# Placeholder hooks for the rest of the automation chain.
def stage_enrich(ctx: dict[str, Any]) -> dict[str, Any]:
    """Stage 2 (future): enrich products (details, scoring, cleaning)."""
    print("[enrich] skipped — not implemented yet")
    ctx["enrich"] = {"status": "skipped"}
    return ctx


def stage_export(ctx: dict[str, Any]) -> dict[str, Any]:
    """Stage 3 (future): push to Sheets / DB / CRM."""
    print("[export] skipped — not implemented yet")
    ctx["export"] = {"status": "skipped"}
    return ctx


STAGES: dict[str, StageFn] = {
    "scrape": stage_scrape,
    "enrich": stage_enrich,
    "export": stage_export,
}

DEFAULT_STAGES = ("scrape",)


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    run_id = args.run_id or new_run_id()
    run_dir = Path(args.out) if args.out else (RUNS_DIR / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    stages = tuple(args.stages) if args.stages else DEFAULT_STAGES
    for name in stages:
        if name not in STAGES:
            raise SystemExit(f"Unknown stage: {name}. Choose from: {', '.join(STAGES)}")

    ctx: dict[str, Any] = {
        "run_id": run_id,
        "run_dir": run_dir,
        "mode": args.mode,
        "categories_html": args.categories_html,
        "category_ids": args.category_ids,
        "limit_categories": args.limit_categories,
        "page_size": args.page_size,
        "max_pages": args.max_pages,
        "delay": args.delay,
        "save_per_category": not args.no_per_category,
        "stages": list(stages),
    }

    pipeline_log = {
        "run_id": run_id,
        "run_dir": str(run_dir.resolve()),
        "stages": list(stages),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stage_results": {},
    }

    print(f"[pipeline] start run_id={run_id}")
    print(f"[pipeline] stages={list(stages)}")
    print(f"[pipeline] out={run_dir}")

    for name in stages:
        print(f"[pipeline] ▶ stage={name}")
        ctx = STAGES[name](ctx)
        pipeline_log["stage_results"][name] = {
            "status": (ctx.get(name) or {}).get("status", "ok"),
            "summary": {
                k: ctx.get(k)
                for k in ("product_count", "products_json", "products_csv")
                if k in ctx
            },
        }

    pipeline_log["finished_at"] = datetime.now(timezone.utc).isoformat()
    pipeline_log["product_count"] = ctx.get("product_count", 0)
    pipeline_log["products_json"] = ctx.get("products_json")
    pipeline_log["products_csv"] = ctx.get("products_csv")
    pipeline_log["status"] = "ok"

    log_path = run_dir / "pipeline.json"
    log_path.write_text(json.dumps(pipeline_log, ensure_ascii=False, indent=2), encoding="utf-8")

    scrape_manifest = ctx.get("scrape") or {}
    if scrape_manifest:
        write_latest(run_dir, scrape_manifest)

    print(f"[pipeline] done products={ctx.get('product_count', 0)}")
    print(f"[pipeline] artifacts → {run_dir}")
    print(f"[pipeline] latest pointer → {LATEST_POINTER}")
    return ctx


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Automation pipeline (stage 1 = scrape all products and save them)"
    )
    p.add_argument(
        "--stages",
        nargs="+",
        default=list(DEFAULT_STAGES),
        help="Stages to run in order (default: scrape). Future: enrich export",
    )
    p.add_argument(
        "--mode",
        choices=("all", "root", "level2", "leaf", "html"),
        default="all",
        help="Category set: all = BASE_URL root + every id in sub-categor.html",
    )
    p.add_argument(
        "--categories-html",
        default=str(ROOT / "sub-categor.html"),
        help="Category panel HTML dump",
    )
    p.add_argument("--category-ids", default="", help="Optional comma-separated filter")
    p.add_argument("--limit-categories", type=int, default=0)
    p.add_argument("--page-size", type=int, default=50)
    p.add_argument("--max-pages", type=int, default=None, help="Debug cap; omit for full scrape")
    p.add_argument("--delay", type=float, default=0.35)
    p.add_argument("--run-id", default="", help="Optional fixed run id")
    p.add_argument(
        "--out",
        default="",
        help="Output dir (default: data/runs/<run_id>)",
    )
    p.add_argument(
        "--no-per-category",
        action="store_true",
        help="Only write merged products.json/csv (skip by_category/*)",
    )
    return p


if __name__ == "__main__":
    run_pipeline(build_parser().parse_args())
