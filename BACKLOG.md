# KoNotesIA — Backlog & Roadmap

Resumen de funcionalidades completadas y próximos pasos para continuar el desarrollo del proyecto.

---

## Completado (v0.0.1 – v0.0.4.1)

### Explorador confinado a Documents y OTA anti-bloqueo por CRC-32 (v0.0.4.1)
- [x] **Explorador de documentos confinado (`browse_device_documents` MCP + Dashboard Web)**: permite navegar en modo solo lectura únicamente por la carpeta de libros/PDFs sincronizada del Kindle (cero acceso a archivos del sistema operativo).
- [x] **Validación OTA reforzada por versión o CRC-32 + compilación Lua**: el plugin detecta actualizaciones aunque coincida el número de versión si cambia el `CRC-32`, comprueba `loadfile()` (sintaxis Lua) y marcadores de autenticidad de `KoNotesIA` antes de sustituir nada, conserva `.env`, borra el `.zip` temporal y soporta disparo remoto (`trigger_device_sync(action="update_plugin")` / botón en Dashboard).
- [x] **Blindaje de borrado MCP y menú de KOReader**: `queue_delete_book_from_device` exige `file_path` real existente en el catálogo sincronizado del Kindle (bloquea rutas vacías), `upload_file_to_device` valida cabecera PDF/ZIP y tamaño mínimo, y el menú flotante de confirmación en KOReader cierra de forma diferida con `pcall` + reporte automático de errores al Dashboard.
- [x] **Telemetría de versión del plugin** (`KoNotesIA-KOReader/0.0.4.1`) visible en el Dashboard y `get_device_status()`, **24 herramientas MCP**, **8/8 tests en verde**, skill de Hermes `v1.9.1`, READMEs bilingües y release pública `v0.0.4.1` en GitHub.

### Envío directo sin Calibre y soporte completo de formatos KOReader (v0.0.4)
- [x] **Herramienta MCP `upload_file_to_device`**: permite a Hermes (o cualquier agente MCP) enviar **cualquier archivo compatible con KOReader** (`pdf`, `epub`, `mobi`, `azw3`, `azw`, `fb2`, `cbz`, `cbr`, `djvu`, `txt`, `rtf`, `doc`, `docx`, `html`, `htm`, `md`, `chm`, `xps`, `pdb`, `prc`) directamente al Kindle **sin necesidad de que esté en Calibre** ni de convertir PDF a EPUB (acepta `content_base64`, `content_text`, `source_path` o `source_url`, con validación de extensión y límite de 100 MB).
- [x] **Subida directa desde el Dashboard Web**: nuevo bloque *Enviar archivo suelto al Kindle (sin Calibre)* en la pestaña **Kindle & Cola** con selector de archivo (todos los formatos KOReader) y carpeta destino.
- [x] **Plugin KOReader (`v0.0.4`)**: `EBOOK_EXTENSIONS` ampliado a los 20 formatos compatibles con KOReader para indexar también documentos enviados directamente.
- [x] **Skill de Hermes (`v1.9.0`)**: actualizada para usar `upload_file_to_device` directamente con cualquier formato KOReader sin exigir Calibre.

### Plugin de KOReader (`plugin/konotesia.koplugin/` — v0.0.1)
- [x] Estructura compatible con KOReader (`_meta.lua`, `client.lua`, `main.lua`, validado con LuaJIT) con indicador visible de versión en el menú (**`KoNotesIA (v0.0.1)`** y **`Plugin version: v0.0.1`**).
- [x] **Actualización OTA directa desde GitHub Releases**: `Check for plugin update (Wi‑Fi)` consulta primero las releases públicas de `thementalcoding/KoNotesIA` en GitHub (con redirección HTTPS, validación CRC-32 + `unzip -t`, conservando `.env`, y respaldo automático al servidor local si GitHub no responde). Workflow automático `.github/workflows/release-plugin.yml` que empaqueta `konotesia.koplugin.zip` en cada tag `v*.*.*`.
- [x] **Sincronización instantánea del libro abierto + contador limpio**: al sincronizar subrayados (manual o remotamente), vuelca primero el libro abierto en memoria (`doc_settings:flush()`) para subir subrayados recién hechos sin cerrar el libro, usa notificación no bloqueante en modo remoto y separa el contador `synced` del de `moved` (evita avisos falsos de «moved 1» y re-escaneos innecesarios del catálogo).
- [x] **Menú flotante interactivo de confirmación de borrado en el Kindle (v0.2.4)**: cuando Hermes solicita borrar uno o varios libros (verificando antes que existen en Calibre y conservando intactos los subrayados), el Kindle muestra un menú flotante con casillas `[✓]` / `[ ]` donde puedes desmarcar los que prefieras conservar y confirmar solo los seleccionados (o cancelar todos).
- [x] **Sincronización remota disparada por IA (v0.2.3)**: cuando Hermes llama a `trigger_device_sync(action="catalog"|"highlights"|"all")` en modo saliente, el servidor encola la acción (`sync_catalog`, `sync_highlights`, `sync_all`) y el Kindle la ejecuta automáticamente en ≤5 s sin intervención manual.
- [x] **Reporte de errores al servidor y motivo en pantalla (v0.2.2)**: cuando falla una descarga, movimiento o borrado en el Kindle, muestra el motivo concreto en pantalla y lo envía a `POST /api/v1/errors` para consultarlo en el Dashboard (con auto-refresco inteligente que evita `401` si no se introdujo token).
- [x] Cliente HTTP/HTTPS con autenticación opcional `Authorization: Bearer <token>`.
- [x] Configuración dual: carga automática desde archivo `.env` (`konotesia.koplugin/.env` o `settings/konotesia.env`, con plantilla `.env.example`) y ajustes manuales desde el menú **Herramientas → KoNotesIA**.
- [x] Prueba de conexión (`Test server connection`).
- [x] Sincronización de subrayados del libro abierto y de todo el historial (`Sync current book highlights`, `Sync all highlights in history`).
- [x] Auto-sincronización opcional al cerrar un libro (`Auto-sync when closing book`).
- [x] Sincronización del catálogo completo de libros del e-reader (`Sync device library catalog`).
- [x] Cola de descarga de libros desde Calibre o subida directa hacia una **subcarpeta elegida** (`target_folder`), **movimiento seguro entre carpetas** (`queue_move_book_on_device`, moviendo libro + `.sdr` y actualizando `ReadHistory` sin perder notas ni progreso), **borrado seguro de libros** (exclusivo del Dashboard) y **eliminación segura de carpetas** (borra carpetas vacías; rechaza carpetas con contenido salvo confirmación explícita).
- [x] **Refresco automático de pantalla en KOReader**: tras cualquier descarga, movimiento o borrado, fuerza `FileManager.instance:onRefresh()` y redibujado de la UI para ver el cambio al instante.
- [x] **Modo Remoto IA con temporizador (`Remote AI mode (timer)`)**: 5 min, 10 min, 30 min, 60 min o 2 horas; usa **consulta saliente** cada 5 segundos *solo* mientras dura el temporizador (supera el firewall del Kindle y funciona también desde fuera de casa con Tailscale Funnel) y apaga el Wi‑Fi automáticamente al terminar el tiempo.
- [x] **Actualización OTA del plugin por Wi‑Fi (`Check for plugin update (Wi‑Fi)`)**: descarga `.zip` desde el servidor, muestra cartel de confirmación, valida **CRC-32** completo + integridad interna (`unzip -t`), sustituye los archivos `.lua` conservando `.env`, borra el `.zip` automáticamente y ofrece reiniciar KOReader.

### Servidor independiente y Docker (`server/`, `docker-compose.yml`)
- [x] Servidor FastAPI ligero empaquetado en Docker (`python:3.12-slim`) con `HEALTHCHECK`, montaje de solo lectura de `./plugin/konotesia.koplugin:/plugin:ro` y `docker-compose.yml`.
- [x] Almacenamiento local en SQLite (`data/konotesia.db`, excluido en `.gitignore`) con deduplicación automática de subrayados por hash.
- [x] Exportación automática de subrayados a Markdown con frontmatter YAML para **Obsidian**.
- [x] Parser automático de título y autor para libros del e-reader que aún no tienen carpeta `.sdr`.
- [x] Puente directo con biblioteca de **Calibre** (`metadata.db`): lectura de libros, autores, formatos, etiquetas/categorías y modo opcional de escritura segura de etiquetas.
- [x] Catálogo **OPDS 1.2** en `/opds` y descarga directa de formatos (`/api/v1/calibre/books/{id}/download/{fmt}`).
- [x] Subida directa de archivos sueltos (PDF/EPUB) sin Calibre (`/api/v1/device/upload`) con resolución insensible a mayúsculas/minúsculas en Linux para evitar errores 404 en nombres con mayúsculas (v0.2.2).
- [x] **Sistema unificado de registro de errores y logs (v0.2.2)**: tabla SQLite `error_logs` (últimos 300 eventos), captura automática de errores HTTP 4xx/5xx y excepciones en middleware, y endpoints `GET/POST/DELETE /api/v1/errors`.
- [x] Cola de transferencia, movimiento, borrado seguro de libros y borrado seguro de carpetas (`/api/v1/device/queue`, `/api/v1/device/queue/move`, `/api/v1/device/queue/delete`, `/api/v1/device/queue/delete-folder`, `/api/v1/device/folders`), con cierre automático de transferencias `pending` al aparecer el libro en el catálogo.
- [x] Endpoints OTA del plugin (`/api/v1/plugin/latest` y `/api/v1/plugin/download`) generando `.zip` determinista en memoria con CRC-32 y SHA-256 (sin incluir nunca `.env`).
- [x] Registro remoto del e-reader (`/api/v1/device/remote`) y soporte inmediato para modo saliente (`port = 0`) sin bloqueos de timeout.
- [x] Batería de pruebas automatizadas (`server/tests/test_server.py`).

### Dashboard Web (`server/app/dashboard.html`)
- [x] Indicadores de estado en vivo para **Kindle / KOReader**, **Calibre** y **clientes MCP**, con **auto-refresco cada 6 segundos** cuando la pestaña está abierta.
- [x] Pestaña **Configuración** mostrando rutas reales del equipo (host) y rutas internas de Docker en desplegable avanzado.
- [x] Pestaña **Biblioteca Calibre y Kindle** con paginación (50/página), búsqueda, filtro por categoría, detección **`✓ En Kindle`**, modal selector de **formato (`EPUB`, `PDF`, `AZW3`…)** + **carpeta destino**, y botón **`Quitar del Kindle`**.
- [x] Pestaña **Kindle & Cola** con estado del dispositivo, cola pendiente, bloque **Carpetas en el Kindle** (eliminación de carpetas vacías o aviso + confirmación si contienen archivos) y catálogo paginado con borrado seguro.
- [x] Pestaña **Subrayados** con libros en acordeón desplegable para leer citas en el sitio y buscador global.
- [x] Pestaña **MCP & OPDS** con telemetría de clientes IA conectados y bloques de configuración listos para copiar.
- [x] Pestaña **Errores / Logs** con contador en vivo, origen (`server` / `kindle-api` / `kindle-plugin`), código HTTP, detalle completo, auto-refresco cada 6 s y botón de limpieza.
- [x] **Comprobador de actualizaciones de GitHub en la cabecera** (`GET /api/v1/updates/check`, caché 5 min): avisa en el Dashboard cuando se publica una nueva release en GitHub.

### Integración IA (MCP), Seguridad CI y Repositorio Público
- [x] Servidor **MCP** (`mcp 2.x`, Streamable HTTP en `/mcp/` y modo `stdio`) con `21` herramientas para Kindle (`list_device_books`, `list_device_folders`, `compare_calibre_vs_device`, `queue_book_for_device`, `queue_move_book_on_device`, `queue_delete_book_from_device` con candado Calibre + menú interactivo en el Kindle, `queue_delete_empty_folder`, `trigger_device_sync`, `list_pending_transfers`, `get_device_status`, `get_server_errors`), Calibre, subrayados y Obsidian.
- [x] Plantilla de skill ultraligera para agentes de IA (`docs/hermes-skill/SKILL.md`, v1.8.0) y guía completa para cualquier agente (`docs/AGENTS_SETUP.md`: Hermes, OpenClaw, Claude, Cursor).
- [x] Documentación bilingüe (`README.md` en inglés + `README.es.md` en español), publicación en GitHub (`thementalcoding/KoNotesIA`) y primera release oficial **`v0.0.1`** verificada OTA en el Kindle.
- [x] **Seguridad y CI en GitHub**: rama `main` protegida con `CODEOWNERS` (`@thementalcoding`), `.github/workflows/ci-security.yml` (`pytest`, Bandit SAST, `pip-audit`, LuaJIT + guardia anti-ofuscación/exfiltración, Gitleaks y Docker build), `dependabot.yml`, `PULL_REQUEST_TEMPLATE.md` y `SECURITY.md`.

---

## Próximos pasos (v0.0.2+)

### Corto plazo
- [x] **Detección de libros ya leídos en Obsidian / consultas puntuales (Issue #11)**: cruce automático de `device_books` y `reading_stat_books` con fichas leídas en Obsidian (`KONOTESIA_OBSIDIAN_BOOKS_DIR`, `PagesRead >= totalPage`, `Lista Maestra`), histórico Kindle y marca manual (`POST /api/v1/reading-stats/mark-read`); badges compactos **`✓ Leído`** + **`🔍 %`** (consulta) / **`↻ %`** (relectura) en *Estadísticas & Calendario*, aviso **`✓ Leído en Obsidian`** en *Kindle & Cola*, y herramientas MCP `list_read_books_on_device` + `mark_book_as_read`.
- [x] **Sincronización automática de Reading Statistics de KOReader (`statistics.sqlite3`) → Dashboard y MCP (v0.0.2)**:
  - Sincronización automática (al cerrar libro, manual y remota vía IA) desde `plugin/konotesia.koplugin` de `statistics.sqlite3` (`book` + `page_stat_data` agregados por día).
  - Nueva pestaña **Estadísticas & Calendario** en el Dashboard con **Reading Progress**, **Time Range** y **Calendar View** interactivo + rachas.
  - Nueva herramienta MCP `get_reading_stats` para consultar libros leídos por año/mes/rango desde Hermes o cualquier cliente IA.
- [ ] **Acceso remoto fuera de casa con Tailscale Funnel**: activar `tailscale funnel --bg 8787` en el servidor y configurar la URL HTTPS + `KONOTESIA_API_TOKEN` en el plugin para que el Kindle sincronice solo desde cualquier Wi‑Fi externa (sin instalar Tailscale en el Kindle ni depender de compartir datos del móvil).
- [ ] **Probar integración MCP con OpenClaw** (actualmente validada en uso diario con Hermes) y documentar cualquier ajuste específico.
- [ ] **Botón de subida directa en el Dashboard**: añadir selector de archivo PDF/EPUB en el Dashboard conectado a `POST /api/v1/device/upload` para enviar documentos sueltos al Kindle sin pasar por Calibre.
- [ ] **Revisar y fusionar PRs de Dependabot** de dependencias seguras en `server/` y GitHub Actions.

### Mejoras futuras (v0.1+)
- [ ] **Sincronización avanzada con Obsidian Bases / Dataview**: incluir `totalPage`, `PagesRead`, `status` y modo de actualización no destructiva para no sobrescribir resúmenes personales existentes en las fichas de libros.
- [ ] **Seguimiento de libros leídos en Calibre**: etiquetar automáticamente en Calibre (`Leído`, `Leyendo`) según el progreso reportado por KOReader y armonizar categorías con las carpetas del Kindle.
- [ ] **Publicación automática de imagen Docker en GHCR (`ghcr.io`)** junto a cada release en GitHub.
- [ ] **Tests ampliados**: añadir tests específicos para `delete-folder` (vacía vs aviso no vacía), `/api/v1/plugin/latest` + `/download` (CRC-32), `/api/v1/updates/check`, `/api/v1/device/upload`, `list_device_folders` y `get_device_status`/`get_server_errors`.
