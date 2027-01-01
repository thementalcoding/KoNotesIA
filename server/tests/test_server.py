from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.mcp_server import create_mcp_server
from app.storage import Storage


def _create_mock_calibre(calibre_dir: Path) -> Path:
    calibre_dir.mkdir(parents=True, exist_ok=True)
    book_folder = calibre_dir / "Daniel Kahneman" / "Thinking Fast and Slow (1)"
    book_folder.mkdir(parents=True, exist_ok=True)
    (book_folder / "Thinking Fast and Slow - Daniel Kahneman.epub").write_bytes(b"FAKE-EPUB-CONTENT")

    db_path = calibre_dir / "metadata.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE books (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            author_sort TEXT,
            path TEXT NOT NULL,
            pubdate TEXT,
            timestamp TEXT,
            last_modified TEXT,
            uuid TEXT,
            series_index REAL DEFAULT 1.0
        );
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER, author INTEGER);
        CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INTEGER, tag INTEGER, UNIQUE(book, tag));
        CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INTEGER, series INTEGER);
        CREATE TABLE comments (id INTEGER PRIMARY KEY, book INTEGER, text TEXT);
        CREATE TABLE data (id INTEGER PRIMARY KEY, book INTEGER, format TEXT, uncompressed_size INTEGER, name TEXT);

        INSERT INTO books (id, title, author_sort, path, last_modified, uuid)
        VALUES (1, 'Thinking, Fast and Slow', 'Kahneman, Daniel', 'Daniel Kahneman/Thinking Fast and Slow (1)', '2026-01-10T12:00:00Z', 'uuid-1');
        INSERT INTO authors (id, name) VALUES (1, 'Daniel Kahneman');
        INSERT INTO books_authors_link (book, author) VALUES (1, 1);
        INSERT INTO tags (id, name) VALUES (1, 'Psicología');
        INSERT INTO books_tags_link (book, tag) VALUES (1, 1);
        INSERT INTO data (book, format, uncompressed_size, name)
        VALUES (1, 'EPUB', 17, 'Thinking Fast and Slow - Daniel Kahneman');
        """
    )
    conn.commit()
    conn.close()
    return calibre_dir


def _make_settings(tmp_path: Path, token: str = "", calibre_dir: Path | None = None, write_calibre: bool = False) -> Settings:
    return Settings(
        host="127.0.0.1",
        port=8787,
        api_token=token,
        data_dir=tmp_path / "data",
        obsidian_dir=tmp_path / "obsidian",
        obsidian_host_dir=str(tmp_path / "obsidian"),
        calibre_dir=calibre_dir,
        calibre_host_dir=str(calibre_dir) if calibre_dir else "",
        calibre_write_enabled=write_calibre,
        mcp_enabled=False,
    )


def _sample_payload() -> dict:
    return {
        "device": "E-Reader",
        "book": {
            "id": "book-md5-1234",
            "title": "Deep Work",
            "author": "Cal Newport",
            "language": "en",
            "pages": 304,
            "percent_finished": 0.42,
        },
        "highlights": [
            {
                "text": "Clarity about what matters provides clarity about what does not.",
                "note": "Key principle for daily planning",
                "chapter": "Rule 1",
                "page": 45,
                "datetime": "2026-01-15 10:20:00",
            },
            {
                "text": "Who you are, what you think, feel, and do is the sum of what you focus on.",
                "chapter": "Rule 1",
                "page": 77,
                "datetime": "2026-01-16 09:05:00",
            },
        ],
    }


def test_sync_deduplication_and_obsidian_export(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    res = client.post("/api/v1/sync", json=_sample_payload())
    assert res.status_code == 200
    body = res.json()
    assert body["highlights_saved"] == 2
    assert body["markdown_path"] is not None

    md_file = Path(body["markdown_path"])
    assert md_file.exists()
    assert 'title: "Deep Work"' in md_file.read_text(encoding="utf-8")

    # Deduplication check
    assert client.post("/api/v1/sync", json=_sample_payload()).status_code == 200
    health = client.get("/health").json()
    assert health["books"] == 1
    assert health["highlights"] == 2


def test_token_authentication(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path, token="secret-token"))
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.post("/api/v1/sync", json=_sample_payload()).status_code == 401
    assert (
        client.post(
            "/api/v1/sync",
            json=_sample_payload(),
            headers={"Authorization": "Bearer secret-token"},
        ).status_code
        == 200
    )


def test_calibre_bridge_tagging_opds_and_transfer_queue(tmp_path: Path) -> None:
    calibre_dir = _create_mock_calibre(tmp_path / "calibre")
    app = create_app(_make_settings(tmp_path, calibre_dir=calibre_dir, write_calibre=True))
    client = TestClient(app)

    # Dashboard serves HTML
    dash = client.get("/")
    assert dash.status_code == 200
    assert "KoNotesIA" in dash.text

    # Calibre status & search by tag
    st = client.get("/api/v1/calibre/status").json()
    assert st["available"] is True
    assert st["book_count"] == 1

    books = client.get("/api/v1/calibre/books", params={"tag": "Psicología"}).json()
    assert books["count"] == 1
    assert books["books"][0]["title"] == "Thinking, Fast and Slow"

    # AI organizes categories/tags
    upd = client.put("/api/v1/calibre/books/1/tags", json={"tags": ["Ciencia", "Favoritos"], "mode": "add"})
    assert upd.status_code == 200
    assert "Ciencia" in upd.json()["tags"]
    assert "Psicología" in upd.json()["tags"]

    # OPDS feed works
    opds = client.get("/opds")
    assert opds.status_code == 200
    assert "Thinking, Fast and Slow" in opds.text

    # Queue book for Kindle delivery + download + ack
    queued = client.post("/api/v1/device/queue", json={"calibre_book_id": 1, "format": "epub", "device": "Kindle"})
    assert queued.status_code == 200
    transfer_id = queued.json()["transfer"]["id"]

    pending = client.get("/api/v1/device/queue", params={"device": "Kindle"}).json()
    assert pending["count"] == 1

    dl = client.get("/api/v1/calibre/books/1/download/epub")
    assert dl.status_code == 200
    assert dl.content == b"FAKE-EPUB-CONTENT"

    ack = client.post(f"/api/v1/device/queue/{transfer_id}/ack")
    assert ack.status_code == 200
    assert client.get("/api/v1/device/queue", params={"device": "Kindle"}).json()["count"] == 0


def test_device_catalog_and_mcp_server(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    cat_res = client.post(
        "/api/v1/device/catalog",
        json={
            "device": "Kindle",
            "books": [
                {
                    "title": "El arte de pensar",
                    "author": "Rolf Dobelli",
                    "format": "epub",
                    "file_path": "/mnt/us/documents/El arte de pensar.epub",
                    "percent_finished": 0.5,
                }
            ],
        },
    )
    assert cat_res.status_code == 200
    assert cat_res.json()["books_synced"] == 1

    listed = client.get("/api/v1/device/books", params={"q": "pensar"}).json()
    assert listed["count"] == 1

    storage = Storage(db_path=tmp_path / "data" / "konotesia.db")
    mcp = create_mcp_server(storage)
    assert mcp.name == "KoNotesIA"


def test_reading_stats_sync_and_summary(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    sync_res = client.post(
        "/api/v1/reading-stats/sync",
        json={
            "device": "Kindle",
            "books": [
                {
                    "koreader_book_id": 10,
                    "title": "Las cajitas del exito",
                    "author": "Aritz Urresti",
                    "pages": 200,
                    "total_read_time": 5400,
                    "total_read_pages": 195,
                    "last_open": 1773000000,
                }
            ],
            "daily_rows": [
                {
                    "koreader_book_id": 10,
                    "read_date": "2026-03-01",
                    "duration_sec": 2400,
                    "pages_read": 95,
                },
                {
                    "koreader_book_id": 10,
                    "read_date": "2026-03-02",
                    "duration_sec": 3000,
                    "pages_read": 100,
                },
            ],
        },
    )
    assert sync_res.status_code == 200
    body = sync_res.json()
    assert body["books_synced"] == 1
    assert body["daily_entries_synced"] == 2

    summary = client.get("/api/v1/reading-stats/summary", params={"year": 2026}).json()
    assert summary["available_years"] == [2026]
    assert summary["summary"]["active_days"] == 2
    assert summary["summary"]["best_streak_days"] == 2
    assert summary["summary"]["books_finished_count"] == 1
    assert len(summary["calendar"]) == 2
    assert summary["books"][0]["title"] == "Las cajitas del exito"
    assert summary["books"][0]["finished"] is True


def test_obsidian_read_detection_and_reference_mode(tmp_path: Path) -> None:
    books_dir = tmp_path / "obsidian_books"
    books_dir.mkdir(parents=True, exist_ok=True)
    (books_dir / "Deja de ser tu.md").write_text(
        "---\ntitle: Deja de ser tú\ntotalPage: 552\nPagesRead: 552\n---\nResumen\n",
        encoding="utf-8",
    )

    settings = _make_settings(tmp_path)
    settings.obsidian_books_dir = books_dir
    app = create_app(settings)
    client = TestClient(app)

    # Catalog includes a book already finished in Obsidian
    client.post(
        "/api/v1/device/catalog",
        json={
            "device": "Kindle",
            "books": [
                {
                    "title": "Deja de ser tú",
                    "author": "Joe Dispenza",
                    "format": "epub",
                    "file_path": "/mnt/us/documents/Deja de ser tu.epub",
                    "percent_finished": 0.05,
                }
            ],
        },
    )

    alerts = client.get("/api/v1/device/read-alerts").json()
    assert alerts["count"] == 1
    assert alerts["books"][0]["read_in_obsidian"] is True

    # Brief consultation (2 pages of 552 -> 0.4%) should be flagged as reference, not in-progress
    client.post(
        "/api/v1/reading-stats/sync",
        json={
            "device": "Kindle",
            "books": [
                {
                    "koreader_book_id": 22,
                    "title": "Deja de ser tú",
                    "author": "Joe Dispenza",
                    "pages": 552,
                    "total_read_time": 120,
                    "total_read_pages": 2,
                }
            ],
            "daily_rows": [
                {
                    "koreader_book_id": 22,
                    "read_date": "2026-05-10",
                    "duration_sec": 120,
                    "pages_read": 2,
                }
            ],
        },
    )
    summary = client.get("/api/v1/reading-stats/summary", params={"year": 2026}).json()
    book = summary["books"][0]
    assert book["read_in_obsidian"] is True
    assert book["previously_read"] is True
    assert book["reading_mode"] == "reference"
    assert summary["summary"]["books_finished_count"] == 0
    assert summary["summary"]["books_previously_read_count"] == 1

    # Manual read override works for books not in Obsidian
    mark = client.post("/api/v1/reading-stats/mark-read", json={"title": "Marca Roja", "is_read": True})
    assert mark.status_code == 200
    assert mark.json()["is_read"] is True


def test_direct_file_upload_all_koreader_formats(tmp_path: Path) -> None:
    import base64

    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    # Valid PDF upload without Calibre
    pdf_b64 = base64.b64encode(b"%PDF-1.4\n" + b"0" * 120 + b"\n%%EOF").decode("ascii")
    res = client.post(
        "/api/v1/device/upload",
        json={
            "device": "Kindle",
            "filename": "Guia_Bullet_Journal.pdf",
            "content_base64": pdf_b64,
            "target_folder": "Desarrollo Personal y Hábitos",
            "title": "Guía Bullet Journal",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["format"] == "pdf"
    assert body["transfer"]["calibre_book_id"] == -1
    assert body["transfer"]["target_folder"] == "Desarrollo Personal y Hábitos"

    # Download queued standalone PDF
    dl = client.get("/api/v1/calibre/books/-1/download/Guia_Bullet_Journal.pdf")
    assert dl.status_code == 200
    assert dl.content.startswith(b"%PDF-1.4")

    # Truncated 9-byte garbage PDF is rejected cleanly
    tiny = client.post(
        "/api/v1/device/upload",
        json={
            "device": "Kindle",
            "filename": "broken.pdf",
            "content_base64": base64.b64encode(b"123456789").decode("ascii"),
        },
    )
    assert tiny.status_code == 400

    # Unsupported executable extension is rejected cleanly
    bad = client.post(
        "/api/v1/device/upload",
        json={
            "device": "Kindle",
            "filename": "script.exe",
            "content_base64": base64.b64encode(b"MZ").decode("ascii"),
        },
    )
    assert bad.status_code == 400


def test_browse_device_documents_jailed_to_documents(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    client.post(
        "/api/v1/device/catalog",
        json={
            "device": "Kindle",
            "books": [
                {"title": "Book A", "author": "Author A", "format": "epub", "file_path": "/mnt/us/documents/Books/Cat1/Book_A.epub"},
                {"title": "Book B", "author": "Author B", "format": "pdf", "file_path": "/mnt/us/documents/Books/RootDoc.pdf"},
            ],
        },
    )
    root = client.get("/api/v1/device/browse").json()
    assert root["folder_count"] == 1
    assert root["folders"][0]["name"] == "Cat1"
    assert root["file_count"] == 1
    assert root["files"][0]["filename"] == "RootDoc.pdf"

    sub = client.get("/api/v1/device/browse", params={"subfolder": "Cat1"}).json()
    assert sub["file_count"] == 1
    assert sub["files"][0]["filename"] == "Book_A.epub"
