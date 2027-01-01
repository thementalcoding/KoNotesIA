from __future__ import annotations

import base64
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

import httpx
from mcp.server.mcpserver import MCPServer

from .calibre import CalibreBridge
from .config import load_settings
from .storage import Storage

KOREADER_SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({
    "epub", "pdf", "mobi", "azw3", "azw", "fb2", "cbz", "cbr",
    "djvu", "txt", "rtf", "doc", "docx", "html", "htm", "md",
    "chm", "xps", "pdb", "prc",
})
MAX_DIRECT_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


def validate_koreader_file_bytes(ext: str, raw_bytes: bytes) -> str | None:
    """Return an error string if the file bytes are obviously invalid/truncated for the declared format, else None."""
    if not raw_bytes:
        return "File content is empty."
    if len(raw_bytes) > MAX_DIRECT_UPLOAD_BYTES:
        return "File exceeds 100 MB limit."
    e = ext.lower()
    if e == "pdf":
        if len(raw_bytes) < 64 or not raw_bytes.lstrip().startswith(b"%PDF-"):
            return "Invalid or truncated PDF file (must start with %PDF- and be >= 64 bytes)."
    elif e in {"epub", "cbz", "docx"}:
        if len(raw_bytes) < 100 or not raw_bytes.startswith(b"PK\x03\x04"):
            return f"Invalid or truncated .{e} archive (must be a valid ZIP container >= 100 bytes)."
    elif e in {"mobi", "azw", "azw3", "pdb", "prc", "djvu", "chm", "xps", "cbr"}:
        if len(raw_bytes) < 100:
            return f"File too small ({len(raw_bytes)} bytes) to be a valid .{e} document."
    return None


def create_mcp_server(
    storage: Storage,
    get_calibre: Callable[[], CalibreBridge] | None = None,
    trigger_device: Callable[[str, str], dict[str, Any]] | None = None,
    get_status: Callable[[], dict[str, Any]] | None = None,
    data_dir: Path | None = None,
) -> MCPServer:
    mcp = MCPServer(
        name="KoNotesIA",
        instructions=(
            "Access KOReader highlights, e-reader book catalog, Obsidian Markdown export, "
            "and Calibre library management via KoNotesIA. Use these tools to analyze what books "
            "the user has on their Kindle/e-reader or in Calibre, filter by topic/category, "
            "organize tags, and inspect reading highlights."
        ),
    )

    def _calibre() -> CalibreBridge:
        if get_calibre is not None:
            return get_calibre()
        cfg = load_settings()
        return CalibreBridge(cfg.calibre_dir, write_enabled=cfg.calibre_write_enabled)

    @mcp.tool()
    def list_books(limit: int = 50) -> str:
        """List books that have synced highlights/notes from KOReader."""
        books = storage.list_books(limit=max(1, min(limit, 500)))
        return json.dumps({"count": len(books), "books": books}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def list_device_books(query: str = "", device: str = "", limit: int = 200) -> str:
        """List or search all books present on the user's e-reader/Kindle catalog (including books without highlights)."""
        books = storage.list_device_books(
            query=query or None,
            device=device or None,
            limit=max(1, min(limit, 1000)),
        )
        return json.dumps({"count": len(books), "books": books}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def get_book_highlights(book_id_or_title: str) -> str:
        """Get all highlights and notes for a book by its ID or partial title."""
        result = storage.get_book_highlights(book_id_or_title)
        if result is None:
            return json.dumps({"error": f"Book not found: {book_id_or_title}"}, ensure_ascii=False)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    def search_highlights(query: str, limit: int = 30) -> str:
        """Search across all synced highlights, personal notes, chapters, and book titles."""
        matches = storage.search_highlights(query=query, limit=max(1, min(limit, 200)))
        return json.dumps({"query": query, "count": len(matches), "matches": matches}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def get_recent_highlights(limit: int = 20) -> str:
        """Get the most recent highlights and notes across all books."""
        items = storage.get_recent_highlights(limit=max(1, min(limit, 200)))
        return json.dumps({"count": len(items), "highlights": items}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def export_book_markdown(book_id_or_title: str) -> str:
        """Render (and save to the Obsidian folder if configured) the Markdown note for a book."""
        exported: dict[str, Any] | None = storage.export_book_markdown(book_id_or_title)
        if exported is None:
            return json.dumps({"error": f"Book not found: {book_id_or_title}"}, ensure_ascii=False)
        return json.dumps(exported, ensure_ascii=False, indent=2)

    @mcp.tool()
    def calibre_status() -> str:
        """Check whether a Calibre library (metadata.db) is configured and accessible."""
        return json.dumps(_calibre().status(), ensure_ascii=False, indent=2)

    @mcp.tool()
    def calibre_list_books(query: str = "", tag: str = "", limit: int = 100) -> str:
        """Search or list books in the connected Calibre library, optionally filtered by query or category tag."""
        bridge = _calibre()
        st = bridge.status()
        if not st["available"]:
            return json.dumps({"error": st.get("error", "Calibre library not configured")}, ensure_ascii=False)
        books = bridge.list_books(
            query=query or None,
            tag=tag or None,
            limit=max(1, min(limit, 500)),
        )
        return json.dumps({"count": len(books), "books": books}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def calibre_get_book(book_id: int) -> str:
        """Get full details (authors, tags, series, formats, comments) for a Calibre book ID."""
        bridge = _calibre()
        if not bridge.status()["available"]:
            return json.dumps({"error": "Calibre library not available"}, ensure_ascii=False)
        book = bridge.get_book(book_id)
        if book is None:
            return json.dumps({"error": f"Calibre book not found: {book_id}"}, ensure_ascii=False)
        return json.dumps(book, ensure_ascii=False, indent=2)

    @mcp.tool()
    def calibre_list_tags() -> str:
        """List all categories/tags in the connected Calibre library with book counts."""
        bridge = _calibre()
        if not bridge.status()["available"]:
            return json.dumps({"error": "Calibre library not available"}, ensure_ascii=False)
        tags = bridge.list_tags()
        return json.dumps({"count": len(tags), "tags": tags}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def calibre_set_book_tags(book_id: int, tags: list[str], mode: str = "add") -> str:
        """Assign or replace category tags on a Calibre book (mode: 'add' or 'replace'). Requires write access enabled."""
        bridge = _calibre()
        try:
            result = bridge.set_book_tags(book_id=book_id, tags=tags, mode=mode)
            return json.dumps({"status": "ok", **result}, ensure_ascii=False, indent=2)
        except Exception as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)

    @mcp.tool()
    def queue_book_for_device(
        calibre_book_id: int,
        format: str = "epub",
        device: str = "Kindle",
        target_folder: str = "",
    ) -> str:
        """Queue a book from Calibre to be downloaded automatically by the user's Kindle/KOReader into an optional target_folder."""
        bridge = _calibre()
        if not bridge.status()["available"]:
            return json.dumps({"error": "Calibre library not available"}, ensure_ascii=False)
        book = bridge.get_book(calibre_book_id)
        if book is None:
            return json.dumps({"error": f"Calibre book not found: {calibre_book_id}"}, ensure_ascii=False)
        fmt = format.strip().lower()
        resolved = bridge.resolve_book_file(calibre_book_id, fmt)
        if resolved is None and book["formats"]:
            fmt = book["formats"][0]["format"].lower()
            resolved = bridge.resolve_book_file(calibre_book_id, fmt)
        if resolved is None:
            return json.dumps({"error": "No downloadable ebook file found for this book"}, ensure_ascii=False)
        _, filename = resolved
        item = storage.enqueue_transfer(
            device=device,
            calibre_book_id=calibre_book_id,
            title=book["title"],
            author=book["authors"],
            fmt=fmt,
            filename=filename,
            target_folder=target_folder,
        )
        return json.dumps({"status": "queued", "transfer": item}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def upload_file_to_device(
        filename: str,
        content_base64: str = "",
        content_text: str = "",
        source_path: str = "",
        source_url: str = "",
        target_folder: str = "",
        title: str = "",
        author: str = "Direct Upload",
        device: str = "Kindle",
    ) -> str:
        """Upload ANY KOReader-compatible file directly to the Kindle/e-reader WITHOUT needing Calibre (accepts pdf, epub, mobi, azw3, azw, fb2, cbz, cbr, djvu, txt, rtf, doc, docx, html, htm, md, chm, xps, pdb, prc). Provide exactly one of: content_base64 (for binary files like PDF/EPUB), content_text (for plain text/MD/HTML), source_path (file inside /obsidian or /data/uploads), or source_url (http/https). Always confirm target_folder with the user first."""
        safe_name = Path(filename or "").name.strip().replace(" ", "_")
        if not safe_name or "." not in safe_name:
            return json.dumps(
                {
                    "status": "error",
                    "error": "Filename must include a valid KOReader extension (e.g. document.pdf, book.epub).",
                    "supported_formats": sorted(KOREADER_SUPPORTED_EXTENSIONS),
                },
                ensure_ascii=False,
            )
        ext = safe_name.rsplit(".", 1)[-1].lower()
        if ext not in KOREADER_SUPPORTED_EXTENSIONS:
            return json.dumps(
                {
                    "status": "error",
                    "error": f"Unsupported format '.{ext}'.",
                    "supported_formats": sorted(KOREADER_SUPPORTED_EXTENSIONS),
                },
                ensure_ascii=False,
            )

        cfg = load_settings()
        base_data_dir = (data_dir or cfg.data_dir).resolve()
        uploads_dir = (base_data_dir / "uploads").resolve()
        uploads_dir.mkdir(parents=True, exist_ok=True)

        raw_bytes: bytes | None = None
        try:
            if content_base64.strip():
                raw_bytes = base64.b64decode(content_base64.strip(), validate=False)
            elif content_text:
                raw_bytes = content_text.encode("utf-8")
            elif source_path.strip():
                cand = Path(source_path.strip()).resolve()
                allowed_roots = [uploads_dir, cfg.obsidian_dir.resolve()]
                if not any(root in cand.parents or cand == root for root in allowed_roots) or not cand.is_file():
                    return json.dumps(
                        {
                            "status": "error",
                            "error": "source_path must point to an existing file inside /obsidian or /data/uploads (for files outside the container, pass content_base64).",
                        },
                        ensure_ascii=False,
                    )
                raw_bytes = cand.read_bytes()
            elif source_url.strip():
                url = source_url.strip()
                if not (url.startswith("http://") or url.startswith("https://")):
                    return json.dumps({"status": "error", "error": "source_url must start with http:// or https://"}, ensure_ascii=False)
                resp = httpx.get(url, follow_redirects=True, timeout=30.0)
                resp.raise_for_status()
                raw_bytes = resp.content
            else:
                return json.dumps(
                    {"status": "error", "error": "Provide one of: content_base64, content_text, source_path, or source_url."},
                    ensure_ascii=False,
                )
        except Exception as exc:
            return json.dumps({"status": "error", "error": f"Failed to load file content: {exc}"}, ensure_ascii=False)

        val_err = validate_koreader_file_bytes(ext, raw_bytes or b"")
        if val_err:
            return json.dumps({"status": "error", "error": val_err}, ensure_ascii=False)

        dest = (uploads_dir / safe_name).resolve()
        if uploads_dir not in dest.parents:
            return json.dumps({"status": "error", "error": "Invalid filename."}, ensure_ascii=False)
        dest.write_bytes(raw_bytes)

        item = storage.enqueue_transfer(
            device=device,
            calibre_book_id=-1,
            title=title.strip() or Path(safe_name).stem.replace("_", " "),
            author=author.strip() or "Direct Upload",
            fmt=safe_name,
            filename=safe_name,
            target_folder=target_folder,
        )
        remote_res = trigger_device(device, "download") if trigger_device is not None else {"ok": False}
        return json.dumps(
            {
                "status": "queued_direct_upload",
                "format": ext,
                "size_bytes": len(raw_bytes),
                "remote_triggered": bool(remote_res.get("ok")),
                "transfer": item,
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def browse_device_documents(subfolder: str = "", device: str = "") -> str:
        """Read-only file explorer strictly jailed to the Kindle's Documents/books directory (never accesses OS/system files). Pass subfolder='' for root or e.g. 'Desarrollo Personal y Hábitos' to browse inside."""
        res = storage.browse_device_documents(subfolder=subfolder, device=device or None)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def list_device_folders(device: str = "") -> str:
        """List available category folders on the user's Kindle/KOReader (to choose target_folder when sending books)."""
        folders = storage.list_device_folders(device=device or None)
        return json.dumps({"count": len(folders), "folders": folders}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def queue_move_book_on_device(
        file_path: str,
        target_folder: str,
        title: str = "",
        device: str = "Kindle",
    ) -> str:
        """Queue moving an existing book on the Kindle (together with its .sdr notes/progress) to target_folder. Always confirm with user first."""
        item = storage.enqueue_move(
            device=device,
            file_path=file_path,
            target_folder=target_folder,
            title=title or file_path.rsplit("/", 1)[-1],
        )
        return json.dumps({"status": "queued_move", "transfer": item}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def queue_delete_book_from_device(
        file_path: str,
        title: str = "",
        device: str = "Kindle",
    ) -> str:
        """Queue safe removal of a book from the Kindle ONLY if it exists in Calibre (never touches Calibre or saved highlights/Obsidian). Opens an interactive checklist popup on the Kindle so the user can uncheck any book before confirming."""
        clean_path = str(file_path or "").strip()
        if not clean_path or not clean_path.startswith("/") or clean_path.endswith("/"):
            return json.dumps(
                {
                    "status": "error",
                    "error": "A valid full file_path from list_device_books() is required (cannot be empty).",
                },
                ensure_ascii=False,
            )

        # Ensure file_path actually exists in the synced Kindle catalog
        device_books = storage.list_device_books(device=device or None, limit=2000)
        on_device = next((b for b in device_books if (b.get("file_path") or "").strip() == clean_path), None)
        if on_device is None:
            return json.dumps(
                {
                    "status": "error",
                    "error": f"Path '{clean_path}' was not found in the synced Kindle catalog. Call list_device_books() first to get the exact file_path.",
                },
                ensure_ascii=False,
            )

        bridge = _calibre()
        st = bridge.status()
        if not st["available"]:
            return json.dumps(
                {"status": "blocked_calibre_unavailable", "error": "Cannot verify book exists in Calibre; deletion blocked for safety."},
                ensure_ascii=False,
            )

        def _norm(s: str) -> str:
            txt = unicodedata.normalize("NFD", str(s or ""))
            txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
            return re.sub(r"[^a-z0-9]+", " ", txt.lower()).strip()

        raw_name = (title or "").strip() or (on_device.get("title") or "").strip() or clean_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        target_norm = _norm(raw_name)
        file_norm = _norm(clean_path.rsplit("/", 1)[-1].rsplit(".", 1)[0])
        if len(target_norm) < 3 and len(file_norm) < 3:
            return json.dumps(
                {"status": "error", "error": "Book title/filename is too short to match safely against Calibre."},
                ensure_ascii=False,
            )

        calibre_books = bridge.list_books(limit=2000, offset=0)

        matched_calibre = None
        for cb in calibre_books:
            ct = _norm(cb.get("title", ""))
            if not ct:
                continue
            exact = (target_norm and ct == target_norm) or (file_norm and ct == file_norm)
            prefix_match = (
                len(ct) >= 10
                and (
                    (len(target_norm) >= 10 and (ct[:26] in target_norm or target_norm[:26] in ct))
                    or (len(file_norm) >= 10 and (ct[:26] in file_norm or file_norm[:26] in ct))
                )
            )
            if exact or prefix_match:
                matched_calibre = cb
                break

        if matched_calibre is None:
            return json.dumps(
                {
                    "status": "blocked_not_in_calibre",
                    "error": f"'{raw_name}' was not found in Calibre. AI deletion is blocked for books not backed up in Calibre; delete manually from the Dashboard if desired.",
                },
                ensure_ascii=False,
                indent=2,
            )

        item = storage.enqueue_delete(
            device=device,
            file_path=clean_path,
            title=matched_calibre["title"],
            author=matched_calibre.get("authors", ""),
            require_confirm=True,
        )
        return json.dumps(
            {
                "status": "queued_delete_confirm_on_kindle",
                "calibre_backup_verified": {"id": matched_calibre["id"], "title": matched_calibre["title"]},
                "note": "Kindle will show a floating checklist popup so the user can uncheck or confirm before deleting. Highlights in KoNotesIA/Obsidian and the book in Calibre are never deleted.",
                "transfer": item,
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def queue_delete_empty_folder(folder: str, device: str = "Kindle") -> str:
        """Queue removing an EMPTY folder on the Kindle. Refuses with a warning if the folder contains books (non-empty folders can only be removed with explicit confirmation from the Dashboard)."""
        try:
            res = storage.enqueue_delete_folder(device=device, folder=folder, force=False)
        except ValueError as exc:
            return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)
        if res.get("requires_confirmation"):
            return json.dumps({"status": "warning_not_empty", **res}, ensure_ascii=False, indent=2)
        return json.dumps({"status": "queued_delete_folder", "transfer": res}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def trigger_device_sync(action: str = "download", device: str = "Kindle") -> str:
        """Trigger the Kindle to immediately execute an action ('download', 'catalog', 'highlights', 'stats', 'all', or 'update_plugin' to check/install a verified CRC-32 plugin update from the local server) when Remote AI mode is enabled on the device."""
        if trigger_device is None:
            return json.dumps({"ok": False, "error": "Remote trigger is only available in HTTP server mode."}, ensure_ascii=False)
        res = trigger_device(device, action)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def compare_calibre_vs_device(
        query: str = "",
        tag: str = "",
        only_missing: bool = True,
        device: str = "",
        limit: int = 40,
    ) -> str:
        """Fast server-side comparison between Calibre library and Kindle/e-reader books. Use this in 1 call to find books in Calibre that are missing from the Kindle (optionally filtered by topic/query or tag)."""
        bridge = _calibre()
        st = bridge.status()
        if not st["available"]:
            return json.dumps({"error": st.get("error", "Calibre not available")}, ensure_ascii=False)

        def _norm(s: str) -> str:
            txt = unicodedata.normalize("NFD", str(s or ""))
            txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
            return re.sub(r"[^a-z0-9]+", " ", txt.lower()).strip()

        device_books = storage.list_device_books(device=device or None, limit=2000)
        device_norms: list[str] = []
        for db in device_books:
            nt = _norm(db.get("title", ""))
            nf = _norm(db.get("file_path", "").rsplit("/", 1)[-1].rsplit(".", 1)[0])
            if nt:
                device_norms.append(nt)
            if nf and nf != nt:
                device_norms.append(nf)
        device_set = set(device_norms)

        calibre_books = bridge.list_books(tag=tag or None, limit=2000, offset=0)
        q_norm = _norm(query)

        results: list[dict[str, Any]] = []
        total_missing = 0
        total_in_kindle = 0

        for cb in calibre_books:
            ct = _norm(cb.get("title", ""))
            # Match exact normalized title or strong prefix/substring (handles Calibre's filename truncation)
            in_kindle = ct in device_set or (
                len(ct) >= 12 and any(ct[:28] in dn or dn[:28] in ct for dn in device_norms if len(dn) >= 12)
            )
            if in_kindle:
                total_in_kindle += 1
            else:
                total_missing += 1

            if only_missing and in_kindle:
                continue
            if q_norm:
                haystack = _norm(f"{cb.get('title', '')} {cb.get('authors', '')} {' '.join(cb.get('tags') or [])}")
                if q_norm not in haystack:
                    continue
            results.append({
                "id": cb["id"],
                "title": cb["title"],
                "authors": cb["authors"],
                "tags": cb.get("tags", []),
                "formats": cb.get("formats", []),
                "in_kindle": in_kindle,
            })

        safe_limit = max(1, min(limit, 100))
        return json.dumps(
            {
                "total_calibre": len(calibre_books),
                "total_on_device": len(device_books),
                "total_in_kindle": total_in_kindle,
                "total_missing": total_missing,
                "filtered_count": len(results),
                "showing": min(len(results), safe_limit),
                "books": results[:safe_limit],
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def list_pending_transfers(device: str = "") -> str:
        """List books currently queued for delivery to the user's Kindle/KOReader."""
        items = storage.list_transfers(device=device or None, status="pending")
        return json.dumps({"count": len(items), "transfers": items}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def get_device_status() -> str:
        """Read current KoNotesIA Dashboard status, Kindle remote mode, last activity, and public settings (without needing the Dashboard REST API token)."""
        if get_status is not None:
            return json.dumps(get_status(), ensure_ascii=False, indent=2)
        cfg = load_settings()
        return json.dumps(
            {
                "settings": cfg.to_public_dict(),
                "calibre": _calibre().status(),
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def get_server_errors(limit: int = 20, source: str = "") -> str:
        """Read recent KoNotesIA server and Kindle plugin error logs without needing the REST API token. Optional source filter: 'server', 'kindle-api', or 'kindle-plugin'."""
        safe_limit = max(1, min(int(limit), 100))
        items = storage.list_errors(limit=safe_limit)
        if source.strip():
            src = source.strip().lower()
            items = [e for e in items if str(e.get("source", "")).lower() == src]
        return json.dumps({"count": len(items), "errors": items}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def get_reading_stats(
        year: int | None = None,
        month: str = "",
        start_date: str = "",
        end_date: str = "",
        device: str = "",
    ) -> str:
        """Read KOReader Reading Statistics (Reading Progress, Time Range, and Calendar View) synced from the Kindle. Filter optionally by year (e.g. 2026), month ('YYYY-MM'), or start_date/end_date ('YYYY-MM-DD')."""
        data = storage.get_reading_stats(
            year=year,
            month=month or None,
            start_date=start_date or None,
            end_date=end_date or None,
            device=device or None,
        )
        return json.dumps(data, ensure_ascii=False, indent=2)

    @mcp.tool()
    def list_read_books_on_device(device: str = "") -> str:
        """List books currently on the Kindle that are already marked as read in Obsidian or manually (to help clean up the e-reader)."""
        items = storage.find_read_books_on_device(device=device or None)
        return json.dumps({"count": len(items), "books": items}, ensure_ascii=False, indent=2)

    @mcp.tool()
    def mark_book_as_read(title: str, is_read: bool = True) -> str:
        """Mark (or unmark) a book title as previously read so brief lookups on the Kindle appear as 'Leído · Consulta' instead of in-progress."""
        res = storage.set_read_override(title=title, is_read=is_read)
        return json.dumps({"status": "ok", **res}, ensure_ascii=False, indent=2)

    return mcp


def main() -> None:
    """Run the KoNotesIA MCP server over stdio (for local AI clients)."""
    settings = load_settings()
    storage = Storage(
        db_path=settings.db_path,
        obsidian_dir=settings.obsidian_dir,
        obsidian_books_dir=settings.obsidian_books_dir,
    )
    mcp = create_mcp_server(storage)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
