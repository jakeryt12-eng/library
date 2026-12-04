"""ISBN lookup helper using the public Open Library Books API."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from typing import Any

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None


def clean_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", raw or "").upper()


def is_valid_isbn_format(isbn: str) -> bool:
    return bool(re.fullmatch(r"(?:\d{9}[\dX]|\d{13})", isbn))


def _ssl_context() -> ssl.SSLContext:
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


def lookup_isbn(raw_isbn: str, timeout: float = 6.0) -> dict[str, Any]:
    isbn = clean_isbn(raw_isbn)
    if not is_valid_isbn_format(isbn):
        return {
            "found": False,
            "isbn": isbn,
            "error": "Enter a valid 10-digit or 13-digit ISBN.",
        }

    url = f"https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ShelfWiseLibraryTracker/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {
            "found": False,
            "isbn": isbn,
            "offline": True,
            "error": f"Could not reach Open Library ({exc}). You can still fill in the details manually.",
        }

    entry = payload.get(f"ISBN:{isbn}")
    if not entry:
        return {
            "found": False,
            "isbn": isbn,
            "error": "No matching book found for that ISBN on Open Library.",
        }

    authors = [a.get("name", "").strip() for a in entry.get("authors", []) if a.get("name")]
    publishers = [p.get("name", "").strip() for p in entry.get("publishers", []) if p.get("name")]
    subjects = [s.get("name", "").strip() for s in entry.get("subjects", []) if s.get("name")]
    dewey_list = (entry.get("classifications") or {}).get("dewey_decimal_class") or []
    cover = entry.get("cover") or {}
    cover_url = cover.get("medium") or cover.get("large") or cover.get("small") or ""

    publish_date = str(entry.get("publish_date") or "").strip()
    year_match = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", publish_date)
    publish_year = year_match.group(1) if year_match else publish_date

    notes = entry.get("notes")
    description = notes.get("value", "") if isinstance(notes, dict) else (notes or "")

    return {
        "found": True,
        "isbn": isbn,
        "title": (entry.get("title") or "").strip(),
        "author": ", ".join(authors),
        "publisher": publishers[0] if publishers else "",
        "publish_year": publish_year,
        "pages": entry.get("number_of_pages"),
        "genre": subjects[0] if subjects else "General",
        "dewey_code": str(dewey_list[0]).strip() if dewey_list else "",
        "cover_url": cover_url,
        "description": str(description).strip(),
    }
