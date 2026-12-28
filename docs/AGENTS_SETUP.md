# AI Agent Setup Guide — KoNotesIA (Hermes, OpenClaw, Claude, Cursor)

> Complete, machine-friendly instructions for any autonomous AI agent (**Hermes**, **OpenClaw**, **Claude Code**, **Cursor**, etc.) to deploy, configure, and operate **KoNotesIA** end-to-end.

---

## 1. Prerequisites

- **Docker** + **Docker Compose** on the host machine.
- An e-reader running **KOReader** (Kindle, Kobo, PocketBook, Android…).
- *(Optional)* A **Calibre** library directory containing `metadata.db`.
- *(Optional)* An **Obsidian** vault folder where Markdown highlight notes will be exported.

---

## 2. Clone & Configure the Server

```bash
git clone https://github.com/thementalcoding/KoNotesIA.git
cd KoNotesIA
cp .env.example .env
```

Edit `.env` (never commit `.env`; it is already in `.gitignore`):

| Variable | Description | Example |
|---|---|---|
| `KONOTESIA_API_TOKEN` | Strong random Bearer token for REST API, Dashboard, and KOReader | `openssl rand -hex 24` |
| `KONOTESIA_OBSIDIAN_HOST_DIR` | Host path to export Markdown highlights | `/path/to/Obsidian/Books` |
| `KONOTESIA_CALIBRE_HOST_DIR` | Host path to Calibre library (`metadata.db`) | `/path/to/Calibre Library` |
| `KONOTESIA_CALIBRE_WRITE` | `false` (read-only, recommended) or `true` (tag editing) | `false` |
| `KONOTESIA_PORT` | HTTP port for Dashboard, REST API, OPDS, and MCP | `8787` |

Start and verify the container:

```bash
docker compose up -d --build
curl -fsS http://127.0.0.1:8787/health
```

Expected response: `{"status":"ok","service":"konotesia","version":"0.0.1",...}`.

---

## 3. Install the KOReader Plugin on the E-Reader

1. Download `konotesia.koplugin.zip` from [GitHub Releases](https://github.com/thementalcoding/KoNotesIA/releases/latest) (or copy `plugin/konotesia.koplugin/` from this repo).
2. Place the folder at `<e-reader>/koreader/plugins/konotesia.koplugin/`.
3. Copy `plugin/konotesia.koplugin/.env.example` → `konotesia.koplugin/.env` and set:
   ```dotenv
   KONOTESIA_SERVER_URL=http://<server-lan-ip>:8787
   KONOTESIA_API_TOKEN=<same token as server .env>
   KONOTESIA_DEVICE_NAME=Kindle
   KONOTESIA_BOOKS_DIR=/mnt/us/documents/KoReaderDocs
   ```
4. Restart KOReader → **Tools (🔧) → KoNotesIA**:
   - Tap **Test server connection**.
   - Tap **Sync device library catalog** and **Sync all highlights in history**.
   - Enable **Remote AI mode (timer)** whenever you want the AI agent to push books or pull highlights automatically (≤5 s).
5. **OTA updates:** tapping **Check for plugin update (Wi‑Fi)** checks GitHub Releases (`thementalcoding/KoNotesIA`) first (with automatic fallback to the local server), validates CRC-32 + ZIP integrity, preserves `.env`, and prompts to restart KOReader.

---

## 4. Connect Any AI Agent via MCP

KoNotesIA exposes **21 MCP tools** over **Streamable HTTP** (`http://127.0.0.1:8787/mcp/`) and **stdio** — **no Dashboard Bearer token is required for MCP**.

### A. Hermes Agent (`config.yaml`)
```yaml
mcp_servers:
  konotesia:
    url: http://127.0.0.1:8787/mcp/
    enabled: true
```
Copy `docs/hermes-skill/SKILL.md` into your Hermes skills directory (`skills/note-taking/konotesia/SKILL.md`) and restart `hermes-gateway`.

### B. OpenClaw / Claude Desktop / Cursor / Generic MCP Clients
- **Streamable HTTP URL:** `http://127.0.0.1:8787/mcp/` (or `http://<host-ip>:8787/mcp/`).
- **Stdio fallback:**
  ```bash
  KONOTESIA_DATA_DIR=/path/to/KoNotesIA/data \
  KONOTESIA_OBSIDIAN_DIR=/path/to/Obsidian/Books \
  KONOTESIA_CALIBRE_DIR=/path/to/Calibre \
  python -m app.mcp_server
  ```

---

## 5. Essential Rules for AI Agents Operating KoNotesIA

1. **Always use MCP tools** — never `curl` `/api/v1/*` and never ask the user for the Dashboard Bearer token.
2. **Syncing highlights vs catalog:**
   - Upload highlights (including the currently open book): `trigger_device_sync(action="highlights")` or `action="all"`.
   - Refresh book list only: `trigger_device_sync(action="catalog")`.
3. **Diagnostics without token:** use `get_device_status()` and `get_server_errors(limit=20)`.
4. **Always ask for user confirmation** before `queue_book_for_device`, `queue_move_book_on_device`, `queue_delete_book_from_device`, `queue_delete_empty_folder`, or `calibre_set_book_tags`.
5. **Compare Calibre vs e-reader in 1 call:** use `compare_calibre_vs_device(query=..., tag=..., only_missing=True)`.

---

## 6. Remote Access Outside Home LAN (Optional)

```bash
tailscale funnel --bg 8787
```
Set `KONOTESIA_SERVER_URL=https://<your-host>.<your-tailnet>.ts.net` in `konotesia.koplugin/.env` with a strong `KONOTESIA_API_TOKEN`.

---

## 7. Security & Privacy Checklist Before Publishing or Deploying

- Never commit `.env`, `data/`, `notes/`, `calibre/`, `*.db`, or `konotesia.koplugin/.env`.
- Keep `KONOTESIA_CALIBRE_WRITE=false` unless you explicitly want the AI to modify Calibre tags (close Calibre Desktop first).
- Always run server tests after changes:
  ```bash
  docker run --rm -v "$(pwd)/server/tests:/app/tests:ro" konotesia-server:latest python -m pytest -v /app/tests/test_server.py
  ```
