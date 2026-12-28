# KoNotesIA — Backlog & Roadmap

Resumen de funcionalidades completadas y próximos pasos para continuar el desarrollo del proyecto.

---

## Completado (v0.1 – v0.2.7)

### Plugin de KOReader (`plugin/konotesia.koplugin/` — v0.2.7)
- [x] Estructura compatible con KOReader (`_meta.lua`, `client.lua`, `main.lua`, validado con LuaJIT) con indicador visible de versión en el menú (**`KoNotesIA (v0.2.7)`** y **`Plugin version: v0.2.7`**).
- [x] **Actualización OTA directa desde GitHub Releases (v0.2.7)**: `Check for plugin update (Wi‑Fi)` consulta primero las releases públicas de `thementalcoding/KoNotesIA` en GitHub (con redirección HTTPS, validación CRC-32 + `unzip -t`, conservando `.env`, y respaldo automático al servidor local si GitHub no responde). Workflow automático `.github/workflows/release-plugin.yml` que empaqueta `konotesia.koplugin.zip` en cada tag `v*.*.*`.
- [x] **Sincronización instantánea del libro abierto + contador limpio (v0.2.5 – v0.2.6)**: al sincronizar subrayados (manual o remotamente), vuelca primero el libro abierto en memoria (`doc_settings:flush()`) para subir subrayados recién hechos sin cerrar el libro, usa notificación no bloqueante en modo remoto y separa el contador `synced` del de `moved` (evita avisos falsos de «moved 1» y re-escaneos innecesarios del catálogo).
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
- [x] Pestaña **Errores / Logs** con contador en vivo, origen (`server` / `kindle-api` / `kindle-plugin`), código HTTP, detalle completo, auto-refresco cada 6 s y botón de limpieza (v0.2.2).

### Integración IA (MCP) y Repositorio Público
- [x] Servidor **MCP** (`mcp 2.x`, Streamable HTTP en `/mcp/` y modo `stdio`) con `21` herramientas para Kindle (`list_device_books`, `list_device_folders`, `compare_calibre_vs_device`, `queue_book_for_device`, `queue_move_book_on_device`, `queue_delete_book_from_device` con candado Calibre + menú interactivo en el Kindle, `queue_delete_empty_folder`, `trigger_device_sync`, `list_pending_transfers`, `get_device_status`, `get_server_errors`), Calibre, subrayados y Obsidian.
- [x] Plantilla de skill ultraligera para agentes de IA (`docs/hermes-skill/SKILL.md`, v1.8.0) con confirmación obligatoria, comparación directa en 1 llamada, sincronización remota de subrayados (`action="highlights"`/`"all"`), diagnóstico por MCP sin token y sugerencia de carpeta por temática.
- [x] Actualización OTA del plugin por Wi‑Fi (`.zip` + CRC-32 + reinicio limpio) verificada en vivo en el Kindle hasta **`v0.2.7`** (ahora directamente desde GitHub Releases con respaldo local).
- [x] Repositorio Git inicializado (`main`), `.gitignore` completo, `README.md` público y auditoría de privacidad con 0 datos personales.

---

## Próximos pasos (Pendiente)

### Corto plazo
- [ ] **Acceso remoto fuera de casa con Tailscale Funnel**: activar `tailscale funnel --bg 8787` en el servidor y configurar la URL HTTPS + `KONOTESIA_API_TOKEN` en el plugin para que el Kindle sincronice solo desde cualquier Wi‑Fi externa (sin instalar Tailscale en el Kindle ni depender de compartir datos del móvil).
- [ ] **Probar menú flotante de borrado (`v0.2.4`) con Hermes**: pedirle a Hermes borrar 2 libros respaldados en Calibre, desmarcar 1 en el menú flotante del Kindle y confirmar que solo se elimina el marcado.
- [ ] **Botón de subida directa en el Dashboard**: añadir selector de archivo PDF/EPUB en el Dashboard conectado a `POST /api/v1/device/upload` para enviar documentos sueltos al Kindle sin pasar por Calibre.

### Mejoras futuras (v0.3+)
- [ ] **Sincronización avanzada con Obsidian Bases / Dataview**: incluir `totalPage`, `PagesRead`, `status` y modo de actualización no destructiva para no sobrescribir resúmenes personales existentes en las fichas de libros.
- [ ] **Seguimiento de libros leídos en Calibre**: etiquetar automáticamente en Calibre (`Leído`, `Leyendo`) según el progreso reportado por KOReader y armonizar categorías con las carpetas del Kindle.
- [ ] **Empaquetado para GitHub Releases**: script o GitHub Action que genere automáticamente el `.zip` de `konotesia.koplugin` y publique la imagen Docker en GHCR (`ghcr.io`).
- [ ] **Tests ampliados**: añadir tests específicos para `delete-folder` (vacía vs aviso no vacía), `/api/v1/plugin/latest` + `/download` (CRC-32), `/api/v1/device/upload`, `list_device_folders`, auto-cierre de transferencias y parser de autores.
