"""Tests for ShelfWise Library Tracker database and HTTP request handler."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from http import cookies
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SHELFWISE_QUIET"] = "1"

import db
import isbn_lookup
import server


class _InMemoryHandler(server.LibraryRequestHandler):
    """Test harness invoking LibraryRequestHandler without opening TCP sockets."""

    def setup(self) -> None:  # pragma: no cover
        pass

    def finish(self) -> None:  # pragma: no cover
        pass


class LibraryBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_library.db"
        self.app = server.LibraryApp(db_path=self.db_path)
        self.cookies: dict[str, str] = {}

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def api(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        headers: dict[str, str] = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw_body))
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())

        header_lines = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        raw_request = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n{header_lines}\r\n".encode("utf-8") + raw_body

        rfile = io.BytesIO(raw_request)
        wfile = io.BytesIO()

        handler = object.__new__(_InMemoryHandler)
        handler.rfile = rfile
        handler.wfile = wfile
        handler.client_address = ("127.0.0.1", 12345)
        handler.server = SimpleNamespace(app=self.app)
        handler.request_version = "HTTP/1.1"
        handler.requestline = f"{method} {path} HTTP/1.1"
        handler.command = method
        handler.path = path
        handler.headers = {}

        # Parse request headers using BaseHTTPRequestHandler
        handler.raw_requestline = rfile.readline()
        handler.parse_request()

        getattr(handler, f"do_{method}")()

        raw_resp = wfile.getvalue().decode("utf-8")
        head, _, resp_body = raw_resp.partition("\r\n\r\n")
        status_line = head.splitlines()[0]
        status_code = int(status_line.split()[1])

        for line in head.splitlines()[1:]:
            if line.lower().startswith("set-cookie:"):
                cookie_val = line.split(":", 1)[1].strip()
                jar = cookies.SimpleCookie()
                jar.load(cookie_val)
                for name, morsel in jar.items():
                    if morsel.value == "":
                        self.cookies.pop(name, None)
                    else:
                        self.cookies[name] = morsel.value

        try:
            return status_code, json.loads(resp_body)
        except json.JSONDecodeError:
            return status_code, resp_body

    def test_auth_isolation_and_full_circulation_flow(self) -> None:
        # Unauthenticated request rejected
        code, _ = self.api("GET", "/api/books")
        self.assertEqual(code, 401)

        # Register account 1
        code, res = self.api(
            "POST",
            "/api/auth/register",
            {
                "username": "ms_taylor",
                "password": "password123",
                "display_name": "Ms. Taylor",
                "library_name": "Room 204 Library",
                "default_loan_days": 14,
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(res["user"]["library_name"], "Room 204 Library")

        # Seed sample library
        code, seed_res = self.api("POST", "/api/demo/seed", {})
        self.assertEqual(code, 201)
        self.assertEqual(seed_res["summary"]["total_titles"], 10)
        self.assertGreaterEqual(seed_res["summary"]["overdue_count"], 1)

        # Add a custom book
        code, book_res = self.api(
            "POST",
            "/api/books",
            {
                "title": "Hatchet",
                "author": "Gary Paulsen",
                "isbn": "9781416936473",
                "genre": "Survival Fiction",
                "dewey_code": "FIC",
                "shelf_location": "Shelf B-3",
                "total_copies": 1,
            },
        )
        self.assertEqual(code, 201)
        book_id = book_res["book"]["id"]

        # Quick name-based checkout (creates patron automatically!)
        yesterday = (date.today() - timedelta(days=2)).isoformat()
        code, loan_res = self.api(
            "POST",
            "/api/loans/checkout",
            {
                "book_id": book_id,
                "patron_name": "Samir Gupta",
                "group_label": "Grade 5",
                "due_date": yesterday,
            },
        )
        self.assertEqual(code, 201)
        loan_id = loan_res["loan"]["id"]
        self.assertTrue(loan_res["loan"]["is_overdue"])
        self.assertEqual(loan_res["loan"]["overdue_days"], 2)

        # Second checkout fails because only 1 copy exists
        code, err_res = self.api(
            "POST",
            "/api/loans/checkout",
            {"book_id": book_id, "patron_name": "Clara Davis"},
        )
        self.assertEqual(code, 400)
        self.assertIn("checked out", err_res["error"].lower())

        # Place a hold for Clara Davis
        code, hold_res = self.api(
            "POST",
            "/api/holds",
            {"book_id": book_id, "patron_name": "Clara Davis"},
        )
        self.assertEqual(code, 201)
        hold_id = hold_res["hold"]["id"]
        self.assertEqual(hold_res["hold"]["queue_position"], 1)

        # Renew loan (+14 days from today since overdue)
        code, renew_res = self.api("POST", f"/api/loans/{loan_id}/renew", {"extra_days": 14})
        self.assertEqual(code, 200)
        self.assertFalse(renew_res["loan"]["is_overdue"])
        self.assertEqual(renew_res["loan"]["renewed_count"], 1)

        # Check in loan -> should promote Clara's hold to 'ready' and return next_hold
        code, checkin_res = self.api("POST", f"/api/loans/{loan_id}/checkin", {})
        self.assertEqual(code, 200)
        self.assertIsNotNone(checkin_res["next_hold"])
        self.assertEqual(checkin_res["next_hold"]["patron_name"], "Clara Davis")

        # Fulfill hold directly into a new loan
        code, fulfill_res = self.api("POST", f"/api/holds/{hold_id}/fulfill", {})
        self.assertEqual(code, 200)
        self.assertEqual(fulfill_res["loan"]["patron_name"], "Clara Davis")

        # Verify patron detail shows history
        code, patrons_res = self.api("GET", "/api/patrons?search=Samir")
        self.assertEqual(code, 200)
        self.assertEqual(len(patrons_res["patrons"]), 1)
        samir_id = patrons_res["patrons"][0]["id"]
        code, samir_detail = self.api("GET", f"/api/patrons/{samir_id}")
        self.assertEqual(code, 200)
        self.assertEqual(len(samir_detail["patron"]["loan_history"]), 1)

        # CSV and JSON exports work
        code, csv_text = self.api("GET", "/api/export/csv")
        self.assertEqual(code, 200)
        self.assertIn("Hatchet", csv_text)

        code, json_export = self.api("GET", "/api/export/json")
        self.assertEqual(code, 200)
        self.assertIn("books", json_export)
        self.assertIn("patrons", json_export)

        # Static assets serve cleanly
        code, index_html = self.api("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("ShelfWise", index_html)
        code, meta = self.api("GET", "/api/meta")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(meta["dewey_classes"]), 10)

        # Account isolation: logout and register account 2
        self.api("POST", "/api/auth/logout", {})
        code, _ = self.api(
            "POST",
            "/api/auth/register",
            {"username": "mr_jones", "password": "secret"},
        )
        self.assertEqual(code, 201)
        code, acct2_books = self.api("GET", "/api/books")
        self.assertEqual(code, 200)
        self.assertEqual(acct2_books["books"], [])

    def test_isbn_validation(self) -> None:
        self.assertEqual(isbn_lookup.clean_isbn("978-0-316-38199-4"), "9780316381994")
        self.assertTrue(isbn_lookup.is_valid_isbn_format("9780316381994"))
        self.assertTrue(isbn_lookup.is_valid_isbn_format("0394820371"))
        self.assertFalse(isbn_lookup.is_valid_isbn_format("12345"))

    def test_postgres_compat_wrapper(self) -> None:
        self.assertEqual(
            db.get_database_url("postgres://user:pass@host/db"),
            "postgresql://user:pass@host/db",
        )

        calls = []

        class FakeCursor:
            def fetchone(self):
                return {"id": 42}

        class FakeRawPg:
            def execute(self, sql, params):
                calls.append((sql, params))
                return FakeCursor()

            def commit(self):
                pass

            def close(self):
                pass

        compat = db._CompatConn(FakeRawPg(), is_postgres=True)
        compat.execute("SELECT * FROM books WHERE user_id = ? AND id = ?", (1, 2))
        self.assertEqual(calls[-1], ("SELECT * FROM books WHERE user_id = %s AND id = %s", (1, 2)))

        new_id = compat.insert_id("INSERT INTO books (user_id, title) VALUES (?, ?)", (1, "Dune"))
        self.assertEqual(new_id, 42)
        self.assertEqual(
            calls[-1],
            ("INSERT INTO books (user_id, title) VALUES (%s, %s) RETURNING id", (1, "Dune")),
        )


if __name__ == "__main__":
    unittest.main()
