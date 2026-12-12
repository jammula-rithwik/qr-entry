-- Tickets live as SHA-256 hashes, so a database dump cannot be turned back
-- into working QR codes.
CREATE TABLE IF NOT EXISTS tickets (
  token_hash TEXT PRIMARY KEY,
  ref        TEXT NOT NULL,
  event      TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'unused',
  used_at    TEXT,
  created_at TEXT NOT NULL,
  batch      TEXT
);

CREATE INDEX IF NOT EXISTS idx_tickets_event_status ON tickets (event, status);
CREATE INDEX IF NOT EXISTS idx_tickets_event_used ON tickets (event, used_at);
