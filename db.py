"""Database layer.

Works against SQLite (default, local) or Postgres (online, shared by many
phones). Set DATABASE_URL to a Postgres connection string to go online;
leave it unset to use the local tickets.db file.

Codes are stored as SHA-256 hashes, never as the token printed in the QR.
That means the database, a backup, or a leaked seed file cannot be turned
back into working tickets, while scanned codes still match exactly.

The only operation that matters at the door is `claim()`: a single atomic
UPDATE that flips a ticket from unused to used. If two phones scan the same
QR at the same moment, exactly one of them sees rows changed and wins.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone

from sqlalchemy import create_engine, text

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.startswith("postgres://"):
        raw = "postgresql+psycopg://" + raw[len("postgres://"):]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


DATABASE_URL = _normalize_url(os.environ.get("DATABASE_URL", ""))
if not DATABASE_URL:
    DATABASE_URL = "sqlite:///" + os.path.join(BASE_DIR, "tickets.db").replace("\\", "/")

_connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    # Flask/gunicorn use threads; SQLite needs this plus a busy timeout so
    # concurrent scans queue instead of throwing "database is locked".
    _connect_args = {"check_same_thread": False, "timeout": 30}

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=_connect_args)

_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS tickets (
        token_hash  CHAR(64) PRIMARY KEY,
        ref         VARCHAR(16) NOT NULL,
        event       VARCHAR(64) NOT NULL,
        status      VARCHAR(16) NOT NULL DEFAULT 'unused',
        used_at     VARCHAR(40),
        created_at  VARCHAR(40) NOT NULL,
        batch       VARCHAR(64)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tickets_event_status ON tickets (event, status)",
    "CREATE INDEX IF NOT EXISTS idx_tickets_event_used ON tickets (event, used_at)",
]


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_token(raw: str) -> str:
    """The only form a token is ever stored in."""
    return hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()


def init_db() -> None:
    if DATABASE_URL.startswith("sqlite"):
        with engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
            conn.commit()
    with engine.begin() as conn:
        for statement in _SCHEMA:
            conn.execute(text(statement))


def claim(token: str, event: str) -> dict:
    """Atomically mark a ticket used. Returns one of three outcomes."""
    now = utcnow_iso()
    token_hash = hash_token(token)
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE tickets SET status = 'used', used_at = :now "
                "WHERE token_hash = :h AND event = :event AND status = 'unused'"
            ),
            {"now": now, "h": token_hash, "event": event},
        )
        if result.rowcount == 1:
            return {"result": "GRANTED", "used_at": now}

        row = conn.execute(
            text("SELECT status, used_at FROM tickets WHERE token_hash = :h AND event = :event"),
            {"h": token_hash, "event": event},
        ).mappings().first()

    if row is None:
        return {"result": "INVALID"}
    return {"result": "ALREADY_SCANNED", "used_at": row["used_at"]}


def stats(event: str) -> dict:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT status, COUNT(*) AS n FROM tickets WHERE event = :event GROUP BY status"),
            {"event": event},
        ).mappings().all()

    counts = {"used": 0, "unused": 0}
    for row in rows:
        if row["status"] in counts:
            counts[row["status"]] = int(row["n"])
    total = counts["used"] + counts["unused"]
    return {"event": event, "used": counts["used"], "unused": counts["unused"], "total": total}


def recent(event: str, limit: int = 15) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT ref, used_at FROM tickets "
                "WHERE event = :event AND status = 'used' AND used_at IS NOT NULL "
                "ORDER BY used_at DESC LIMIT :limit"
            ),
            {"event": event, "limit": int(limit)},
        ).mappings().all()
    return [{"code": "..." + row["ref"], "used_at": row["used_at"]} for row in rows]


def reset(event: str) -> int:
    """Return every used ticket in an event to unused. Returns rows changed."""
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE tickets SET status = 'unused', used_at = NULL "
                "WHERE event = :event AND status = 'used'"
            ),
            {"event": event},
        )
        return int(result.rowcount or 0)


def insert_tokens(rows: list[dict]) -> int:
    """Insert generated tickets. Existing codes are left untouched."""
    if not rows:
        return 0
    inserted = 0
    with engine.begin() as conn:
        for row in rows:
            token_hash = row.get("token_hash") or hash_token(row["token"])
            result = conn.execute(
                text(
                    "INSERT INTO tickets (token_hash, ref, event, status, created_at, batch) "
                    "VALUES (:h, :ref, :event, 'unused', :created_at, :batch) "
                    "ON CONFLICT (token_hash) DO NOTHING"
                ),
                {
                    "h": token_hash,
                    "ref": token_hash[-6:],
                    "event": row["event"],
                    "created_at": row["created_at"],
                    "batch": row["batch"],
                },
            )
            inserted += int(result.rowcount or 0)
    return inserted


def existing_hashes(event: str) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT token_hash FROM tickets WHERE event = :event"), {"event": event}
        ).scalars().all()
    return set(rows)


def seed_file_path() -> str:
    return os.environ.get("SEED_FILE") or os.path.join(BASE_DIR, "seed", "default.json")


def auto_seed() -> dict:
    """Load pre-issued codes into an empty event, so printed QRs work on boot.

    Safe to call on every start: it only acts when the event has no rows, and
    the seed file contains hashes, so it cannot be turned back into codes.
    """
    if os.environ.get("AUTO_SEED", "1") not in ("1", "true", "yes"):
        return {"seeded": 0, "reason": "disabled"}

    path = seed_file_path()
    if not os.path.exists(path):
        return {"seeded": 0, "reason": "no seed file"}

    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError) as exc:
        return {"seeded": 0, "reason": f"unreadable seed: {exc}"}

    event = (payload.get("event") or "default").strip() or "default"
    hashes = [h for h in payload.get("hashes", []) if isinstance(h, str) and len(h) == 64]
    if not hashes:
        return {"seeded": 0, "reason": "empty seed"}

    current = stats(event)
    if current["total"] > 0:
        return {"seeded": 0, "reason": "event already populated", "total": current["total"]}

    rows = [
        {
            "token_hash": token_hash,
            "event": event,
            "created_at": payload.get("created_at") or utcnow_iso(),
            "batch": payload.get("batch") or "seeded",
        }
        for token_hash in hashes
    ]
    inserted = insert_tokens(rows)
    return {"seeded": inserted, "event": event, "total": stats(event)["total"]}


init_db()
