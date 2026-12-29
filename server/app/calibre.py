from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape


class CalibreBridge:
    """Reads (and optionally tags) a Calibre library via its SQLite metadata.db."""

    def __init__(self, library_dir: Path | None, write_enabled: bool = False) -> None:
        self.library_dir = library_dir
        self.write_enabled = write_enabled

    @property
    def db_path(self) -> Path | None:
        if self.library_dir is None:
            return None
        return self.library_dir / "metadata.db"

    def status(self) -> dict[str, Any]:
        if self.library_dir is None:
            return {
                "configured": False,
                "available": False,
                "library_dir": None,
                "db_exists": False,
                "write_enabled": self.write_enabled,
                "book_count": 0,
            }

        db = self.db_path
        db_exists = db is not None and db.is_file()
        if not db_exists:
            return {
                "configured": True,
                "available": False,
                "library_dir": str(self.library_dir),
                "db_exists": False,
                "write_enabled": self.write_enabled,
                "book_count": 0,
                "error": f"metadata.db not found in {self.library_dir}",
            }

        try:
            with self._connect(readonly=True) as conn:
                book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
                tag_count = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
            return {
                "configured": True,
                "available": True,
                "library_dir": str(self.library_dir),
                "db_exists": True,
                "write_enabled": self.write_enabled,
                "book_count": int(book_count),
                "tag_count": int(tag_count),
            }
        except sqlite3.Error as exc:
            return {
                "configured": True,
                "available": False,
                "library_dir": str(self.library_dir),
                "db_exists": True,
                "write_enabled": self.write_enabled,
                "book_count": 0,
                "error": f"Failed to read metadata.db: {exc}",
            }

    def _connect(self, readonly: bool = True) -> sqlite3.Connection:
        db = self.db_path
        if db is None or not db.is_file():
            raise FileNotFoundError("Calibre metadata.db is not available")
        if readonly:
            uri = f"file:{quote(str(db))}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
        else:
            conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        return conn

    def count_books(self, query: str | None = None, tag: str | None = None) -> int:
        where_clauses: list[str] = []
        params: list[Any] = []
        if query and query.strip():
            q = f"%{query.strip()}%"
            where_clauses.append(
                "(LOWER(b.title) LIKE LOWER(?) OR LOWER(COALESCE(b.author_sort, '')) LIKE LOWER(?) "
                "OR EXISTS (SELECT 1 FROM books_authors_link bal JOIN authors a ON a.id = bal.author "
                "WHERE bal.book = b.id AND LOWER(a.name) LIKE LOWER(?)))"
            )
            params.extend([q, q, q])
        if tag and tag.strip():
            where_clauses.append(
                "EXISTS (SELECT 1 FROM books_tags_link btl JOIN tags t ON t.id = btl.tag "
                "WHERE btl.book = b.id AND LOWER(t.name) = LOWER(?))"
            )
            params.append(tag.strip())
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        with self._connect(readonly=True) as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM books b {where_sql}", params).fetchone()[0]  # nosec B608
        return int(total)

    def list_books(
        self,
        query: str | None = None,
        tag: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where_clauses: list[str] = []
        params: list[Any] = []

        if query and query.strip():
            q = f"%{query.strip()}%"
            where_clauses.append(
                "(LOWER(b.title) LIKE LOWER(?) OR LOWER(COALESCE(b.author_sort, '')) LIKE LOWER(?) "
                "OR EXISTS (SELECT 1 FROM books_authors_link bal JOIN authors a ON a.id = bal.author "
                "WHERE bal.book = b.id AND LOWER(a.name) LIKE LOWER(?)))"
            )
            params.extend([q, q, q])

        if tag and tag.strip():
            where_clauses.append(
                "EXISTS (SELECT 1 FROM books_tags_link btl JOIN tags t ON t.id = btl.tag "
                "WHERE btl.book = b.id AND LOWER(t.name) = LOWER(?))"
            )
            params.append(tag.strip())

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        sql = f"""  # nosec B608
            SELECT
                b.id,
                b.title,
                b.author_sort,
                b.path,
                b.pubdate,
                b.timestamp,
                b.last_modified,
                b.uuid,
                (SELECT GROUP_CONCAT(a.name, ', ')
                 FROM books_authors_link bal
                 JOIN authors a ON a.id = bal.author
                 WHERE bal.book = b.id) AS authors,
                (SELECT GROUP_CONCAT(t.name, '||')
                 FROM books_tags_link btl
                 JOIN tags t ON t.id = btl.tag
                 WHERE btl.book = b.id) AS tags_raw,
                (SELECT GROUP_CONCAT(d.format, ',')
                 FROM data d
                 WHERE d.book = b.id) AS formats_raw,
                (SELECT s.name
                 FROM books_series_link bsl
                 JOIN series s ON s.id = bsl.series
                 WHERE bsl.book = b.id
                 LIMIT 1) AS series,
                b.series_index
            FROM books b
            {where_sql}
            ORDER BY b.last_modified DESC, b.id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])

        with self._connect(readonly=True) as conn:
            rows = conn.execute(sql, params).fetchall()

        books: list[dict[str, Any]] = []
        for r in rows:
            tags = [t for t in (r["tags_raw"] or "").split("||") if t]
            formats = [f for f in (r["formats_raw"] or "").split(",") if f]
            books.append(
                {
                    "id": int(r["id"]),
                    "title": r["title"],
                    "authors": r["authors"] or r["author_sort"] or "Unknown Author",
                    "tags": tags,
                    "formats": formats,
                    "series": r["series"],
                    "series_index": r["series_index"],
                    "path": r["path"],
                    "uuid": r["uuid"],
                    "last_modified": r["last_modified"],
                }
            )
        return books

    def get_book(self, book_id: int) -> dict[str, Any] | None:
        with self._connect(readonly=True) as conn:
            row = conn.execute(
                """
                SELECT
                    b.id,
                    b.title,
                    b.author_sort,
                    b.path,
                    b.pubdate,
                    b.timestamp,
                    b.last_modified,
                    b.uuid,
                    b.series_index,
                    (SELECT c.text FROM comments c WHERE c.book = b.id LIMIT 1) AS comments,
                    (SELECT s.name FROM books_series_link bsl JOIN series s ON s.id = bsl.series WHERE bsl.book = b.id LIMIT 1) AS series
                FROM books b
                WHERE b.id = ?
                """,
                (book_id,),
            ).fetchone()
            if row is None:
                return None

            authors = [
                r["name"]
                for r in conn.execute(
                    "SELECT a.name FROM books_authors_link bal JOIN authors a ON a.id = bal.author WHERE bal.book = ?",
                    (book_id,),
                ).fetchall()
            ]
            tags = [
                r["name"]
                for r in conn.execute(
                    "SELECT t.name FROM books_tags_link btl JOIN tags t ON t.id = btl.tag WHERE btl.book = ? ORDER BY t.name",
                    (book_id,),
                ).fetchall()
            ]
            formats = [
                {"format": r["format"], "name": r["name"], "size": r["uncompressed_size"]}
                for r in conn.execute(
                    "SELECT format, name, uncompressed_size FROM data WHERE book = ?",
                    (book_id,),
                ).fetchall()
            ]

        return {
            "id": int(row["id"]),
            "title": row["title"],
            "authors": ", ".join(authors) if authors else (row["author_sort"] or "Unknown Author"),
            "tags": tags,
            "formats": formats,
            "series": row["series"],
            "series_index": row["series_index"],
            "comments": row["comments"],
            "path": row["path"],
            "uuid": row["uuid"],
            "last_modified": row["last_modified"],
        }

    def list_tags(self) -> list[dict[str, Any]]:
        with self._connect(readonly=True) as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.name, COUNT(btl.book) AS book_count
                FROM tags t
                LEFT JOIN books_tags_link btl ON btl.tag = t.id
                GROUP BY t.id
                ORDER BY book_count DESC, LOWER(t.name) ASC
                """
            ).fetchall()
        return [{"id": int(r["id"]), "name": r["name"], "book_count": int(r["book_count"])} for r in rows]

    def set_book_tags(self, book_id: int, tags: list[str], mode: str = "replace") -> dict[str, Any]:
        """Set or add tags in Calibre's metadata.db (requires write_enabled=True)."""
        if not self.write_enabled:
            raise PermissionError(
                "Writing to Calibre metadata.db is disabled. Enable it in the Dashboard settings "
                "(and make sure Calibre Desktop is closed before modifying metadata.db)."
            )

        clean_tags = sorted({t.strip() for t in tags if t and t.strip()})
        with self._connect(readonly=False) as conn:
            exists = conn.execute("SELECT id, title FROM books WHERE id = ?", (book_id,)).fetchone()
            if exists is None:
                raise LookupError(f"Calibre book not found: {book_id}")

            if mode == "replace":
                conn.execute("DELETE FROM books_tags_link WHERE book = ?", (book_id,))

            for tag_name in clean_tags:
                tag_row = conn.execute(
                    "SELECT id FROM tags WHERE LOWER(name) = LOWER(?)", (tag_name,)
                ).fetchone()
                if tag_row is None:
                    cur = conn.execute("INSERT INTO tags (name) VALUES (?)", (tag_name,))
                    tag_id = int(cur.lastrowid)
                else:
                    tag_id = int(tag_row["id"])

                conn.execute(
                    "INSERT OR IGNORE INTO books_tags_link (book, tag) VALUES (?, ?)",
                    (book_id, tag_id),
                )

            conn.commit()
            final_tags = [
                r["name"]
                for r in conn.execute(
                    "SELECT t.name FROM books_tags_link btl JOIN tags t ON t.id = btl.tag WHERE btl.book = ? ORDER BY t.name",
                    (book_id,),
                ).fetchall()
            ]

        return {"book_id": book_id, "title": exists["title"], "tags": final_tags}

    def resolve_book_file(self, book_id: int, fmt: str) -> tuple[Path, str] | None:
        if self.library_dir is None:
            return None
        book = self.get_book(book_id)
        if not book:
            return None
        fmt_upper = fmt.strip().upper()
        for entry in book["formats"]:
            if entry["format"].upper() == fmt_upper:
                rel_dir = Path(book["path"])
                candidate = (self.library_dir / rel_dir / f'{entry["name"]}.{fmt_upper.lower()}').resolve()
                if self.library_dir.resolve() not in candidate.parents:
                    return None
                if candidate.is_file():
                    return candidate, f'{entry["name"]}.{fmt_upper.lower()}'
        return None

    def render_opds_feed(self, base_url: str, query: str | None = None, limit: int = 100) -> str:
        """Render an OPDS 1.2 Atom XML feed compatible with KOReader's OPDS catalog."""
        books = self.list_books(query=query, limit=limit)
        mime_map = {
            "EPUB": "application/epub+zip",
            "PDF": "application/pdf",
            "MOBI": "application/x-mobipocket-ebook",
            "AZW3": "application/vnd.amazon.ebook",
            "CBZ": "application/vnd.comicbook+zip",
            "FB2": "application/x-fictionbook+xml",
        }
        base = base_url.rstrip("/")
        entries: list[str] = []
        for b in books:
            links: list[str] = []
            for fmt in b["formats"]:
                mime = mime_map.get(fmt.upper(), "application/octet-stream")
                href = f'{base}/api/v1/calibre/books/{b["id"]}/download/{fmt.lower()}'
                links.append(
                    f'    <link rel="http://opds-spec.org/acquisition" href="{escape(href)}" type="{escape(mime)}"/>'
                )
            categories = "\n".join(
                f'    <category term="{escape(t)}" label="{escape(t)}"/>' for t in b["tags"]
            )
            entries.append(
                "\n".join(
                    [
                        "  <entry>",
                        f'    <id>urn:konotesia:calibre:{b["id"]}</id>',
                        f'    <title>{escape(b["title"])}</title>',
                        f'    <author><name>{escape(b["authors"])}</name></author>',
                        f'    <updated>{escape(str(b["last_modified"] or "2026-01-01T00:00:00Z"))}</updated>',
                        categories,
                        "\n".join(links),
                        "  </entry>",
                    ]
                )
            )

        return "\n".join(
            [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<feed xmlns="http://www.w3.org/2005/Atom">',
                "  <id>urn:konotesia:opds</id>",
                "  <title>KoNotesIA Calibre Library</title>",
                f'  <link rel="self" href="{escape(base)}/opds" type="application/atom+xml;profile=opds-catalog"/>',
                "\n".join(entries),
                "</feed>",
            ]
        )
