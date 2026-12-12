"""End-to-end checks for the QR entry system.

Run from the project folder:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest

TMP = tempfile.mkdtemp(prefix="qr-entry-test-")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(TMP, "test.db").replace("\\", "/")
os.environ["DEFAULT_EVENT"] = "test-event"
os.environ["STAFF_PIN"] = ""
os.environ["AUTO_SEED"] = "0"

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import db  # noqa: E402
import generate  # noqa: E402
from app import app  # noqa: E402


class FlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp(prefix="qr-out-")
        cls.result = generate.generate(
            count=6,
            event="test-event",
            out_dir=cls.out,
            box_size=4,
            border=2,
            sheet=True,
        )
        cls.client = app.test_client()

    def _tokens(self):
        with open(self.result["csv"], encoding="utf-8") as handle:
            rows = handle.read().strip().splitlines()[1:]
        return [line.split(",")[1] for line in rows]

    def test_generated_count_and_randomness(self):
        tokens = self._tokens()
        self.assertEqual(len(tokens), 6)
        self.assertEqual(len(set(tokens)), 6)
        for token in tokens:
            self.assertGreaterEqual(len(token), 20)
            self.assertNotIn("test-event", token)
        # No shared prefix, no ordering: codes carry no detectable pattern.
        self.assertEqual(len({token[:2] for token in tokens}), len(tokens))
        self.assertTrue(os.path.isdir(os.path.join(self.out, "qr")))
        self.assertTrue(os.path.exists(self.result["sheet"]))

    def test_first_scan_grants_second_denies(self):
        token = self._tokens()[0]
        first = self.client.post("/api/scan", json={"token": token, "event": "test-event"}).get_json()
        self.assertEqual(first["result"], "GRANTED")
        self.assertIn("used_at", first)

        again = self.client.post("/api/scan", json={"token": token, "event": "test-event"}).get_json()
        self.assertEqual(again["result"], "ALREADY_SCANNED")
        self.assertEqual(again["used_at"], first["used_at"])

    def test_unknown_and_forged_codes_rejected(self):
        for junk in ["nope", "a" * 40, "../../etc/passwd", "https://evil.example/x"]:
            res = self.client.post("/api/scan", json={"token": junk, "event": "test-event"}).get_json()
            self.assertEqual(res["result"], "INVALID", junk)
        res = self.client.post("/api/scan", json={"token": ""}).status_code
        self.assertEqual(res, 400)

    def test_event_isolation(self):
        token = self._tokens()[1]
        other = self.client.post("/api/scan", json={"token": token, "event": "other-event"}).get_json()
        self.assertEqual(other["result"], "INVALID")
        mine = self.client.post("/api/scan", json={"token": token, "event": "test-event"}).get_json()
        self.assertEqual(mine["result"], "GRANTED")

    def test_concurrent_scans_admit_once(self):
        token = self._tokens()[2]
        outcomes = []
        lock = threading.Lock()
        barrier = threading.Barrier(8)

        def worker():
            client = app.test_client()
            barrier.wait()
            body = client.post("/api/scan", json={"token": token, "event": "test-event"}).get_json()
            with lock:
                outcomes.append(body["result"])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(outcomes.count("GRANTED"), 1, outcomes)
        self.assertEqual(outcomes.count("ALREADY_SCANNED"), 7, outcomes)

    def test_stats_and_reset(self):
        before = self.client.get("/api/stats?event=test-event").get_json()
        self.assertEqual(before["total"], 6)
        self.assertGreater(before["used"], 0)

        denied = self.client.post("/api/reset", json={"event": "test-event"})
        self.assertEqual(denied.status_code, 400)

        cleared = self.client.post(
            "/api/reset", json={"event": "test-event", "confirm": "RESET"}
        ).get_json()
        self.assertEqual(cleared["stats"]["used"], 0)
        self.assertEqual(cleared["stats"]["total"], 6)

    def test_recent_list_masks_codes(self):
        self.client.post(
            "/api/scan", json={"token": self._tokens()[3], "event": "test-event"}
        )
        items = self.client.get("/api/recent?event=test-event").get_json()["items"]
        self.assertTrue(items)
        self.assertTrue(items[0]["code"].startswith("..."))
        self.assertEqual(len(items[0]["code"]), 9)


class StorageTest(unittest.TestCase):
    def test_database_stores_only_hashes(self):
        from sqlalchemy import text

        token = "ABCDEFGHIJKLMNOPQRSTUV"
        db.insert_tokens(
            [
                {
                    "token": token,
                    "event": "hash-event",
                    "batch": "b",
                    "created_at": db.utcnow_iso(),
                }
            ]
        )
        with db.engine.connect() as conn:
            row = conn.execute(
                text("SELECT token_hash, ref FROM tickets WHERE event = 'hash-event'")
            ).mappings().one()

        self.assertEqual(row["token_hash"], db.hash_token(token))
        self.assertEqual(len(row["token_hash"]), 64)
        self.assertNotIn(token, row["token_hash"])
        self.assertEqual(row["ref"], db.hash_token(token)[-6:])

    def test_auto_seed_populates_empty_event_once(self):
        import json as _json

        hashes = [db.hash_token(f"seed-token-{i}") for i in range(3)]
        handle, path = tempfile.mkstemp(suffix=".json")
        os.close(handle)
        with open(path, "w", encoding="utf-8") as fh:
            _json.dump({"event": "seed-event", "hashes": hashes}, fh)

        previous_file = os.environ.get("SEED_FILE")
        previous_auto = os.environ.get("AUTO_SEED")
        os.environ["SEED_FILE"] = path
        os.environ["AUTO_SEED"] = "1"
        try:
            first = db.auto_seed()
            second = db.auto_seed()
        finally:
            if previous_file is None:
                os.environ.pop("SEED_FILE", None)
            else:
                os.environ["SEED_FILE"] = previous_file
            os.environ["AUTO_SEED"] = previous_auto or "0"
            os.remove(path)

        self.assertEqual(first["seeded"], 3)
        self.assertEqual(second["seeded"], 0)
        self.assertEqual(db.stats("seed-event")["total"], 3)

        client = app.test_client()
        granted = client.post(
            "/api/scan", json={"token": "seed-token-1", "event": "seed-event"}
        ).get_json()
        self.assertEqual(granted["result"], "GRANTED")


class AdminTest(unittest.TestCase):
    def test_admin_generate_streams_zip(self):
        import io as _io
        import zipfile as _zip

        client = app.test_client()
        res = client.post(
            "/api/admin/generate", json={"event": "admin-event", "count": 4}
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "application/zip")

        with _zip.ZipFile(_io.BytesIO(res.data)) as archive:
            names = archive.namelist()
            listing = archive.read("tokens.csv").decode()

        self.assertEqual(len([n for n in names if n.endswith(".png")]), 4)
        self.assertIn("tokens.csv", names)
        self.assertEqual(len(listing.strip().splitlines()), 5)  # header + 4

        stats = client.get("/api/stats?event=admin-event").get_json()
        self.assertEqual(stats["total"], 4)
        self.assertEqual(stats["used"], 0)

    def test_admin_generate_rejects_bad_counts(self):
        client = app.test_client()
        for bad in (0, 501, "abc"):
            res = client.post("/api/admin/generate", json={"count": bad})
            self.assertEqual(res.status_code, 400, bad)


class PinTest(unittest.TestCase):
    def tearDown(self):
        import app as app_module

        app_module.STAFF_PIN = ""

    def test_pin_required(self):
        import app as app_module

        app_module.STAFF_PIN = "1234"
        client = app.test_client()
        self.assertEqual(client.post("/api/scan", json={"token": "x"}).status_code, 401)
        self.assertEqual(client.get("/api/stats").status_code, 401)
        ok = client.get("/api/stats", headers={"X-Staff-Pin": "1234"})
        self.assertEqual(ok.status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
