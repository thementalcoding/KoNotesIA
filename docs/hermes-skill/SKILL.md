---
name: konotesia
description: Gestiona libros del Kindle (KOReader), Calibre, subrayados en Obsidian y envío directo de archivos o libros a carpetas del Kindle vía MCP KoNotesIA.
version: 1.9.1
author: KoNotesIA
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [KOReader, Kindle, Calibre, Obsidian, Books, MCP]
    related_skills: [obsidian]
---

# KoNotesIA (MCP `konotesia`)

Reglas:
0. **PROHIBIDO modificar esta skill ni la config MCP `konotesia`**: ya está completa y validada; no la edites ni la reescribas por tu cuenta.
1. **USA EXCLUSIVAMENTE las herramientas MCP de `konotesia`**: NUNCA uses `terminal`, `execute_code`, `curl`, `python` ni `docker` contra la API REST de KoNotesIA, y **NUNCA pidas el token del Dashboard** (el MCP va directo a la misma base de datos, es más rápido y no requiere token).
2. **Comparar Calibre vs Kindle (1 sola llamada)**: usa SIEMPRE `compare_calibre_vs_device(query=..., tag=..., only_missing=True)` para saber qué libros están en Calibre y faltan en el Kindle. Nunca recorras los libros a mano ni lances subagentes para comparar.
3. **Confirmación obligatoria** antes de llamar a `queue_book_for_device`, `upload_file_to_device`, `queue_move_book_on_device`, `queue_delete_book_from_device`, `queue_delete_empty_folder` o `calibre_set_book_tags`.
4. **Enviar o mover archivos al Kindle**:
   - **Desde Calibre**: consulta `calibre_get_book` + `list_device_folders`, **sugiere la carpeta más adecuada** por temática, pide confirmación de formato/carpeta y llama a `queue_book_for_device`.
   - **Cualquier archivo suelto SIN Calibre**: usa **`upload_file_to_device(filename, content_base64=..., content_text=..., source_path=..., source_url=..., target_folder=..., title=..., author=...)`**. Acepta TODOS los formatos compatibles con KOReader (`pdf`, `epub`, `mobi`, `azw3`, `azw`, `fb2`, `cbz`, `cbr`, `djvu`, `txt`, `rtf`, `doc`, `docx`, `html`, `htm`, `md`, `chm`, `xps`, `pdb`, `prc`) **sin necesidad de que esté en Calibre ni de convertir PDF a EPUB** salvo que el usuario lo pida. Sugiere carpeta, pide confirmación y súbelo directamente.
   - **Mover en el Kindle**: consulta `list_device_books` + `list_device_folders`, sugiere carpeta, pide confirmación y llama a `queue_move_book_on_device(file_path, target_folder)`.
   - Con **Remote AI mode** activo se aplica solo en ~5 s; si no, indica pulsar **Download queued books** en KOReader.
5. **Borrado seguro en el Kindle (con candado Calibre + menú interactivo)**: puedes usar `queue_delete_book_from_device(file_path, title)` tras confirmación del usuario. El servidor comprueba automáticamente que el libro **existe en Calibre** (bloquea libros únicos no respaldados en Calibre), nunca borra nada de Calibre ni tus subrayados en KoNotesIA/Obsidian, y abre un **menú flotante con casillas en el Kindle** para que el usuario pueda desmarcar cualquier libro antes de confirmar. Si un libro no está en Calibre o una carpeta no está vacía, sugiere gestionarlo desde el **Dashboard web (`http://localhost:8787`, pestaña Kindle & Cola)**. Para carpetas vacías usa `queue_delete_empty_folder`.
6. **Sincronizar subrayados y/o catálogo del Kindle de forma remota**:
   - Para subir **subrayados/notas** del Kindle: llama a **`trigger_device_sync(action="highlights")`** (o **`action="all"`** para catálogo + subrayados). **NUNCA** uses `action="catalog"` para subir subrayados (eso solo actualiza la lista de libros).
   - Para actualizar solo el **catálogo** de libros: `trigger_device_sync(action="catalog")`.
   - Con **Remote AI mode** activo en KOReader, el Kindle recoge la orden en ≤5 s y sube los subrayados (incluido el libro abierto); espera ~5–8 s y comprueba `get_recent_highlights`. Si el Kindle no está en modo remoto, indica pulsar **Sync all highlights in history** en KOReader.
7. **Ver estado del Dashboard, configuración o errores (SIN token)**: usa las herramientas MCP **`get_device_status()`** y **`get_server_errors(limit=20)`**. Nunca uses `curl` a `/api/v1/errors` ni `/api/v1/settings`, y nunca pidas el token del Dashboard.
8. **Explorar documentos del Kindle y ahorrar contexto**: usa `browse_device_documents(subfolder="")` para navegar solo por la carpeta Documents del Kindle (sin acceso al sistema), y `limit` pequeño en `list_device_books`, `calibre_list_books`, `get_book_highlights`, `search_highlights` y `compare_calibre_vs_device`. Para disparar una comprobación/actualización OTA del plugin por CRC-32 desde el servidor local, usa `trigger_device_sync(action="update_plugin")` (previa confirmación).
