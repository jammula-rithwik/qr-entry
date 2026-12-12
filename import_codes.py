"""Load already-issued codes into a database and/or build the seed file.

Your printed QRs must keep working, so this takes the existing token list
(CSV from generate.py), stores only SHA-256 hashes in the database, and writes
`seed/<event>.json` which the app loads automatically on a fresh deployment.

    python import_codes.py --csv output/tokens-default-batch-....csv
    python import_codes.py --csv ... --seed seed/default.json --no-db
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timezone

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def read_csv(path: str) -> tuple[list[dict], str]:
    rows = []
    event = ""
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            token = (row.get("token") or "").strip()
            if not token:
                continue
            event = event or (row.get("event") or "").strip()
            rows.append(
                {
                    "token": token,
                    "event": (row.get("event") or "").strip() or event,
                    "batch": (row.get("batch") or "").strip() or "imported",
                    "created_at": (row.get("created_at") or "").strip() or db.utcnow_iso(),
                }
            )
    return rows, event or "default"


def dedupe(rows: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for row in rows:
        digest = db.hash_token(row["token"])
        if digest in seen:
            continue
        seen.add(digest)
        unique.append({**row, "token_hash": digest})
    return unique


def write_seed(path: str, rows: list[dict], event: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    batches = sorted({row["batch"] for row in rows})
    payload = {
        "event": event,
        "batch": batches[0] if len(batches) == 1 else "imported",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "SHA-256 of each issued code. Cannot be turned back into a QR.",
        "count": len(rows),
        "hashes": [row["token_hash"] for row in rows],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Import already-issued QR codes.")
    parser.add_argument("--csv", required=True, help="token list produced by generate.py")
    parser.add_argument("--seed", default=os.path.join(BASE_DIR, "seed", "default.json"))
    parser.add_argument("--no-db", action="store_true", help="only write the seed file")
    parser.add_argument("--no-seed", action="store_true", help="only write to the database")
    args = parser.parse_args()

    rows, event = read_csv(args.csv)
    if not rows:
        raise SystemExit("No codes found in that CSV.")
    rows = dedupe(rows)

    print(f"Read {len(rows)} unique codes for event '{event}'.")

    if not args.no_seed:
        write_seed(args.seed, rows, event)
        print(f"Seed file written: {args.seed}")

    if not args.no_db:
        inserted = db.insert_tokens(rows)
        counts = db.stats(event)
        print(f"Inserted {inserted} into {db.DATABASE_URL.split('@')[-1]}")
        print(f"Event '{event}' now has {counts['total']} codes ({counts['unused']} unused).")


if __name__ == "__main__":
    main()
