from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import zipfile
import zlib
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

from .calibre import CalibreBridge
from .config import Settings, load_settings
from .mcp_server import (
    KOREADER_SUPPORTED_EXTENSIONS,
    MAX_DIRECT_UPLOAD_BYTES,
    create_mcp_server,
    validate_koreader_file_bytes,
)
from .storage import Storage

DASHBOARD_PATH = Path(__file__).parent / "dashboard.html"


class BookPayload(BaseModel):
    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    author: str = "Unknown Author"
    language: str | None = None
    pages: int | None = None
    percent_finished: float | None = None


class HighlightPayload(BaseModel):
    text: str = ""
    note: str | None = None
    chapter: str | None = None
    page: int | None = None
    location: str | None = None
    drawer: str | None = None
    color: str | None = None
    datetime: str | None = None
    datetime_updated: str | None = None


class SyncRequest(BaseModel):
    device: str = "KOReader"
    book: BookPayload
    highlights: list[HighlightPayload] = Field(default_factory=list)


class DeviceBookItem(BaseModel):
    title: str = ""
    author: str = "Unknown Author"
    format: str | None = None
    file_path: str = ""
    pages: int | None = None
    percent_finished: float | None = None
    highlight_count: int = 0


class DeviceCatalogRequest(BaseModel):
    device: str = "KOReader"
    replace: bool = True
    books: list[DeviceBookItem] = Field(default_factory=list)


class SettingsUpdateRequest(BaseModel):
    obsidian_dir: str | None = None
    calibre_dir: str | None = None
    calibre_write_enabled: bool | None = None


class CalibreTagsUpdateRequest(BaseModel):
    tags: list[str] = Field(default_factory=list)
    mode: str = Field(default="replace", pattern="^(replace|add)$")


class QueueTransferRequest(BaseModel):
    calibre_book_id: int
    format: str = "epub"
    device: str = "Kindle"
    target_folder: str = ""


class QueueDeleteRequest(BaseModel):
    device: str = "Kindle"
    file_path: str
    title: str = ""
    author: str = ""


class QueueMoveRequest(BaseModel):
    device: str = "Kindle"
    file_path: str
    target_folder: str = ""
    title: str = ""
    author: str = ""


class DirectUploadRequest(BaseModel):
    device: str = "Kindle"
    filename: str
    content_base64: str
    target_folder: str = ""
    title: str = ""
    author: str = ""


class QueueDeleteFolderRequest(BaseModel):
    device: str = "Kindle"
    folder: str
    force: bool = False


class DeviceErrorRequest(BaseModel):
    device: str = "Kindle"
    source: str = "kindle"
    level: str = "error"
    endpoint: str = ""
    status_code: int | None = None
    message: str
    details: str = ""


class RemoteRegisterRequest(BaseModel):
    device: str = "Kindle"
    port: int = 8788
    active: bool = True
    minutes: int = 10


class TriggerDeviceRequest(BaseModel):
    device: str = "Kindle"
    action: str = Field(default="download", pattern="^(download|catalog|highlights|stats|all|update_plugin)$")


class ReadingStatBookItem(BaseModel):
    koreader_book_id: int
    title: str = ""
    author: str = "Unknown Author"
    pages: int = 0
    total_read_time: int = 0
    total_read_pages: int = 0
    last_open: int = 0
    md5: str = ""


class ReadingStatDayItem(BaseModel):
    koreader_book_id: int
    read_date: str
    duration_sec: int = 0
    pages_read: int = 0
    first_ts: int = 0
    last_ts: int = 0


class ReadingStatsSyncRequest(BaseModel):
    device: str = "Kindle"
    books: list[ReadingStatBookItem] = Field(default_factory=list)
    daily_rows: list[ReadingStatDayItem] = Field(default_factory=list)


class ReadOverrideRequest(BaseModel):
    title: str = Field(..., min_length=1)
    is_read: bool = True


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    storage = Storage(
        db_path=cfg.db_path,
        obsidian_dir=cfg.obsidian_dir,
        obsidian_books_dir=cfg.obsidian_books_dir,
    )
    storage.repair_unknown_device_authors()

    remote_devices: dict[str, dict[str, Any]] = {}

    def get_calibre() -> CalibreBridge:
        return CalibreBridge(cfg.calibre_dir, write_enabled=cfg.calibre_write_enabled)

    def trigger_remote_device(device: str = "Kindle", action: str = "download") -> dict[str, Any]:
        entry = remote_devices.get(device.lower())
        if not entry and remote_devices:
            entry = next(iter(remote_devices.values()))
        if not entry or not entry.get("active"):
            return {
                "ok": False,
                "error": "Remote AI mode is not active on the Kindle. Enable 'Remote AI mode (timer)' in KOReader or tap 'Download queued books'.",
            }
        expires = datetime.fromisoformat(entry["expires_at"])
        if datetime.now(timezone.utc) >= expires:
            entry["active"] = False
            return {
                "ok": False,
                "error": "Kindle Remote AI mode timer has expired. Re-enable it in KOReader.",
            }
        # Outbound polling mode (port == 0): Kindle polls /api/v1/device/queue every few seconds while timer is active
        if not entry.get("port"):
            queued_item = None
            if action in ("catalog", "highlights", "stats", "all"):
                queued_item = storage.enqueue_sync(device=entry["device"], action=f"sync_{action}")
            elif action == "update_plugin":
                queued_item = storage.enqueue_sync(device=entry["device"], action="update_plugin")
            return {
                "ok": True,
                "mode": "outbound_poll",
                "device": entry["device"],
                "action": action,
                "ip": entry["ip"],
                "queued_sync": queued_item,
            }
        url = f'http://{entry["ip"]}:{entry["port"]}/trigger?action={action}'
        headers = {"Authorization": f"Bearer {cfg.api_token}"} if cfg.api_token else {}
        try:
            resp = httpx.post(url, headers=headers, timeout=2.0)
            if resp.status_code == 200:
                return {"ok": True, "device": entry["device"], "action": action, "ip": entry["ip"]}
            return {"ok": False, "error": f"Kindle returned HTTP {resp.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": f"Could not reach Kindle at {entry['ip']}:{entry['port']}: {exc}"}

    def get_public_status() -> dict[str, Any]:
        return {
            "device_activity": dict(app.state.device_activity),
            "remote_devices": [
                {
                    "device": v["device"],
                    "ip": v["ip"],
                    "port": v["port"],
                    "mode": v.get("mode", "poll"),
                    "registered_at": v.get("registered_at"),
                }
                for v in app.state.remote_devices.values()
            ],
            "settings": cfg.to_public_dict(),
            "calibre": get_calibre().status(),
        }

    mcp_instance = (
        create_mcp_server(
            storage,
            get_calibre=get_calibre,
            trigger_device=trigger_remote_device,
            get_status=get_public_status,
            data_dir=cfg.data_dir,
        )
        if cfg.mcp_enabled
        else None
    )
    mcp_http_app = (
        mcp_instance.streamable_http_app(streamable_http_path="/")
        if mcp_instance is not None
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if mcp_instance is not None and hasattr(mcp_instance, "session_manager"):
            async with mcp_instance.session_manager.run():
                yield
        else:
            yield

    app = FastAPI(
        title="KoNotesIA Server",
        description="Self-hosted KOReader highlight & catalog hub with Obsidian export, Calibre bridge, OPDS, and MCP server.",
        version="0.0.4.1",
        lifespan=lifespan,
    )
    app.state.storage = storage
    app.state.settings = cfg
    app.state.mcp_activity = {
        "total_requests": 0,
        "last_seen_at": None,
        "last_client": None,
        "last_method": None,
        "clients": {},
    }

    app.state.device_activity = {
        "total_requests": 0,
        "last_seen_at": None,
        "last_device": None,
        "last_action": None,
        "last_ip": None,
        "plugin_version": None,
    }

    @app.middleware("http")
    async def track_mcp_activity(request: Request, call_next):
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ua = request.headers.get("user-agent", "")
        path = request.url.path

        if ua.startswith("KoNotesIA-KOReader") or path in {"/api/v1/sync", "/api/v1/device/catalog"} or path.startswith("/api/v1/device/queue"):
            dact = app.state.device_activity
            dact["total_requests"] += 1
            dact["last_seen_at"] = now
            dact["last_ip"] = request.client.host if request.client else None
            if ua.startswith("KoNotesIA-KOReader/"):
                dact["plugin_version"] = ua.split("/", 1)[1].strip()
            if path == "/health":
                dact["last_action"] = "Test conexión"
            elif path == "/api/v1/sync":
                dact["last_action"] = "Sync subrayados"
            elif path == "/api/v1/device/catalog":
                dact["last_action"] = "Sync catálogo"
            elif path.endswith("/ack"):
                dact["last_action"] = "Descarga confirmada"
            elif path.startswith("/api/v1/device/queue"):
                dact["last_action"] = "Consulta cola"
            else:
                dact["last_action"] = path
            if not dact["last_device"]:
                dact["last_device"] = "Kindle / KOReader"

        if path.startswith("/mcp"):
            client_name = ua.split("/")[0].strip() or "mcp-client"
            method_name = request.method
            if request.method == "POST":
                body_bytes = await request.body()
                if body_bytes:
                    try:
                        parsed = json.loads(body_bytes.decode("utf-8", errors="ignore"))
                        if isinstance(parsed, dict):
                            method_name = str(parsed.get("method") or method_name)
                            params = parsed.get("params")
                            if isinstance(params, dict):
                                cinfo = params.get("clientInfo")
                                if isinstance(cinfo, dict) and cinfo.get("name"):
                                    client_name = str(cinfo["name"])
                    except Exception:
                        pass

            act = app.state.mcp_activity
            act["total_requests"] += 1
            act["last_seen_at"] = now
            act["last_method"] = method_name
            if client_name and client_name.lower() not in {"python-httpx", "curl"}:
                act["last_client"] = client_name
            elif not act["last_client"]:
                act["last_client"] = client_name

            clients_map = act["clients"]
            entry = clients_map.get(client_name, {"name": client_name, "requests": 0})
            entry["requests"] += 1
            entry["last_seen_at"] = now
            entry["last_method"] = method_name
            clients_map[client_name] = entry

        try:
            response = await call_next(request)
        except Exception as exc:
            storage.log_error(
                message=f"Unhandled server error: {exc}",
                level="error",
                source="server",
                device="Kindle" if ua.startswith("KoNotesIA-KOReader") else "",
                endpoint=f"{request.method} {path}",
                status_code=500,
                details=f"ip={request.client.host if request.client else ''} ua={ua[:120]}",
            )
            raise

        is_mcp_probe = path.startswith("/mcp") and response.status_code in {400, 404, 405}
        if response.status_code >= 400 and path != "/favicon.ico" and not is_mcp_probe:
            is_kindle = ua.startswith("KoNotesIA-KOReader") or path.startswith("/api/v1/calibre/books/") or path.startswith("/api/v1/device/")
            storage.log_error(
                message=f"HTTP {response.status_code} en {request.method} {path}",
                level="warning" if response.status_code < 500 else "error",
                source="kindle-api" if is_kindle else "server",
                device="Kindle" if is_kindle else "",
                endpoint=f"{request.method} {path}",
                status_code=response.status_code,
                details=f"ip={request.client.host if request.client else ''} query={request.url.query}",
            )
        return response

    def verify_token(authorization: str | None = Header(default=None)) -> None:
        if not cfg.api_token:
            return
        expected = f"Bearer {cfg.api_token}"
        if not authorization or not hmac.compare_digest(authorization.strip(), expected):
            raise HTTPException(status_code=401, detail="Invalid or missing API token")

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> HTMLResponse:
        if DASHBOARD_PATH.is_file():
            return HTMLResponse(DASHBOARD_PATH.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>KoNotesIA Server</h1><p>Dashboard file missing.</p>")

    @app.get("/health")
    def health() -> dict[str, Any]:
        counts = storage.stats()
        calibre_info = get_calibre().status()
        return {
            "status": "ok",
            "service": "konotesia",
            "version": "0.0.4.1",
            "auth_required": bool(cfg.api_token),
            "mcp_enabled": cfg.mcp_enabled,
            "mcp_activity": {
                "total_requests": app.state.mcp_activity["total_requests"],
                "last_seen_at": app.state.mcp_activity["last_seen_at"],
                "last_client": app.state.mcp_activity["last_client"],
                "last_method": app.state.mcp_activity["last_method"],
                "clients": list(app.state.mcp_activity["clients"].values()),
            },
            "device_activity": app.state.device_activity,
            "calibre": calibre_info,
            **counts,
        }

    @app.get("/api/v1/settings", dependencies=[Depends(verify_token)])
    def get_settings() -> dict[str, Any]:
        return {
            "settings": cfg.to_public_dict(),
            "calibre": get_calibre().status(),
        }

    @app.put("/api/v1/settings", dependencies=[Depends(verify_token)])
    def update_settings(payload: SettingsUpdateRequest) -> dict[str, Any]:
        if payload.obsidian_dir is not None:
            raw = payload.obsidian_dir.strip()
            cfg.obsidian_dir = Path(raw).resolve() if raw else None
            storage.set_obsidian_dir(cfg.obsidian_dir)
        if payload.calibre_dir is not None:
            raw = payload.calibre_dir.strip()
            cfg.calibre_dir = Path(raw).resolve() if raw else None
        if payload.calibre_write_enabled is not None:
            cfg.calibre_write_enabled = payload.calibre_write_enabled

        cfg.save_overrides()
        return {
            "status": "ok",
            "settings": cfg.to_public_dict(),
            "calibre": get_calibre().status(),
        }

    @app.post("/api/v1/sync", dependencies=[Depends(verify_token)])
    def sync_highlights(payload: SyncRequest) -> dict[str, Any]:
        app.state.device_activity["last_device"] = payload.device
        result = storage.sync_book(
            book=payload.book.model_dump(),
            highlights=[h.model_dump() for h in payload.highlights],
            device=payload.device,
        )
        return {"status": "ok", **result}

    @app.post("/api/v1/device/catalog", dependencies=[Depends(verify_token)])
    def sync_device_catalog(payload: DeviceCatalogRequest) -> dict[str, Any]:
        app.state.device_activity["last_device"] = payload.device
        result = storage.sync_device_catalog(
            device=payload.device,
            books=[b.model_dump() for b in payload.books],
            replace_device=payload.replace,
        )
        return {"status": "ok", **result}

    @app.get("/api/v1/device/books", dependencies=[Depends(verify_token)])
    def list_device_books(
        q: str | None = Query(default=None),
        device: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> dict[str, Any]:
        books = storage.list_device_books(query=q, device=device, limit=limit)
        return {"count": len(books), "books": books}

    @app.get("/api/v1/books", dependencies=[Depends(verify_token)])
    def list_books(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
        books = storage.list_books(limit=limit)
        return {"count": len(books), "books": books}

    @app.get("/api/v1/books/{book_id}/highlights", dependencies=[Depends(verify_token)])
    def get_book_highlights(book_id: str) -> dict[str, Any]:
        data = storage.get_book_highlights(book_id)
        if data is None:
            raise HTTPException(status_code=404, detail="Book not found")
        return data

    @app.get("/api/v1/highlights/search", dependencies=[Depends(verify_token)])
    def search_highlights(
        q: str = Query(..., min_length=1),
        limit: int = Query(default=30, ge=1, le=200),
    ) -> dict[str, Any]:
        matches = storage.search_highlights(query=q, limit=limit)
        return {"query": q, "count": len(matches), "matches": matches}

    @app.get("/api/v1/highlights/recent", dependencies=[Depends(verify_token)])
    def recent_highlights(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
        items = storage.get_recent_highlights(limit=limit)
        return {"count": len(items), "highlights": items}

    # --- Calibre Bridge Endpoints ---

    @app.get("/api/v1/calibre/status", dependencies=[Depends(verify_token)])
    def calibre_status() -> dict[str, Any]:
        return get_calibre().status()

    @app.get("/api/v1/calibre/books", dependencies=[Depends(verify_token)])
    def calibre_books(
        q: str | None = Query(default=None),
        tag: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        bridge = get_calibre()
        st = bridge.status()
        if not st["available"]:
            raise HTTPException(status_code=400, detail=st.get("error", "Calibre library not available"))
        total = bridge.count_books(query=q, tag=tag)
        books = bridge.list_books(query=q, tag=tag, limit=limit, offset=offset)
        return {"total": total, "limit": limit, "offset": offset, "count": len(books), "books": books}

    @app.get("/api/v1/calibre/books/{book_id}", dependencies=[Depends(verify_token)])
    def calibre_book_detail(book_id: int) -> dict[str, Any]:
        bridge = get_calibre()
        if not bridge.status()["available"]:
            raise HTTPException(status_code=400, detail="Calibre library not available")
        book = bridge.get_book(book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Calibre book not found")
        return book

    @app.get("/api/v1/calibre/tags", dependencies=[Depends(verify_token)])
    def calibre_tags() -> dict[str, Any]:
        bridge = get_calibre()
        if not bridge.status()["available"]:
            raise HTTPException(status_code=400, detail="Calibre library not available")
        tags = bridge.list_tags()
        return {"count": len(tags), "tags": tags}

    @app.put("/api/v1/calibre/books/{book_id}/tags", dependencies=[Depends(verify_token)])
    def calibre_update_tags(book_id: int, payload: CalibreTagsUpdateRequest) -> dict[str, Any]:
        bridge = get_calibre()
        if not bridge.status()["available"]:
            raise HTTPException(status_code=400, detail="Calibre library not available")
        try:
            result = bridge.set_book_tags(book_id=book_id, tags=payload.tags, mode=payload.mode)
            return {"status": "ok", **result}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/calibre/books/{book_id}/download/{fmt}")
    def calibre_download(book_id: int, fmt: str) -> FileResponse:
        if book_id < 0:
            uploads_dir = (cfg.data_dir / "uploads").resolve()
            safe_name = Path(fmt).name
            candidate = (uploads_dir / safe_name).resolve()
            if uploads_dir in candidate.parents and candidate.is_file():
                return FileResponse(path=str(candidate), filename=candidate.name)
            # Case-insensitive fallback on Linux filesystems for uploaded files
            if uploads_dir.is_dir():
                target_lower = safe_name.lower()
                for f in uploads_dir.iterdir():
                    if f.is_file() and f.name.lower() == target_lower:
                        return FileResponse(path=str(f), filename=f.name)
            raise HTTPException(status_code=404, detail=f"Uploaded file not found: {safe_name}")
        bridge = get_calibre()
        resolved = bridge.resolve_book_file(book_id, fmt)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Book format file not found")
        file_path, filename = resolved
        return FileResponse(path=str(file_path), filename=filename)

    @app.post("/api/v1/device/upload", dependencies=[Depends(verify_token)])
    def upload_direct_to_device(payload: DirectUploadRequest) -> dict[str, Any]:
        """Upload any KOReader-compatible file directly into the device download queue (without Calibre)."""
        uploads_dir = (cfg.data_dir / "uploads").resolve()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(payload.filename).name.replace(" ", "_")
        if not safe_name or "." not in safe_name:
            raise HTTPException(status_code=400, detail="Invalid filename (extension required)")
        ext = safe_name.rsplit(".", 1)[-1].lower()
        if ext not in KOREADER_SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported format '.{ext}'. Supported KOReader formats: {', '.join(sorted(KOREADER_SUPPORTED_EXTENSIONS))}",
            )
        try:
            raw_bytes = base64.b64decode(payload.content_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 content: {exc}") from exc
        val_err = validate_koreader_file_bytes(ext, raw_bytes)
        if val_err:
            code = 413 if "100 MB" in val_err else 400
            raise HTTPException(status_code=code, detail=val_err)
        dest = (uploads_dir / safe_name).resolve()
        if uploads_dir not in dest.parents:
            raise HTTPException(status_code=400, detail="Invalid filename")
        dest.write_bytes(raw_bytes)
        item = storage.enqueue_transfer(
            device=payload.device,
            calibre_book_id=-1,
            title=payload.title or Path(safe_name).stem,
            author=payload.author or "Local Upload",
            fmt=safe_name,
            filename=safe_name,
            target_folder=payload.target_folder,
        )
        triggered = trigger_remote_device(device=payload.device, action="download")
        return {"status": "ok", "format": ext, "size_bytes": len(raw_bytes), "transfer": item, "remote_triggered": triggered.get("ok", False)}

    @app.get("/api/v1/device/folders", dependencies=[Depends(verify_token)])
    def list_device_folders(device: str | None = Query(default=None)) -> dict[str, Any]:
        folders = storage.list_device_folders(device=device)
        return {"count": len(folders), "folders": folders}

    @app.get("/api/v1/device/browse", dependencies=[Depends(verify_token)])
    def browse_device_documents(
        subfolder: str = Query(default=""),
        device: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Read-only file explorer strictly confined to the Kindle Documents/books folder."""
        return storage.browse_device_documents(subfolder=subfolder, device=device)

    @app.post("/api/v1/device/queue", dependencies=[Depends(verify_token)])
    def queue_book_for_device(payload: QueueTransferRequest) -> dict[str, Any]:
        bridge = get_calibre()
        if not bridge.status()["available"]:
            raise HTTPException(status_code=400, detail="Calibre library not available")
        book = bridge.get_book(payload.calibre_book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Calibre book not found")
        preferred_fmt = payload.format.strip().lower()
        resolved = bridge.resolve_book_file(payload.calibre_book_id, preferred_fmt)
        if resolved is None and book["formats"]:
            preferred_fmt = book["formats"][0]["format"].lower()
            resolved = bridge.resolve_book_file(payload.calibre_book_id, preferred_fmt)
        if resolved is None:
            raise HTTPException(status_code=404, detail="No downloadable ebook file found for this book")
        _, filename = resolved
        item = storage.enqueue_transfer(
            device=payload.device,
            calibre_book_id=payload.calibre_book_id,
            title=book["title"],
            author=book["authors"],
            fmt=preferred_fmt,
            filename=filename,
            target_folder=payload.target_folder,
        )
        triggered = trigger_remote_device(device=payload.device, action="download")
        return {"status": "ok", "transfer": item, "remote_triggered": triggered.get("ok", False)}

    @app.post("/api/v1/device/queue/move", dependencies=[Depends(verify_token)])
    def queue_move_on_device(payload: QueueMoveRequest) -> dict[str, Any]:
        """Queue moving a book (together with its .sdr notes/progress) to another folder on the Kindle."""
        item = storage.enqueue_move(
            device=payload.device,
            file_path=payload.file_path,
            target_folder=payload.target_folder,
            title=payload.title or Path(payload.file_path).stem,
            author=payload.author,
        )
        triggered = trigger_remote_device(device=payload.device, action="download")
        return {"status": "ok", "transfer": item, "remote_triggered": triggered.get("ok", False)}

    @app.post("/api/v1/device/queue/delete", dependencies=[Depends(verify_token)])
    def queue_delete_from_device(payload: QueueDeleteRequest) -> dict[str, Any]:
        """Queue removal of a book file from the Kindle (never touches Calibre or saved highlights)."""
        item = storage.enqueue_delete(
            device=payload.device,
            file_path=payload.file_path,
            title=payload.title or Path(payload.file_path).stem,
            author=payload.author,
        )
        triggered = trigger_remote_device(device=payload.device, action="download")
        return {"status": "ok", "transfer": item, "remote_triggered": triggered.get("ok", False)}

    @app.post("/api/v1/device/queue/delete-folder", dependencies=[Depends(verify_token)])
    def queue_delete_folder_from_device(payload: QueueDeleteFolderRequest) -> dict[str, Any]:
        """Queue removal of a folder on the Kindle. Warns if the folder is not empty unless force=True."""
        try:
            res = storage.enqueue_delete_folder(
                device=payload.device,
                folder=payload.folder,
                force=payload.force,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if res.get("requires_confirmation"):
            return {"status": "warning", **res}
        triggered = trigger_remote_device(device=payload.device, action="download")
        return {"status": "ok", "transfer": res, "remote_triggered": triggered.get("ok", False)}

    @app.post("/api/v1/device/remote", dependencies=[Depends(verify_token)])
    def register_remote_device(payload: RemoteRegisterRequest, request: Request) -> dict[str, Any]:
        key = payload.device.strip().lower() or "kindle"
        if not payload.active:
            remote_devices.pop(key, None)
            return {"status": "ok", "active": False}
        client_ip = request.client.host if request.client else "127.0.0.1"
        expires_at = (
            datetime.now(timezone.utc) + timedelta(minutes=max(1, min(payload.minutes, 240)))
        ).replace(microsecond=0).isoformat()
        remote_devices[key] = {
            "device": payload.device,
            "ip": client_ip,
            "port": payload.port,
            "active": True,
            "expires_at": expires_at,
        }
        return {"status": "ok", "remote": remote_devices[key]}

    @app.post("/api/v1/device/trigger", dependencies=[Depends(verify_token)])
    def api_trigger_device(payload: TriggerDeviceRequest) -> dict[str, Any]:
        return trigger_remote_device(device=payload.device, action=payload.action)

    @app.get("/api/v1/device/queue", dependencies=[Depends(verify_token)])
    def list_device_queue(
        device: str | None = Query(default=None),
        status: str | None = Query(default="pending"),
    ) -> dict[str, Any]:
        items = storage.list_transfers(device=device, status=status)
        return {"count": len(items), "transfers": items}

    @app.post("/api/v1/device/queue/{transfer_id}/ack", dependencies=[Depends(verify_token)])
    def ack_device_transfer(transfer_id: int) -> dict[str, Any]:
        item = storage.mark_transfer_delivered(transfer_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Transfer item not found")
        return {"status": "ok", "transfer": item}

    @app.post("/api/v1/reading-stats/sync", dependencies=[Depends(verify_token)])
    def sync_reading_stats(payload: ReadingStatsSyncRequest) -> dict[str, Any]:
        result = storage.sync_reading_stats(
            device=payload.device,
            books=[b.model_dump() for b in payload.books],
            daily_rows=[d.model_dump() for d in payload.daily_rows],
        )
        return {"status": "ok", **result}

    @app.get("/api/v1/reading-stats/summary", dependencies=[Depends(verify_token)])
    def get_reading_stats_summary(
        year: int | None = Query(default=None),
        month: str | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        device: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return storage.get_reading_stats(
            year=year,
            month=month,
            start_date=start_date,
            end_date=end_date,
            device=device,
        )

    @app.post("/api/v1/reading-stats/mark-read", dependencies=[Depends(verify_token)])
    def mark_book_read_override(payload: ReadOverrideRequest) -> dict[str, Any]:
        try:
            res = storage.set_read_override(title=payload.title, is_read=payload.is_read)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @app.get("/api/v1/device/read-alerts", dependencies=[Depends(verify_token)])
    def list_device_read_alerts(device: str | None = Query(default=None)) -> dict[str, Any]:
        items = storage.find_read_books_on_device(device=device)
        return {"count": len(items), "books": items}

    @app.get("/api/v1/errors", dependencies=[Depends(verify_token)])
    def list_errors(limit: int = Query(default=100, ge=1, le=300)) -> dict[str, Any]:
        errors = storage.list_errors(limit=limit)
        return {"count": len(errors), "errors": errors}

    @app.post("/api/v1/errors", dependencies=[Depends(verify_token)])
    def report_error(payload: DeviceErrorRequest) -> dict[str, Any]:
        entry = storage.log_error(
            message=payload.message,
            level=payload.level,
            source=payload.source,
            device=payload.device,
            endpoint=payload.endpoint,
            status_code=payload.status_code,
            details=payload.details,
        )
        return {"status": "ok", "error": entry}

    @app.delete("/api/v1/errors", dependencies=[Depends(verify_token)])
    def clear_errors() -> dict[str, Any]:
        cleared = storage.clear_errors()
        return {"status": "ok", "cleared": cleared}

    @app.get("/opds")
    def opds_feed(request: Request, q: str | None = Query(default=None)) -> Response:
        bridge = get_calibre()
        if not bridge.status()["available"]:
            raise HTTPException(status_code=400, detail="Calibre library not available")
        base_url = str(request.base_url).rstrip("/")
        xml = bridge.render_opds_feed(base_url=base_url, query=q)
        return Response(content=xml, media_type="application/atom+xml;profile=opds-catalog; charset=utf-8")

    # --- Plugin OTA Wi-Fi Update Endpoints (ZIP + CRC-32 + SHA-256) ---

    PLUGIN_OTA_FILES = ("_meta.lua", "client.lua", "main.lua")

    def _build_plugin_package() -> dict[str, Any]:
        candidates = [
            Path(os.getenv("KONOTESIA_PLUGIN_DIR", "/plugin")),
            Path(__file__).resolve().parents[2] / "plugin" / "konotesia.koplugin",
        ]
        plugin_dir = next((p for p in candidates if (p / "main.lua").is_file()), None)
        if plugin_dir is None:
            raise HTTPException(status_code=404, detail="Plugin source directory not mounted")

        main_text = (plugin_dir / "main.lua").read_text(encoding="utf-8")
        m = re.search(r'PLUGIN_VERSION\s*=\s*"([^"]+)"', main_text)
        version = m.group(1) if m else "0.0.4.1"

        buf = io.BytesIO()
        included: list[str] = []
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname in PLUGIN_OTA_FILES:
                fpath = plugin_dir / fname
                if fpath.is_file():
                    zinfo = zipfile.ZipInfo(fname, date_time=(2026, 1, 1, 0, 0, 0))
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    zf.writestr(zinfo, fpath.read_bytes())
                    included.append(fname)
        zip_bytes = buf.getvalue()
        crc32_hex = f"{zlib.crc32(zip_bytes) & 0xFFFFFFFF:08x}"
        sha256_hex = hashlib.sha256(zip_bytes).hexdigest()
        return {
            "version": version,
            "files": included,
            "size": len(zip_bytes),
            "crc32": crc32_hex,
            "sha256": sha256_hex,
            "zip_bytes": zip_bytes,
        }

    GITHUB_REPO = os.getenv("KONOTESIA_GITHUB_REPO", "thementalcoding/KoNotesIA").strip()
    _gh_update_cache: dict[str, Any] = {"ts": 0.0, "data": None}

    @app.get("/api/v1/updates/check")
    def check_github_updates(force: bool = Query(default=False)) -> dict[str, Any]:
        """Check latest release on GitHub so Dashboard can notify when a new version is available."""
        import time

        now = time.time()
        if not force and _gh_update_cache["data"] is not None and (now - _gh_update_cache["ts"]) < 300:
            return _gh_update_cache["data"]
        current = "0.0.4.1"
        url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
        try:
            resp = httpx.get(
                url,
                headers={"Accept": "application/vnd.github+json", "User-Agent": f"KoNotesIA/{current}"},
                timeout=6.0,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "repo": GITHUB_REPO,
                    "current_version": current,
                    "error": f"GitHub HTTP {resp.status_code}",
                }
            data = resp.json()
            latest = str(data.get("tag_name") or "").lstrip("v").strip()
            result = {
                "ok": True,
                "repo": GITHUB_REPO,
                "current_version": current,
                "latest_version": latest,
                "update_available": bool(latest and latest != current),
                "release_url": data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest",
                "published_at": data.get("published_at") or "",
            }
            _gh_update_cache["ts"] = now
            _gh_update_cache["data"] = result
            return result
        except Exception as exc:
            return {
                "ok": False,
                "repo": GITHUB_REPO,
                "current_version": current,
                "error": str(exc),
            }

    @app.get("/api/v1/plugin/latest", dependencies=[Depends(verify_token)])
    def plugin_latest() -> dict[str, Any]:
        pkg = _build_plugin_package()
        return {
            "version": pkg["version"],
            "files": pkg["files"],
            "size": pkg["size"],
            "crc32": pkg["crc32"],
            "sha256": pkg["sha256"],
            "download_url": "/api/v1/plugin/download",
        }

    @app.get("/api/v1/plugin/download", dependencies=[Depends(verify_token)])
    def plugin_download() -> Response:
        pkg = _build_plugin_package()
        return Response(
            content=pkg["zip_bytes"],
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="konotesia-v{pkg["version"]}.zip"',
                "X-Plugin-Version": pkg["version"],
                "X-Plugin-CRC32": pkg["crc32"],
                "X-Plugin-SHA256": pkg["sha256"],
            },
        )

    if mcp_http_app is not None:
        app.mount("/mcp", mcp_http_app)

    return app


app = create_app()
