"""One scheduled observation: pull one sailing, diff it against the previous
snapshot, append one line to the watch log.

    python -m tracker.watch --ship ST --date 2027-02-21 [--out snapshots]

Built for the multi-day watch that measures how often prices change and how
often a price goes null and comes back. Safe to run unattended:
  * if the pull is blocked it writes <out>/BLOCKED and every later run refuses
    to send a request until a person deletes that file;
  * all output goes to <out>/watch.log, so it also runs under pythonw.
RCL_WEB_APPKEY is read from the environment, else from a .env file in the
working directory (gitignored).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from .diff import diff_snapshots
from .royal_api import APPKEY_ENV, Blocked, FetchError, RoyalApi
from .snapshot import read_snapshot, write_snapshot

STOP_FILE = "BLOCKED"


def load_dotenv(path: Path = Path(".env")) -> None:
    if os.environ.get(APPKEY_ENV) or not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == APPKEY_ENV:
            os.environ[APPKEY_ENV] = value.strip().strip("'\"")


def previous_snapshot(out: Path, ship: str, date_iso: str) -> Path | None:
    snaps = sorted(out.glob(f"{ship}_{date_iso}_*.json"))
    return snaps[-1] if snaps else None


def summarize(snap: dict, d: dict | None) -> dict:
    products = snap["products"].values()
    row = {
        "fetched_at": snap["fetched_at"],
        "requests": snap["request_count"],
        "products": len(snap["products"]),
        "priced": sum(1 for p in products if p["price"] is not None),
        "complete": snap["complete"],
        "warnings": snap["warnings"],
    }
    if d is not None:
        row["vs"] = d["old_fetched_at"]
        for key in ("price_drops", "price_rises", "newly_priced", "now_unpriced",
                    "added", "removed"):
            row[key] = [r["id"] for r in d[key]]
    return row


def run(ship: str, date_iso: str, out: Path, pull_fn) -> int:
    """pull_fn(ship, yyyymmdd) -> snapshot dict. Injected so tests stay offline."""
    out.mkdir(parents=True, exist_ok=True)
    log = out / "watch.log"

    def say(msg: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with log.open("a", encoding="utf-8") as f:
            f.write(f"{stamp} {msg}\n")

    stop = out / STOP_FILE
    if stop.exists():
        say(f"REFUSED: {stop} exists from an earlier block - no request sent. "
            "Read it, decide, then delete it to resume.")
        return 3

    # Loaded before the write: two runs in one second share a filename.
    prev_path = previous_snapshot(out, ship, date_iso)
    prev = read_snapshot(prev_path) if prev_path else None
    try:
        snap = pull_fn(ship, date_iso.replace("-", ""))
    except Blocked as e:
        stop.write_text(f"{datetime.now(timezone.utc).isoformat()}\n{e}\n", encoding="utf-8")
        say(f"BLOCKED - wrote {stop}; later runs will refuse: {e}")
        return 3
    except FetchError as e:
        say(f"FETCH FAILED - nothing written: {e}")
        return 2

    path = write_snapshot(out, snap)
    d = diff_snapshots(prev, snap) if prev else None
    row = summarize(snap, d)
    with (out / "watch-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    changes = "" if d is None else (
        f", {len(row['price_drops'])} drops, {len(row['price_rises'])} rises, "
        f"{len(row['now_unpriced'])} lost price, {len(row['newly_priced'])} regained")
    say(f"ok {path.name}: {row['products']} products, {row['priced']} priced, "
        f"{row['requests']} requests{changes}")
    return 0 if snap["complete"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ship", required=True)
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--out", default="snapshots", type=Path)
    ap.add_argument("--delay", default=1.5, type=float)
    args = ap.parse_args(argv)
    load_dotenv()

    from .poll import pull

    def pull_fn(ship, yyyymmdd):
        return pull(RoyalApi(delay_s=args.delay), ship, yyyymmdd)

    try:
        return run(args.ship.upper(), args.date, args.out, pull_fn)
    except Exception:
        args.out.mkdir(parents=True, exist_ok=True)
        with (args.out / "watch.log").open("a", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        return 4


if __name__ == "__main__":
    sys.exit(main())
