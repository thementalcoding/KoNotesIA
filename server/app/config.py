from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Settings:
    host: str
    port: int
    api_token: str
    data_dir: Path
    obsidian_dir: Path | None
    obsidian_host_dir: str
    calibre_dir: Path | None
    calibre_host_dir: str
    calibre_write_enabled: bool
    mcp_enabled: bool
    obsidian_books_dir: Path | None = None
    obsidian_books_host_dir: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "konotesia.db"

    @property
    def config_file(self) -> Path:
        return self.data_dir / "config.json"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "data_dir": str(self.data_dir),
            "obsidian_dir": str(self.obsidian_dir) if self.obsidian_dir else "",
            "obsidian_host_dir": self.obsidian_host_dir,
            "obsidian_books_dir": str(self.obsidian_books_dir) if self.obsidian_books_dir else "",
            "obsidian_books_host_dir": self.obsidian_books_host_dir,
            "calibre_dir": str(self.calibre_dir) if self.calibre_dir else "",
            "calibre_host_dir": self.calibre_host_dir,
            "calibre_write_enabled": self.calibre_write_enabled,
            "mcp_enabled": self.mcp_enabled,
            "auth_required": bool(self.api_token),
        }

    def save_overrides(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "obsidian_dir": str(self.obsidian_dir) if self.obsidian_dir else "",
            "calibre_dir": str(self.calibre_dir) if self.calibre_dir else "",
            "calibre_write_enabled": self.calibre_write_enabled,
        }
        self.config_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _parse_optional_path(raw: str | None) -> Path | None:
    if not raw or not str(raw).strip():
        return None
    return Path(str(raw).strip()).resolve()


def _parse_bool(raw: str | bool | None, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    data_dir = Path(os.getenv("KONOTESIA_DATA_DIR", "./data")).resolve()
    obsidian_dir = _parse_optional_path(os.getenv("KONOTESIA_OBSIDIAN_DIR", ""))
    obsidian_books_dir = _parse_optional_path(os.getenv("KONOTESIA_OBSIDIAN_BOOKS_DIR", ""))
    calibre_dir = _parse_optional_path(os.getenv("KONOTESIA_CALIBRE_DIR", ""))
    calibre_write_enabled = _parse_bool(os.getenv("KONOTESIA_CALIBRE_WRITE", "false"), False)

    config_file = data_dir / "config.json"
    if config_file.is_file():
        try:
            saved = json.loads(config_file.read_text(encoding="utf-8"))
            if "obsidian_dir" in saved:
                obsidian_dir = _parse_optional_path(saved.get("obsidian_dir"))
            if "calibre_dir" in saved:
                calibre_dir = _parse_optional_path(saved.get("calibre_dir"))
            if "calibre_write_enabled" in saved:
                calibre_write_enabled = _parse_bool(saved.get("calibre_write_enabled"), False)
        except Exception:
            pass

    return Settings(
        host=os.getenv("KONOTESIA_HOST", "0.0.0.0"),  # nosec B104
        port=int(os.getenv("KONOTESIA_PORT", "8787")),
        api_token=os.getenv("KONOTESIA_API_TOKEN", "").strip(),
        data_dir=data_dir,
        obsidian_dir=obsidian_dir,
        obsidian_host_dir=os.getenv("KONOTESIA_OBSIDIAN_HOST_DIR", "").strip(),
        calibre_dir=calibre_dir,
        calibre_host_dir=os.getenv("KONOTESIA_CALIBRE_HOST_DIR", "").strip(),
        calibre_write_enabled=calibre_write_enabled,
        mcp_enabled=_parse_bool(os.getenv("KONOTESIA_MCP_ENABLED", "true"), True),
        obsidian_books_dir=obsidian_books_dir,
        obsidian_books_host_dir=os.getenv("KONOTESIA_OBSIDIAN_BOOKS_HOST_DIR", "").strip(),
    )
