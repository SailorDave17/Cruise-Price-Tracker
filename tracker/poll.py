"""Pull every add-on category and product for one sailing, once, and write a
timestamped JSON snapshot.

    python -m tracker.poll --ship ST --date 2027-02-21 [--out snapshots] [--delay 1.5]

Needs RCL_WEB_APPKEY in the environment (see NOTES.md).
Exit codes: 0 complete snapshot, 1 snapshot written with warnings,
2 fetch failed (nothing written), 3 blocked (nothing written - stop and look).
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .royal_api import Blocked, FetchError, RoyalApi
from .snapshot import build_snapshot, write_snapshot

SHOREX = "shorex"


def pull(api: RoyalApi, ship_code: str, sail_date: str) -> dict:
    """sail_date is YYYYMMDD. Returns a snapshot dict (not yet written)."""
    warnings: list[str] = []
    voyage = api.get_voyage(ship_code, sail_date)
    nights = int(voyage.get("duration") or 0)
    if nights <= 0:
        raise FetchError(f"voyage has no usable duration: {voyage.get('duration')!r}")

    categories = api.get_categories(ship_code, sail_date)
    if not categories:
        raise FetchError("no categories returned - schema change or block?")

    tagged: list[tuple[str, int | None, dict]] = []
    for cat in categories:
        cid = cat["id"]
        if cid == SHOREX:
            # Excursions only come back per itinerary day (1 .. nights+1).
            found = 0
            for day in range(1, nights + 2):
                batch = api.get_products(ship_code, sail_date, cid, day_number=day)
                tagged.extend((cid, day, p) for p in batch)
                found += len(batch)
        else:
            batch = api.get_products(ship_code, sail_date, cid)
            tagged.extend((cid, None, p) for p in batch)
            found = len(batch)
        if found == 0:
            # Categories are requested with limitCategoriesWithProducts, so an
            # empty one is suspect, never "everything sold out".
            warnings.append(f"category {cid!r} listed but returned 0 products")
        print(f"  {cid:<20} {found:>4} products", file=sys.stderr)

    return build_snapshot(
        ship_code=ship_code, sail_date=sail_date, currency=api.currency,
        categories={c["id"]: c["name"] for c in categories},
        tagged_products=tagged, request_count=api.stats.requests, warnings=warnings,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ship", required=True, help="two-letter ship code, e.g. ST")
    ap.add_argument("--date", required=True, help="sail date, YYYY-MM-DD")
    ap.add_argument("--currency", default="USD")
    ap.add_argument("--out", default="snapshots", type=Path)
    ap.add_argument("--delay", default=1.5, type=float, help="seconds before each request (min 1.0)")
    args = ap.parse_args(argv)

    sail_date = datetime.strptime(args.date, "%Y-%m-%d").strftime("%Y%m%d")
    try:
        api = RoyalApi(delay_s=args.delay, currency=args.currency)
        snap = pull(api, args.ship.upper(), sail_date)
    except Blocked as e:
        print(f"BLOCKED - stopping, nothing written: {e}", file=sys.stderr)
        return 3
    except FetchError as e:
        print(f"FETCH FAILED - nothing written: {e}", file=sys.stderr)
        return 2

    path = write_snapshot(args.out, snap)
    priced = sum(1 for p in snap["products"].values() if p["price"] is not None)
    print(f"wrote {path} - {len(snap['products'])} products ({priced} priced), "
          f"{snap['request_count']} requests", file=sys.stderr)
    for w in snap["warnings"]:
        print(f"  warning: {w}", file=sys.stderr)
    return 0 if snap["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
