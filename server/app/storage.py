from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:140] or "Untitled Book"


def _highlight_hash(book_id: str, item: dict[str, Any]) -> str:
    key = "|".join(
        [
            book_id,
            str(item.get("text") or "").strip(),
            str(item.get("page") or ""),
            str(item.get("location") or ""),
            str(item.get("datetime") or ""),
        ]
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _parse_title_and_author(title: str, author: str) -> tuple[str, str]:
    clean_title = (title or "").strip()
    clean_author = (author or "").strip()
    if clean_author and clean_author.lower() != "unknown author":
        return clean_title, clean_author

    # Strip trailing Calibre numeric id like " (726)"
    stripped = re.sub(r"\s*\(\d+\)\s*$", "", clean_title).strip()
    if " - " in stripped:
        left, right = stripped.rsplit(" - ", 1)
        left = left.strip()
        right = right.strip()
        if left and right and len(right) <= 80:
            return left, right
    return clean_title, clean_author or "Unknown Author"


class Storage:
    def __init__(self, db_path: Path, obsidian_dir: Path | None = None) -> None:
        self.db_path = db_path
        self.obsidian_dir = obsidian_dir
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.obsidian_dir is not None:
            self.obsidian_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def set_obsidian_dir(self, obsidian_dir: Path | None) -> None:
        self.obsidian_dir = obsidian_dir
        if self.obsidian_dir is not None:
            self.obsidian_dir.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS books (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    language TEXT,
                    pages INTEGER,
                    percent_finished REAL,
                    device TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS highlights (
                    hash TEXT PRIMARY KEY,
                    book_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    note TEXT,
                    chapter TEXT,
                    page INTEGER,
                    location TEXT,
                    drawer TEXT,
                    color TEXT,
                    datetime TEXT,
                    datetime_updated TEXT,
                    synced_at TEXT NOT NULL,
                    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS device_books (
                    id TEXT PRIMARY KEY,
                    device TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    format TEXT,
                    file_path TEXT NOT NULL,
                    pages INTEGER,
                    percent_finished REAL,
                    highlight_count INTEGER DEFAULT 0,
                    synced_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transfer_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device TEXT NOT NULL,
                    calibre_book_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    format TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    target_folder TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    delivered_at TEXT
                );

                CREATE TABLE IF NOT EXISTS error_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'error',
                    source TEXT NOT NULL DEFAULT 'server',
                    device TEXT NOT NULL DEFAULT '',
                    endpoint TEXT NOT NULL DEFAULT '',
                    status_code INTEGER,
                    message TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_highlights_book_id ON highlights(book_id);
                CREATE INDEX IF NOT EXISTS idx_highlights_datetime ON highlights(datetime);
                CREATE INDEX IF NOT EXISTS idx_device_books_device ON device_books(device);
                CREATE INDEX IF NOT EXISTS idx_transfer_queue_status ON transfer_queue(device, status);
                CREATE INDEX IF NOT EXISTS idx_error_logs_created ON error_logs(created_at DESC);
                """
            )
            # Lightweight schema migration for existing DBs
            cols = {r[1] for r in conn.execute("PRAGMA table_info(transfer_queue)").fetchall()}
            if "target_folder" not in cols:
                conn.execute("ALTER TABLE transfer_queue ADD COLUMN target_folder TEXT DEFAULT ''")
            if "action" not in cols:
                conn.execute("ALTER TABLE transfer_queue ADD COLUMN action TEXT NOT NULL DEFAULT 'download'")
            if "file_path" not in cols:
                conn.execute("ALTER TABLE transfer_queue ADD COLUMN file_path TEXT DEFAULT ''")

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            books = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
            highlights = conn.execute("SELECT COUNT(*) FROM highlights").fetchone()[0]
            device_books = conn.execute("SELECT COUNT(*) FROM device_books").fetchone()[0]
            pending_transfers = conn.execute(
                "SELECT COUNT(*) FROM transfer_queue WHERE status = 'pending'"
            ).fetchone()[0]
            error_count = conn.execute("SELECT COUNT(*) FROM error_logs").fetchone()[0]
        return {
            "books": int(books),
            "highlights": int(highlights),
            "device_books": int(device_books),
            "pending_transfers": int(pending_transfers),
            "error_count": int(error_count),
        }

    def log_error(
        self,
        message: str,
        *,
        level: str = "error",
        source: str = "server",
        device: str = "",
        endpoint: str = "",
        status_code: int | None = None,
        details: str = "",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO error_logs (created_at, level, source, device, endpoint, status_code, message, details)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    (level or "error").lower(),
                    (source or "server").strip()[:60],
                    (device or "").strip()[:80],
                    (endpoint or "").strip()[:200],
                    status_code,
                    (message or "Unknown error").strip()[:500],
                    (details or "").strip()[:2000],
                ),
            )
            conn.execute(
                """
                DELETE FROM error_logs
                WHERE id NOT IN (SELECT id FROM error_logs ORDER BY id DESC LIMIT 300)
                """
            )
            row = conn.execute("SELECT * FROM error_logs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def list_errors(self, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 300))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM error_logs ORDER BY id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_errors(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM error_logs")
            return int(cur.rowcount or 0)

    def enqueue_transfer(
        self,
        device: str,
        calibre_book_id: int,
        title: str,
        author: str,
        fmt: str,
        filename: str,
        target_folder: str = "",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        folder_clean = target_folder.strip().strip("/\\")
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM transfer_queue
                WHERE device = ? AND calibre_book_id = ? AND LOWER(format) = LOWER(?) AND status = 'pending'
                """,
                (device_name, calibre_book_id, fmt),
            ).fetchone()
            if existing is not None:
                if folder_clean != (existing["target_folder"] or ""):
                    conn.execute(
                        "UPDATE transfer_queue SET target_folder = ? WHERE id = ?",
                        (folder_clean, existing["id"]),
                    )
                    existing = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (existing["id"],)).fetchone()
                return dict(existing)
            cur = conn.execute(
                """
                INSERT INTO transfer_queue (device, calibre_book_id, title, author, format, filename, target_folder, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (device_name, calibre_book_id, title, author, fmt if calibre_book_id < 0 else fmt.lower(), filename, folder_clean, now),
            )
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def list_device_folders(self, device: str | None = None) -> list[str]:
        params: list[Any] = []
        where = ""
        if device and device.strip():
            where = "WHERE LOWER(device) = LOWER(?)"
            params.append(device.strip())
        with self._connect() as conn:
            rows = conn.execute(f"SELECT DISTINCT file_path FROM device_books {where}", params).fetchall()  # nosec B608
        parents: set[str] = set()
        for r in rows:
            fp = (r["file_path"] or "").replace("\\", "/")
            if "/" in fp:
                parent = fp.rsplit("/", 1)[0]
                if parent:
                    parents.add(parent)
        if not parents:
            return []
        # Find common root prefix (e.g. /mnt/us/documents/books) and return relative subfolders
        split_paths = [p.split("/") for p in sorted(parents)]
        common: list[str] = []
        for parts in zip(*split_paths):
            if len(set(parts)) == 1:
                common.append(parts[0])
            else:
                break
        prefix = "/".join(common)
        rel_folders: set[str] = set()
        for p in parents:
            if prefix and p.startswith(prefix + "/"):
                rel = p[len(prefix) + 1:].strip("/")
                if rel:
                    rel_folders.add(rel)
            elif p != prefix:
                rel_folders.add(p.rsplit("/", 1)[-1])
        return sorted(rel_folders)

    def list_transfers(self, device: str | None = None, status: str | None = "pending") -> list[dict[str, Any]]:
        where_clauses: list[str] = []
        params: list[Any] = []
        if device and device.strip():
            where_clauses.append("LOWER(device) = LOWER(?)")
            params.append(device.strip())
        if status and status.strip():
            where_clauses.append("status = ?")
            params.append(status.strip())
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM transfer_queue {where_sql} ORDER BY created_at ASC",  # nosec B608
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def enqueue_move(
        self,
        device: str,
        file_path: str,
        target_folder: str,
        title: str = "",
        author: str = "",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        folder_clean = target_folder.strip().strip("/\\")
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM transfer_queue
                WHERE device = ? AND file_path = ? AND action = 'move' AND status = 'pending'
                """,
                (device_name, file_path),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    "UPDATE transfer_queue SET target_folder = ? WHERE id = ?",
                    (folder_clean, existing["id"]),
                )
                row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row)
            cur = conn.execute(
                """
                INSERT INTO transfer_queue (
                    device, calibre_book_id, title, author, format, filename,
                    target_folder, action, file_path, status, created_at
                )
                VALUES (?, 0, ?, ?, '', '', ?, 'move', ?, 'pending', ?)
                """,
                (device_name, title or Path(file_path).stem, author, folder_clean, file_path, now),
            )
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def enqueue_sync(
        self,
        device: str,
        action: str = "sync_catalog",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        act = action if action in ("sync_catalog", "sync_highlights", "sync_all") else "sync_catalog"
        label = {
            "sync_catalog": "Sincronizar catálogo del Kindle",
            "sync_highlights": "Sincronizar subrayados del Kindle",
            "sync_all": "Sincronizar catálogo y subrayados",
        }[act]
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM transfer_queue
                WHERE device = ? AND action = ? AND status = 'pending'
                """,
                (device_name, act),
            ).fetchone()
            if existing is not None:
                return dict(existing)
            cur = conn.execute(
                """
                INSERT INTO transfer_queue (
                    device, calibre_book_id, title, author, format, filename,
                    target_folder, action, file_path, status, created_at
                )
                VALUES (?, 0, ?, '', '', '', '', ?, '', 'pending', ?)
                """,
                (device_name, label, act, now),
            )
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def enqueue_delete(
        self,
        device: str,
        file_path: str,
        title: str,
        author: str = "",
        require_confirm: bool = False,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        mode = "confirm" if require_confirm else ""
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM transfer_queue
                WHERE device = ? AND file_path = ? AND action = 'delete' AND status = 'pending'
                """,
                (device_name, file_path),
            ).fetchone()
            if existing is not None:
                return dict(existing)
            cur = conn.execute(
                """
                INSERT INTO transfer_queue (
                    device, calibre_book_id, title, author, format, filename,
                    target_folder, action, file_path, status, created_at
                )
                VALUES (?, 0, ?, ?, ?, '', '', 'delete', ?, 'pending', ?)
                """,
                (device_name, title, author, mode, file_path, now),
            )
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def enqueue_delete_folder(
        self,
        device: str,
        folder: str,
        force: bool = False,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        folder_clean = folder.strip().strip("/").replace("..", "")
        if not folder_clean:
            raise ValueError("Folder name cannot be empty.")
        with self._connect() as conn:
            pattern = f"%/{folder_clean}/%"
            row_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM device_books WHERE LOWER(file_path) LIKE LOWER(?)",
                (pattern,),
            ).fetchone()
            books_count = int(row_cnt["c"]) if row_cnt else 0
            if books_count > 0 and not force:
                return {
                    "requires_confirmation": True,
                    "folder": folder_clean,
                    "books_count": books_count,
                    "warning": f"La carpeta '{folder_clean}' no está vacía ({books_count} libro(s) detectados). Confirma antes de eliminarla.",
                }
            existing = conn.execute(
                """
                SELECT * FROM transfer_queue
                WHERE device = ? AND target_folder = ? AND action = 'delete_folder' AND status = 'pending'
                """,
                (device_name, folder_clean),
            ).fetchone()
            if existing is not None:
                return dict(existing)
            mode = "force" if force else "empty_only"
            cur = conn.execute(
                """
                INSERT INTO transfer_queue (
                    device, calibre_book_id, title, author, format, filename,
                    target_folder, action, file_path, status, created_at
                )
                VALUES (?, 0, ?, '', ?, '', ?, 'delete_folder', '', 'pending', ?)
                """,
                (device_name, f"Eliminar carpeta: {folder_clean}", mode, folder_clean, now),
            )
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def mark_transfer_delivered(self, transfer_id: int) -> dict[str, Any] | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (transfer_id,)).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE transfer_queue SET status = 'delivered', delivered_at = ? WHERE id = ?",
                (now, transfer_id),
            )
            if row["action"] == "delete" and row["file_path"]:
                # Remove book from device catalog while preserving all highlights/notes in books & highlights tables
                conn.execute(
                    "DELETE FROM device_books WHERE device = ? AND file_path = ?",
                    (row["device"], row["file_path"]),
                )
            updated = conn.execute("SELECT * FROM transfer_queue WHERE id = ?", (transfer_id,)).fetchone()
        return dict(updated) if updated else None

    def sync_device_catalog(
        self,
        device: str,
        books: list[dict[str, Any]],
        replace_device: bool = True,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        device_name = device.strip() or "KOReader"
        saved = 0
        with self._connect() as conn:
            if replace_device:
                conn.execute("DELETE FROM device_books WHERE device = ?", (device_name,))

            for item in books:
                file_path = str(item.get("file_path") or "").strip()
                title = str(item.get("title") or "").strip()
                if not file_path and not title:
                    continue
                raw_title = title or Path(file_path).stem
                raw_author = str(item.get("author") or "Unknown Author").strip()
                parsed_title, parsed_author = _parse_title_and_author(raw_title, raw_author)
                entry_id = hashlib.sha256(f"{device_name}|{file_path or raw_title}".encode("utf-8")).hexdigest()[:32]
                conn.execute(
                    """
                    INSERT INTO device_books (
                        id, device, title, author, format, file_path,
                        pages, percent_finished, highlight_count, synced_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        author = excluded.author,
                        format = excluded.format,
                        file_path = excluded.file_path,
                        pages = excluded.pages,
                        percent_finished = excluded.percent_finished,
                        highlight_count = excluded.highlight_count,
                        synced_at = excluded.synced_at
                    """,
                    (
                        entry_id,
                        device_name,
                        parsed_title,
                        parsed_author,
                        item.get("format"),
                        file_path,
                        item.get("pages"),
                        item.get("percent_finished"),
                        int(item.get("highlight_count") or 0),
                        now,
                    ),
                )
                saved += 1

            # Auto-close any pending download transfers whose file is now present on the device
            pending_rows = conn.execute(
                "SELECT id, filename, title FROM transfer_queue WHERE LOWER(device) = LOWER(?) AND action = 'download' AND status = 'pending'",
                (device_name,),
            ).fetchall()
            if pending_rows:
                synced_paths = {
                    (r["file_path"] or "").lower()
                    for r in conn.execute(
                        "SELECT file_path FROM device_books WHERE LOWER(device) = LOWER(?)",
                        (device_name,),
                    ).fetchall()
                }
                for pr in pending_rows:
                    fname = (pr["filename"] or "").lower()
                    tlow = (pr["title"] or "").lower()
                    if any((fname and fname in p) or (tlow and tlow in p) for p in synced_paths):
                        conn.execute(
                            "UPDATE transfer_queue SET status = 'delivered', delivered_at = ? WHERE id = ?",
                            (now, pr["id"]),
                        )
        return {"device": device_name, "books_synced": saved}

    def repair_unknown_device_authors(self) -> int:
        updated = 0
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, author FROM device_books WHERE author IS NULL OR author = '' OR LOWER(author) = 'unknown author'"
            ).fetchall()
            for r in rows:
                new_title, new_author = _parse_title_and_author(r["title"], r["author"] or "")
                if new_author.lower() != "unknown author" or new_title != r["title"]:
                    conn.execute(
                        "UPDATE device_books SET title = ?, author = ? WHERE id = ?",
                        (new_title, new_author, r["id"]),
                    )
                    updated += 1
        return updated

    def list_device_books(
        self,
        query: str | None = None,
        device: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        where_clauses: list[str] = []
        params: list[Any] = []
        if device and device.strip():
            where_clauses.append("LOWER(device) = LOWER(?)")
            params.append(device.strip())
        if query and query.strip():
            q = f"%{query.strip()}%"
            where_clauses.append(
                "(LOWER(title) LIKE LOWER(?) OR LOWER(author) LIKE LOWER(?) OR LOWER(file_path) LIKE LOWER(?))"
            )
            params.extend([q, q, q])
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""  # nosec B608
                SELECT id, device, title, author, format, file_path, pages, percent_finished, highlight_count, synced_at
                FROM device_books
                {where_sql}
                ORDER BY synced_at DESC, LOWER(title) ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def sync_book(
        self,
        book: dict[str, Any],
        highlights: list[dict[str, Any]],
        device: str = "KOReader",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        book_id = str(book["id"]).strip()
        title = str(book.get("title") or "Unknown Book").strip()
        author = str(book.get("author") or "Unknown Author").strip()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO books (id, title, author, language, pages, percent_finished, device, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    author = excluded.author,
                    language = excluded.language,
                    pages = excluded.pages,
                    percent_finished = excluded.percent_finished,
                    device = excluded.device,
                    updated_at = excluded.updated_at
                """,
                (
                    book_id,
                    title,
                    author,
                    book.get("language"),
                    book.get("pages"),
                    book.get("percent_finished"),
                    device,
                    now,
                ),
            )

            saved = 0
            for item in highlights:
                text = str(item.get("text") or "").strip()
                note = item.get("note")
                note_clean = str(note).strip() if note is not None and str(note).strip() else None
                if not text and not note_clean:
                    continue

                h_hash = _highlight_hash(book_id, item)
                conn.execute(
                    """
                    INSERT INTO highlights (
                        hash, book_id, text, note, chapter, page, location,
                        drawer, color, datetime, datetime_updated, synced_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(hash) DO UPDATE SET
                        note = excluded.note,
                        chapter = excluded.chapter,
                        page = excluded.page,
                        location = excluded.location,
                        drawer = excluded.drawer,
                        color = excluded.color,
                        datetime_updated = excluded.datetime_updated,
                        synced_at = excluded.synced_at
                    """,
                    (
                        h_hash,
                        book_id,
                        text,
                        note_clean,
                        item.get("chapter"),
                        item.get("page"),
                        item.get("location"),
                        item.get("drawer"),
                        item.get("color"),
                        item.get("datetime"),
                        item.get("datetime_updated"),
                        now,
                    ),
                )
                saved += 1

        markdown_path: str | None = None
        if self.obsidian_dir is not None:
            exported = self.export_book_markdown(book_id)
            if exported:
                markdown_path = str(exported["path"])

        return {
            "book_id": book_id,
            "title": title,
            "highlights_saved": saved,
            "markdown_path": markdown_path,
        }

    def list_books(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    b.id,
                    b.title,
                    b.author,
                    b.language,
                    b.pages,
                    b.percent_finished,
                    b.device,
                    b.updated_at,
                    COUNT(h.hash) AS highlight_count
                FROM books b
                LEFT JOIN highlights h ON h.book_id = b.id
                GROUP BY b.id
                ORDER BY b.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def find_book(self, book_id_or_title: str) -> dict[str, Any] | None:
        query = book_id_or_title.strip()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM books WHERE id = ?", (query,)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM books WHERE LOWER(title) LIKE LOWER(?) ORDER BY updated_at DESC LIMIT 1",
                    (f"%{query}%",),
                ).fetchone()
        return dict(row) if row else None

    def get_book_highlights(self, book_id_or_title: str) -> dict[str, Any] | None:
        book = self.find_book(book_id_or_title)
        if not book:
            return None
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT hash, text, note, chapter, page, location, drawer, color, datetime, datetime_updated
                FROM highlights
                WHERE book_id = ?
                ORDER BY COALESCE(page, 0) ASC, COALESCE(datetime, '') ASC
                """,
                (book["id"],),
            ).fetchall()
        return {
            "book": book,
            "highlights": [dict(r) for r in rows],
        }

    def search_highlights(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        pattern = f"%{query.strip()}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    h.hash,
                    h.book_id,
                    b.title AS book_title,
                    b.author AS book_author,
                    h.text,
                    h.note,
                    h.chapter,
                    h.page,
                    h.datetime
                FROM highlights h
                JOIN books b ON b.id = h.book_id
                WHERE LOWER(h.text) LIKE LOWER(?)
                   OR LOWER(COALESCE(h.note, '')) LIKE LOWER(?)
                   OR LOWER(COALESCE(h.chapter, '')) LIKE LOWER(?)
                   OR LOWER(b.title) LIKE LOWER(?)
                ORDER BY COALESCE(h.datetime, h.synced_at) DESC
                LIMIT ?
                """,
                (pattern, pattern, pattern, pattern, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_highlights(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    h.hash,
                    h.book_id,
                    b.title AS book_title,
                    b.author AS book_author,
                    h.text,
                    h.note,
                    h.chapter,
                    h.page,
                    h.datetime,
                    h.synced_at
                FROM highlights h
                JOIN books b ON b.id = h.book_id
                ORDER BY COALESCE(h.datetime, h.synced_at) DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def render_book_markdown(self, book: dict[str, Any], highlights: list[dict[str, Any]]) -> str:
        progress = book.get("percent_finished")
        progress_pct = f"{round(float(progress) * 100, 1)}%" if progress is not None else "unknown"
        title_escaped = str(book["title"]).replace('"', '\\"')
        author_escaped = str(book["author"]).replace('"', '\\"')

        lines = [
            "---",
            f'title: "{title_escaped}"',
            f'author: "{author_escaped}"',
            f'book_id: "{book["id"]}"',
            f'device: "{book.get("device") or "KOReader"}"',
            f"progress: {progress_pct}",
            f'updated_at: "{book["updated_at"]}"',
            "tags:",
            "  - koreader",
            "  - highlights",
            "  - konotesia",
            "---",
            "",
            f'# {book["title"]}',
            f'**Author:** {book["author"]}',
            "",
        ]

        current_chapter: str | None = None
        for item in highlights:
            chapter = item.get("chapter") or "General"
            if chapter != current_chapter:
                lines.append(f"## {chapter}")
                lines.append("")
                current_chapter = chapter

            text = (item.get("text") or "").strip()
            if text:
                for text_line in text.splitlines():
                    lines.append(f"> {text_line}")
            if item.get("note"):
                lines.append("")
                lines.append(f'**Note:** {item["note"]}')

            meta_parts: list[str] = []
            if item.get("page") is not None:
                meta_parts.append(f'Page {item["page"]}')
            if item.get("datetime"):
                meta_parts.append(str(item["datetime"]))
            if meta_parts:
                lines.append("")
                lines.append(f'*{" · ".join(meta_parts)}*')
            lines.append("")
            lines.append("---")
            lines.append("")

        return "\n".join(lines).rstrip() + "\n"

    def export_book_markdown(self, book_id_or_title: str) -> dict[str, Any] | None:
        data = self.get_book_highlights(book_id_or_title)
        if not data:
            return None
        book = data["book"]
        highlights = data["highlights"]
        markdown = self.render_book_markdown(book, highlights)

        target_path: Path | None = None
        if self.obsidian_dir is not None:
            filename = _sanitize_filename(f'{book["title"]} - {book["author"]}') + ".md"
            target_path = self.obsidian_dir / filename
            target_path.write_text(markdown, encoding="utf-8")

        return {
            "book_id": book["id"],
            "title": book["title"],
            "path": str(target_path) if target_path else None,
            "markdown": markdown,
        }
