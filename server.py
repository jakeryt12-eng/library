"""HTTP server and REST API for ShelfWise Library Tracker."""

from __future__ import annotations

import argparse
import csv
import io
import json
import mimetypes
import os
import threading
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import db
import isbn_lookup

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_COOKIE_NAME = "shelfwise_session"


class LibraryApp:
    """Thread-safe application state wrapper around SQLite or PostgreSQL."""

    def __init__(
        self,
        db_path: str | Path = db.DEFAULT_DB_PATH,
        database_url: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.database_url = database_url
        db.init_db(self.db_path, database_url=self.database_url)
        self.lock = threading.RLock()

    def connect(self):
        return db.get_connection(self.db_path, database_url=self.database_url)


class LibraryRequestHandler(BaseHTTPRequestHandler):
    server_version = "ShelfWise/1.0"

    @property
    def app(self) -> LibraryApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        if os.environ.get("SHELFWISE_QUIET") != "1":
            super().log_message(format, *args)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 2_000_000:
            raise ValueError("Request payload too large.")
        raw = self.rfile.read(length).decode("utf-8")
        if not raw.strip():
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        data: bytes,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _get_session_token(self) -> str | None:
        raw_cookie = self.headers.get("Cookie")
        if not raw_cookie:
            return None
        jar = cookies.SimpleCookie()
        jar.load(raw_cookie)
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _session_cookie_header(self, token: str, clear: bool = False) -> tuple[str, str]:
        if clear:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
            )
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000",
        )

    def _current_user(self, conn) -> dict[str, Any] | None:
        token = self._get_session_token()
        return db.get_user_for_session(conn, token)

    def _require_user(self, conn) -> dict[str, Any] | None:
        user = self._current_user(conn)
        if not user:
            self._send_json(401, {"error": "Please sign in to access your library."})
            return None
        return user

    def _serve_static(self, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        candidate = (STATIC_DIR / rel).resolve()
        if not str(candidate).startswith(str(STATIC_DIR.resolve())) or not candidate.is_file():
            # SPA fallback for unknown non-api paths
            candidate = STATIC_DIR / "index.html"
        if not candidate.is_file():
            self._send_json(404, {"error": "Static asset not found."})
            return
        mime, _ = mimetypes.guess_type(str(candidate))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"
        self._send_bytes(200, content_type, candidate.read_bytes())

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        with self.app.lock:
            conn = self.app.connect()
            try:
                if path == "/api/health":
                    self._send_json(200, {"ok": True})
                    return

                if path == "/api/meta":
                    self._send_json(
                        200,
                        {
                            "dewey_classes": [
                                {"code": code, "label": label} for code, label in db.DEWEY_CLASSES
                            ]
                        },
                    )
                    return

                if path == "/api/auth/me":
                    user = self._current_user(conn)
                    self._send_json(200, {"user": user})
                    return

                user = self._require_user(conn)
                if not user:
                    return
                uid = user["id"]

                if path == "/api/dashboard":
                    self._send_json(200, db.get_dashboard_summary(conn, uid))
                    return

                if path == "/api/books":
                    books = db.list_books(
                        conn,
                        uid,
                        search=qs.get("search", [""])[0],
                        status=qs.get("status", ["all"])[0],
                        dewey=qs.get("dewey", [""])[0],
                        genre=qs.get("genre", [""])[0],
                        shelf=qs.get("shelf", [""])[0],
                    )
                    self._send_json(200, {"books": books})
                    return

                if path.startswith("/api/books/"):
                    book_id = _parse_int_segment(path, 3)
                    if book_id is None:
                        self._send_json(404, {"error": "Invalid book ID."})
                        return
                    book = db.get_book(conn, uid, book_id)
                    if not book:
                        self._send_json(404, {"error": "Book not found."})
                        return
                    self._send_json(200, {"book": book})
                    return

                if path == "/api/patrons":
                    patrons = db.list_patrons(conn, uid, search=qs.get("search", [""])[0])
                    self._send_json(200, {"patrons": patrons})
                    return

                if path.startswith("/api/patrons/"):
                    patron_id = _parse_int_segment(path, 3)
                    if patron_id is None:
                        self._send_json(404, {"error": "Invalid patron ID."})
                        return
                    patron = db.get_patron(conn, uid, patron_id)
                    if not patron:
                        self._send_json(404, {"error": "Patron not found."})
                        return
                    self._send_json(200, {"patron": patron})
                    return

                if path == "/api/loans":
                    scope = qs.get("scope", ["active"])[0]
                    loans = db.list_loans(conn, uid, scope=scope)
                    self._send_json(200, {"loans": loans})
                    return

                if path == "/api/holds":
                    status = qs.get("status", ["active"])[0]
                    holds = db.list_holds(conn, uid, status=status)
                    self._send_json(200, {"holds": holds})
                    return

                if path.startswith("/api/isbn/"):
                    raw_isbn = path[len("/api/isbn/") :]
                    result = isbn_lookup.lookup_isbn(raw_isbn)
                    self._send_json(200, result)
                    return

                if path == "/api/export/json":
                    export_payload = {
                        "exported_at": db.utc_now_iso(),
                        "library": user,
                        "books": db.list_books(conn, uid),
                        "patrons": db.list_patrons(conn, uid),
                        "loans": db.list_loans(conn, uid, scope="all"),
                        "holds": db.list_holds(conn, uid, status="all"),
                    }
                    raw_bytes = json.dumps(export_payload, indent=2).encode("utf-8")
                    self._send_bytes(
                        200,
                        "application/json; charset=utf-8",
                        raw_bytes,
                        [("Content-Disposition", 'attachment; filename="library-backup.json"')],
                    )
                    return

                if path == "/api/export/csv":
                    books = db.list_books(conn, uid)
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(
                        [
                            "Title",
                            "Author",
                            "ISBN",
                            "Genre",
                            "Dewey Code",
                            "Shelf Location",
                            "Total Copies",
                            "Available Copies",
                            "Status",
                            "Current Borrowers",
                        ]
                    )
                    for b in books:
                        borrowers = "; ".join(
                            f"{l['patron_name']} (due {l['due_date']})" for l in b["active_loans"]
                        )
                        writer.writerow(
                            [
                                b["title"],
                                b["author"],
                                b["isbn"],
                                b["genre"],
                                b["dewey_code"],
                                b["shelf_location"],
                                b["total_copies"],
                                b["available_copies"],
                                b["status"],
                                borrowers,
                            ]
                        )
                    self._send_bytes(
                        200,
                        "text/csv; charset=utf-8",
                        buf.getvalue().encode("utf-8"),
                        [("Content-Disposition", 'attachment; filename="library-catalog.csv"')],
                    )
                    return

                self._send_json(404, {"error": "Endpoint not found."})
            finally:
                conn.close()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            data = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return

        with self.app.lock:
            conn = self.app.connect()
            try:
                if path == "/api/auth/register":
                    try:
                        user = db.create_user(
                            conn,
                            username=str(data.get("username") or ""),
                            password=str(data.get("password") or ""),
                            display_name=str(data.get("display_name") or ""),
                            library_name=str(data.get("library_name") or "Classroom Library"),
                            default_loan_days=int(data.get("default_loan_days") or 14),
                        )
                        token = db.create_session(conn, user["id"])
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(
                        201,
                        {"user": user},
                        [self._session_cookie_header(token)],
                    )
                    return

                if path == "/api/auth/login":
                    user = db.authenticate_user(
                        conn,
                        str(data.get("username") or ""),
                        str(data.get("password") or ""),
                    )
                    if not user:
                        self._send_json(401, {"error": "Invalid username or password."})
                        return
                    token = db.create_session(conn, user["id"])
                    self._send_json(
                        200,
                        {"user": user},
                        [self._session_cookie_header(token)],
                    )
                    return

                if path == "/api/auth/logout":
                    token = self._get_session_token()
                    if token:
                        db.delete_session(conn, token)
                    self._send_json(
                        200,
                        {"ok": True},
                        [self._session_cookie_header("", clear=True)],
                    )
                    return

                user = self._require_user(conn)
                if not user:
                    return
                uid = user["id"]

                if path == "/api/books":
                    try:
                        book = db.create_book(conn, uid, data)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(201, {"book": book})
                    return

                if path == "/api/patrons":
                    try:
                        patron = db.create_patron(conn, uid, data)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(201, {"patron": patron})
                    return

                if path == "/api/loans/checkout":
                    try:
                        loan = db.checkout_book(
                            conn,
                            uid,
                            book_id=int(data.get("book_id") or 0),
                            patron_id=int(data["patron_id"]) if data.get("patron_id") else None,
                            patron_name=data.get("patron_name"),
                            group_label=str(data.get("group_label") or ""),
                            due_date=data.get("due_date"),
                            loan_days=int(data["loan_days"]) if data.get("loan_days") else None,
                            notes=str(data.get("notes") or ""),
                        )
                    except (ValueError, TypeError) as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(201, {"loan": loan})
                    return

                if path.startswith("/api/loans/") and path.endswith("/checkin"):
                    loan_id = _parse_int_segment(path, 3)
                    if loan_id is None:
                        self._send_json(404, {"error": "Invalid loan ID."})
                        return
                    try:
                        result = db.checkin_loan(conn, uid, loan_id)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, result)
                    return

                if path.startswith("/api/loans/") and path.endswith("/renew"):
                    loan_id = _parse_int_segment(path, 3)
                    if loan_id is None:
                        self._send_json(404, {"error": "Invalid loan ID."})
                        return
                    try:
                        extra_days = int(data.get("extra_days") or user["default_loan_days"] or 14)
                        loan = db.renew_loan(conn, uid, loan_id, extra_days=extra_days)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"loan": loan})
                    return

                if path == "/api/holds":
                    try:
                        hold = db.place_hold(
                            conn,
                            uid,
                            book_id=int(data.get("book_id") or 0),
                            patron_id=int(data["patron_id"]) if data.get("patron_id") else None,
                            patron_name=data.get("patron_name"),
                            group_label=str(data.get("group_label") or ""),
                        )
                    except (ValueError, TypeError) as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(201, {"hold": hold})
                    return

                if path.startswith("/api/holds/") and path.endswith("/fulfill"):
                    hold_id = _parse_int_segment(path, 3)
                    if hold_id is None:
                        self._send_json(404, {"error": "Invalid hold ID."})
                        return
                    try:
                        loan = db.fulfill_hold(
                            conn,
                            uid,
                            hold_id,
                            loan_days=int(data["loan_days"]) if data.get("loan_days") else None,
                        )
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"loan": loan})
                    return

                if path == "/api/demo/seed":
                    try:
                        summary = db.seed_sample_library(conn, uid)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(201, {"summary": summary})
                    return

                self._send_json(404, {"error": "Endpoint not found."})
            finally:
                conn.close()

    def do_PUT(self) -> None:
        self._handle_put_patch()

    def do_PATCH(self) -> None:
        self._handle_put_patch()

    def _handle_put_patch(self) -> None:
        path = urlparse(self.path).path
        try:
            data = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return

        with self.app.lock:
            conn = self.app.connect()
            try:
                user = self._require_user(conn)
                if not user:
                    return
                uid = user["id"]

                if path == "/api/auth/settings":
                    try:
                        updated = db.update_user_settings(
                            conn,
                            uid,
                            display_name=data.get("display_name"),
                            library_name=data.get("library_name"),
                            default_loan_days=data.get("default_loan_days"),
                        )
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"user": updated})
                    return

                if path.startswith("/api/books/"):
                    book_id = _parse_int_segment(path, 3)
                    if book_id is None:
                        self._send_json(404, {"error": "Invalid book ID."})
                        return
                    try:
                        book = db.update_book(conn, uid, book_id, data)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"book": book})
                    return

                if path.startswith("/api/patrons/"):
                    patron_id = _parse_int_segment(path, 3)
                    if patron_id is None:
                        self._send_json(404, {"error": "Invalid patron ID."})
                        return
                    try:
                        patron = db.update_patron(conn, uid, patron_id, data)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"patron": patron})
                    return

                self._send_json(404, {"error": "Endpoint not found."})
            finally:
                conn.close()

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        with self.app.lock:
            conn = self.app.connect()
            try:
                user = self._require_user(conn)
                if not user:
                    return
                uid = user["id"]

                if path.startswith("/api/books/"):
                    book_id = _parse_int_segment(path, 3)
                    if book_id is None:
                        self._send_json(404, {"error": "Invalid book ID."})
                        return
                    try:
                        db.delete_book(conn, uid, book_id)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"ok": True})
                    return

                if path.startswith("/api/patrons/"):
                    patron_id = _parse_int_segment(path, 3)
                    if patron_id is None:
                        self._send_json(404, {"error": "Invalid patron ID."})
                        return
                    try:
                        db.delete_patron(conn, uid, patron_id)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"ok": True})
                    return

                if path.startswith("/api/holds/"):
                    hold_id = _parse_int_segment(path, 3)
                    if hold_id is None:
                        self._send_json(404, {"error": "Invalid hold ID."})
                        return
                    try:
                        db.cancel_hold(conn, uid, hold_id)
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self._send_json(200, {"ok": True})
                    return

                self._send_json(404, {"error": "Endpoint not found."})
            finally:
                conn.close()


def _parse_int_segment(path: str, index: int) -> int | None:
    parts = [p for p in path.split("/") if p]
    if len(parts) <= index - 1:
        return None
    try:
        return int(parts[index - 1])
    except ValueError:
        return None


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: str | Path = db.DEFAULT_DB_PATH,
    database_url: str | None = None,
) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), LibraryRequestHandler)
    httpd.app = LibraryApp(db_path=db_path, database_url=database_url)  # type: ignore[attr-defined]
    return httpd


def main() -> None:
    default_host = "0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1"
    parser = argparse.ArgumentParser(description="Run ShelfWise Library Tracker")
    parser.add_argument("--host", default=os.environ.get("HOST", default_host))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--db", default=os.environ.get("LIBRARY_DB_PATH", str(db.DEFAULT_DB_PATH)))
    args = parser.parse_args()

    pg_url = db.get_database_url()
    backend = "PostgreSQL (DATABASE_URL)" if pg_url else f"SQLite ({args.db})"
    httpd = create_server(host=args.host, port=args.port, db_path=args.db)
    print(f"ShelfWise Library Tracker running at http://{args.host}:{httpd.server_address[1]} [{backend}]", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down ShelfWise...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
