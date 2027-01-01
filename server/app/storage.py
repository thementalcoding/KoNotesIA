from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _norm_book_title(text: str) -> str:
    raw = unicodedata.normalize("NFD", str(text or ""))
    raw = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    raw = re.sub(r"\([^)]*\)", " ", raw)
    raw = re.sub(r"[^a-z0-9]+", " ", raw.lower()).strip()
    return raw


def _titles_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 8 and shorter in longer:
        return True
    if len(shorter) >= 14 and shorter[:22] == longer[:22]:
        return True
    return False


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
    def __init__(
        self,
        db_path: Path,
        obsidian_dir: Path | None = None,
        obsidian_books_dir: Path | None = None,
    ) -> None:
        self.db_path = db_path
        self.obsidian_dir = obsidian_dir
        self.obsidian_books_dir = obsidian_books_dir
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

                CREATE TABLE IF NOT EXISTS reading_stat_books (
                    id TEXT PRIMARY KEY,
                    device TEXT NOT NULL,
                    koreader_book_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    pages INTEGER DEFAULT 0,
                    total_read_time INTEGER DEFAULT 0,
                    total_read_pages INTEGER DEFAULT 0,
                    last_open INTEGER DEFAULT 0,
                    md5 TEXT DEFAULT '',
                    synced_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reading_stat_days (
                    device TEXT NOT NULL,
                    book_id TEXT NOT NULL,
                    read_date TEXT NOT NULL,
                    duration_sec INTEGER NOT NULL DEFAULT 0,
                    pages_read INTEGER NOT NULL DEFAULT 0,
                    first_ts INTEGER DEFAULT 0,
                    last_ts INTEGER DEFAULT 0,
                    synced_at TEXT NOT NULL,
                    PRIMARY KEY (device, book_id, read_date),
                    FOREIGN KEY (book_id) REFERENCES reading_stat_books(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS read_overrides (
                    norm_title TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 1,
                    source TEXT NOT NULL DEFAULT 'manual',
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_highlights_book_id ON highlights(book_id);
                CREATE INDEX IF NOT EXISTS idx_highlights_datetime ON highlights(datetime);
                CREATE INDEX IF NOT EXISTS idx_device_books_device ON device_books(device);
                CREATE INDEX IF NOT EXISTS idx_transfer_queue_status ON transfer_queue(device, status);
                CREATE INDEX IF NOT EXISTS idx_error_logs_created ON error_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_reading_stat_days_date ON reading_stat_days(read_date);
                CREATE INDEX IF NOT EXISTS idx_reading_stat_days_book ON reading_stat_days(book_id);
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
        act = action if action in ("sync_catalog", "sync_highlights", "sync_stats", "sync_all", "update_plugin") else "sync_catalog"
        label = {
            "sync_catalog": "Sincronizar catálogo del Kindle",
            "sync_highlights": "Sincronizar subrayados del Kindle",
            "sync_stats": "Sincronizar estadísticas de lectura del Kindle",
            "sync_all": "Sincronizar catálogo, subrayados y estadísticas",
            "update_plugin": "Comprobar/actualizar plugin KoNotesIA (CRC-32)",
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

    def browse_device_documents(
        self,
        subfolder: str = "",
        device: str | None = None,
    ) -> dict[str, Any]:
        """Read-only explorer strictly confined to the Kindle's synced Documents/books directory."""
        clean_sub = subfolder.strip().strip("/").replace("..", "")
        books = self.list_device_books(device=device, limit=2000)

        # Infer common books root prefix from synced paths (strictly inside Kindle documents)
        roots: list[str] = []
        for b in books:
            fp = (b.get("file_path") or "").strip()
            if "/documents/" in fp:
                idx = fp.index("/documents/")
                rest = fp[idx + len("/documents/"):]
                parts = rest.split("/")
                if len(parts) >= 2:
                    roots.append(fp[: idx + len("/documents/")] + parts[0])
                else:
                    roots.append(fp[: idx + len("/documents/")].rstrip("/"))
        root_prefix = max(set(roots), key=roots.count) if roots else "/mnt/us/documents"

        folder_counts: dict[str, int] = {}
        files: list[dict[str, Any]] = []
        prefix_with_sub = f"{root_prefix}/{clean_sub}" if clean_sub else root_prefix

        for b in books:
            fp = (b.get("file_path") or "").strip()
            if not fp.startswith(prefix_with_sub + "/"):
                continue
            rel = fp[len(prefix_with_sub) + 1:]
            if "/" in rel:
                child_dir = rel.split("/", 1)[0]
                folder_counts[child_dir] = folder_counts.get(child_dir, 0) + 1
            else:
                files.append({
                    "filename": rel,
                    "title": b.get("title") or rel,
                    "author": b.get("author") or "",
                    "format": b.get("format") or "",
                    "file_path": fp,
                    "pages": b.get("pages"),
                    "percent_finished": b.get("percent_finished"),
                    "highlight_count": b.get("highlight_count") or 0,
                })

        folders = [{"name": k, "file_count": folder_counts[k]} for k in sorted(folder_counts.keys(), key=str.lower)]
        files.sort(key=lambda x: x["filename"].lower())
        return {
            "root": root_prefix,
            "current_folder": clean_sub,
            "folder_count": len(folders),
            "file_count": len(files),
            "folders": folders,
            "files": files,
        }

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
                (
                    "SELECT id, device, title, author, format, file_path, pages, percent_finished, highlight_count, synced_at "
                    f"FROM device_books {where_sql} "  # nosec B608
                    "ORDER BY synced_at DESC, LOWER(title) ASC LIMIT ?"
                ),
                params,
            ).fetchall()
        known = self.get_known_read_books(include_device_history=False)
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            src = self._match_known_read(d.get("title", ""), known)
            d["read_in_obsidian"] = src == "obsidian"
            d["previously_read"] = bool(src)
            d["read_source"] = src
            items.append(d)
        return items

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

    # --- KOReader Reading Statistics (Reading Progress, Time Range, Calendar View) ---

    def sync_reading_stats(
        self,
        device: str,
        books: list[dict[str, Any]],
        daily_rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        dev = (device or "KOReader").strip() or "KOReader"
        books_upserted = 0
        days_upserted = 0
        id_map: dict[int, str] = {}

        with self._connect() as conn:
            for b in books:
                ko_id = int(b.get("koreader_book_id") or b.get("id") or 0)
                if ko_id <= 0:
                    continue
                md5 = str(b.get("md5") or "").strip()
                raw_title = str(b.get("title") or "").strip() or f"Book #{ko_id}"
                raw_author = str(b.get("author") or b.get("authors") or "").strip()
                if raw_author.upper() in ("", "N/A", "NONE", "UNKNOWN"):
                    raw_author = "Unknown Author"
                clean_title, clean_author = _parse_title_and_author(raw_title, raw_author)
                stat_book_id = f"{dev.lower()}:{ko_id}"
                id_map[ko_id] = stat_book_id
                conn.execute(
                    """
                    INSERT INTO reading_stat_books (
                        id, device, koreader_book_id, title, author,
                        pages, total_read_time, total_read_pages, last_open, md5, synced_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        author = excluded.author,
                        pages = excluded.pages,
                        total_read_time = excluded.total_read_time,
                        total_read_pages = excluded.total_read_pages,
                        last_open = excluded.last_open,
                        md5 = excluded.md5,
                        synced_at = excluded.synced_at
                    """,
                    (
                        stat_book_id,
                        dev,
                        ko_id,
                        clean_title,
                        clean_author,
                        int(b.get("pages") or 0),
                        int(b.get("total_read_time") or 0),
                        int(b.get("total_read_pages") or 0),
                        int(b.get("last_open") or 0),
                        md5,
                        now,
                    ),
                )
                books_upserted += 1

            for row in daily_rows:
                ko_id = int(row.get("koreader_book_id") or row.get("id_book") or 0)
                read_date = str(row.get("read_date") or row.get("date") or "").strip()[:10]
                if ko_id <= 0 or len(read_date) != 10:
                    continue
                stat_book_id = id_map.get(ko_id) or f"{dev.lower()}:{ko_id}"
                # Ensure parent book exists if daily_rows arrived independently
                if ko_id not in id_map:
                    exists = conn.execute(
                        "SELECT 1 FROM reading_stat_books WHERE id = ?",
                        (stat_book_id,),
                    ).fetchone()
                    if not exists:
                        continue
                conn.execute(
                    """
                    INSERT INTO reading_stat_days (
                        device, book_id, read_date, duration_sec, pages_read, first_ts, last_ts, synced_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(device, book_id, read_date) DO UPDATE SET
                        duration_sec = excluded.duration_sec,
                        pages_read = excluded.pages_read,
                        first_ts = excluded.first_ts,
                        last_ts = excluded.last_ts,
                        synced_at = excluded.synced_at
                    """,
                    (
                        dev,
                        stat_book_id,
                        read_date,
                        max(0, int(row.get("duration_sec") or row.get("duration") or 0)),
                        max(0, int(row.get("pages_read") or row.get("pages") or 0)),
                        int(row.get("first_ts") or 0),
                        int(row.get("last_ts") or 0),
                        now,
                    ),
                )
                days_upserted += 1

        return {
            "device": dev,
            "books_synced": books_upserted,
            "daily_entries_synced": days_upserted,
            "synced_at": now,
        }

    def get_reading_stats(
        self,
        year: int | None = None,
        month: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        device: str | None = None,
    ) -> dict[str, Any]:
        where_clauses: list[str] = []
        params: list[Any] = []

        if device and device.strip():
            where_clauses.append("LOWER(d.device) = LOWER(?)")
            params.append(device.strip())
        if month and re.match(r"^\d{4}-\d{2}$", month.strip()):
            where_clauses.append("d.read_date LIKE ?")
            params.append(f"{month.strip()}-%")
        elif year is not None:
            where_clauses.append("d.read_date LIKE ?")
            params.append(f"{int(year):04d}-%")
        if start_date and re.match(r"^\d{4}-\d{2}-\d{2}$", start_date.strip()):
            where_clauses.append("d.read_date >= ?")
            params.append(start_date.strip())
        if end_date and re.match(r"^\d{4}-\d{2}-\d{2}$", end_date.strip()):
            where_clauses.append("d.read_date <= ?")
            params.append(end_date.strip())

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        with self._connect() as conn:
            # Available years for UI selector
            year_rows = conn.execute(
                "SELECT DISTINCT substr(read_date, 1, 4) AS yr FROM reading_stat_days ORDER BY yr DESC"
            ).fetchall()
            available_years = [int(r["yr"]) for r in year_rows if r["yr"] and r["yr"].isdigit()]

            # Per-book reading progress within the selected time range
            book_rows = conn.execute(
                (
                    "SELECT b.id, b.title, b.author, b.pages, b.total_read_time, b.total_read_pages, b.device, "
                    "SUM(d.duration_sec) AS range_duration_sec, "
                    "SUM(d.pages_read) AS range_pages_read, "
                    "COUNT(DISTINCT d.read_date) AS active_days, "
                    "MIN(d.read_date) AS first_date, "
                    "MAX(d.read_date) AS last_date "
                    "FROM reading_stat_days d "
                    "JOIN reading_stat_books b ON b.id = d.book_id "
                    f"{where_sql} "  # nosec B608
                    "GROUP BY b.id "
                    "ORDER BY last_date DESC, range_duration_sec DESC"
                ),
                params,
            ).fetchall()

            # Per-day calendar entries (Calendar View + Time Range)
            day_rows = conn.execute(
                (
                    "SELECT d.read_date, SUM(d.duration_sec) AS duration_sec, "
                    "SUM(d.pages_read) AS pages_read, COUNT(DISTINCT d.book_id) AS book_count "
                    "FROM reading_stat_days d "
                    f"{where_sql} "  # nosec B608
                    "GROUP BY d.read_date "
                    "ORDER BY d.read_date ASC"
                ),
                params,
            ).fetchall()

            # Books per day (for Calendar View tooltips/details)
            day_book_rows = conn.execute(
                (
                    "SELECT d.read_date, b.title, b.author, d.duration_sec, d.pages_read "
                    "FROM reading_stat_days d "
                    "JOIN reading_stat_books b ON b.id = d.book_id "
                    f"{where_sql} "  # nosec B608
                    "ORDER BY d.read_date ASC, d.duration_sec DESC"
                ),
                params,
            ).fetchall()

            last_sync_row = conn.execute("SELECT MAX(synced_at) AS ts FROM reading_stat_books").fetchone()

        books_by_day: dict[str, list[dict[str, Any]]] = {}
        for r in day_book_rows:
            books_by_day.setdefault(r["read_date"], []).append(
                {
                    "title": r["title"],
                    "author": r["author"],
                    "duration_sec": int(r["duration_sec"] or 0),
                    "pages_read": int(r["pages_read"] or 0),
                }
            )

        calendar_days: list[dict[str, Any]] = []
        total_duration_sec = 0
        total_pages_read = 0
        for r in day_rows:
            dur = int(r["duration_sec"] or 0)
            pgs = int(r["pages_read"] or 0)
            total_duration_sec += dur
            total_pages_read += pgs
            calendar_days.append(
                {
                    "date": r["read_date"],
                    "duration_sec": dur,
                    "duration_min": round(dur / 60.0, 1),
                    "pages_read": pgs,
                    "book_count": int(r["book_count"] or 0),
                    "books": books_by_day.get(r["read_date"], []),
                }
            )

        # Compute reading streaks from calendar_days
        best_streak = 0
        current_streak = 0
        prev_day = None
        for entry in calendar_days:
            cur_day = datetime.strptime(entry["date"], "%Y-%m-%d").date()
            if prev_day is not None and (cur_day - prev_day).days == 1:
                current_streak += 1
            else:
                current_streak = 1
            if current_streak > best_streak:
                best_streak = current_streak
            prev_day = cur_day

        books_progress: list[dict[str, Any]] = []
        finished_count = 0
        previously_read_count = 0
        known_read = self.get_known_read_books(include_device_history=True)
        for r in book_rows:
            pages = int(r["pages"] or 0)
            tot_pages = int(r["total_read_pages"] or 0)
            range_pages = int(r["range_pages_read"] or 0)
            # Estimate completion % overall and within the selected time range
            if pages > 0:
                pct = min(100.0, round((max(tot_pages, range_pages) / pages) * 100.0, 1))
                range_pct = min(100.0, round((range_pages / pages) * 100.0, 1))
            else:
                pct = 0.0
                range_pct = 0.0

            read_src = self._match_known_read(r["title"], known_read)
            # A book is genuinely finished in this range if user read >=70% of it in the range (or >=85% overall with >=20% in range)
            finished_in_range = pages >= 20 and (range_pct >= 70.0 or (pct >= 85.0 and range_pct >= 20.0))
            is_prev_read = bool(read_src) and not finished_in_range
            if finished_in_range:
                reading_mode = "finished"
                finished_count += 1
            elif is_prev_read:
                reading_mode = "reference" if range_pct < 10.0 else "reread"
                previously_read_count += 1
            else:
                reading_mode = "reading"

            dur_sec = int(r["range_duration_sec"] or 0)
            books_progress.append(
                {
                    "id": r["id"],
                    "title": r["title"],
                    "author": r["author"],
                    "device": r["device"],
                    "pages": pages,
                    "total_read_pages": tot_pages,
                    "range_pages_read": range_pages,
                    "percent_finished": pct,
                    "range_percent": range_pct,
                    "finished": finished_in_range or is_prev_read,
                    "finished_in_range": finished_in_range,
                    "read_in_obsidian": read_src == "obsidian",
                    "previously_read": is_prev_read,
                    "read_source": read_src,
                    "reading_mode": reading_mode,
                    "range_duration_sec": dur_sec,
                    "range_duration_min": round(dur_sec / 60.0, 1),
                    "range_duration_hours": round(dur_sec / 3600.0, 2),
                    "active_days": int(r["active_days"] or 0),
                    "first_date": r["first_date"],
                    "last_date": r["last_date"],
                }
            )

        active_days_count = len(calendar_days)
        avg_min_per_active_day = round((total_duration_sec / 60.0) / active_days_count, 1) if active_days_count else 0.0

        return {
            "filters": {
                "year": year,
                "month": month,
                "start_date": start_date,
                "end_date": end_date,
                "device": device,
            },
            "available_years": available_years,
            "last_synced_at": last_sync_row["ts"] if last_sync_row else None,
            "summary": {
                "total_duration_sec": total_duration_sec,
                "total_duration_min": round(total_duration_sec / 60.0, 1),
                "total_duration_hours": round(total_duration_sec / 3600.0, 2),
                "total_pages_read": total_pages_read,
                "active_days": active_days_count,
                "avg_min_per_active_day": avg_min_per_active_day,
                "books_read_count": len(books_progress),
                "books_finished_count": finished_count,
                "books_previously_read_count": previously_read_count,
                "best_streak_days": best_streak,
                "latest_streak_days": current_streak,
            },
            "books": books_progress,
            "calendar": calendar_days,
        }

    # --- Obsidian Read-Book Detection & Manual Overrides (Issue #11) ---

    def set_read_override(self, title: str, is_read: bool = True) -> dict[str, Any]:
        clean = (title or "").strip()
        norm = _norm_book_title(clean)
        if not norm:
            raise ValueError("Book title cannot be empty")
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO read_overrides (norm_title, title, is_read, source, updated_at)
                VALUES (?, ?, ?, 'manual', ?)
                ON CONFLICT(norm_title) DO UPDATE SET
                    title = excluded.title,
                    is_read = excluded.is_read,
                    source = 'manual',
                    updated_at = excluded.updated_at
                """,
                (norm, clean, 1 if is_read else 0, now),
            )
        return {"title": clean, "norm_title": norm, "is_read": bool(is_read), "updated_at": now}

    def scan_obsidian_read_books(self) -> dict[str, str]:
        """Scan configured Obsidian book/notes folders and return {norm_title: raw_title} for finished books."""
        found: dict[str, str] = {}
        dirs: list[Path] = []
        for candidate in (self.obsidian_books_dir, self.obsidian_dir):
            if candidate is not None and candidate.is_dir() and candidate not in dirs:
                dirs.append(candidate)

        done_statuses = {"leido", "leído", "terminado", "read", "finished", "completed", "completado"}

        for folder in dirs:
            for md_file in folder.glob("*.md"):
                try:
                    head = md_file.read_text(encoding="utf-8", errors="ignore")[:3500]
                except OSError:
                    continue

                # Special case: parse "## ✅ LEÍDOS" markdown table in Lista Maestra de Lectura.md
                if "lista maestra" in md_file.name.lower():
                    in_read_section = False
                    for line in head.splitlines():
                        low = line.lower()
                        if line.startswith("## "):
                            in_read_section = "leído" in low or "leido" in low
                            continue
                        if in_read_section and line.strip().startswith("|"):
                            cells = [c.strip() for c in line.strip().strip("|").split("|")]
                            if cells and not cells[0].startswith("-") and "libro" not in cells[0].lower():
                                raw_t = re.sub(r"^\d+\.\s*", "", cells[0]).strip(" *~")
                                nt = _norm_book_title(raw_t)
                                if nt:
                                    found[nt] = raw_t
                    continue

                # Parse YAML frontmatter
                if not head.startswith("---"):
                    continue
                end_idx = head.find("\n---", 3)
                if end_idx == -1:
                    continue
                fm = head[3:end_idx]

                is_done = False
                tp_m = re.search(r"(?mi)^totalPage:\s*(\d+)", fm)
                pr_m = re.search(r"(?mi)^PagesRead:\s*(\d+)", fm)
                if tp_m and pr_m and int(tp_m.group(1)) > 0 and int(pr_m.group(1)) >= int(tp_m.group(1)):
                    is_done = True

                prog_m = re.search(r"(?mi)^progress:\s*([0-9]+(?:\.[0-9]+)?)\s*%?", fm)
                if prog_m and float(prog_m.group(1)) >= 90.0:
                    is_done = True

                st_m = re.search(r"(?mi)^(?:status|estado):\s*([^\n]+)", fm)
                if st_m and st_m.group(1).strip().strip("'\"").lower() in done_statuses:
                    is_done = True

                if not is_done:
                    continue

                title_m = re.search(r'(?mi)^title:\s*"?([^"\n]+)"?', fm)
                raw_title = title_m.group(1).strip() if title_m else md_file.stem
                for candidate_title in (raw_title, md_file.stem):
                    nt = _norm_book_title(candidate_title)
                    if nt:
                        found[nt] = raw_title
        return found

    def get_known_read_books(self, include_device_history: bool = True) -> dict[str, str]:
        """Return {norm_title: source} combining Obsidian, historical Kindle 90%+ books, and manual overrides."""
        known: dict[str, str] = {}

        if include_device_history:
            with self._connect() as conn:
                for tbl in ("device_books", "books"):
                    rows = conn.execute(
                        f"SELECT title FROM {tbl} WHERE COALESCE(percent_finished, 0) >= 0.90"  # nosec B608
                    ).fetchall()
                    for r in rows:
                        nt = _norm_book_title(r["title"])
                        if nt:
                            known[nt] = "kindle_history"

        for nt in self.scan_obsidian_read_books():
            known[nt] = "obsidian"

        with self._connect() as conn:
            ov_rows = conn.execute("SELECT norm_title, is_read FROM read_overrides").fetchall()
            for r in ov_rows:
                if int(r["is_read"]):
                    known[r["norm_title"]] = "manual"
                else:
                    known.pop(r["norm_title"], None)

        return known

    @staticmethod
    def _match_known_read(title: str, known: dict[str, str]) -> str:
        nt = _norm_book_title(title)
        if not nt:
            return ""
        if nt in known:
            return known[nt]
        for k, src in known.items():
            if _titles_match(nt, k):
                return src
        return ""

    def find_read_books_on_device(self, device: str | None = None) -> list[dict[str, Any]]:
        """List books currently on the Kindle that are already marked as read in Obsidian or manually."""
        items = self.list_device_books(device=device, limit=1000)
        return [b for b in items if b.get("previously_read")]
