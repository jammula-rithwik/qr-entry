"""Private QR generator.

Creates tickets whose tokens come from the OS cryptographic RNG. There is no
ordering, no prefix, no counter and no relationship between one code and the
next: knowing any code tells you nothing about the others.

Used two ways:
  * from the command line, writing PNGs to disk
  * from the scanner's admin page, streaming a zip straight to the browser
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import secrets
import zipfile
from datetime import datetime, timezone

import qrcode
from qrcode.constants import ERROR_CORRECT_Q

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_BYTES = 16          # 128 bits of entropy -> 22 url-safe characters
TOKEN_MIN_LEN = 20        # guard against accidentally short tokens
MAX_BATCH = 500


def new_token() -> str:
    # 128 bits is far beyond guessable, and the short payload keeps the QR
    # coarse enough to scan quickly off a phone screen.
    return secrets.token_urlsafe(TOKEN_BYTES)


def build_qr(token: str, box_size: int, border: int):
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_Q,  # 25% damage tolerance
        box_size=box_size,
        border=border,
    )
    qr.add_data(token)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB")


def png_bytes(token: str, box_size: int = 10, border: int = 4) -> bytes:
    buffer = io.BytesIO()
    build_qr(token, box_size, border).save(buffer, format="PNG")
    return buffer.getvalue()


def make_codes(count: int, event: str) -> list[dict]:
    """Create `count` unique tokens with random file names, not yet saved."""
    taken = db.existing_hashes(event)
    tokens: list[str] = []
    seen: set[str] = set()
    # Bounded retries so a full hash space can never spin forever.
    for _ in range(count * 1000):
        if len(tokens) >= count:
            break
        token = new_token()
        if len(token) < TOKEN_MIN_LEN:
            continue
        digest = db.hash_token(token)
        if digest in taken or digest in seen:
            continue
        seen.add(digest)
        tokens.append(token)

    if len(tokens) < count:
        raise RuntimeError("could not create enough unique tokens")

    batch = "batch-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    created_at = db.utcnow_iso()
    return [
        {
            "token": token,
            "event": event,
            "batch": batch,
            "created_at": created_at,
            # Random filename: the file names leak nothing about the tokens.
            "file": "qr/" + secrets.token_hex(8) + ".png",
        }
        for token in tokens
    ]


def persist(rows: list[dict]) -> int:
    return db.insert_tokens(
        [
            {
                "token": row["token"],
                "event": row["event"],
                "created_at": row["created_at"],
                "batch": row["batch"],
            }
            for row in rows
        ]
    )


def zip_bytes(rows: list[dict], box_size: int = 10, border: int = 4) -> bytes:
    """The whole batch as a zip: images plus the private token list."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for row in rows:
            archive.writestr(row["file"], png_bytes(row["token"], box_size, border))
        listing = io.StringIO()
        writer = csv.DictWriter(
            listing,
            fieldnames=["file", "token", "event", "status", "batch", "created_at"],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "status": "unused"})
        archive.writestr("tokens.csv", listing.getvalue())
    return buffer.getvalue()


def generate(count: int, event: str, out_dir: str, box_size: int, border: int, sheet: bool):
    qr_dir = os.path.join(out_dir, "qr")
    os.makedirs(qr_dir, exist_ok=True)

    rows = make_codes(count, event)
    batch = rows[0]["batch"]

    files = []
    for row in rows:
        filename = os.path.basename(row["file"])
        with open(os.path.join(qr_dir, filename), "wb") as handle:
            handle.write(png_bytes(row["token"], box_size, border))
        files.append((filename, row["token"]))

    inserted = persist(rows)

    csv_path = os.path.join(out_dir, f"tokens-{event}-{batch}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["file", "token", "event", "status", "batch", "created_at"]
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "status": "unused"})

    zip_path = os.path.join(out_dir, f"qr-{event}-{batch}.zip")
    with open(zip_path, "wb") as handle:
        handle.write(zip_bytes(rows, box_size, border))

    sheet_path = None
    if sheet:
        sheet_path = os.path.join(out_dir, f"sheet-{event}-{batch}.html")
        write_sheet(sheet_path, event, batch, files)

    return {
        "requested": count,
        "created": len(rows),
        "inserted": inserted,
        "batch": batch,
        "qr_dir": qr_dir,
        "csv": csv_path,
        "zip": zip_path,
        "event": event,
        "sheet": sheet_path,
    }


def write_sheet(path: str, event: str, batch: str, files: list[tuple[str, str]]) -> None:
    """Printable cut-out sheet. Optional, and kept out of the way by default."""
    cells = []
    for index, (filename, _token) in enumerate(files, start=1):
        cells.append(
            f'<figure><img src="qr/{filename}" alt=""><figcaption>{index}</figcaption></figure>'
        )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{event} — {batch}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; color: #111; }}
  h1 {{ font-size: 16px; font-weight: 600; margin: 0 0 16px; }}
  .grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; }}
  figure {{ margin: 0; border: 1px dashed #bbb; padding: 8px; text-align: center; }}
  img {{ width: 100%; height: auto; display: block; }}
  figcaption {{ font-size: 10px; color: #555; margin-top: 4px; }}
  @media print {{ body {{ margin: 0 }} figure {{ break-inside: avoid }} }}
</style></head>
<body>
<h1>{event} &middot; {batch} &middot; {len(files)} codes</h1>
<div class="grid">{''.join(cells)}</div>
</body></html>"""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(html)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate private, single-use QR codes.")
    parser.add_argument("--count", type=int, default=200, help="how many codes (default 200)")
    parser.add_argument(
        "--event",
        default=os.environ.get("DEFAULT_EVENT", "default"),
        help="event key the scanner must match",
    )
    parser.add_argument(
        "--out", default=os.path.join(BASE_DIR, "output"), help="output folder"
    )
    parser.add_argument("--box-size", type=int, default=10, help="QR pixel scale")
    parser.add_argument("--border", type=int, default=4, help="quiet zone in modules")
    parser.add_argument("--sheet", action="store_true", help="also write a printable HTML sheet")
    args = parser.parse_args()

    if args.count < 1:
        raise SystemExit("--count must be at least 1")
    if args.count > MAX_BATCH:
        raise SystemExit(f"--count must be {MAX_BATCH} or less")

    result = generate(
        count=args.count,
        event=args.event,
        out_dir=args.out,
        box_size=args.box_size,
        border=args.border,
        sheet=args.sheet,
    )

    print("\nDone.\n")
    print(f"  Event          {result['event']}")
    print(f"  Batch          {result['batch']}")
    print(f"  Codes created  {result['created']}  (new rows: {result['inserted']})")
    print(f"  QR images      {result['qr_dir']}")
    print(f"  Token list     {result['csv']}")
    print(f"  Zip            {result['zip']}")
    if result["sheet"]:
        print(f"  Print sheet    {result['sheet']}")
    print(
        "\n  Keep the CSV private: it is the only file that links a code to its file name.\n"
    )


if __name__ == "__main__":
    main()
