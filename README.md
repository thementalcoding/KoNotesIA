# KoNotesIA

🇬🇧 **English** | [🇪🇸 Español](README.es.md)

**KoNotesIA** connects your **KOReader** e-reader (Kindle, Kobo, PocketBook, Android…), your **Calibre** library, your **Obsidian** vault, and any **MCP-compatible AI agent** (Hermes, Claude, Cursor…) in a lightweight self-hosted **Docker** server.

## Features

### 1. KOReader Plugin (`plugin/konotesia.koplugin` — v0.0.4.1)
- Syncs highlights and notes from the currently open book (including unsaved in-memory highlights) or your entire reading history (`Sync current book highlights`, `Sync all highlights in history`).
- Uploads your e-reader's **complete book catalog** across all 20 KOReader-compatible formats (`pdf`, `epub`, `mobi`, `azw3`, `azw`, `fb2`, `cbz`, `cbr`, `djvu`, `txt`, `rtf`, `doc`, `docx`, `html`, `htm`, `md`, `chm`, `xps`, `pdb`, `prc`) and **KOReader Reading Statistics** (`Sync reading statistics (Calendar)` from `statistics.sqlite3`, also synced automatically on book close and remotely via AI).
- **Automated download, safe folder moves, and protected deletion** (`Download queued books`): downloads books queued from Calibre or direct upload into your chosen **target subfolder**, moves books between folders while preserving `.sdr` sidecars and `ReadHistory`, deletes empty folders safely, and supports interactive checkbox deletion on the e-reader (only for books backed up in Calibre, never touching Calibre or your highlights), **automatically refreshing the KOReader UI**.
- **Remote AI Mode with timer (`Remote AI mode (timer)`)**: enable for 5, 10, 30, 60 min or 2 hours to execute AI-triggered actions within ~5 s using outbound polling (works behind the Kindle firewall and remotely over Tailscale Funnel); automatically disables Wi‑Fi when the timer expires to save battery.
- **Direct Wi‑Fi OTA updates from GitHub Releases (`Check for plugin update (Wi‑Fi)`)**: checks `thementalcoding/KoNotesIA` GitHub Releases first (with automatic fallback to your local KoNotesIA server), verifies **CRC-32** and ZIP integrity, updates `.lua` files while preserving `.env`, deletes the temporary `.zip`, and prompts to restart KOReader.
- **Easy `.env` or menu configuration**: place `konotesia.koplugin/.env` (from `.env.example`) to avoid typing long URLs or tokens on the e-reader, or configure manually under **Tools → KoNotesIA**.
- Optional auto-sync when closing a book.

### 2. Web Dashboard (`http://<server>:8787/`)
- Live status indicators for **Kindle / KOReader**, **Calibre**, and **MCP clients**, with **6-second auto-refresh**.
- **Settings** showing real host paths and automatic `metadata.db` detection.
- **Calibre & Kindle Library** paginated view (50 books/page) with search, tag/category filter, **`✓ On Kindle`** detection, format selector modal (`EPUB`, `PDF`, `AZW3`…) + **target folder**, and **`Remove from Kindle`**.
- **Kindle & Queue** tab with live device activity (including detected plugin version), pending queue, **direct standalone file upload (no Calibre needed)** for all 20 KOReader formats, **Documents-only file explorer** (read-only, strictly confined to Kindle Documents), remote OTA plugin check button, **folder management**, and paginated device catalog.
- **Highlights** grouped by book with expandable cards and global full-text search.
- **Statistics & Calendar** tab with **Reading Progress**, **Time Range** filters (year / custom dates), **Obsidian read-book detection** (compact reference/reread badges), interactive monthly **Calendar View** (daily reading minutes, books read per day, and streaks), and one-click remote Kindle sync.
- **MCP & OPDS** panel with connected AI clients and ready-to-copy config snippets.
- **Errors / Logs** tab with live server and Kindle plugin error reporting.

### 3. Calibre Bridge + OPDS + Obsidian
- Reads Calibre's `metadata.db` directly without installing Calibre inside Docker.
- Optional tag-writing mode so your AI can organize library categories (close Calibre Desktop before writing).
- Native **OPDS 1.2** catalog at `/opds` compatible with KOReader.
- Automatic Markdown export with YAML frontmatter for **Obsidian** and deduplicated SQLite storage.

### 4. MCP Server (`/mcp/` and `stdio` — 24 tools)
Tools exposed for AI agents:
- **Kindle**: `list_device_books`, `browse_device_documents` *(read-only explorer strictly jailed to Kindle Documents)*, `list_device_folders`, `compare_calibre_vs_device`, `queue_book_for_device`, `upload_file_to_device` *(direct upload of any KOReader-compatible file without Calibre: PDF, EPUB, MOBI, AZW3, CBZ, TXT, MD, DOCX…)*, `queue_move_book_on_device`, `queue_delete_book_from_device` *(Calibre-verified + interactive Kindle checkbox menu)*, `queue_delete_empty_folder`, `trigger_device_sync` (`download` | `catalog` | `highlights` | `stats` | `all` | `update_plugin`), `list_pending_transfers`, `get_device_status`, `get_server_errors`, `get_reading_stats` *(Reading Progress, Time Range, Obsidian read-book detection & Calendar View)*.
- **Calibre**: `calibre_status`, `calibre_list_books`, `calibre_get_book`, `calibre_list_tags`, `calibre_set_book_tags`.
- **Highlights & Obsidian**: `list_books`, `get_book_highlights`, `search_highlights`, `get_recent_highlights`, `export_book_markdown`.

---

## Project Structure

```text
KoNotesIA/
├── .github/workflows/
│   └── release-plugin.yml          # Auto-builds konotesia.koplugin.zip on v*.*.* tags
├── docker-compose.yml              # Ready-to-run Docker deployment
├── .env.example                    # Config template (copy to .env)
├── docs/
│   └── hermes-skill/SKILL.md       # Lightweight skill template for Hermes/MCP agents
├── plugin/
│   └── konotesia.koplugin/         # Copy into koreader/plugins/
│       ├── _meta.lua
│       ├── client.lua
│       ├── main.lua
│       └── .env.example            # Optional e-reader config template
└── server/                         # FastAPI + SQLite + Calibre + MCP + Dashboard
    ├── Dockerfile
    ├── requirements.txt
    ├── app/
    │   ├── api.py
    │   ├── calibre.py
    │   ├── config.py
    │   ├── dashboard.html
    │   ├── mcp_server.py
    │   └── storage.py
    └── tests/
        └── test_server.py
```

---

## 1. Start the Server with Docker

```bash
cp .env.example .env
# Edit .env with your KONOTESIA_API_TOKEN, Obsidian path, and Calibre directory
docker compose up -d --build
```

Open the Dashboard at `http://localhost:8787/` and enter your `KONOTESIA_API_TOKEN` in the top-right corner if configured.

### Run Server Tests

```bash
docker run --rm -v "$(pwd)/server/tests:/app/tests:ro" konotesia-server:latest python -m pytest -v /app/tests/test_server.py
```

---

## 2. Install the Plugin in KOReader

1. Connect your e-reader via USB (or download `konotesia.koplugin.zip` from [Releases](https://github.com/thementalcoding/KoNotesIA/releases/latest)).
2. Copy `plugin/konotesia.koplugin` into `koreader/plugins/`.
3. *(Recommended)* Copy `plugin/konotesia.koplugin/.env.example` to `plugin/konotesia.koplugin/.env` on your e-reader and fill in `KONOTESIA_SERVER_URL`, `KONOTESIA_API_TOKEN`, `KONOTESIA_DEVICE_NAME`, and `KONOTESIA_BOOKS_DIR`.
4. Eject, restart KOReader, and open **Tools (🔧) → KoNotesIA**.
5. Tap **Test server connection**, then **Sync device library catalog** and **Sync all highlights in history**.

---

## 3. Secure Remote Access (No Open Ports)

Most e-readers do not include a native VPN/Tailscale client. To sync from any Wi‑Fi without opening router ports:

- **Tailscale Funnel + API Token (recommended)**:
  ```bash
  tailscale funnel --bg 8787
  ```
  Use the generated HTTPS URL (`https://<your-host>.<your-tailnet>.ts.net`) together with a strong `KONOTESIA_API_TOKEN` in `.env` and in the KOReader plugin.
- **Alternative**: HTTPS reverse proxy (Caddy, Nginx, Cloudflare Tunnel) pointing to port `8787` with `KONOTESIA_API_TOKEN` enabled.

---

## 4. Connect Your AI Agent via MCP

- **Streamable HTTP (Docker)**: `http://<your-server>:8787/mcp/`
  - Example for **Hermes Agent** (`config.yaml`):
    ```yaml
    mcp_servers:
      konotesia:
        url: http://127.0.0.1:8787/mcp/
        enabled: true
    ```
  - You can copy the lightweight skill template from `docs/hermes-skill/SKILL.md`.
  - **Full step-by-step setup guide for AI agents (Hermes, OpenClaw, Claude, Cursor):** [docs/AGENTS_SETUP.md](docs/AGENTS_SETUP.md).
- **stdio (local clients)**:
  ```bash
  KONOTESIA_DATA_DIR=/path/data KONOTESIA_OBSIDIAN_DIR=/path/obsidian KONOTESIA_CALIBRE_DIR=/path/calibre python -m app.mcp_server
  ```
