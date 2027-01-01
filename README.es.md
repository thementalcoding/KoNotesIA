# KoNotesIA

[🇬🇧 English](README.md) | 🇪🇸 **Español**

**KoNotesIA** conecta tu e-reader con **KOReader** (Kindle, Kobo, PocketBook, Android…), tu biblioteca de **Calibre**, tu bóveda de **Obsidian** y cualquier **agente de IA por MCP** (Hermes, Claude, Cursor…) en un servidor ligero con **Docker**.

## Funcionalidades

### 1. Plugin de KOReader (`plugin/konotesia.koplugin` — v0.0.4.1)
- Sincroniza subrayados y notas del libro actual (incluyendo subrayados recién hechos en memoria) o de todo tu historial (`Sync current book highlights`, `Sync all highlights in history`).
- Sube el **catálogo completo de libros** de tu e-reader en los **20 formatos compatibles con KOReader** (`pdf`, `epub`, `mobi`, `azw3`, `azw`, `fb2`, `cbz`, `cbr`, `djvu`, `txt`, `rtf`, `doc`, `docx`, `html`, `htm`, `md`, `chm`, `xps`, `pdb`, `prc`) y tus **estadísticas de lectura de KOReader** (`Sync reading statistics (Calendar)` desde `statistics.sqlite3`, también sincronizadas automáticamente al cerrar un libro o en remoto desde la IA/Dashboard).
- **Descarga automática, movimiento y borrado seguro** (`Download queued books`): descarga libros encolados desde Calibre o subida directa en la **subcarpeta exacta** que elijas, mueve libros entre carpetas conservando sus `.sdr` y tu historial, elimina carpetas vacías (con protección ante carpetas con archivos) o retira libros del dispositivo con menú interactivo de confirmación en el Kindle (solo si existen en Calibre) sin tocar Calibre ni perder tus subrayados, **refrescando automáticamente la pantalla de KOReader**.
- **Modo Remoto IA con temporizador (`Remote AI mode (timer)`)**: actívalo 5, 10, 30, 60 min o 2 horas para recibir acciones al instante mediante consulta saliente (supera el firewall del Kindle y funciona también desde fuera de casa); al finalizar el tiempo, detiene el modo remoto y apaga el Wi‑Fi automáticamente para ahorrar batería.
- **Actualización OTA directa desde GitHub Releases (`Check for plugin update (Wi‑Fi)`)**: comprueba primero las releases públicas de `thementalcoding/KoNotesIA` en GitHub (con respaldo automático a tu servidor local), pide confirmación en pantalla, valida la integridad con **CRC-32**, actualiza los archivos `.lua` sin tocar `.env`, borra el `.zip` temporal y ofrece reiniciar KOReader.
- **Configuración cómoda con `.env` o menú manual**: coloca un archivo `.env` en `konotesia.koplugin/.env` (a partir de `.env.example`) para no teclear URLs ni tokens largos en el e-reader, o edítalo desde **Herramientas → KoNotesIA**.
- Auto-sincronización opcional al cerrar un libro.

### 2. Dashboard Web (`http://<servidor>:8787/`)
- Indicadores de estado en vivo para **Kindle / KOReader**, **Calibre** y **clientes MCP**, con **auto-refresco cada 6 segundos**.
- **Configuración** con rutas del equipo (host) y autodetección automática de `metadata.db`.
- **Biblioteca Calibre y Kindle** paginada (50 libros/página) con buscador, filtro por categorías, detección automática **`✓ En Kindle`**, modal para elegir **formato (`EPUB`, `PDF`, `AZW3`…)** y **carpeta destino del Kindle**, y botón **`Quitar del Kindle`**.
- **Kindle & Cola** con estado en vivo (incluida la versión del plugin detectada), cola pendiente, **subida directa de archivos sueltos sin Calibre** (todos los formatos de KOReader), **explorador de documentos confinado a Documents** (solo lectura, sin acceso al sistema operativo), botón remoto de comprobación OTA, **gestión de carpetas del Kindle** (aviso y confirmación si una carpeta no está vacía) y catálogo paginado.
- **Subrayados** organizados por libro con tarjetas desplegables para leer cada cita y buscador global.
- **Estadísticas & Calendario** con **Reading Progress**, filtros de **Time Range** (año / rango personalizado), **detección de libros leídos en Obsidian** (badges de consulta/relectura), **Calendar View** mensual interactivo (minutos leídos por día, detalle de libros por jornada y rachas) y botón de sincronización remota con el Kindle.
- Panel **MCP & OPDS** con clientes conectados y bloques de configuración listos para copiar.
- Pestaña **Errores / Logs** con registro en vivo del servidor y del plugin del Kindle.

### 3. Puente con Calibre + OPDS + Obsidian
- Lee directamente `metadata.db` de Calibre sin instalar Calibre dentro del contenedor.
- Modo opcional de escritura de etiquetas/categorías para que tu IA organice tu biblioteca (cerrando Calibre Desktop antes de escribir).
- Catálogo **OPDS 1.2** nativo en `/opds` compatible con KOReader.
- Exportación automática de subrayados en **Markdown con frontmatter YAML** para **Obsidian** y almacenamiento deduplicado en SQLite.

### 4. Servidor MCP (`/mcp/` y `stdio` — 24 herramientas)
Herramientas expuestas para agentes de IA:
- **Kindle**: `list_device_books`, `browse_device_documents` *(explorador solo lectura confinado estrictamente a la carpeta Documents del Kindle)*, `list_device_folders`, `compare_calibre_vs_device`, `queue_book_for_device`, `upload_file_to_device` *(envío directo de cualquier archivo compatible con KOReader sin Calibre: PDF, EPUB, MOBI, AZW3, CBZ, TXT, MD, DOCX…)*, `queue_move_book_on_device`, `queue_delete_book_from_device` *(solo si el libro existe en Calibre; abre menú flotante con casillas en el Kindle para desmarcar o confirmar)*, `queue_delete_empty_folder`, `trigger_device_sync` (`download` | `catalog` | `highlights` | `stats` | `all` | `update_plugin`), `list_pending_transfers`, `get_device_status`, `get_server_errors`, `get_reading_stats` *(Reading Progress, Time Range, detección de leídos en Obsidian y Calendar View)*.
- **Calibre**: `calibre_status`, `calibre_list_books`, `calibre_get_book`, `calibre_list_tags`, `calibre_set_book_tags`.
- **Subrayados y Obsidian**: `list_books`, `get_book_highlights`, `search_highlights`, `get_recent_highlights`, `export_book_markdown`.

---

## Estructura del proyecto

```text
KoNotesIA/
├── .github/workflows/
│   └── release-plugin.yml          # Empaqueta konotesia.koplugin.zip al subir un tag v*.*.*
├── docker-compose.yml              # Despliegue listo con Docker
├── .env.example                    # Plantilla de configuración (copiar a .env)
├── docs/
│   └── hermes-skill/SKILL.md       # Skill ligera de ejemplo para agentes Hermes/MCP
├── plugin/
│   └── konotesia.koplugin/         # Plugin para copiar a koreader/plugins/
│       ├── _meta.lua
│       ├── client.lua
│       ├── main.lua
│       └── .env.example            # Plantilla opcional para el e-reader
└── server/                         # Servidor FastAPI + SQLite + Calibre + MCP + Dashboard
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

## 1. Levantar el servidor con Docker

```bash
cp .env.example .env
# Edita .env con tu KONOTESIA_API_TOKEN, ruta de Obsidian y carpeta de Calibre
docker compose up -d --build
```

Abre el Dashboard en `http://localhost:8787/` y aplica tu `KONOTESIA_API_TOKEN` arriba a la derecha si lo configuraste.

### Ejecutar pruebas del servidor

```bash
docker run --rm -v "$(pwd)/server/tests:/app/tests:ro" konotesia-server:latest python -m pytest -v /app/tests/test_server.py
```

---

## 2. Instalar el plugin en KOReader

1. Conecta tu e-reader por USB (o descarga `konotesia.koplugin.zip` desde [Releases](https://github.com/thementalcoding/KoNotesIA/releases/latest)).
2. Copia `plugin/konotesia.koplugin` dentro de `koreader/plugins/`.
3. *(Recomendado)* Copia `plugin/konotesia.koplugin/.env.example` a `plugin/konotesia.koplugin/.env` en tu e-reader y rellena tu `KONOTESIA_SERVER_URL`, `KONOTESIA_API_TOKEN`, `KONOTESIA_DEVICE_NAME` y `KONOTESIA_BOOKS_DIR`.
4. Expulsa el dispositivo, reinicia KOReader y abre **Herramientas (🔧) → KoNotesIA** (si tienes muchos plugins, aparece en la Página 2 del menú 🔧).
5. Pulsa **Test server connection** y después **Sync device library catalog** y **Sync all highlights in history**.

---

## 3. Acceso seguro desde fuera de casa (sin abrir puertos)

Los e-readers no suelen traer cliente VPN/Tailscale nativo. Para sincronizar desde cualquier Wi‑Fi sin abrir puertos en tu router:

- **Tailscale Funnel + API Token (recomendado)**:
  ```bash
  tailscale funnel --bg 8787
  ```
  Usa la URL HTTPS generada (`https://<tu-equipo>.<tu-tailnet>.ts.net`) junto con un `KONOTESIA_API_TOKEN` robusto en `.env` y en el plugin de KOReader.
- **Alternativa**: proxy inverso HTTPS (Caddy, Nginx, Cloudflare Tunnel) apuntando al puerto `8787` con `KONOTESIA_API_TOKEN` activo.

---

## 4. Conectar tu agente de IA por MCP

- **Streamable HTTP (Docker)**: `http://<tu-servidor>:8787/mcp/`
  - Ejemplo en **Hermes Agent** (`config.yaml`):
    ```yaml
    mcp_servers:
      konotesia:
        url: http://127.0.0.1:8787/mcp/
        enabled: true
    ```
  - Puedes copiar la skill ligera incluida en `docs/hermes-skill/SKILL.md`.
  - **Guía completa de instalación y configuración para agentes de IA (Hermes, OpenClaw, Claude, Cursor):** [docs/AGENTS_SETUP.md](docs/AGENTS_SETUP.md).
- **stdio (clientes locales)**:
  ```bash
  KONOTESIA_DATA_DIR=/ruta/data KONOTESIA_OBSIDIAN_DIR=/ruta/obsidian KONOTESIA_CALIBRE_DIR=/ruta/calibre python -m app.mcp_server
  ```
