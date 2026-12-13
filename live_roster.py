"""Live roster: merges your printed codes with the cloud database.

Writes roster.csv and refreshes it every few seconds, so you can keep it open
in VS Code and type participant names next to each code.

    python live_roster.py                 # refresh forever, every 5s
    python live_roster.py --once          # one snapshot and exit
    python live_roster.py --interval 3    # faster
    python live_roster.py --pin 4821      # if the scanner has a staff PIN

Names you type are preserved: the script re-reads the file each cycle and
keys names by code, so a refresh never erases your edits.
"""

from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_URL = "https://qr-entry.qr-entry.workers.dev"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) qr-roster/1.0"

FIELDS = ["no", "file", "code_ref", "participant", "status", "used_at", "checked_in"]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def load_codes() -> list[dict]:
    """Every printed code, in generation order."""
    paths = sorted(glob.glob(os.path.join(BASE_DIR, "output", "tokens-*.csv")))
    if not paths:
        raise SystemExit("No token list found in output/. Run generate.py first.")

    rows = []
    seen = set()
    for path in paths:
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                token = (row.get("token") or "").strip()
                if not token:
                    continue
                digest = token_hash(token)
                if digest in seen:
                    continue
                seen.add(digest)
                rows.append(
                    {
                        "hash": digest,
                        "file": os.path.basename(row.get("file") or ""),
                        "event": (row.get("event") or "default").strip(),
                    }
                )
    return rows


def fetch_export(base: str, event: str, pin: str) -> dict:
    request = urllib.request.Request(
        f"{base}/api/export?event={urllib.parse.quote(event)}",
        headers={"User-Agent": UA, **({"X-Staff-Pin": pin} if pin else {})},
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read())


def read_names(path: str) -> dict[str, str]:
    if not os.path.exists(path):
        return {}
    names: dict[str, str] = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            key = (row.get("code_ref") or "").strip()
            name = (row.get("participant") or "").strip()
            if key and name:
                names[key] = name
    return names


def write_csv(path: str, rows: list[dict]) -> bool:
    """Write only when the content actually changed, so an open editor is quiet."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    content = buffer.getvalue()

    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                if handle.read() == content:
                    return False
        except OSError:
            pass

    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as handle:
        handle.write(content)
    os.replace(tmp, path)
    return True


def build_rows(codes: list[dict], export: dict, names: dict[str, str]) -> list[dict]:
    state = {item["token_hash"]: item for item in export.get("items", [])}
    rows = []
    for index, code in enumerate(codes, start=1):
        live = state.get(code["hash"], {})
        ref = live.get("ref") or code["hash"][-6:]
        status = live.get("status", "missing")
        used_at = live.get("used_at") or ""
        rows.append(
            {
                "no": index,
                "file": code["file"],
                "code_ref": ref,
                "participant": names.get(ref, ""),
                "status": status,
                "used_at": used_at,
                "checked_in": "yes" if status == "used" else "no",
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Live roster CSV for the QR scanner.")
    parser.add_argument("--url", default=os.environ.get("SCANNER_URL", DEFAULT_URL))
    parser.add_argument("--event", default=os.environ.get("DEFAULT_EVENT", "default"))
    parser.add_argument("--out", default=os.path.join(BASE_DIR, "roster.csv"))
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--pin", default=os.environ.get("STAFF_PIN", ""))
    args = parser.parse_args()

    codes = load_codes()
    print(f"{len(codes)} printed codes, event '{args.event}'")
    print(f"Writing {args.out} every {args.interval:g}s. Ctrl+C to stop.\n")

    last_summary = None
    while True:
        try:
            export = fetch_export(args.url.rstrip("/"), args.event, args.pin)
            names = read_names(args.out)
            rows = build_rows(codes, export, names)
            write_csv(args.out, rows)

            used = sum(1 for row in rows if row["checked_in"] == "yes")
            summary = f"{used}/{len(rows)} checked in"
            if summary != last_summary:
                stamp = time.strftime("%H:%M:%S")
                print(f"[{stamp}] {summary}")
                last_summary = summary
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                print("Staff PIN required: pass --pin or set STAFF_PIN.")
                return
            print(f"HTTP {exc.code} from the scanner.")
        except Exception as exc:  # network hiccup: keep going
            print(f"retrying: {exc}")

        if args.once:
            return
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
