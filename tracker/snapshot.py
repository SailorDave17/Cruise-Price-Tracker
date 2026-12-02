"""Storage layer: normalize raw products into a snapshot, and read/write it.

Knows the snapshot format and nothing about HTTP. The fetch layer hands over
raw product dicts tagged with the category (and day) they came from.

Snapshot format (schema_version 1):
{
  "schema_version": 1,
  "source": "royal_web_graphql",
  "ship_code": "ST", "sail_date": "2027-02-21", "currency": "USD",
  "fetched_at": "2026-12-01T22:10:00Z",
  "complete": true,             # false when any warning below fired
  "warnings": [...],            # signs the pull may be partial
  "price_conflicts": [...],     # one id, different prices in two categories
  "request_count": 57,
  "categories": {"beverage": "Beverage Packages", ...},
  "products": {
    "<product id>": {
      "id", "title", "categories": [...], "days": [...],
      "price": 73.99 | null, "sales_unit": {"code","name","label"} | null,
      "price_raw": {...}        # the API's price object, untouched
    }
  }
}
Products are keyed by id alone: one product is listed under several
categories (e.g. a bundle under beverage, cococay, internet and packages).

"price" null means the API sent no price object. That happens permanently for
some products and transiently for others (17 items were priced in one pull and
null an hour later), so null is "unknown", never "free" or "removed".
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1


def _to_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^0-9.]", "", str(value))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def extract_price(price_obj: dict | None) -> float | None:
    """Same precedence as the reference script: promotional, base, shipboard.

    0 means "no price" (the API uses it for unpriced variants), so it is None.
    """
    if not price_obj:
        return None
    for key in ("formattedPromotionalPrice", "formattedBasePrice", "shipboardPrice"):
        n = _to_number(price_obj.get(key))
        if n:
            return n
    return None


def _price_obj(raw: dict) -> dict | None:
    p = raw.get("price")
    if isinstance(p, list):
        p = p[0] if p else None
    return p if isinstance(p, dict) else None


def build_snapshot(*, ship_code: str, sail_date: str, currency: str,
                   categories: dict[str, str],
                   tagged_products: list[tuple[str, int | None, dict]],
                   request_count: int, warnings: list[str]) -> dict:
    """tagged_products: (category_id, day_number_or_None, raw_product)."""
    products: dict[str, dict] = {}
    warnings = list(warnings)
    conflicts: list[str] = []
    for category, day, raw in tagged_products:
        pid = raw.get("id")
        if not pid:
            warnings.append(f"{category}: product without an id skipped")
            continue
        price_obj = _price_obj(raw)
        price = extract_price(price_obj)
        entry = products.get(pid)
        if entry is None:
            entry = products[pid] = {
                "id": pid,
                "title": (raw.get("title") or "").strip(),
                "categories": [],
                "days": [],
                "price": price,
                "sales_unit": (price_obj or {}).get("salesUnit"),
                "price_raw": price_obj,
            }
        elif price is not None and entry["price"] is None:
            # Measured: one id can be priced in one category query and null in
            # another (ZH01: shorex day 2 vs cococay). A price beats no price.
            entry.update(price=price, sales_unit=(price_obj or {}).get("salesUnit"),
                         price_raw=price_obj)
        elif price is not None and entry["price"] != price:
            conflicts.append(
                f"{pid}: price {entry['price']} in {entry['categories']} "
                f"but {price} in {category} - kept the first"
            )
        if category not in entry["categories"]:
            entry["categories"].append(category)
        if day is not None and day not in entry["days"]:
            entry["days"].append(day)

    return {
        "schema_version": SCHEMA_VERSION,
        "source": "royal_web_graphql",
        "ship_code": ship_code,
        "sail_date": f"{sail_date[:4]}-{sail_date[4:6]}-{sail_date[6:]}",
        "currency": currency,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "complete": not warnings,
        "warnings": warnings,
        "price_conflicts": conflicts,
        "request_count": request_count,
        "categories": categories,
        "products": dict(sorted(products.items())),
    }


def snapshot_path(directory: Path, snap: dict) -> Path:
    stamp = snap["fetched_at"].replace("-", "").replace(":", "")
    return directory / f"{snap['ship_code']}_{snap['sail_date']}_{stamp}.json"


def write_snapshot(directory: Path, snap: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = snapshot_path(directory, snap)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def read_snapshot(path: Path) -> dict:
    snap = json.loads(Path(path).read_text(encoding="utf-8"))
    if snap.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{path}: unsupported schema_version {snap.get('schema_version')!r}")
    return snap
