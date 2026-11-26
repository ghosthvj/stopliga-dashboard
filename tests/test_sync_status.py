import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch

from app import server


STALE = (
    "Status feed is stale (lastUpdate=2026-11-25T16:59:06+00:00, "
    "age=102295s, limit=3600s). Preserving remote state"
)


class SyncStatusTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.state_path = Path(directory) / "state.json"
        self.enterContext(patch.multiple(server, DATA_DIR=Path(directory), STATE_FILE="state.json",
                                         GUARD_FILE="bootstrap_guard.json"))
        http = self.enterContext(server.ThreadingHTTPServer(("127.0.0.1", 0), server.StatusHandler))
        worker = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(http.shutdown)
        self.url = f"http://127.0.0.1:{http.server_port}/api/status"

    def request_status(self, **fields):
        snapshot = {
            "status": "error",
            "last_error": STALE,
            "last_is_blocked": False,
            "last_success_at": "2026-11-25T17:58:56+00:00",
            "consecutive_failures": 329,
            "destination_count": 0,
        } | fields
        self.state_path.write_text(json.dumps(snapshot), encoding="utf-8")
        with urlopen(self.url, timeout=2) as response:
            self.assertEqual(response.status, 200)
            payload = json.load(response)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), json.dumps(snapshot))
        for key in ("status", "last_error", "last_is_blocked", "last_success_at", "consecutive_failures"):
            self.assertEqual(payload["derived"][key], snapshot[key])
        return payload

    def test_stale_feed_has_a_reason_without_rewriting_stopliga_state(self):
        for active in (False, True):
            with self.subTest(active=active):
                payload = self.request_status(last_is_blocked=active)
                self.assertEqual(payload["derived"]["sync_reason"], "feed_stale")
                self.assertEqual(payload["errors"], [])
                self.assertIs(payload["healthy"], False)

    def test_other_errors_and_remote_write_issues_are_not_stale_feed_waits(self):
        for fields in (
            {"last_error": "Unable to reach Hayahora"},
            {"last_error": "Status feed lastUpdate is in the future. Preserving remote state"},
            {"last_error": "Unable to parse feed: " + STALE},
            {"last_error_stage": "remote-write"},
            {"partial_failure": True},
            {"reconciliation_required": True},
        ):
            with self.subTest(fields=fields):
                payload = self.request_status(**fields)
                self.assertIsNone(payload["derived"]["sync_reason"])
                self.assertIs(payload["healthy"], False)

    def test_success_is_not_a_stale_feed_wait(self):
        payload = self.request_status(status="success", last_error=None, consecutive_failures=0)
        self.assertIsNone(payload["derived"]["sync_reason"])
        self.assertIs(payload["healthy"], True)
