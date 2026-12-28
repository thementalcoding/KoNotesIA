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
