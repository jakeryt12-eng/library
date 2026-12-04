"""Database schema (SQLite or PostgreSQL via DATABASE_URL), auth helpers, and library circulation logic."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "library.db"


class _CompatConn:
    """Thin wrapper normalizing SQLite and PostgreSQL connections."""

    def __init__(self, raw: Any, is_postgres: bool) -> None:
        self.raw = raw
        self.is_postgres = is_postgres

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.is_postgres else sql

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        return self.raw.execute(self._sql(sql), params)

    def insert_id(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        if self.is_postgres:
            cur = self.raw.execute(self._sql(sql).rstrip() + " RETURNING id", params)
            row = cur.fetchone()
            return int(row["id"])
        cur = self.raw.execute(sql, params)
        return int(cur.lastrowid)

    def commit(self) -> None:
        self.raw.commit()

    def close(self) -> None:
        self.raw.close()

DEWEY_CLASSES = [
    ("FIC", "FIC - Fiction & Literature"),
    ("PIC", "PIC - Picture Books & Early Readers"),
    ("GN", "GN - Graphic Novels & Comics"),
    ("BIO", "BIO - Biography & Memoir"),
    ("000", "000 - Computer Science & General"),
    ("100", "100 - Philosophy & Psychology"),
    ("200", "200 - Religion & Mythology"),
    ("300", "300 - Social Sciences & Folktales"),
    ("400", "400 - Language & Dictionaries"),
    ("500", "500 - Science & Nature"),
    ("600", "600 - Technology & Engineering"),
    ("700", "700 - Arts, Music & Recreation"),
    ("800", "800 - Literature, Poetry & Drama"),
    ("900", "900 - History & Geography"),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    return date.today().isoformat()


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    ).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, f"{salt}${expected}")


def get_database_url(database_url: str | None = None) -> str:
    url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def get_connection(
    db_path: str | Path = DEFAULT_DB_PATH,
    database_url: str | None = None,
) -> _CompatConn:
    pg_url = get_database_url(database_url)
    if pg_url:
        if psycopg is None:
            raise RuntimeError("psycopg is required when DATABASE_URL is set. Install psycopg[binary].")
        raw = psycopg.connect(pg_url, row_factory=dict_row, connect_timeout=10)
        return _CompatConn(raw, is_postgres=True)

    raw = sqlite3.connect(str(db_path), check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON")
    return _CompatConn(raw, is_postgres=False)


def init_db(
    db_path: str | Path = DEFAULT_DB_PATH,
    database_url: str | None = None,
) -> None:
    conn = get_connection(db_path, database_url=database_url)
    pk = "SERIAL PRIMARY KEY" if conn.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS users (
            id {pk},
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            library_name TEXT NOT NULL DEFAULT 'Classroom Library',
            password_hash TEXT NOT NULL,
            default_loan_days INTEGER NOT NULL DEFAULT 14,
            created_at TEXT NOT NULL
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users(LOWER(username))",
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS books (
            id {pk},
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            author TEXT NOT NULL DEFAULT '',
            isbn TEXT NOT NULL DEFAULT '',
            publisher TEXT NOT NULL DEFAULT '',
            publish_year TEXT NOT NULL DEFAULT '',
            pages INTEGER,
            genre TEXT NOT NULL DEFAULT 'General',
            dewey_code TEXT NOT NULL DEFAULT '',
            dewey_category TEXT NOT NULL DEFAULT '',
            shelf_location TEXT NOT NULL DEFAULT '',
            cover_url TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            total_copies INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_books_user ON books(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_books_isbn ON books(user_id, isbn)",
        f"""
        CREATE TABLE IF NOT EXISTS patrons (
            id {pk},
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            card_number TEXT NOT NULL DEFAULT '',
            group_label TEXT NOT NULL DEFAULT '',
            contact TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_patrons_user ON patrons(user_id)",
        f"""
        CREATE TABLE IF NOT EXISTS loans (
            id {pk},
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            patron_id INTEGER NOT NULL REFERENCES patrons(id) ON DELETE CASCADE,
            copy_number INTEGER NOT NULL DEFAULT 1,
            checked_out_at TEXT NOT NULL,
            due_date TEXT NOT NULL,
            returned_at TEXT,
            renewed_count INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT ''
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_loans_user_active ON loans(user_id, returned_at)",
        "CREATE INDEX IF NOT EXISTS idx_loans_book ON loans(book_id, returned_at)",
        "CREATE INDEX IF NOT EXISTS idx_loans_patron ON loans(patron_id, returned_at)",
        f"""
        CREATE TABLE IF NOT EXISTS holds (
            id {pk},
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            patron_id INTEGER NOT NULL REFERENCES patrons(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'waiting',
            created_at TEXT NOT NULL,
            notified_at TEXT,
            fulfilled_at TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_holds_book_status ON holds(book_id, status)",
        f"""
        CREATE TABLE IF NOT EXISTS activity_log (
            id {pk},
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            summary TEXT NOT NULL,
            book_id INTEGER,
            patron_id INTEGER,
            created_at TEXT NOT NULL
        )
        """,
    ]
    try:
        for stmt in statements:
            conn.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def log_activity(
    conn: sqlite3.Connection,
    user_id: int,
    action: str,
    summary: str,
    book_id: int | None = None,
    patron_id: int | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO activity_log (user_id, action, summary, book_id, patron_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, action, summary, book_id, patron_id, utc_now_iso()),
    )


def create_user(
    conn: sqlite3.Connection,
    username: str,
    password: str,
    display_name: str,
    library_name: str = "Classroom Library",
    default_loan_days: int = 14,
) -> dict[str, Any]:
    username = username.strip()
    display_name = display_name.strip() or username
    library_name = library_name.strip() or "Classroom Library"
    if len(username) < 2:
        raise ValueError("Username must be at least 2 characters.")
    if len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")

    existing = conn.execute(
        "SELECT id FROM users WHERE LOWER(username) = LOWER(?)",
        (username,),
    ).fetchone()
    if existing:
        raise ValueError("An account with that username already exists.")

    now = utc_now_iso()
    pw_hash = hash_password(password)
    user_id = conn.insert_id(
        """
        INSERT INTO users (username, display_name, library_name, password_hash, default_loan_days, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (username, display_name, library_name, pw_hash, max(1, min(90, int(default_loan_days))), now),
    )
    conn.commit()
    return get_user_by_id(conn, user_id)  # type: ignore[return-value]


def authenticate_user(
    conn: Any, username: str, password: str
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM users WHERE LOWER(username) = LOWER(?)",
        (username.strip(),),
    ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        return None
    return user_row_to_dict(row)


def user_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "library_name": row["library_name"],
        "default_loan_days": row["default_loan_days"],
        "created_at": row["created_at"],
    }


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return user_row_to_dict(row) if row else None


def create_session(conn: sqlite3.Connection, user_id: int, days_valid: int = 30) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=days_valid)
    conn.execute(
        """
        INSERT INTO sessions (token, user_id, created_at, expires_at)
        VALUES (?, ?, ?, ?)
        """,
        (
            token,
            user_id,
            now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )
    conn.commit()
    return token


def get_user_for_session(conn: sqlite3.Connection, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    row = conn.execute(
        """
        SELECT u.*
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ? AND s.expires_at > ?
        """,
        (token, utc_now_iso()),
    ).fetchone()
    return user_row_to_dict(row) if row else None


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()


def update_user_settings(
    conn: sqlite3.Connection,
    user_id: int,
    display_name: str | None = None,
    library_name: str | None = None,
    default_loan_days: int | None = None,
) -> dict[str, Any]:
    user = get_user_by_id(conn, user_id)
    if not user:
        raise ValueError("Account not found.")
    new_display = (display_name if display_name is not None else user["display_name"]).strip() or user["display_name"]
    new_library = (library_name if library_name is not None else user["library_name"]).strip() or user["library_name"]
    new_days = (
        max(1, min(90, int(default_loan_days)))
        if default_loan_days is not None
        else user["default_loan_days"]
    )
    conn.execute(
        """
        UPDATE users
        SET display_name = ?, library_name = ?, default_loan_days = ?
        WHERE id = ?
        """,
        (new_display, new_library, new_days, user_id),
    )
    conn.commit()
    return get_user_by_id(conn, user_id)  # type: ignore[return-value]


def normalize_dewey_category(dewey_code: str, dewey_category: str = "") -> tuple[str, str]:
    code = (dewey_code or "").strip().upper()
    cat = (dewey_category or "").strip()
    if cat:
        return code, cat
    if not code:
        return "", ""
    for prefix, label in DEWEY_CLASSES:
        if code == prefix:
            return code, label
    if code[0].isdigit() and len(code) >= 3:
        hundreds = f"{code[0]}00"
        for prefix, label in DEWEY_CLASSES:
            if prefix == hundreds:
                return code, label
    return code, cat or code


def _compute_overdue_days(due_date_str: str, returned_at: str | None) -> int:
    if returned_at:
        return 0
    try:
        due = date.fromisoformat(due_date_str[:10])
    except ValueError:
        return 0
    diff = (date.today() - due).days
    return max(0, diff)


def list_books(
    conn: sqlite3.Connection,
    user_id: int,
    search: str = "",
    status: str = "all",
    dewey: str = "",
    genre: str = "",
    shelf: str = "",
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT b.*,
               (SELECT COUNT(*) FROM loans l WHERE l.book_id = b.id AND l.returned_at IS NULL) AS checked_out_copies,
               (SELECT COUNT(*) FROM holds h WHERE h.book_id = b.id AND h.status IN ('waiting', 'ready')) AS active_holds_count
        FROM books b
        WHERE b.user_id = ?
        ORDER BY LOWER(b.title) ASC, b.id DESC
        """,
        (user_id,),
    ).fetchall()

    # Fetch active loans indexed by book_id
    active_loans_rows = conn.execute(
        """
        SELECT l.*, p.name AS patron_name, p.card_number AS patron_card, p.group_label AS patron_group
        FROM loans l
        JOIN patrons p ON p.id = l.patron_id
        WHERE l.user_id = ? AND l.returned_at IS NULL
        ORDER BY l.due_date ASC
        """,
        (user_id,),
    ).fetchall()
    loans_by_book: dict[int, list[dict[str, Any]]] = {}
    for lr in active_loans_rows:
        od = _compute_overdue_days(lr["due_date"], lr["returned_at"])
        loans_by_book.setdefault(lr["book_id"], []).append(
            {
                "id": lr["id"],
                "book_id": lr["book_id"],
                "patron_id": lr["patron_id"],
                "patron_name": lr["patron_name"],
                "patron_card": lr["patron_card"],
                "patron_group": lr["patron_group"],
                "copy_number": lr["copy_number"],
                "checked_out_at": lr["checked_out_at"],
                "due_date": lr["due_date"],
                "renewed_count": lr["renewed_count"],
                "overdue_days": od,
                "is_overdue": od > 0,
            }
        )

    # Fetch active holds indexed by book_id
    holds_rows = conn.execute(
        """
        SELECT h.*, p.name AS patron_name, p.card_number AS patron_card
        FROM holds h
        JOIN patrons p ON p.id = h.patron_id
        WHERE h.user_id = ? AND h.status IN ('waiting', 'ready')
        ORDER BY CASE WHEN h.status = 'ready' THEN 0 ELSE 1 END, h.created_at ASC
        """,
        (user_id,),
    ).fetchall()
    holds_by_book: dict[int, list[dict[str, Any]]] = {}
    for hr in holds_rows:
        holds_by_book.setdefault(hr["book_id"], []).append(
            {
                "id": hr["id"],
                "book_id": hr["book_id"],
                "patron_id": hr["patron_id"],
                "patron_name": hr["patron_name"],
                "patron_card": hr["patron_card"],
                "status": hr["status"],
                "created_at": hr["created_at"],
                "notified_at": hr["notified_at"],
            }
        )

    q = search.strip().lower()
    dewey_f = dewey.strip().upper()
    genre_f = genre.strip().lower()
    shelf_f = shelf.strip().lower()

    results: list[dict[str, Any]] = []
    for row in rows:
        book_id = row["id"]
        total = max(1, int(row["total_copies"]))
        checked_out = int(row["checked_out_copies"])
        available = max(0, total - checked_out)
        active_loans = loans_by_book.get(book_id, [])
        active_holds = holds_by_book.get(book_id, [])
        has_overdue = any(l["is_overdue"] for l in active_loans)

        if available > 0 and any(h["status"] == "ready" for h in active_holds):
            book_status = "on_hold"
        elif available > 0:
            book_status = "available"
        elif has_overdue:
            book_status = "overdue"
        else:
            book_status = "checked_out"

        if status == "available" and available <= 0:
            continue
        if status == "checked_out" and checked_out <= 0:
            continue
        if status == "overdue" and not has_overdue:
            continue
        if status == "on_hold" and len(active_holds) == 0:
            continue

        if dewey_f:
            code = (row["dewey_code"] or "").upper()
            if dewey_f.endswith("00") and len(dewey_f) == 3 and dewey_f.isdigit():
                if not (code.startswith(dewey_f[0]) and code[:1].isdigit()):
                    continue
            elif not code.startswith(dewey_f):
                continue

        if genre_f and (row["genre"] or "").lower() != genre_f:
            continue
        if shelf_f and (row["shelf_location"] or "").lower() != shelf_f:
            continue

        if q:
            patron_names = " ".join(l["patron_name"] for l in active_loans).lower()
            haystack = " ".join(
                [
                    row["title"] or "",
                    row["author"] or "",
                    row["isbn"] or "",
                    row["genre"] or "",
                    row["dewey_code"] or "",
                    row["dewey_category"] or "",
                    row["shelf_location"] or "",
                    patron_names,
                ]
            ).lower()
            if q not in haystack:
                continue

        results.append(
            {
                "id": book_id,
                "title": row["title"],
                "author": row["author"],
                "isbn": row["isbn"],
                "publisher": row["publisher"],
                "publish_year": row["publish_year"],
                "pages": row["pages"],
                "genre": row["genre"],
                "dewey_code": row["dewey_code"],
                "dewey_category": row["dewey_category"],
                "shelf_location": row["shelf_location"],
                "cover_url": row["cover_url"],
                "description": row["description"],
                "total_copies": total,
                "checked_out_copies": checked_out,
                "available_copies": available,
                "active_holds_count": len(active_holds),
                "has_overdue": has_overdue,
                "status": book_status,
                "active_loans": active_loans,
                "active_holds": active_holds,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
    return results


def get_book(conn: sqlite3.Connection, user_id: int, book_id: int) -> dict[str, Any] | None:
    books = list_books(conn, user_id)
    for b in books:
        if b["id"] == book_id:
            # Also attach loan history for this book
            history_rows = conn.execute(
                """
                SELECT l.*, p.name AS patron_name, p.card_number AS patron_card
                FROM loans l
                JOIN patrons p ON p.id = l.patron_id
                WHERE l.user_id = ? AND l.book_id = ?
                ORDER BY l.checked_out_at DESC
                LIMIT 25
                """,
                (user_id, book_id),
            ).fetchall()
            b["loan_history"] = [
                {
                    "id": hr["id"],
                    "patron_id": hr["patron_id"],
                    "patron_name": hr["patron_name"],
                    "patron_card": hr["patron_card"],
                    "copy_number": hr["copy_number"],
                    "checked_out_at": hr["checked_out_at"],
                    "due_date": hr["due_date"],
                    "returned_at": hr["returned_at"],
                    "overdue_days": _compute_overdue_days(hr["due_date"], hr["returned_at"]),
                }
                for hr in history_rows
            ]
            return b
    return None


def create_book(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> dict[str, Any]:
    title = (data.get("title") or "").strip()
    if not title:
        raise ValueError("Book title is required.")
    total_copies = max(1, min(500, int(data.get("total_copies") or 1)))
    pages_raw = data.get("pages")
    pages = int(pages_raw) if pages_raw not in (None, "", 0) else None
    dewey_code, dewey_category = normalize_dewey_category(
        data.get("dewey_code", ""),
        data.get("dewey_category", ""),
    )
    now = utc_now_iso()
    book_id = conn.insert_id(
        """
        INSERT INTO books (
            user_id, title, author, isbn, publisher, publish_year, pages,
            genre, dewey_code, dewey_category, shelf_location, cover_url,
            description, total_copies, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            title,
            (data.get("author") or "").strip(),
            (data.get("isbn") or "").strip(),
            (data.get("publisher") or "").strip(),
            str(data.get("publish_year") or "").strip(),
            pages,
            (data.get("genre") or "General").strip() or "General",
            dewey_code,
            dewey_category,
            (data.get("shelf_location") or "").strip(),
            (data.get("cover_url") or "").strip(),
            (data.get("description") or "").strip(),
            total_copies,
            now,
            now,
        ),
    )
    log_activity(conn, user_id, "book_added", f"Added \"{title}\" ({total_copies} copy/copies)", book_id=book_id)
    conn.commit()
    return get_book(conn, user_id, book_id)  # type: ignore[return-value]


def update_book(
    conn: sqlite3.Connection, user_id: int, book_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM books WHERE id = ? AND user_id = ?",
        (book_id, user_id),
    ).fetchone()
    if not existing:
        raise ValueError("Book not found.")

    title = (data.get("title") if "title" in data else existing["title"]).strip()
    if not title:
        raise ValueError("Book title cannot be empty.")

    active_count = conn.execute(
        "SELECT COUNT(*) AS c FROM loans WHERE book_id = ? AND user_id = ? AND returned_at IS NULL",
        (book_id, user_id),
    ).fetchone()["c"]
    total_copies = max(1, min(500, int(data.get("total_copies", existing["total_copies"]))))
    if total_copies < active_count:
        raise ValueError(
            f"Cannot reduce total copies to {total_copies}: {active_count} copy/copies are currently checked out."
        )

    pages_raw = data.get("pages", existing["pages"])
    pages = int(pages_raw) if pages_raw not in (None, "", 0) else None
    dewey_code, dewey_category = normalize_dewey_category(
        data.get("dewey_code", existing["dewey_code"]),
        data.get("dewey_category", existing["dewey_category"]) if "dewey_code" not in data or "dewey_category" in data else "",
    )

    conn.execute(
        """
        UPDATE books
        SET title = ?, author = ?, isbn = ?, publisher = ?, publish_year = ?,
            pages = ?, genre = ?, dewey_code = ?, dewey_category = ?,
            shelf_location = ?, cover_url = ?, description = ?,
            total_copies = ?, updated_at = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            title,
            (data.get("author", existing["author"]) or "").strip(),
            (data.get("isbn", existing["isbn"]) or "").strip(),
            (data.get("publisher", existing["publisher"]) or "").strip(),
            str(data.get("publish_year", existing["publish_year"]) or "").strip(),
            pages,
            (data.get("genre", existing["genre"]) or "General").strip() or "General",
            dewey_code,
            dewey_category,
            (data.get("shelf_location", existing["shelf_location"]) or "").strip(),
            (data.get("cover_url", existing["cover_url"]) or "").strip(),
            (data.get("description", existing["description"]) or "").strip(),
            total_copies,
            utc_now_iso(),
            book_id,
            user_id,
        ),
    )
    conn.commit()
    return get_book(conn, user_id, book_id)  # type: ignore[return-value]


def delete_book(conn: sqlite3.Connection, user_id: int, book_id: int) -> None:
    existing = conn.execute(
        "SELECT title FROM books WHERE id = ? AND user_id = ?",
        (book_id, user_id),
    ).fetchone()
    if not existing:
        raise ValueError("Book not found.")
    active_count = conn.execute(
        "SELECT COUNT(*) AS c FROM loans WHERE book_id = ? AND user_id = ? AND returned_at IS NULL",
        (book_id, user_id),
    ).fetchone()["c"]
    if active_count > 0:
        raise ValueError("Check in all borrowed copies before removing this book.")
    conn.execute("DELETE FROM books WHERE id = ? AND user_id = ?", (book_id, user_id))
    conn.commit()


def _next_card_number(conn: sqlite3.Connection, user_id: int) -> str:
    count = conn.execute("SELECT COUNT(*) AS c FROM patrons WHERE user_id = ?", (user_id,)).fetchone()["c"]
    candidate = count + 1
    while True:
        code = f"LIB-{candidate:04d}"
        exists = conn.execute(
            "SELECT id FROM patrons WHERE user_id = ? AND card_number = ?",
            (user_id, code),
        ).fetchone()
        if not exists:
            return code
        candidate += 1


def list_patrons(conn: sqlite3.Connection, user_id: int, search: str = "") -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT p.*,
               (SELECT COUNT(*) FROM loans l WHERE l.patron_id = p.id AND l.returned_at IS NULL) AS active_loans_count,
               (SELECT COUNT(*) FROM loans l WHERE l.patron_id = p.id) AS total_loans_count,
               (SELECT COUNT(*) FROM holds h WHERE h.patron_id = p.id AND h.status IN ('waiting', 'ready')) AS active_holds_count
        FROM patrons p
        WHERE p.user_id = ?
        ORDER BY LOWER(p.name) ASC
        """,
        (user_id,),
    ).fetchall()

    active_rows = conn.execute(
        """
        SELECT l.*, b.title AS book_title, b.author AS book_author
        FROM loans l
        JOIN books b ON b.id = l.book_id
        WHERE l.user_id = ? AND l.returned_at IS NULL
        ORDER BY l.due_date ASC
        """,
        (user_id,),
    ).fetchall()
    active_by_patron: dict[int, list[dict[str, Any]]] = {}
    for lr in active_rows:
        od = _compute_overdue_days(lr["due_date"], lr["returned_at"])
        active_by_patron.setdefault(lr["patron_id"], []).append(
            {
                "id": lr["id"],
                "book_id": lr["book_id"],
                "book_title": lr["book_title"],
                "book_author": lr["book_author"],
                "copy_number": lr["copy_number"],
                "checked_out_at": lr["checked_out_at"],
                "due_date": lr["due_date"],
                "overdue_days": od,
                "is_overdue": od > 0,
            }
        )

    q = search.strip().lower()
    results = []
    for row in rows:
        pid = row["id"]
        active_loans = active_by_patron.get(pid, [])
        overdue_count = sum(1 for l in active_loans if l["is_overdue"])
        if q:
            haystack = " ".join(
                [
                    row["name"] or "",
                    row["card_number"] or "",
                    row["group_label"] or "",
                    row["contact"] or "",
                ]
            ).lower()
            if q not in haystack:
                continue
        results.append(
            {
                "id": pid,
                "name": row["name"],
                "card_number": row["card_number"],
                "group_label": row["group_label"],
                "contact": row["contact"],
                "notes": row["notes"],
                "active_loans_count": int(row["active_loans_count"]),
                "overdue_count": overdue_count,
                "total_loans_count": int(row["total_loans_count"]),
                "active_holds_count": int(row["active_holds_count"]),
                "active_loans": active_loans,
                "created_at": row["created_at"],
            }
        )
    return results


def get_patron(conn: sqlite3.Connection, user_id: int, patron_id: int) -> dict[str, Any] | None:
    for p in list_patrons(conn, user_id):
        if p["id"] == patron_id:
            history = conn.execute(
                """
                SELECT l.*, b.title AS book_title, b.author AS book_author
                FROM loans l
                JOIN books b ON b.id = l.book_id
                WHERE l.user_id = ? AND l.patron_id = ?
                ORDER BY l.checked_out_at DESC
                LIMIT 50
                """,
                (user_id, patron_id),
            ).fetchall()
            p["loan_history"] = [
                {
                    "id": hr["id"],
                    "book_id": hr["book_id"],
                    "book_title": hr["book_title"],
                    "book_author": hr["book_author"],
                    "copy_number": hr["copy_number"],
                    "checked_out_at": hr["checked_out_at"],
                    "due_date": hr["due_date"],
                    "returned_at": hr["returned_at"],
                    "renewed_count": hr["renewed_count"],
                    "overdue_days": _compute_overdue_days(hr["due_date"], hr["returned_at"]),
                }
                for hr in history
            ]
            holds = conn.execute(
                """
                SELECT h.*, b.title AS book_title, b.author AS book_author
                FROM holds h
                JOIN books b ON b.id = h.book_id
                WHERE h.user_id = ? AND h.patron_id = ?
                ORDER BY h.created_at DESC
                LIMIT 25
                """,
                (user_id, patron_id),
            ).fetchall()
            p["holds"] = [dict(h) for h in holds]
            return p
    return None


def create_patron(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> dict[str, Any]:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("Patron name is required.")
    card_number = (data.get("card_number") or "").strip() or _next_card_number(conn, user_id)
    now = utc_now_iso()
    pid = conn.insert_id(
        """
        INSERT INTO patrons (user_id, name, card_number, group_label, contact, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            name,
            card_number,
            (data.get("group_label") or "").strip(),
            (data.get("contact") or "").strip(),
            (data.get("notes") or "").strip(),
            now,
        ),
    )
    log_activity(conn, user_id, "patron_added", f"Registered borrower {name} ({card_number})", patron_id=pid)
    conn.commit()
    return get_patron(conn, user_id, pid)  # type: ignore[return-value]


def update_patron(
    conn: sqlite3.Connection, user_id: int, patron_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM patrons WHERE id = ? AND user_id = ?",
        (patron_id, user_id),
    ).fetchone()
    if not existing:
        raise ValueError("Patron not found.")
    name = (data.get("name", existing["name"]) or "").strip()
    if not name:
        raise ValueError("Patron name cannot be empty.")
    conn.execute(
        """
        UPDATE patrons
        SET name = ?, card_number = ?, group_label = ?, contact = ?, notes = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            name,
            (data.get("card_number", existing["card_number"]) or "").strip() or existing["card_number"],
            (data.get("group_label", existing["group_label"]) or "").strip(),
            (data.get("contact", existing["contact"]) or "").strip(),
            (data.get("notes", existing["notes"]) or "").strip(),
            patron_id,
            user_id,
        ),
    )
    conn.commit()
    return get_patron(conn, user_id, patron_id)  # type: ignore[return-value]


def delete_patron(conn: sqlite3.Connection, user_id: int, patron_id: int) -> None:
    existing = conn.execute(
        "SELECT id FROM patrons WHERE id = ? AND user_id = ?",
        (patron_id, user_id),
    ).fetchone()
    if not existing:
        raise ValueError("Patron not found.")
    active = conn.execute(
        "SELECT COUNT(*) AS c FROM loans WHERE patron_id = ? AND user_id = ? AND returned_at IS NULL",
        (patron_id, user_id),
    ).fetchone()["c"]
    if active > 0:
        raise ValueError("Return all active books for this borrower before removing them.")
    conn.execute("DELETE FROM patrons WHERE id = ? AND user_id = ?", (patron_id, user_id))
    conn.commit()


def _resolve_or_create_patron(
    conn: sqlite3.Connection,
    user_id: int,
    patron_id: int | None,
    patron_name: str | None,
    group_label: str = "",
) -> sqlite3.Row:
    if patron_id:
        row = conn.execute(
            "SELECT * FROM patrons WHERE id = ? AND user_id = ?",
            (int(patron_id), user_id),
        ).fetchone()
        if not row:
            raise ValueError("Selected patron was not found.")
        return row
    clean_name = (patron_name or "").strip()
    if not clean_name:
        raise ValueError("Please select a patron or enter a borrower name.")
    existing = conn.execute(
        "SELECT * FROM patrons WHERE user_id = ? AND LOWER(name) = LOWER(?)",
        (user_id, clean_name),
    ).fetchone()
    if existing:
        return existing
    created = create_patron(
        conn,
        user_id,
        {"name": clean_name, "group_label": group_label},
    )
    return conn.execute("SELECT * FROM patrons WHERE id = ?", (created["id"],)).fetchone()


def checkout_book(
    conn: sqlite3.Connection,
    user_id: int,
    book_id: int,
    patron_id: int | None = None,
    patron_name: str | None = None,
    group_label: str = "",
    due_date: str | None = None,
    loan_days: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    book = conn.execute(
        "SELECT * FROM books WHERE id = ? AND user_id = ?",
        (int(book_id), user_id),
    ).fetchone()
    if not book:
        raise ValueError("Book not found.")

    active_rows = conn.execute(
        "SELECT copy_number FROM loans WHERE book_id = ? AND user_id = ? AND returned_at IS NULL",
        (book["id"], user_id),
    ).fetchall()
    used_copies = {r["copy_number"] for r in active_rows}
    total_copies = max(1, int(book["total_copies"]))
    if len(used_copies) >= total_copies:
        raise ValueError("All copies of this book are currently checked out. Place a hold instead.")

    copy_number = 1
    for candidate in range(1, total_copies + 1):
        if candidate not in used_copies:
            copy_number = candidate
            break

    patron = _resolve_or_create_patron(conn, user_id, patron_id, patron_name, group_label)

    if due_date:
        # Validate ISO date format
        date.fromisoformat(due_date[:10])
        resolved_due = due_date[:10]
    else:
        user_row = conn.execute("SELECT default_loan_days FROM users WHERE id = ?", (user_id,)).fetchone()
        days = int(loan_days) if loan_days else (user_row["default_loan_days"] if user_row else 14)
        days = max(1, min(365, days))
        resolved_due = (date.today() + timedelta(days=days)).isoformat()

    now = utc_now_iso()
    loan_id = conn.insert_id(
        """
        INSERT INTO loans (user_id, book_id, patron_id, copy_number, checked_out_at, due_date, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, book["id"], patron["id"], copy_number, now, resolved_due, notes.strip()),
    )

    # Auto-fulfill any active hold for this patron + book
    conn.execute(
        """
        UPDATE holds
        SET status = 'fulfilled', fulfilled_at = ?
        WHERE user_id = ? AND book_id = ? AND patron_id = ? AND status IN ('waiting', 'ready')
        """,
        (now, user_id, book["id"], patron["id"]),
    )

    log_activity(
        conn,
        user_id,
        "checkout",
        f"Checked out \"{book['title']}\" (Copy #{copy_number}) to {patron['name']} (due {resolved_due})",
        book_id=book["id"],
        patron_id=patron["id"],
    )
    conn.commit()
    return get_loan_by_id(conn, user_id, loan_id)  # type: ignore[return-value]


def get_loan_by_id(conn: sqlite3.Connection, user_id: int, loan_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT l.*, b.title AS book_title, b.author AS book_author, b.isbn AS book_isbn,
               b.shelf_location AS shelf_location,
               p.name AS patron_name, p.card_number AS patron_card, p.group_label AS patron_group
        FROM loans l
        JOIN books b ON b.id = l.book_id
        JOIN patrons p ON p.id = l.patron_id
        WHERE l.id = ? AND l.user_id = ?
        """,
        (loan_id, user_id),
    ).fetchone()
    if not row:
        return None
    od = _compute_overdue_days(row["due_date"], row["returned_at"])
    return {
        "id": row["id"],
        "book_id": row["book_id"],
        "book_title": row["book_title"],
        "book_author": row["book_author"],
        "book_isbn": row["book_isbn"],
        "shelf_location": row["shelf_location"],
        "patron_id": row["patron_id"],
        "patron_name": row["patron_name"],
        "patron_card": row["patron_card"],
        "patron_group": row["patron_group"],
        "copy_number": row["copy_number"],
        "checked_out_at": row["checked_out_at"],
        "due_date": row["due_date"],
        "returned_at": row["returned_at"],
        "renewed_count": row["renewed_count"],
        "notes": row["notes"],
        "overdue_days": od,
        "is_overdue": od > 0,
    }


def list_loans(
    conn: sqlite3.Connection, user_id: int, scope: str = "active"
) -> list[dict[str, Any]]:
    where_clause = ""
    if scope == "active":
        where_clause = "AND l.returned_at IS NULL"
    elif scope == "returned":
        where_clause = "AND l.returned_at IS NOT NULL"
    rows = conn.execute(
        f"""
        SELECT l.*, b.title AS book_title, b.author AS book_author, b.isbn AS book_isbn,
               b.shelf_location AS shelf_location,
               p.name AS patron_name, p.card_number AS patron_card, p.group_label AS patron_group
        FROM loans l
        JOIN books b ON b.id = l.book_id
        JOIN patrons p ON p.id = l.patron_id
        WHERE l.user_id = ? {where_clause}
        ORDER BY CASE WHEN l.returned_at IS NULL THEN 0 ELSE 1 END, l.due_date ASC, l.checked_out_at DESC
        LIMIT 250
        """,
        (user_id,),
    ).fetchall()
    loans = []
    for row in rows:
        od = _compute_overdue_days(row["due_date"], row["returned_at"])
        if scope == "overdue" and (row["returned_at"] is not None or od <= 0):
            continue
        loans.append(
            {
                "id": row["id"],
                "book_id": row["book_id"],
                "book_title": row["book_title"],
                "book_author": row["book_author"],
                "book_isbn": row["book_isbn"],
                "shelf_location": row["shelf_location"],
                "patron_id": row["patron_id"],
                "patron_name": row["patron_name"],
                "patron_card": row["patron_card"],
                "patron_group": row["patron_group"],
                "copy_number": row["copy_number"],
                "checked_out_at": row["checked_out_at"],
                "due_date": row["due_date"],
                "returned_at": row["returned_at"],
                "renewed_count": row["renewed_count"],
                "notes": row["notes"],
                "overdue_days": od,
                "is_overdue": od > 0,
            }
        )
    return loans


def checkin_loan(conn: sqlite3.Connection, user_id: int, loan_id: int) -> dict[str, Any]:
    loan = conn.execute(
        """
        SELECT l.*, b.title AS book_title, p.name AS patron_name
        FROM loans l
        JOIN books b ON b.id = l.book_id
        JOIN patrons p ON p.id = l.patron_id
        WHERE l.id = ? AND l.user_id = ?
        """,
        (loan_id, user_id),
    ).fetchone()
    if not loan:
        raise ValueError("Loan record not found.")
    if loan["returned_at"] is not None:
        raise ValueError("This book has already been checked in.")

    now = utc_now_iso()
    conn.execute(
        "UPDATE loans SET returned_at = ? WHERE id = ? AND user_id = ?",
        (now, loan_id, user_id),
    )

    # Promote oldest waiting hold to ready
    next_hold_row = conn.execute(
        """
        SELECT h.*, p.name AS patron_name, p.card_number AS patron_card
        FROM holds h
        JOIN patrons p ON p.id = h.patron_id
        WHERE h.user_id = ? AND h.book_id = ? AND h.status = 'waiting'
        ORDER BY h.created_at ASC
        LIMIT 1
        """,
        (user_id, loan["book_id"]),
    ).fetchone()
    next_hold = None
    if next_hold_row:
        conn.execute(
            "UPDATE holds SET status = 'ready', notified_at = ? WHERE id = ?",
            (now, next_hold_row["id"]),
        )
        next_hold = {
            "id": next_hold_row["id"],
            "book_id": loan["book_id"],
            "book_title": loan["book_title"],
            "patron_id": next_hold_row["patron_id"],
            "patron_name": next_hold_row["patron_name"],
            "patron_card": next_hold_row["patron_card"],
        }

    log_activity(
        conn,
        user_id,
        "checkin",
        f"Checked in \"{loan['book_title']}\" from {loan['patron_name']}",
        book_id=loan["book_id"],
        patron_id=loan["patron_id"],
    )
    conn.commit()
    return {
        "loan": get_loan_by_id(conn, user_id, loan_id),
        "next_hold": next_hold,
    }


def renew_loan(
    conn: sqlite3.Connection, user_id: int, loan_id: int, extra_days: int = 14
) -> dict[str, Any]:
    loan = conn.execute(
        """
        SELECT l.*, b.title AS book_title, p.name AS patron_name
        FROM loans l
        JOIN books b ON b.id = l.book_id
        JOIN patrons p ON p.id = l.patron_id
        WHERE l.id = ? AND l.user_id = ?
        """,
        (loan_id, user_id),
    ).fetchone()
    if not loan:
        raise ValueError("Loan not found.")
    if loan["returned_at"] is not None:
        raise ValueError("Cannot renew a book that has already been returned.")

    base_date = max(date.today(), date.fromisoformat(loan["due_date"][:10]))
    new_due = (base_date + timedelta(days=max(1, min(90, int(extra_days))))).isoformat()
    conn.execute(
        """
        UPDATE loans
        SET due_date = ?, renewed_count = renewed_count + 1
        WHERE id = ? AND user_id = ?
        """,
        (new_due, loan_id, user_id),
    )
    log_activity(
        conn,
        user_id,
        "renew",
        f"Renewed \"{loan['book_title']}\" for {loan['patron_name']} (new due {new_due})",
        book_id=loan["book_id"],
        patron_id=loan["patron_id"],
    )
    conn.commit()
    return get_loan_by_id(conn, user_id, loan_id)  # type: ignore[return-value]


def place_hold(
    conn: sqlite3.Connection,
    user_id: int,
    book_id: int,
    patron_id: int | None = None,
    patron_name: str | None = None,
    group_label: str = "",
) -> dict[str, Any]:
    book = conn.execute(
        "SELECT * FROM books WHERE id = ? AND user_id = ?",
        (int(book_id), user_id),
    ).fetchone()
    if not book:
        raise ValueError("Book not found.")
    patron = _resolve_or_create_patron(conn, user_id, patron_id, patron_name, group_label)

    existing_hold = conn.execute(
        """
        SELECT id FROM holds
        WHERE user_id = ? AND book_id = ? AND patron_id = ? AND status IN ('waiting', 'ready')
        """,
        (user_id, book["id"], patron["id"]),
    ).fetchone()
    if existing_hold:
        raise ValueError(f"{patron['name']} already has an active hold on this book.")

    existing_loan = conn.execute(
        """
        SELECT id FROM loans
        WHERE user_id = ? AND book_id = ? AND patron_id = ? AND returned_at IS NULL
        """,
        (user_id, book["id"], patron["id"]),
    ).fetchone()
    if existing_loan:
        raise ValueError(f"{patron['name']} already has a copy of this book checked out.")

    now = utc_now_iso()
    hold_id = conn.insert_id(
        """
        INSERT INTO holds (user_id, book_id, patron_id, status, created_at)
        VALUES (?, ?, ?, 'waiting', ?)
        """,
        (user_id, book["id"], patron["id"], now),
    )
    log_activity(
        conn,
        user_id,
        "hold_placed",
        f"Placed hold for {patron['name']} on \"{book['title']}\"",
        book_id=book["id"],
        patron_id=patron["id"],
    )
    conn.commit()
    return [h for h in list_holds(conn, user_id, status="active") if h["id"] == hold_id][0]


def list_holds(
    conn: sqlite3.Connection, user_id: int, status: str = "active"
) -> list[dict[str, Any]]:
    where = "AND h.status IN ('waiting', 'ready')" if status == "active" else ""
    rows = conn.execute(
        f"""
        SELECT h.*, b.title AS book_title, b.author AS book_author, b.total_copies,
               (SELECT COUNT(*) FROM loans l WHERE l.book_id = b.id AND l.returned_at IS NULL) AS checked_out_copies,
               p.name AS patron_name, p.card_number AS patron_card, p.group_label AS patron_group
        FROM holds h
        JOIN books b ON b.id = h.book_id
        JOIN patrons p ON p.id = h.patron_id
        WHERE h.user_id = ? {where}
        ORDER BY CASE WHEN h.status = 'ready' THEN 0 ELSE 1 END, h.created_at ASC
        """,
        (user_id,),
    ).fetchall()

    # Compute queue position per book
    pos_counters: dict[int, int] = {}
    results = []
    for r in rows:
        pos = None
        if r["status"] in ("waiting", "ready"):
            pos_counters[r["book_id"]] = pos_counters.get(r["book_id"], 0) + 1
            pos = pos_counters[r["book_id"]]
        available = max(0, int(r["total_copies"]) - int(r["checked_out_copies"]))
        results.append(
            {
                "id": r["id"],
                "book_id": r["book_id"],
                "book_title": r["book_title"],
                "book_author": r["book_author"],
                "available_copies": available,
                "patron_id": r["patron_id"],
                "patron_name": r["patron_name"],
                "patron_card": r["patron_card"],
                "patron_group": r["patron_group"],
                "status": r["status"],
                "queue_position": pos,
                "created_at": r["created_at"],
                "notified_at": r["notified_at"],
                "fulfilled_at": r["fulfilled_at"],
            }
        )
    return results


def fulfill_hold(
    conn: sqlite3.Connection, user_id: int, hold_id: int, loan_days: int | None = None
) -> dict[str, Any]:
    hold = conn.execute(
        "SELECT * FROM holds WHERE id = ? AND user_id = ?",
        (hold_id, user_id),
    ).fetchone()
    if not hold:
        raise ValueError("Hold not found.")
    if hold["status"] not in ("waiting", "ready"):
        raise ValueError("Hold is no longer active.")
    return checkout_book(
        conn,
        user_id,
        book_id=hold["book_id"],
        patron_id=hold["patron_id"],
        loan_days=loan_days,
    )


def cancel_hold(conn: sqlite3.Connection, user_id: int, hold_id: int) -> None:
    hold = conn.execute(
        """
        SELECT h.*, b.title AS book_title, p.name AS patron_name
        FROM holds h
        JOIN books b ON b.id = h.book_id
        JOIN patrons p ON p.id = h.patron_id
        WHERE h.id = ? AND h.user_id = ?
        """,
        (hold_id, user_id),
    ).fetchone()
    if not hold:
        raise ValueError("Hold not found.")
    conn.execute("UPDATE holds SET status = 'cancelled' WHERE id = ?", (hold_id,))
    log_activity(
        conn,
        user_id,
        "hold_cancelled",
        f"Cancelled hold for {hold['patron_name']} on \"{hold['book_title']}\"",
        book_id=hold["book_id"],
        patron_id=hold["patron_id"],
    )
    conn.commit()


def get_dashboard_summary(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    totals = conn.execute(
        """
        SELECT COUNT(*) AS total_titles,
               COALESCE(SUM(total_copies), 0) AS total_copies
        FROM books
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()
    active_loans = list_loans(conn, user_id, scope="active")
    overdue_loans = [l for l in active_loans if l["is_overdue"]]
    active_holds = list_holds(conn, user_id, status="active")
    patrons_count = conn.execute(
        "SELECT COUNT(*) AS c FROM patrons WHERE user_id = ?",
        (user_id,),
    ).fetchone()["c"]
    recent_activity = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM activity_log
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (user_id,),
        ).fetchall()
    ]
    return {
        "total_titles": int(totals["total_titles"]),
        "total_copies": int(totals["total_copies"]),
        "available_copies": max(0, int(totals["total_copies"]) - len(active_loans)),
        "checked_out_count": len(active_loans),
        "overdue_count": len(overdue_loans),
        "active_holds_count": len(active_holds),
        "patrons_count": int(patrons_count),
        "recent_activity": recent_activity,
    }


def seed_sample_library(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    existing_count = conn.execute(
        "SELECT COUNT(*) AS c FROM books WHERE user_id = ?",
        (user_id,),
    ).fetchone()["c"]
    if existing_count > 0:
        raise ValueError("Sample library can only be loaded into an empty catalog.")

    sample_books = [
        {
            "title": "The Wild Robot",
            "author": "Peter Brown",
            "isbn": "9780316381994",
            "publisher": "Little, Brown Books for Young Readers",
            "publish_year": "2016",
            "pages": 288,
            "genre": "Adventure Fiction",
            "dewey_code": "FIC",
            "shelf_location": "Shelf A-1",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780316381994-M.jpg",
            "total_copies": 2,
            "description": "When robot Roz opens her eyes for the first time, she discovers that she is alone on a remote, wild island.",
        },
        {
            "title": "Charlotte's Web",
            "author": "E. B. White",
            "isbn": "9780064400558",
            "publisher": "HarperCollins",
            "publish_year": "1952",
            "pages": 192,
            "genre": "Classic Fiction",
            "dewey_code": "FIC",
            "shelf_location": "Shelf A-2",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780064400558-M.jpg",
            "total_copies": 2,
            "description": "A spider named Charlotte saves Wilbur the pig with messages woven into her web.",
        },
        {
            "title": "The Phantom Tollbooth",
            "author": "Norton Juster",
            "isbn": "9780394820378",
            "publisher": "Random House",
            "publish_year": "1961",
            "pages": 256,
            "genre": "Fantasy",
            "dewey_code": "FIC",
            "shelf_location": "Shelf A-2",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780394820378-M.jpg",
            "total_copies": 1,
            "description": "Milo drives through a mysterious tollbooth into the Kingdom of Wisdom.",
        },
        {
            "title": "Cosmos",
            "author": "Carl Sagan",
            "isbn": "9780345539434",
            "publisher": "Ballantine Books",
            "publish_year": "1980",
            "pages": 432,
            "genre": "Science",
            "dewey_code": "520",
            "shelf_location": "Science Bay 1",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780345539434-M.jpg",
            "total_copies": 1,
            "description": "A journey across space, time, and the history of scientific discovery.",
        },
        {
            "title": "Hidden Figures (Young Readers' Edition)",
            "author": "Margot Lee Shetterly",
            "isbn": "9780062662378",
            "publisher": "HarperCollins",
            "publish_year": "2016",
            "pages": 240,
            "genre": "History & STEM",
            "dewey_code": "510",
            "shelf_location": "STEM Bin 2",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780062662378-M.jpg",
            "total_copies": 1,
            "description": "The untold story of the Black women mathematicians who helped launch NASA's astronauts into space.",
        },
        {
            "title": "New Kid",
            "author": "Jerry Craft",
            "isbn": "9780062691194",
            "publisher": "Quill Tree Books",
            "publish_year": "2019",
            "pages": 256,
            "genre": "Graphic Novel",
            "dewey_code": "GN",
            "shelf_location": "Graphic Novel Rack",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780062691194-M.jpg",
            "total_copies": 2,
            "description": "Jordan Banks navigates a new school where he is one of the few kids of color in his grade.",
        },
        {
            "title": "Where the Sidewalk Ends",
            "author": "Shel Silverstein",
            "isbn": "9780060256678",
            "publisher": "HarperCollins",
            "publish_year": "1974",
            "pages": 176,
            "genre": "Poetry",
            "dewey_code": "811",
            "shelf_location": "Poetry Corner",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780060256678-M.jpg",
            "total_copies": 1,
            "description": "Classic humorous poems and illustrations for readers of all ages.",
        },
        {
            "title": "A Short History of Nearly Everything",
            "author": "Bill Bryson",
            "isbn": "9780767908184",
            "publisher": "Broadway Books",
            "publish_year": "2003",
            "pages": 544,
            "genre": "History & Science",
            "dewey_code": "500",
            "shelf_location": "Science Bay 2",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9780767908184-M.jpg",
            "total_copies": 1,
            "description": "An accessible tour of geology, physics, chemistry, and human history.",
        },
        {
            "title": "Ada Twist, Scientist",
            "author": "Andrea Beaty",
            "isbn": "9781419721373",
            "publisher": "Abrams Books",
            "publish_year": "2016",
            "pages": 32,
            "genre": "Picture Book",
            "dewey_code": "PIC",
            "shelf_location": "Red Reading Bin",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9781419721373-M.jpg",
            "total_copies": 2,
            "description": "Ada Marie uses curiosity and experiments to solve mysteries around her home.",
        },
        {
            "title": "The Coding Book for Kids",
            "author": "Carol Vorderman",
            "isbn": "9781465419569",
            "publisher": "DK Publishing",
            "publish_year": "2014",
            "pages": 224,
            "genre": "Technology",
            "dewey_code": "005",
            "shelf_location": "STEM Bin 1",
            "cover_url": "https://covers.openlibrary.org/b/isbn/9781465419569-M.jpg",
            "total_copies": 1,
            "description": "Visual step-by-step introduction to Scratch and Python programming.",
        },
    ]

    created_books = [create_book(conn, user_id, b) for b in sample_books]
    sample_patrons = [
        {"name": "Maya Lin", "group_label": "Grade 5 - Room 204", "contact": "lin.family@example.com"},
        {"name": "Leo Hernandez", "group_label": "Grade 5 - Room 204", "contact": ""},
        {"name": "Sofia Patel", "group_label": "Grade 4 - Room 108", "contact": "patel.home@example.com"},
        {"name": "Marcus Cole", "group_label": "Book Club", "contact": ""},
        {"name": "Elena Brooks", "group_label": "Community Member", "contact": "ebrooks@example.com"},
    ]
    created_patrons = [create_patron(conn, user_id, p) for p in sample_patrons]

    # 1 active normal loan, 1 overdue loan, 1 loan with waitlist hold, 1 returned loan
    checkout_book(
        conn,
        user_id,
        book_id=created_books[0]["id"],
        patron_id=created_patrons[0]["id"],
        due_date=(date.today() + timedelta(days=9)).isoformat(),
    )
    # Overdue loan on The Phantom Tollbooth (single copy)
    checkout_book(
        conn,
        user_id,
        book_id=created_books[2]["id"],
        patron_id=created_patrons[1]["id"],
        due_date=(date.today() - timedelta(days=4)).isoformat(),
    )
    # Place a hold on The Phantom Tollbooth
    place_hold(
        conn,
        user_id,
        book_id=created_books[2]["id"],
        patron_id=created_patrons[2]["id"],
    )
    # Active loan on New Kid
    checkout_book(
        conn,
        user_id,
        book_id=created_books[5]["id"],
        patron_id=created_patrons[3]["id"],
        due_date=(date.today() + timedelta(days=5)).isoformat(),
    )
    # Returned history loan
    past_loan = checkout_book(
        conn,
        user_id,
        book_id=created_books[1]["id"],
        patron_id=created_patrons[4]["id"],
        due_date=(date.today() + timedelta(days=10)).isoformat(),
    )
    checkin_loan(conn, user_id, past_loan["id"])
    return get_dashboard_summary(conn, user_id)
