"""Parse level-2 / leaf categories from the saved Alibaba category panel HTML."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class Category:
    name: str
    category_id: str
    level: str  # "level2" | "leaf"
    search_url: str


def _name_from_link(a) -> str:
    title = a.select_one(".level-category-name, .item-title")
    if title:
        return " ".join(title.get_text(" ", strip=True).split())
    return a.get_text(" ", strip=True)


def _category_id_from_href(href: str) -> str | None:
    if not href:
        return None
    qs = parse_qs(urlparse(href).query)
    values = qs.get("categoryId") or qs.get("categoryIds")
    if not values:
        return None
    return values[0]


def parse_categories(html_path: str | Path) -> list[Category]:
    html = Path(html_path).read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    out: list[Category] = []
    seen: set[str] = set()

    for a in soup.select("a.panel-item, a.leaf-nav-item"):
        href = a.get("href") or ""
        cid = _category_id_from_href(unquote(href.replace("&amp;", "&")))
        if not cid or cid in seen:
            continue
        seen.add(cid)
        level = "leaf" if "leaf-nav-item" in (a.get("class") or []) else "level2"
        out.append(
            Category(
                name=_name_from_link(a),
                category_id=cid,
                level=level,
                search_url=href.replace("&amp;", "&"),
            )
        )
    return out


def categories_as_dicts(html_path: str | Path) -> list[dict]:
    return [asdict(c) for c in parse_categories(html_path)]


if __name__ == "__main__":
    import json

    cats = parse_categories(Path(__file__).with_name("sub-categor.html"))
    print(json.dumps([asdict(c) for c in cats], ensure_ascii=False, indent=2))
    print(f"\n{len(cats)} categories")
