"""Compare two snapshots of the same sailing and list what changed.

    python -m tracker.diff OLD.json NEW.json [--json]

Price drops are listed first: they are what an alert will be about. A
product missing from NEW is reported as "removed" only when NEW is a complete
snapshot. In a partial pull, absence means "not fetched", not "gone".
Exit codes: 0 no price changes, 1 price changes found, 2 snapshots not comparable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .snapshot import read_snapshot


class NotComparable(ValueError):
    pass


def diff_snapshots(old: dict, new: dict) -> dict:
    for key in ("ship_code", "sail_date", "currency"):
        if old.get(key) != new.get(key):
            raise NotComparable(f"{key} differs: {old.get(key)!r} vs {new.get(key)!r}")

    o, n = old["products"], new["products"]
    changes, newly_priced, now_unpriced = [], [], []
    for pid in sorted(o.keys() & n.keys()):
        a, b = o[pid]["price"], n[pid]["price"]
        if a == b:
            continue
        row = {"id": pid, "title": n[pid]["title"], "categories": n[pid]["categories"],
               "old": a, "new": b}
        if a is None:
            newly_priced.append(row)
        elif b is None:
            now_unpriced.append(row)
        else:
            row["delta"] = round(b - a, 2)
            row["pct"] = round((b - a) / a * 100, 1)
            changes.append(row)

    changes.sort(key=lambda r: r["pct"])  # biggest drop first
    added = [{"id": p, "title": n[p]["title"], "price": n[p]["price"]}
             for p in sorted(n.keys() - o.keys())]
    removed = [{"id": p, "title": o[p]["title"], "price": o[p]["price"]}
               for p in sorted(o.keys() - n.keys())]
    return {
        "ship_code": new["ship_code"], "sail_date": new["sail_date"],
        "currency": new["currency"],
        "old_fetched_at": old["fetched_at"], "new_fetched_at": new["fetched_at"],
        "old_complete": old["complete"], "new_complete": new["complete"],
        "price_drops": [r for r in changes if r["delta"] < 0],
        "price_rises": [r for r in changes if r["delta"] > 0],
        "newly_priced": newly_priced,
        "now_unpriced": now_unpriced,
        "added": added,
        "removed": removed if new["complete"] else [],
        "removed_suppressed": 0 if new["complete"] else len(removed),
    }


def _fmt(d: dict) -> str:
    cur = d["currency"]
    lines = [f"{d['ship_code']} {d['sail_date']}  {d['old_fetched_at']} -> {d['new_fetched_at']}"]
    for side in ("old", "new"):
        if not d[f"{side}_complete"]:
            lines.append(f"WARNING: {side} snapshot is incomplete - treat this diff with care")
    for label, key in (("Price drops", "price_drops"), ("Price rises", "price_rises")):
        lines.append(f"\n{label} ({len(d[key])})")
        for r in d[key]:
            lines.append(f"  {r['id']:<14} {r['old']:>9.2f} -> {r['new']:>9.2f} {cur} "
                         f"({r['delta']:+.2f}, {r['pct']:+.1f}%)  {r['title']}")
    for label, key in (("Newly priced", "newly_priced"), ("No longer priced", "now_unpriced")):
        if d[key]:
            lines.append(f"\n{label} ({len(d[key])})")
            lines += [f"  {r['id']:<14} {r['old']} -> {r['new']}  {r['title']}" for r in d[key]]
    for label, key in (("Added", "added"), ("Removed", "removed")):
        if d[key]:
            lines.append(f"\n{label} ({len(d[key])})")
            lines += [f"  {r['id']:<14} {r['price']}  {r['title']}" for r in d[key]]
    if d["removed_suppressed"]:
        lines.append(f"\n{d['removed_suppressed']} product(s) absent from the new snapshot "
                     "not reported as removed: it is incomplete")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    try:
        d = diff_snapshots(read_snapshot(args.old), read_snapshot(args.new))
    except (NotComparable, ValueError) as e:
        print(f"not comparable: {e}", file=sys.stderr)
        return 2
    print(json.dumps(d, indent=2) if args.json else _fmt(d))
    return 1 if (d["price_drops"] or d["price_rises"]) else 0


if __name__ == "__main__":
    sys.exit(main())
