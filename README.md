# ShelfWise — Classroom & Community Library Tracker

A full-stack web application for tracking books, borrowers, check-ins/check-outs, due dates, overdue items, holds/waitlists, and Dewey Decimal / shelf organization. All data is saved per library account in a local SQLite database (`library.db`).

## Quick Start

```bash
python3 server.py
```

Then open `http://127.0.0.1:8765` in your web browser.

### Optional Flags

- `--port 8080` (or `PORT=8080`): change the server port
- `--host 0.0.0.0`: allow access from other devices on your local network
- `--db /path/to/library.db`: specify a custom SQLite database file

## Features

- **Persistent Library Accounts**: Sign up and sign in to keep your catalog, borrowers, active loans, holds, and history saved in SQLite (`users`, `sessions`, `books`, `patrons`, `loans`, `holds`, `activity_log`).
- **ISBN Lookup & Barcode Scanning**: Look up book metadata and covers via Open Library using ISBN-10/13, type with a USB barcode scanner, or use the built-in browser camera scanner (`BarcodeDetector` where supported).
- **Dewey Decimal & Shelf Organization**: Organize books by Dewey Decimal class (`000`–`900`, `FIC`, `PIC`, `GN`, `BIO`), genre, and custom shelf/bin labels.
- **Fast Check-In / Check-Out**: Check out books to existing patrons or by typing a new borrower's name on the spot, set custom due dates, renew loans, and automatically flag overdue items.
- **Holds & Waitlists**: Add borrowers to a FIFO waitlist when all copies are out; returning a book automatically promotes the next waiting borrower to **Ready for Pickup**.
- **Sample Classroom Library**: New empty accounts can load 10 sample books, borrowers, and demo loans in one click.
- **CSV & JSON Export**: Download backups anytime from **Settings**.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
