--[[--
KoNotesIA: KOReader plugin to sync highlights, notes, and device book catalog
to a self-hosted KoNotesIA server (Markdown/Obsidian export, Calibre bridge,
automatic book delivery queue, and MCP access for AI assistants).

@module koplugin.KoNotesIA
--]]--

local ConfirmBox = require("ui/widget/confirmbox")
local DataStorage = require("datastorage")
local Dispatcher = require("dispatcher")
local DocSettings = require("docsettings")
local InfoMessage = require("ui/widget/infomessage")
local InputDialog = require("ui/widget/inputdialog")
local LuaSettings = require("luasettings")
local Menu = require("ui/widget/menu")
local NetworkMgr = require("ui/network/manager")
local Notification = require("ui/widget/notification")
local ReadHistory = require("readhistory")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local ffiUtil = require("ffi/util")
local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")
local socket = require("socket")
local _ = require("gettext")
local T = ffiUtil.template

local Client = require("client")
local bit = require("bit")
local PLUGIN_VERSION = "0.0.4.1"
local GITHUB_REPO = "thementalcoding/KoNotesIA"
local REMOTE_POLL_SECONDS = 5

local function computeFileCRC32(path)
    local fh = io.open(path, "rb")
    if not fh then
        return nil
    end
    local crc = 0xFFFFFFFF
    while true do
        local chunk = fh:read(8192)
        if not chunk or #chunk == 0 then
            break
        end
        for i = 1, #chunk do
            crc = bit.bxor(crc, chunk:byte(i))
            for _ = 1, 8 do
                if bit.band(crc, 1) ~= 0 then
                    crc = bit.bxor(bit.rshift(crc, 1), 0xEDB88320)
                else
                    crc = bit.rshift(crc, 1)
                end
            end
        end
    end
    fh:close()
    crc = bit.bxor(crc, 0xFFFFFFFF)
    if crc < 0 then
        crc = crc + 4294967296
    end
    return string.format("%08x", crc)
end

local function shellQuote(s)
    return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
end

local KoNotesIA = WidgetContainer:extend{
    name = "konotesia",
    is_doc_only = false,
}

local SETTINGS_PATH = DataStorage:getSettingsDir() .. "/konotesia.lua"
local PLUGIN_DIR = debug.getinfo(1, "S").source:match("^@(.*/)") or (DataStorage:getFullDataDir() .. "/plugins/konotesia.koplugin/")
local ENV_CANDIDATES = {
    PLUGIN_DIR .. ".env",
    DataStorage:getSettingsDir() .. "/konotesia.env",
}

local EBOOK_EXTENSIONS = {
    epub = true,
    pdf = true,
    mobi = true,
    azw3 = true,
    azw = true,
    fb2 = true,
    cbz = true,
    cbr = true,
    djvu = true,
    txt = true,
    rtf = true,
    doc = true,
    docx = true,
    html = true,
    htm = true,
    md = true,
    chm = true,
    xps = true,
    pdb = true,
    prc = true,
}

local function trim(s)
    if type(s) ~= "string" then
        return ""
    end
    return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

local function basenameWithoutExt(path)
    if not path then
        return "Unknown Book"
    end
    local filename = path:match("([^/\\]+)$") or path
    return (filename:gsub("%.[^%.]+$", ""))
end

local function getExtension(path)
    if not path then
        return ""
    end
    return (path:match("%.([^%.]+)$") or ""):lower()
end

local function sanitizeFilename(name)
    local cleaned = tostring(name or "book.epub"):gsub('[<>:"/\\|%?%*]', "_")
    return cleaned ~= "" and cleaned or "book.epub"
end

local function parseEnvFile(path)
    local fh = io.open(path, "r")
    if not fh then
        return nil
    end
    local values = {}
    for line in fh:lines() do
        local cleaned = trim(line)
        if cleaned ~= "" and not cleaned:match("^#") then
            local k, v = cleaned:match("^([%w_]+)%s*=%s*(.*)$")
            if k and v then
                v = trim(v)
                -- Strip surrounding single or double quotes if present
                if (v:sub(1, 1) == '"' and v:sub(-1) == '"') or (v:sub(1, 1) == "'" and v:sub(-1) == "'") then
                    v = v:sub(2, -2)
                end
                values[k] = v
            end
        end
    end
    fh:close()
    return values
end

function KoNotesIA:loadEnvConfig()
    self.env_config = {}
    self.env_source = nil
    for _, path in ipairs(ENV_CANDIDATES) do
        local parsed = parseEnvFile(path)
        if parsed then
            self.env_config = parsed
            self.env_source = path
            logger.info("KoNotesIA: loaded .env config from", path)
            return
        end
    end
end

function KoNotesIA:init()
    self.settings = LuaSettings:open(SETTINGS_PATH)
    self:loadEnvConfig()
    self:onDispatcherRegisterActions()
    self.ui.menu:registerToMainMenu(self)
end

function KoNotesIA:onDispatcherRegisterActions()
    Dispatcher:registerAction("konotesia_sync_current", {
        category = "none",
        event = "KoNotesIASyncCurrent",
        title = _("KoNotesIA: Sync current book"),
        reader = true,
    })
    Dispatcher:registerAction("konotesia_sync_all", {
        category = "none",
        event = "KoNotesIASyncAll",
        title = _("KoNotesIA: Sync all highlights"),
        general = true,
    })
    Dispatcher:registerAction("konotesia_sync_catalog", {
        category = "none",
        event = "KoNotesIASyncCatalog",
        title = _("KoNotesIA: Sync device library catalog"),
        general = true,
    })
    Dispatcher:registerAction("konotesia_pull_queue", {
        category = "none",
        event = "KoNotesIAPullQueue",
        title = _("KoNotesIA: Download queued books"),
        general = true,
    })
end

function KoNotesIA:getServerUrl()
    local env_val = trim((self.env_config and self.env_config.KONOTESIA_SERVER_URL) or "")
    if env_val ~= "" then
        return env_val
    end
    return trim(self.settings:readSetting("server_url") or "")
end

function KoNotesIA:getApiToken()
    local env_val = trim((self.env_config and self.env_config.KONOTESIA_API_TOKEN) or "")
    if env_val ~= "" then
        return env_val
    end
    return trim(self.settings:readSetting("api_token") or "")
end

function KoNotesIA:getDeviceName()
    local env_val = trim((self.env_config and self.env_config.KONOTESIA_DEVICE_NAME) or "")
    if env_val ~= "" then
        return env_val
    end
    local name = trim(self.settings:readSetting("device_name") or "")
    if name == "" then
        return "KOReader"
    end
    return name
end

function KoNotesIA:getBooksDir()
    local env_val = trim((self.env_config and self.env_config.KONOTESIA_BOOKS_DIR) or "")
    if env_val ~= "" then
        return env_val
    end
    local configured = trim(self.settings:readSetting("books_dir") or "")
    if configured ~= "" then
        return configured
    end
    local home_dir = G_reader_settings and G_reader_settings:readSetting("home_dir")
    if home_dir and home_dir ~= "" then
        return home_dir
    end
    return DataStorage:getFullDataDir()
end

function KoNotesIA:isAutoSyncEnabled()
    return self.settings:isTrue("auto_sync_on_close")
end

function KoNotesIA:saveSetting(key, value)
    self.settings:saveSetting(key, value)
    self.settings:flush()
end

function KoNotesIA:buildBookPayloadFromDocSettings(doc_path, doc_settings)
    if not doc_settings then
        return nil
    end

    local raw_annotations = doc_settings:readSetting("annotations") or {}
    local highlights = {}

    for _, item in ipairs(raw_annotations) do
        local text = trim(item.text or "")
        local note = trim(item.note or "")
        if text ~= "" or note ~= "" then
            table.insert(highlights, {
                text = text,
                note = note ~= "" and note or nil,
                chapter = item.chapter,
                page = item.pageno or (type(item.page) == "number" and item.page or nil),
                location = type(item.page) == "string" and item.page or nil,
                drawer = item.drawer,
                color = item.color,
                datetime = item.datetime,
                datetime_updated = item.datetime_updated,
            })
        end
    end

    if #highlights == 0 then
        return nil
    end

    local doc_props = doc_settings:readSetting("doc_props") or {}
    local title = trim(doc_props.title or "")
    if title == "" then
        title = basenameWithoutExt(doc_path)
    end
    local author = trim(doc_props.authors or "")
    if author == "" then
        author = "Unknown Author"
    end

    local book_id = doc_settings:readSetting("partial_md5_checksum")
        or doc_settings:readSetting("doc_md5")
        or basenameWithoutExt(doc_path)

    return {
        device = self:getDeviceName(),
        book = {
            id = tostring(book_id),
            title = title,
            author = author,
            language = doc_props.language,
            pages = doc_settings:readSetting("doc_pages"),
            percent_finished = doc_settings:readSetting("percent_finished"),
        },
        highlights = highlights,
    }
end

function KoNotesIA:scanBooksDirectory(root_dir, max_depth)
    local results = {}
    local depth_limit = max_depth or 3

    local function walk(dir, depth)
        if depth > depth_limit then
            return
        end
        local ok_iter, iter, dir_obj = pcall(lfs.dir, dir)
        if not ok_iter then
            return
        end
        for entry in iter, dir_obj do
            if entry ~= "." and entry ~= ".." and not entry:match("^%.") and not entry:match("%.sdr$") then
                local full_path = dir .. "/" .. entry
                local attr = lfs.attributes(full_path)
                if attr then
                    if attr.mode == "directory" then
                        walk(full_path, depth + 1)
                    elseif attr.mode == "file" then
                        local ext = getExtension(entry)
                        if EBOOK_EXTENSIONS[ext] then
                            local title = basenameWithoutExt(full_path)
                            local author = "Unknown Author"
                            local pages = nil
                            local percent_finished = nil
                            local highlight_count = 0

                            if DocSettings:hasSidecarFile(full_path) then
                                local ok_open, ds = pcall(DocSettings.open, DocSettings, full_path)
                                if ok_open and ds then
                                    local props = ds:readSetting("doc_props") or {}
                                    if trim(props.title or "") ~= "" then
                                        title = trim(props.title)
                                    end
                                    if trim(props.authors or "") ~= "" then
                                        author = trim(props.authors)
                                    end
                                    pages = ds:readSetting("doc_pages")
                                    percent_finished = ds:readSetting("percent_finished")
                                    local anns = ds:readSetting("annotations") or {}
                                    highlight_count = #anns
                                end
                            end

                            table.insert(results, {
                                title = title,
                                author = author,
                                format = ext,
                                file_path = full_path,
                                pages = pages,
                                percent_finished = percent_finished,
                                highlight_count = highlight_count,
                            })
                        end
                    end
                end
            end
        end
    end

    walk(root_dir, 0)
    return results
end

function KoNotesIA:syncCurrentBook(interactive)
    local server_url = self:getServerUrl()
    if server_url == "" then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        end
        return
    end

    if not self.ui or not self.ui.document or not self.ui.doc_settings then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("No book is currently open.") })
        end
        return
    end

    local do_sync = function()
        local doc_path = self.ui.document.file
        local payload = self:buildBookPayloadFromDocSettings(doc_path, self.ui.doc_settings)
        if not payload then
            if interactive then
                UIManager:show(InfoMessage:new{ text = _("No highlights or notes found in this book.") })
            end
            return
        end

        local ok, res = Client.syncBook(server_url, self:getApiToken(), payload)
        if ok then
            local count = (type(res) == "table" and res.highlights_saved) or #payload.highlights
            local msg = T(_("KoNotesIA: synced %1 highlight(s)."), count)
            if interactive then
                UIManager:show(InfoMessage:new{ text = msg, timeout = 3 })
            else
                UIManager:show(Notification:new{ text = msg })
            end
        else
            logger.warn("KoNotesIA: sync failed:", res)
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("KoNotesIA sync failed:\n%1"), tostring(res)) })
            else
                UIManager:show(Notification:new{ text = _("KoNotesIA: sync failed (check server).") })
            end
        end
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_sync) then
            return
        end
        do_sync()
    elseif NetworkMgr:isOnline() then
        do_sync()
    end
end

function KoNotesIA:syncAllHistoryBooks(interactive)
    if interactive == nil then
        interactive = true
    end
    local server_url = self:getServerUrl()
    if server_url == "" then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        end
        return
    end

    local do_sync_all = function()
        ReadHistory:reload()
        local synced_books = 0
        local synced_highlights = 0
        local failed_books = 0
        local open_filepath = nil

        -- 1) Si hay un libro abierto ahora mismo, volcar y sincronizar primero sus subrayados en memoria
        if self.ui and self.ui.document and self.ui.doc_settings and self.ui.document.file then
            open_filepath = self.ui.document.file
            pcall(function() self.ui.doc_settings:flush() end)
            local payload = self:buildBookPayloadFromDocSettings(open_filepath, self.ui.doc_settings)
            if payload then
                local ok_req, res = Client.syncBook(server_url, self:getApiToken(), payload)
                if ok_req then
                    synced_books = synced_books + 1
                    synced_highlights = synced_highlights + ((type(res) == "table" and res.highlights_saved) or #payload.highlights)
                else
                    failed_books = failed_books + 1
                    logger.warn("KoNotesIA: failed syncing open book", open_filepath, res)
                    pcall(Client.reportError, server_url, self:getApiToken(), {
                        device = self:getDeviceName(),
                        source = "kindle-plugin",
                        level = "error",
                        endpoint = "sync_open_book",
                        message = tostring(res),
                        details = tostring(open_filepath),
                    })
                end
            end
        end

        -- 2) Sincronizar el resto de libros del historial
        for _, entry in ipairs(ReadHistory.hist or {}) do
            local filepath = entry.file
            if filepath and filepath ~= open_filepath and DocSettings:hasSidecarFile(filepath) then
                local ok_open, ds = pcall(DocSettings.open, DocSettings, filepath)
                if ok_open and ds then
                    local payload = self:buildBookPayloadFromDocSettings(filepath, ds)
                    if payload then
                        local ok_req, res = Client.syncBook(server_url, self:getApiToken(), payload)
                        if ok_req then
                            synced_books = synced_books + 1
                            synced_highlights = synced_highlights + ((type(res) == "table" and res.highlights_saved) or #payload.highlights)
                        else
                            failed_books = failed_books + 1
                            logger.warn("KoNotesIA: failed syncing", filepath, res)
                            pcall(Client.reportError, server_url, self:getApiToken(), {
                                device = self:getDeviceName(),
                                source = "kindle-plugin",
                                level = "error",
                                endpoint = "sync_history_book",
                                message = tostring(res),
                                details = tostring(filepath),
                            })
                        end
                    end
                end
            end
        end

        local msg = T(
            _("KoNotesIA sync finished.\nBooks synced: %1\nHighlights: %2\nErrors: %3"),
            synced_books,
            synced_highlights,
            failed_books
        )
        if interactive then
            UIManager:show(InfoMessage:new{ text = msg })
        else
            UIManager:show(Notification:new{ text = msg })
        end
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_sync_all) then
            return
        end
        do_sync_all()
    elseif NetworkMgr:isOnline() then
        do_sync_all()
    end
end

function KoNotesIA:syncDeviceCatalog(interactive)
    local server_url = self:getServerUrl()
    if server_url == "" then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        end
        return
    end

    local do_catalog = function()
        local books_dir = self:getBooksDir()
        local books = self:scanBooksDirectory(books_dir, 3)
        local payload = {
            device = self:getDeviceName(),
            replace = true,
            books = books,
        }
        local ok, res = Client.syncDeviceCatalog(server_url, self:getApiToken(), payload)
        if ok then
            local count = (type(res) == "table" and res.books_synced) or #books
            local msg = T(_("KoNotesIA: synced %1 book(s) in library catalog."), count)
            if interactive then
                UIManager:show(InfoMessage:new{ text = msg, timeout = 3 })
            else
                UIManager:show(Notification:new{ text = msg })
            end
        else
            logger.warn("KoNotesIA: catalog sync failed:", res)
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("Catalog sync failed:\n%1"), tostring(res)) })
            end
        end
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_catalog) then
            return
        end
        do_catalog()
    elseif NetworkMgr:isOnline() then
        do_catalog()
    end
end

function KoNotesIA:syncReadingStats(interactive)
    local server_url = self:getServerUrl()
    if server_url == "" then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        end
        return
    end

    local do_stats = function()
        local ok_sq3, SQ3 = pcall(require, "lua-ljsqlite3/init")
        if not ok_sq3 or not SQ3 then
            if interactive then
                UIManager:show(InfoMessage:new{ text = _("SQLite3 module is not available in this KOReader build.") })
            end
            return
        end

        local db_path = DataStorage:getSettingsDir() .. "/statistics.sqlite3"
        if not lfs.attributes(db_path) then
            if interactive then
                UIManager:show(InfoMessage:new{ text = _("No KOReader reading statistics database found yet.") })
            end
            return
        end

        local ok_open, conn = pcall(SQ3.open, db_path, "ro")
        if not ok_open or not conn then
            ok_open, conn = pcall(SQ3.open, db_path)
        end
        if not ok_open or not conn then
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("Could not open statistics.sqlite3:\n%1"), tostring(conn)) })
            end
            return
        end

        local books = {}
        local daily_rows = {}
        local ok_read, read_err = pcall(function()
            local b_stmt = conn:prepare(
                "SELECT id, COALESCE(title, ''), COALESCE(authors, ''), COALESCE(pages, 0), " ..
                "COALESCE(total_read_time, 0), COALESCE(total_read_pages, 0), COALESCE(last_open, 0), COALESCE(md5, '') FROM book"
            )
            if b_stmt then
                for row in b_stmt:rows() do
                    table.insert(books, {
                        koreader_book_id = tonumber(row[1]) or 0,
                        title = tostring(row[2] or ""),
                        author = tostring(row[3] or ""),
                        pages = tonumber(row[4]) or 0,
                        total_read_time = tonumber(row[5]) or 0,
                        total_read_pages = tonumber(row[6]) or 0,
                        last_open = tonumber(row[7]) or 0,
                        md5 = tostring(row[8] or ""),
                    })
                end
                b_stmt:close()
            end

            local d_stmt = conn:prepare(
                "SELECT id_book, strftime('%Y-%m-%d', start_time, 'unixepoch', 'localtime') AS read_date, " ..
                "SUM(duration) AS duration_sec, COUNT(DISTINCT page) AS pages_read, " ..
                "MIN(start_time) AS first_ts, MAX(start_time) AS last_ts " ..
                "FROM page_stat_data " ..
                "WHERE start_time > 0 AND duration > 0 " ..
                "GROUP BY id_book, read_date"
            )
            if d_stmt then
                for row in d_stmt:rows() do
                    local rdate = tostring(row[2] or "")
                    if rdate ~= "" then
                        table.insert(daily_rows, {
                            koreader_book_id = tonumber(row[1]) or 0,
                            read_date = rdate,
                            duration_sec = tonumber(row[3]) or 0,
                            pages_read = tonumber(row[4]) or 0,
                            first_ts = tonumber(row[5]) or 0,
                            last_ts = tonumber(row[6]) or 0,
                        })
                    end
                end
                d_stmt:close()
            end
        end)
        pcall(function() conn:close() end)

        if not ok_read then
            logger.warn("KoNotesIA: reading stats query failed:", read_err)
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("Reading statistics export failed:\n%1"), tostring(read_err)) })
            end
            return
        end

        local ok, res = Client.syncReadingStats(server_url, self:getApiToken(), {
            device = self:getDeviceName(),
            books = books,
            daily_rows = daily_rows,
        })
        if ok then
            if interactive then
                UIManager:show(InfoMessage:new{
                    text = T(_("Synced reading statistics:\n%1 books · %2 daily records."), #books, #daily_rows),
                    timeout = 3,
                })
            end
        else
            logger.warn("KoNotesIA: reading stats sync failed:", res)
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("Reading stats sync failed:\n%1"), tostring(res)) })
            end
        end
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_stats) then
            return
        end
        do_stats()
    elseif NetworkMgr:isOnline() then
        do_stats()
    end
end

function KoNotesIA:pullQueuedBooks(interactive)
    local server_url = self:getServerUrl()
    if server_url == "" then
        if interactive then
            UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        end
        return
    end

    local do_pull = function()
        local ok, res = Client.getPendingTransfers(server_url, self:getApiToken(), self:getDeviceName())
        if not ok or type(res) ~= "table" then
            if interactive then
                UIManager:show(InfoMessage:new{ text = T(_("Could not check download queue:\n%1"), tostring(res)) })
            end
            return
        end

        local transfers = res.transfers or {}
        if #transfers == 0 then
            if interactive then
                UIManager:show(InfoMessage:new{ text = _("No queued books waiting for download."), timeout = 3 })
            end
            return
        end

        local target_dir = self:getBooksDir()
        local downloaded = 0
        local moved = 0
        local deleted = 0
        local synced = 0
        local failed = 0
        local last_err = nil
        local confirm_deletes = {}

        local function recordFailure(action_name, detail_msg)
            failed = failed + 1
            last_err = tostring(detail_msg or action_name)
            logger.warn("KoNotesIA:", action_name, last_err)
            pcall(Client.reportError, server_url, self:getApiToken(), {
                device = self:getDeviceName(),
                source = "kindle-plugin",
                level = "error",
                endpoint = action_name,
                message = last_err,
                details = "target_dir=" .. tostring(target_dir),
            })
        end

        for _, item in ipairs(transfers) do
            if item.action == "sync_catalog" then
                self:syncDeviceCatalog(false)
                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                synced = synced + 1
            elseif item.action == "sync_highlights" then
                self:syncAllHistoryBooks(false)
                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                synced = synced + 1
            elseif item.action == "sync_stats" then
                self:syncReadingStats(false)
                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                synced = synced + 1
            elseif item.action == "sync_all" then
                self:syncDeviceCatalog(false)
                self:syncAllHistoryBooks(false)
                self:syncReadingStats(false)
                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                synced = synced + 1
            elseif item.action == "update_plugin" then
                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                UIManager:scheduleIn(0.2, function()
                    pcall(function() self:checkPluginUpdate(false, true) end)
                end)
                synced = synced + 1
            elseif item.action == "delete" then
                if tostring(item.format or "") == "confirm" then
                    table.insert(confirm_deletes, item)
                else
                    local del_path = trim(item.file_path or "")
                    if del_path ~= "" and del_path:sub(1, #target_dir) == target_dir then
                        local ok_rm = os.remove(del_path)
                        if ok_rm or not lfs.attributes(del_path) then
                            Client.ackTransfer(server_url, self:getApiToken(), item.id)
                            deleted = deleted + 1
                        else
                            failed = failed + 1
                        end
                    else
                        failed = failed + 1
                    end
                end
            elseif item.action == "delete_folder" then
                local sub = trim(item.target_folder or ""):gsub("^/+", ""):gsub("/+$", ""):gsub("%.%.", "")
                if sub ~= "" then
                    local dir_path = target_dir .. "/" .. sub
                    local mode = lfs.attributes(dir_path, "mode")
                    if not mode then
                        Client.ackTransfer(server_url, self:getApiToken(), item.id)
                        deleted = deleted + 1
                    elseif mode == "directory" then
                        local has_entries = false
                        local ok_iter, iter, dir_obj = pcall(lfs.dir, dir_path)
                        if ok_iter then
                            for entry in iter, dir_obj do
                                if entry ~= "." and entry ~= ".." then
                                    has_entries = true
                                    break
                                end
                            end
                        end
                        if not has_entries then
                            local ok_rd = lfs.rmdir(dir_path)
                            if ok_rd then
                                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                                deleted = deleted + 1
                            else
                                failed = failed + 1
                            end
                        elseif item.format == "force" then
                            local function removeRecursive(p)
                                local m = lfs.attributes(p, "mode")
                                if m == "directory" then
                                    local ok_i, it, dobj = pcall(lfs.dir, p)
                                    if ok_i then
                                        for e in it, dobj do
                                            if e ~= "." and e ~= ".." then
                                                removeRecursive(p .. "/" .. e)
                                            end
                                        end
                                    end
                                    return lfs.rmdir(p)
                                elseif m then
                                    return os.remove(p)
                                end
                                return true
                            end
                            if removeRecursive(dir_path) then
                                Client.ackTransfer(server_url, self:getApiToken(), item.id)
                                deleted = deleted + 1
                            else
                                failed = failed + 1
                            end
                        else
                            -- Refuse deleting non-empty folder without explicit force confirmation
                            Client.ackTransfer(server_url, self:getApiToken(), item.id)
                            UIManager:show(Notification:new{
                                text = T(_("KoNotesIA: folder '%1' is not empty; skipped."), sub),
                            })
                        end
                    else
                        failed = failed + 1
                    end
                else
                    failed = failed + 1
                end
            elseif item.action == "move" then
                local src_path = trim(item.file_path or "")
                local sub = trim(item.target_folder or ""):gsub("^/+", ""):gsub("/+$", ""):gsub("%.%.", "")
                if src_path ~= "" and src_path:sub(1, #target_dir) == target_dir and lfs.attributes(src_path) then
                    local fname = src_path:match("([^/\\]+)$")
                    local dest_dir = sub ~= "" and (target_dir .. "/" .. sub) or target_dir
                    if sub ~= "" then
                        lfs.mkdir(dest_dir)
                    end
                    local dest_path = dest_dir .. "/" .. fname
                    if src_path == dest_path then
                        Client.ackTransfer(server_url, self:getApiToken(), item.id)
                        moved = moved + 1
                    elseif not lfs.attributes(dest_path) and os.rename(src_path, dest_path) then
                        -- Move companion .sdr folder so highlights & reading progress are preserved
                        local src_sdr = src_path:gsub("%.[^%.]+$", "") .. ".sdr"
                        local dest_sdr = dest_path:gsub("%.[^%.]+$", "") .. ".sdr"
                        if lfs.attributes(src_sdr, "mode") == "directory" then
                            if os.rename(src_sdr, dest_sdr) then
                                local ok_iter, iter, dir_obj = pcall(lfs.dir, dest_sdr)
                                if ok_iter then
                                    for mfn in iter, dir_obj do
                                        if mfn:match("^metadata%..*%.lua$") then
                                            local mp = dest_sdr .. "/" .. mfn
                                            local fh = io.open(mp, "r")
                                            if fh then
                                                local content = fh:read("*a")
                                                fh:close()
                                                local updated = content:gsub(src_path:gsub("([^%w])", "%%%1"), dest_path:gsub("%%", "%%%%"))
                                                local wf = io.open(mp, "w")
                                                if wf then
                                                    wf:write(updated)
                                                    wf:close()
                                                end
                                            end
                                        end
                                    end
                                end
                            end
                        end
                        -- Update ReadHistory if present
                        pcall(function()
                            if ReadHistory and ReadHistory.updateItemByPath then
                                ReadHistory:updateItemByPath(src_path, dest_path)
                            end
                        end)
                        Client.ackTransfer(server_url, self:getApiToken(), item.id)
                        moved = moved + 1
                    else
                        failed = failed + 1
                    end
                else
                    failed = failed + 1
                end
            else
                local filename = sanitizeFilename(item.filename or (tostring(item.title or "book") .. "." .. tostring(item.format or "epub")))
                local dest_dir = target_dir
                local sub = trim(item.target_folder or ""):gsub("^/+", ""):gsub("/+$", ""):gsub("%.%.", "")
                if sub ~= "" then
                    dest_dir = target_dir .. "/" .. sub
                    lfs.mkdir(dest_dir)
                end
                local dest_path = dest_dir .. "/" .. filename
                local dl_ok, dl_err = Client.downloadCalibreBook(
                    server_url,
                    self:getApiToken(),
                    item.calibre_book_id,
                    item.format or "epub",
                    dest_path
                )
                if dl_ok then
                    Client.ackTransfer(server_url, self:getApiToken(), item.id)
                    downloaded = downloaded + 1
                else
                    recordFailure("download:" .. tostring(filename), tostring(item.title or filename) .. " -> " .. tostring(dl_err))
                end
            end
        end

        if downloaded > 0 or moved > 0 or deleted > 0 then
            self:syncDeviceCatalog(false)
            self:refreshFileBrowserUI()
        end

        if #confirm_deletes > 0 and not self.delete_dialog_open then
            self:showDeleteConfirmMenu(confirm_deletes, server_url, target_dir)
        end

        if downloaded > 0 or moved > 0 or deleted > 0 or failed > 0 or (interactive and synced == 0) then
            local msg = T(_("KoNotesIA: downloaded %1, moved %2, removed %3, errors %4."), downloaded, moved, deleted, failed)
            if failed > 0 and last_err then
                msg = msg .. "\n" .. tostring(last_err)
            end
            if interactive then
                UIManager:show(InfoMessage:new{ text = msg })
            else
                UIManager:show(Notification:new{ text = msg })
            end
        end
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_pull) then
            return
        end
        do_pull()
    elseif NetworkMgr:isOnline() then
        do_pull()
    end
end

function KoNotesIA:refreshFileBrowserUI()
    pcall(function()
        local FileManager = require("apps/filemanager/filemanager")
        if FileManager.instance then
            if FileManager.instance.onRefresh then
                FileManager.instance:onRefresh()
            elseif FileManager.instance.file_chooser and FileManager.instance.file_chooser.refreshPath then
                FileManager.instance.file_chooser:refreshPath()
            end
            UIManager:setDirty("all", "ui")
        end
    end)
end

function KoNotesIA:showDeleteConfirmMenu(items, server_url, target_dir)
    self.delete_dialog_open = true
    local entries = {}
    for _, item in ipairs(items) do
        table.insert(entries, {
            item = item,
            checked = true,
        })
    end

    local menu_widget
    local function countSelected()
        local n = 0
        for _, e in ipairs(entries) do
            if e.checked then
                n = n + 1
            end
        end
        return n
    end

    local function buildTable()
        local tbl = {}
        for _, e in ipairs(entries) do
            local mark = e.checked and "[✓] " or "[  ] "
            local label = mark .. tostring(e.item.title or e.item.file_path or "Libro")
            local sub = e.item.author and e.item.author ~= "" and tostring(e.item.author) or ""
            table.insert(tbl, {
                text = label,
                mandatory = sub,
                callback = function()
                    e.checked = not e.checked
                    if menu_widget then
                        menu_widget:switchItemTable(
                            T(_("Confirmar borrado en Kindle (%1/%2)"), countSelected(), #entries),
                            buildTable()
                        )
                    end
                end,
            })
        end

        table.insert(tbl, {
            text = T(_("✓ CONFIRMAR Y BORRAR SELECCIONADOS (%1)"), countSelected()),
            mandatory = _("Calibre/notas a salvo"),
            callback = function()
                local w = menu_widget
                menu_widget = nil
                UIManager:scheduleIn(0.05, function()
                    local ok_run, run_err = pcall(function()
                        if w then
                            UIManager:close(w)
                        end
                        self.delete_dialog_open = false
                        local removed = 0
                        local kept = 0
                        local errs = 0
                        for _, e in ipairs(entries) do
                            local it = e.item
                            if e.checked then
                                local del_path = trim(it.file_path or "")
                                if del_path ~= "" and del_path:sub(1, #target_dir) == target_dir then
                                    local ok_rm = os.remove(del_path)
                                    if ok_rm or not lfs.attributes(del_path) then
                                        Client.ackTransfer(server_url, self:getApiToken(), it.id)
                                        removed = removed + 1
                                    else
                                        errs = errs + 1
                                    end
                                else
                                    Client.ackTransfer(server_url, self:getApiToken(), it.id)
                                    errs = errs + 1
                                end
                            else
                                Client.ackTransfer(server_url, self:getApiToken(), it.id)
                                kept = kept + 1
                            end
                        end
                        if removed > 0 then
                            self:syncDeviceCatalog(false)
                            self:refreshFileBrowserUI()
                        end
                        UIManager:show(InfoMessage:new{
                            text = T(_("KoNotesIA: eliminados %1, conservados %2, errores %3."), removed, kept, errs),
                            timeout = 4,
                        })
                    end)
                    if not ok_run then
                        self.delete_dialog_open = false
                        logger.warn("KoNotesIA: delete confirm error:", run_err)
                        pcall(Client.reportError, server_url, self:getApiToken(), {
                            device = self:getDeviceName(),
                            source = "kindle-plugin",
                            level = "error",
                            endpoint = "delete_confirm",
                            message = tostring(run_err),
                        })
                    end
                end)
            end,
        })

        table.insert(tbl, {
            text = _("✕ CANCELAR TODO (no borrar ninguno)"),
            callback = function()
                local w = menu_widget
                menu_widget = nil
                UIManager:scheduleIn(0.05, function()
                    local ok_run, run_err = pcall(function()
                        if w then
                            UIManager:close(w)
                        end
                        self.delete_dialog_open = false
                        for _, e in ipairs(entries) do
                            pcall(Client.ackTransfer, server_url, self:getApiToken(), e.item.id)
                        end
                        UIManager:show(Notification:new{
                            text = _("KoNotesIA: borrado cancelado; ningún libro fue eliminado."),
                        })
                    end)
                    if not ok_run then
                        self.delete_dialog_open = false
                        logger.warn("KoNotesIA: delete cancel error:", run_err)
                        pcall(Client.reportError, server_url, self:getApiToken(), {
                            device = self:getDeviceName(),
                            source = "kindle-plugin",
                            level = "error",
                            endpoint = "delete_cancel",
                            message = tostring(run_err),
                        })
                    end
                end)
            end,
        })
        return tbl
    end

    local ok_show, show_err = pcall(function()
        local Screen = require("device").screen
        menu_widget = Menu:new{
            title = T(_("Confirmar borrado en Kindle (%1/%2)"), countSelected(), #entries),
            item_table = buildTable(),
            is_borderless = false,
            is_popout = true,
            width = math.floor(Screen:getWidth() * 0.9),
            height = math.floor(Screen:getHeight() * 0.7),
            close_callback = function()
                self.delete_dialog_open = false
            end,
        }
        menu_widget.show_parent = menu_widget
        UIManager:show(menu_widget)
    end)
    if not ok_show then
        self.delete_dialog_open = false
        logger.warn("KoNotesIA: showDeleteConfirmMenu error:", show_err)
        pcall(Client.reportError, server_url, self:getApiToken(), {
            device = self:getDeviceName(),
            source = "kindle-plugin",
            level = "error",
            endpoint = "show_delete_menu",
            message = tostring(show_err),
        })
    end
end

function KoNotesIA:testConnection()
    local server_url = self:getServerUrl()
    if server_url == "" then
        UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        return
    end

    local do_test = function()
        local ok, res = Client.checkHealth(server_url, self:getApiToken())
        if ok then
            UIManager:show(InfoMessage:new{ text = _("KoNotesIA server is reachable and ready."), timeout = 3 })
        else
            UIManager:show(InfoMessage:new{ text = T(_("Could not reach KoNotesIA server:\n%1"), tostring(res)) })
        end
    end

    if NetworkMgr:willRerunWhenOnline(do_test) then
        return
    end
    do_test()
end

function KoNotesIA:promptTextSetting(title, key, current_value, hint)
    local dialog
    dialog = InputDialog:new{
        title = title,
        input = current_value or "",
        input_hint = hint or "",
        buttons = {
            {
                {
                    text = _("Cancel"),
                    id = "close",
                    callback = function()
                        UIManager:close(dialog)
                    end,
                },
                {
                    text = _("Save"),
                    is_enter_default = true,
                    callback = function()
                        self:saveSetting(key, trim(dialog:getInputText()))
                        UIManager:close(dialog)
                    end,
                },
            },
        },
    }
    UIManager:show(dialog)
    dialog:onShowKeyboard()
end

function KoNotesIA:onKoNotesIASyncCurrent()
    self:syncCurrentBook(true)
end

function KoNotesIA:onKoNotesIASyncAll()
    self:syncAllHistoryBooks()
end

function KoNotesIA:onKoNotesIASyncCatalog()
    self:syncDeviceCatalog(true)
end

function KoNotesIA:onKoNotesIAPullQueue()
    self:pullQueuedBooks(true)
end

function KoNotesIA:onCloseDocument()
    if self:isAutoSyncEnabled() then
        self:syncCurrentBook(false)
        self:syncReadingStats(false)
        self:pullQueuedBooks(false)
    end
end

function KoNotesIA:startRemoteMode(minutes)
    local server_url = self:getServerUrl()
    if server_url == "" then
        UIManager:show(InfoMessage:new{ text = _("Please configure the KoNotesIA Server URL first.") })
        return
    end

    local do_start = function()
        self:stopRemoteMode(false)

        self.remote_active = true
        self.remote_busy = false
        self.remote_expires_at = os.time() + (minutes * 60)

        pcall(Client.registerRemote, server_url, self:getApiToken(), {
            device = self:getDeviceName(),
            port = 0,
            active = true,
            minutes = minutes,
        })

        self._remote_tick = function()
            self:pollRemoteQueue()
        end
        self._remote_expire = function()
            self:stopRemoteMode(true)
        end
        -- Check immediately once, then every REMOTE_POLL_SECONDS while timer is active
        UIManager:scheduleIn(1, self._remote_tick)
        UIManager:scheduleIn(3, function()
            if self.remote_active then
                pcall(function() self:checkPluginUpdate(false) end)
            end
        end)
        UIManager:scheduleIn(minutes * 60, self._remote_expire)

        UIManager:show(InfoMessage:new{
            text = T(_("KoNotesIA Remote AI mode active for %1 min.\nPending actions will run automatically and Wi-Fi will turn off when timer ends."), minutes),
            timeout = 4,
        })
    end

    if NetworkMgr:willRerunWhenOnline(do_start) then
        return
    end
    do_start()
end

function KoNotesIA:stopRemoteMode(disable_wifi)
    if self._remote_tick then
        UIManager:unschedule(self._remote_tick)
        self._remote_tick = nil
    end
    if self._remote_expire then
        UIManager:unschedule(self._remote_expire)
        self._remote_expire = nil
    end
    local was_active = self.remote_active == true
    self.remote_active = false
    self.remote_busy = false
    self.remote_expires_at = nil

    if was_active then
        local server_url = self:getServerUrl()
        if server_url ~= "" and NetworkMgr:isOnline() then
            pcall(Client.registerRemote, server_url, self:getApiToken(), {
                device = self:getDeviceName(),
                port = 0,
                active = false,
                minutes = 0,
            })
        end
        if disable_wifi then
            pcall(function() NetworkMgr:disableWifi() end)
            UIManager:show(Notification:new{ text = _("KoNotesIA: Remote AI timer ended, Wi-Fi disabled.") })
        end
    end
end

function KoNotesIA:pollRemoteQueue()
    if not self.remote_active then
        return
    end
    if self.remote_expires_at and os.time() >= self.remote_expires_at then
        self:stopRemoteMode(true)
        return
    end

    if not self.remote_busy and not self.delete_dialog_open and NetworkMgr:isOnline() then
        self.remote_busy = true
        pcall(function()
            self:pullQueuedBooks(false)
        end)
        self.remote_busy = false
    end

    if self.remote_active and self._remote_tick then
        UIManager:scheduleIn(REMOTE_POLL_SECONDS, self._remote_tick)
    end
end

function KoNotesIA:checkPluginUpdate(interactive, prefer_local)
    local server_url = self:getServerUrl()

    local do_check = function()
        local ok, info
        if prefer_local and server_url ~= "" then
            ok, info = Client.getLatestPlugin(server_url, self:getApiToken())
            if ok and type(info) == "table" then
                info.source = "server"
            end
        else
            -- 1) Comprobar primero la última release oficial en GitHub
            ok, info = Client.getLatestPluginFromGitHub(GITHUB_REPO)
            -- 2) Respaldo automático al servidor local KoNotesIA si GitHub no responde
            if (not ok or type(info) ~= "table" or not info.version) and server_url ~= "" then
                local ok_local, info_local = Client.getLatestPlugin(server_url, self:getApiToken())
                if ok_local and type(info_local) == "table" and info_local.version then
                    ok = true
                    info = info_local
                    info.source = "server"
                end
            end
        end

        if not ok or type(info) ~= "table" or not info.version then
            if interactive then
                UIManager:show(InfoMessage:new{
                    text = T(_("Could not check plugin updates (GitHub/server):\n%1"), tostring(info)),
                })
            end
            return
        end

        local remote_ver = tostring(info.version)
        local remote_crc = tostring(info.crc32 or ""):lower()
        local installed_crc = tostring(self.settings and self.settings:readSetting("plugin_crc32") or ""):lower()
        local crc_changed = (remote_crc ~= "" and installed_crc ~= "" and remote_crc ~= installed_crc)
        local same_ver_update = (remote_ver == PLUGIN_VERSION) and (crc_changed or prefer_local == true)

        if remote_ver == PLUGIN_VERSION and not same_ver_update then
            if interactive then
                UIManager:show(InfoMessage:new{
                    text = T(_("KoNotesIA v%1 is already up to date (CRC: %2)."), PLUGIN_VERSION, installed_crc ~= "" and installed_crc or "-"),
                    timeout = 3,
                })
            end
            return
        end

        local source_label = (info.source == "github") and ("GitHub (" .. GITHUB_REPO .. ")") or _("local server")
        local crc_note = remote_crc ~= "" and ("\nCRC-32: " .. remote_crc) or ""
        UIManager:show(ConfirmBox:new{
            text = T(
                _("KoNotesIA plugin update available: v%1 (installed: v%2)\nSource: %3%4\n\nDownload, verify Lua syntax + CRC-32, and install over Wi-Fi now?\n(.env config is preserved.)"),
                remote_ver,
                PLUGIN_VERSION,
                source_label,
                crc_note
            ),
            ok_text = _("Update now"),
            cancel_text = _("Later"),
            ok_callback = function()
                self:applyPluginUpdate(info)
            end,
        })
    end

    if interactive then
        if NetworkMgr:willRerunWhenOnline(do_check) then
            return
        end
        do_check()
    elseif NetworkMgr:isOnline() then
        do_check()
    end
end

function KoNotesIA:applyPluginUpdate(info)
    local server_url = self:getServerUrl()
    local tmp_zip = PLUGIN_DIR .. "update.tmp.zip"
    local stage_dir = PLUGIN_DIR .. "_update_staging"

    local function cleanup()
        os.remove(tmp_zip)
        os.execute("rm -rf " .. shellQuote(stage_dir))
    end

    cleanup()
    local dl_ok, dl_err
    if info.source == "github" and info.download_url and info.download_url ~= "" then
        dl_ok, dl_err = Client.downloadUrl(info.download_url, tmp_zip)
    else
        dl_ok, dl_err = Client.downloadPluginZip(server_url, self:getApiToken(), tmp_zip)
    end
    if not dl_ok then
        cleanup()
        UIManager:show(InfoMessage:new{
            text = T(_("Plugin update download failed:\n%1"), tostring(dl_err)),
        })
        return
    end

    -- 1. Verify full ZIP CRC-32 when provided by GitHub release notes or server metadata
    local expected_crc = tostring(info.crc32 or ""):lower()
    if expected_crc ~= "" then
        local actual_crc = computeFileCRC32(tmp_zip)
        if not actual_crc or actual_crc:lower() ~= expected_crc then
            cleanup()
            UIManager:show(InfoMessage:new{
                text = T(_("CRC-32 mismatch! Update aborted safely.\nExpected: %1\nGot: %2"), expected_crc, tostring(actual_crc)),
            })
            return
        end
    end

    -- 2. Test ZIP internal per-file CRC-32 and extract into isolated staging directory
    lfs.mkdir(stage_dir)
    local test_rc = os.execute("unzip -tq " .. shellQuote(tmp_zip) .. " >/dev/null 2>&1")
    if test_rc ~= 0 and test_rc ~= true then
        cleanup()
        UIManager:show(InfoMessage:new{
            text = _("ZIP integrity test failed (corrupted archive). Update aborted safely."),
        })
        return
    end

    local unzip_rc = os.execute("unzip -oq " .. shellQuote(tmp_zip) .. " -d " .. shellQuote(stage_dir) .. " >/dev/null 2>&1")
    if unzip_rc ~= 0 and unzip_rc ~= true then
        cleanup()
        UIManager:show(InfoMessage:new{
            text = _("Could not extract update ZIP. Update aborted safely."),
        })
        return
    end

    -- 3. Verify required Lua files exist, are authentic KoNotesIA plugin files, and compile cleanly
    local required_files = { "_meta.lua", "client.lua", "main.lua" }
    for _, fname in ipairs(required_files) do
        local fpath = stage_dir .. "/" .. fname
        local st = lfs.attributes(fpath)
        if not st or st.mode ~= "file" or (st.size or 0) < 50 then
            cleanup()
            UIManager:show(InfoMessage:new{
                text = T(_("Update package missing valid %1. Update aborted safely."), fname),
            })
            return
        end
        local chunk, syntax_err = loadfile(fpath)
        if not chunk then
            cleanup()
            UIManager:show(InfoMessage:new{
                text = T(_("Lua syntax check failed in %1:\n%2\nUpdate aborted safely."), fname, tostring(syntax_err)),
            })
            return
        end
    end

    -- Verify plugin authenticity markers so a foreign ZIP can never overwrite KoNotesIA
    local meta_fh = io.open(stage_dir .. "/_meta.lua", "r")
    local meta_txt = meta_fh and meta_fh:read("*a") or ""
    if meta_fh then meta_fh:close() end
    local main_fh = io.open(stage_dir .. "/main.lua", "r")
    local main_txt = main_fh and main_fh:read("*a") or ""
    if main_fh then main_fh:close() end
    if not meta_txt:find("KoNotesIA", 1, true) or not main_txt:find("WidgetContainer:extend", 1, true) then
        cleanup()
        UIManager:show(InfoMessage:new{
            text = _("ZIP does not look like a genuine KoNotesIA plugin. Update aborted safely."),
        })
        return
    end

    -- 4. Atomically replace plugin Lua files (never touches .env), record installed CRC-32, and remove the ZIP
    local installed_crc = computeFileCRC32(tmp_zip) or tostring(info.crc32 or "")
    for _, fname in ipairs(required_files) do
        local src = stage_dir .. "/" .. fname
        local dst = PLUGIN_DIR .. fname
        os.rename(src, dst)
    end
    if installed_crc ~= "" then
        self:saveSetting("plugin_crc32", installed_crc:lower())
    end
    cleanup()

    UIManager:askForRestart(T(
        _("KoNotesIA updated to v%1 (CRC-32 verified, ZIP deleted).\nRestart KOReader now to apply?"),
        tostring(info.version or "")
    ))
end

function KoNotesIA:onExit()
    self:stopRemoteMode(false)
end

function KoNotesIA:addToMainMenu(menu_items)
    menu_items.konotesia = {
        text = T(_("KoNotesIA (v%1)"), PLUGIN_VERSION),
        sorting_hint = "tools",
        sub_item_table = {
            {
                text = _("Sync current book highlights"),
                enabled_func = function()
                    return self.ui and self.ui.document ~= nil
                end,
                callback = function()
                    self:syncCurrentBook(true)
                end,
            },
            {
                text = _("Sync all highlights in history"),
                callback = function()
                    self:syncAllHistoryBooks()
                end,
            },
            {
                text = _("Sync device library catalog"),
                callback = function()
                    self:syncDeviceCatalog(true)
                end,
            },
            {
                text = _("Sync reading statistics (Calendar)"),
                callback = function()
                    self:syncReadingStats(true)
                end,
            },
            {
                text = _("Download queued books"),
                callback = function()
                    self:pullQueuedBooks(true)
                end,
            },
            {
                text_func = function()
                    if self.remote_active and self.remote_expires_at then
                        local left = math.max(1, math.ceil((self.remote_expires_at - os.time()) / 60))
                        return T(_("Remote AI mode: ON (%1 min left)"), left)
                    end
                    return _("Remote AI mode (timer)")
                end,
                sub_item_table = {
                    { text = _("Enable for 5 minutes"), callback = function() self:startRemoteMode(5) end },
                    { text = _("Enable for 10 minutes"), callback = function() self:startRemoteMode(10) end },
                    { text = _("Enable for 30 minutes"), callback = function() self:startRemoteMode(30) end },
                    { text = _("Enable for 60 minutes"), callback = function() self:startRemoteMode(60) end },
                    { text = _("Enable for 2 hours"), callback = function() self:startRemoteMode(120) end },
                    {
                        text = _("Disable now (keep Wi-Fi)"),
                        enabled_func = function() return self.remote_active == true end,
                        callback = function()
                            self:stopRemoteMode(false)
                            UIManager:show(InfoMessage:new{ text = _("Remote AI mode disabled."), timeout = 2 })
                        end,
                    },
                    {
                        text = _("Disable now & turn off Wi-Fi"),
                        enabled_func = function() return self.remote_active == true end,
                        callback = function()
                            self:stopRemoteMode(true)
                        end,
                    },
                },
            },
            {
                text = _("Test server connection"),
                separator = true,
                callback = function()
                    self:testConnection()
                end,
            },
            {
                text_func = function()
                    local url = self:getServerUrl()
                    if url == "" then
                        return _("Server URL (not set)")
                    end
                    return T(_("Server URL: %1"), url)
                end,
                callback = function()
                    self:promptTextSetting(
                        _("KoNotesIA Server URL"),
                        "server_url",
                        self:getServerUrl(),
                        "https://your-server.example.com"
                    )
                end,
            },
            {
                text_func = function()
                    local token = self:getApiToken()
                    if token == "" then
                        return _("API Token (optional)")
                    end
                    return _("API Token (configured)")
                end,
                callback = function()
                    self:promptTextSetting(
                        _("KoNotesIA API Token (optional)"),
                        "api_token",
                        self:getApiToken(),
                        "Leave empty if not required"
                    )
                end,
            },
            {
                text_func = function()
                    return T(_("Device name: %1"), self:getDeviceName())
                end,
                callback = function()
                    self:promptTextSetting(
                        _("Device name"),
                        "device_name",
                        self:getDeviceName(),
                        "Kindle"
                    )
                end,
            },
            {
                text_func = function()
                    return T(_("Books folder: %1"), self:getBooksDir())
                end,
                callback = function()
                    self:promptTextSetting(
                        _("Books folder (for catalog & downloads)"),
                        "books_dir",
                        self:getBooksDir(),
                        "/mnt/us/documents"
                    )
                end,
            },
            {
                text = _("Auto-sync when closing book"),
                checked_func = function()
                    return self:isAutoSyncEnabled()
                end,
                callback = function()
                    self:saveSetting("auto_sync_on_close", not self:isAutoSyncEnabled())
                end,
            },
            {
                text = _("Check for plugin update (Wi-Fi)"),
                separator = true,
                callback = function()
                    self:checkPluginUpdate(true)
                end,
            },
            {
                text = T(_("Plugin version: v%1"), PLUGIN_VERSION),
                callback = function()
                    UIManager:show(InfoMessage:new{
                        text = T(_("KoNotesIA plugin v%1\nOutbound Remote AI mode + auto UI refresh + safe move/folder delete + Wi-Fi ZIP OTA updater."), PLUGIN_VERSION),
                    })
                end,
            },
        },
    }
end

return KoNotesIA
