"""Live roster for the QR scanner.

Two files, so an open editor can never fight the script:

  names.csv  - yours. Type participant names here. The script never rewrites
               it, only reads it.
  live.csv   - generated. Rewritten whenever something changes. Never edit it;
               it refreshes itself, and VS Code reloads it silently because
               it is never dirty.

    python live_roster.py                 # refresh forever, every 5s
    python live_roster.py --once          # one snapshot and exit
    python live_roster.py --pin 4821      # if the scanner has a staff PIN
"""

from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_URL = "https://qr-entry.qr-entry.workers.dev"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) qr-roster/1.0"

NAME_FIELDS = ["no", "file", "code_ref", "participant"]
LIVE_FIELDS = ["no", "code_ref", "participant", "status", "used_at", "checked_in"]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def load_codes() -> list[dict]:
    """Every printed code, in generation order."""
    paths = sorted(glob.glob(os.path.join(BASE_DIR, "output", "tokens-*.csv")))
    if not paths:
        raise SystemExit("No token list found in output/. Run generate.py first.")

    codes, seen = [], set()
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
                codes.append(
                    {
                        "hash": digest,
                        "ref": digest[-6:],
                        "file": os.path.basename(row.get("file") or ""),
                    }
                )
    return codes


def read_csv(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_if_changed(path: str, fields: list[str], rows: list[dict]) -> bool:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields)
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


def ensure_names(path: str, codes: list[dict]) -> None:
    """Create names.csv once, and add any codes issued later."""
    existing = read_csv(path)
    by_ref = {(row.get("code_ref") or "").strip(): row for row in existing}

    rows = []
    for index, code in enumerate(codes, start=1):
        row = by_ref.get(code["ref"])
        rows.append(
            {
                "no": index,
                "file": code["file"],
                "code_ref": code["ref"],
                "participant": (row or {}).get("participant", ""),
            }
        )
    write_if_changed(path, NAME_FIELDS, rows)


def read_names(path: str) -> dict[str, str]:
    return {
        (row.get("code_ref") or "").strip(): (row.get("participant") or "").strip()
        for row in read_csv(path)
        if (row.get("participant") or "").strip()
    }


def fetch_export(base: str, event: str, pin: str) -> dict:
    request = urllib.request.Request(
        f"{base}/api/export?event={urllib.parse.quote(event)}",
        headers={"User-Agent": UA, **({"X-Staff-Pin": pin} if pin else {})},
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read())


def main() -> None:
    parser = argparse.ArgumentParser(description="Live roster for the QR scanner.")
    parser.add_argument("--url", default=os.environ.get("SCANNER_URL", DEFAULT_URL))
    parser.add_argument("--event", default=os.environ.get("DEFAULT_EVENT", "default"))
    parser.add_argument("--names", default=os.path.join(BASE_DIR, "names.csv"))
    parser.add_argument("--out", default=os.path.join(BASE_DIR, "live.csv"))
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--pin", default=os.environ.get("STAFF_PIN", ""))
    args = parser.parse_args()

    codes = load_codes()
    ensure_names(args.names, codes)
    print(f"{len(codes)} printed codes, event '{args.event}'")
    print(f"Names:  {args.names}   (edit this)")
    print(f"Status: {args.out}   (read-only, refreshes itself)\n")

    last = None
    while True:
        try:
            export = fetch_export(args.url.rstrip("/"), args.event, args.pin)
            state = {item["token_hash"]: item for item in export.get("items", [])}
            names = read_names(args.names)

            rows = []
            for index, code in enumerate(codes, start=1):
                live = state.get(code["hash"], {})
                status = live.get("status", "missing")
                rows.append(
                    {
                        "no": index,
                        "code_ref": code["ref"],
                        "participant": names.get(code["ref"], ""),
                        "status": status,
                        "used_at": live.get("used_at") or "",
                        "checked_in": "yes" if status == "used" else "no",
                    }
                )

            write_if_changed(args.out, LIVE_FIELDS, rows)

            used = sum(1 for row in rows if row["checked_in"] == "yes")
            summary = f"{used}/{len(rows)} checked in"
            if summary != last:
                print(f"[{time.strftime('%H:%M:%S')}] {summary}")
                last = summary
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                print("Staff PIN required: pass --pin or set STAFF_PIN.")
                return
            print(f"HTTP {exc.code} from the scanner.")
        except Exception as exc:
            print(f"retrying: {exc}")

        if args.once:
            return
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
