"""Scanner web app.

Serves the camera scanner page and the API the page talks to:
  POST /api/scan    -> GRANTED | ALREADY_SCANNED | INVALID
  GET  /api/stats   -> used / total for an event
  GET  /api/recent  -> the last few check-ins
  POST /api/reset   -> return an event's tickets to unused (needs confirmation)

Everything is keyed by `event`, so several events can be scanned at the same
time from different phones without interfering with each other.
"""

from __future__ import annotations

import hmac
import io
import os

from flask import Flask, jsonify, render_template, request, send_file

import db
import generate as qrgen

app = Flask(__name__, static_folder="static", template_folder="templates")

STAFF_PIN = os.environ.get("STAFF_PIN", "").strip()
DEFAULT_EVENT = (os.environ.get("DEFAULT_EVENT", "default").strip() or "default")
MAX_TOKEN_LEN = 128


def _authorized() -> bool:
    """A staff PIN guards the API when one is configured."""
    if not STAFF_PIN:
        return True
    supplied = request.headers.get("X-Staff-Pin", "")
    return hmac.compare_digest(supplied.encode(), STAFF_PIN.encode())


def _event(payload: dict | None = None) -> str:
    event = ""
    if isinstance(payload, dict) and isinstance(payload.get("event"), str):
        event = payload["event"].strip()
    if not event:
        event = (request.args.get("event") or "").strip()
    return event[:64] or DEFAULT_EVENT


def _normalize_token(raw) -> str:
    """Trim noise from whatever the camera read."""
    if not isinstance(raw, str):
        return ""
    token = raw.strip()
    if not token:
        return ""
    # Tolerate a scanned URL, e.g. https://host/t/<token>?x=1
    if "/" in token:
        token = token.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        token = token.rsplit("/", 1)[-1]
    return token[:MAX_TOKEN_LEN]


def _unauthorized():
    return jsonify(error="unauthorized", message="Staff PIN required."), 401


@app.get("/")
def index():
    return render_template(
        "scan.html",
        default_event=DEFAULT_EVENT,
        pin_required=bool(STAFF_PIN),
    )


@app.get("/healthz")
def healthz():
    # Used by hosting platforms to confirm the app *and* its database are up.
    try:
        counts = db.stats(DEFAULT_EVENT)
        return jsonify(ok=True, database=db.DATABASE_URL.split("@")[-1].split("://")[0], total=counts["total"])
    except Exception as exc:  # noqa: BLE001 - surface the reason, never crash
        return jsonify(ok=False, error=str(exc)[:200]), 500


@app.post("/api/scan")
def api_scan():
    if not _authorized():
        return _unauthorized()

    payload = request.get_json(silent=True) or {}
    token = _normalize_token(payload.get("token"))
    if not token:
        return jsonify(result="INVALID", message="No code supplied."), 400

    event = _event(payload)
    outcome = db.claim(token, event)
    body = {"result": outcome["result"], "event": event}
    if outcome.get("used_at"):
        body["used_at"] = outcome["used_at"]
    body["stats"] = db.stats(event)
    return jsonify(body)


@app.get("/api/stats")
def api_stats():
    if not _authorized():
        return _unauthorized()
    return jsonify(db.stats(_event()))


@app.get("/api/recent")
def api_recent():
    if not _authorized():
        return _unauthorized()
    return jsonify(items=db.recent(_event(), limit=15))


@app.post("/api/admin/generate")
def api_admin_generate():
    """Create a batch in the live database and stream it back as a zip."""
    if not _authorized():
        return _unauthorized()

    payload = request.get_json(silent=True) or {}
    try:
        count = int(payload.get("count", 200))
    except (TypeError, ValueError):
        return jsonify(error="bad_count", message="Count must be a number."), 400
    if not 1 <= count <= qrgen.MAX_BATCH:
        return jsonify(error="count_range", message=f"Count must be 1-{qrgen.MAX_BATCH}."), 400

    event = _event(payload)
    rows = qrgen.make_codes(count, event)
    qrgen.persist(rows)
    archive = qrgen.zip_bytes(rows)
    filename = f"qr-{event}-{rows[0]['batch']}.zip"
    return send_file(
        io.BytesIO(archive),
        mimetype="application/zip",
        as_attachment=True,
        download_name=filename,
        max_age=0,
    )


@app.post("/api/reset")
def api_reset():
    if not _authorized():
        return _unauthorized()

    payload = request.get_json(silent=True) or {}
    if payload.get("confirm") != "RESET":
        return jsonify(error="confirmation_required", message="Send confirm=RESET."), 400

    event = _event(payload)
    changed = db.reset(event)
    return jsonify(reset=changed, stats=db.stats(event))


# Pre-issued codes are loaded on first boot so already-printed QRs just work.
_boot_seed = db.auto_seed()


if __name__ == "__main__":
    counts = db.stats(DEFAULT_EVENT)
    if _boot_seed.get("seeded"):
        print(f"  Loaded {_boot_seed['seeded']} pre-issued codes for '{DEFAULT_EVENT}'.")
    print(f"  Codes ready:         {counts['total']} ({counts['used']} used)")

    port = int(os.environ.get("PORT", "5000"))
    print(f"\n  Scan station ready:  http://localhost:{port}")
    print(f"  Event:               {DEFAULT_EVENT}")
    print(f"  Staff PIN required:  {'yes' if STAFF_PIN else 'no'}\n")
    app.run(host="0.0.0.0", port=port, debug=False)
