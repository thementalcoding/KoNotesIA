local JSON = require("json")
local http = require("socket.http")
local ltn12 = require("ltn12")
local logger = require("logger")
local socketutil = require("socketutil")

local has_https, https = pcall(require, "ssl.https")

local Client = {}

local function normalizeUrl(url)
    if not url then
        return ""
    end
    return (url:gsub("%s+$", ""):gsub("/+$", ""))
end

local function urlEncode(str)
    if not str then
        return ""
    end
    return (tostring(str):gsub("([^%w%-_%.~])", function(c)
        return string.format("%%%02X", string.byte(c))
    end))
end

local function doRequest(method, url, token, body_table, sink_file_path, _redirects)
    local redirects = _redirects or 0
    local is_https = url:match("^https://") ~= nil
    if is_https and not has_https then
        return false, "HTTPS is not available in this KOReader build"
    end

    local headers = {
        ["Accept"] = sink_file_path and "*/*" or "application/vnd.github+json, application/json",
        ["User-Agent"] = "KoNotesIA-KOReader/0.0.4.1",
    }

    if token and token ~= "" then
        headers["Authorization"] = "Bearer " .. token
    end

    local payload_str = nil
    if body_table ~= nil then
        local ok_enc, encoded = pcall(JSON.encode, body_table)
        if not ok_enc then
            return false, "Failed to encode JSON payload: " .. tostring(encoded)
        end
        payload_str = encoded
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = tostring(#payload_str)
    end

    local response_chunks = {}
    local sink
    if sink_file_path then
        local fh, err = io.open(sink_file_path, "wb")
        if not fh then
            return false, "Cannot open file for writing: " .. tostring(err)
        end
        sink = ltn12.sink.file(fh)
    else
        sink = ltn12.sink.table(response_chunks)
    end

    local request = {
        url = url,
        method = method,
        headers = headers,
        sink = sink,
    }

    if payload_str then
        request.source = ltn12.source.string(payload_str)
    end

    local transport = is_https and https or http
    socketutil:set_timeout(socketutil.LARGE_BLOCK_TIMEOUT, socketutil.LARGE_TOTAL_TIMEOUT)
    local ok, code, _resp_headers, status = transport.request(request)
    socketutil:reset_timeout()

    if not ok then
        logger.warn("KoNotesIA: request error:", code)
        return false, tostring(code or "Network error")
    end

    local numeric_code = tonumber(code)
    -- Follow HTTP redirects (needed for GitHub Release asset downloads)
    if method == "GET" and redirects < 5 and (numeric_code == 301 or numeric_code == 302 or numeric_code == 303 or numeric_code == 307 or numeric_code == 308) then
        local loc = nil
        if type(_resp_headers) == "table" then
            for k, v in pairs(_resp_headers) do
                if tostring(k):lower() == "location" then
                    loc = tostring(v)
                    break
                end
            end
        end
        if loc and loc ~= "" then
            if sink_file_path then
                os.remove(sink_file_path)
            end
            return doRequest("GET", loc, nil, nil, sink_file_path, redirects + 1)
        end
    end

    local raw_body = sink_file_path and "" or table.concat(response_chunks)
    if not numeric_code or numeric_code < 200 or numeric_code >= 300 then
        logger.warn("KoNotesIA: HTTP error:", code, raw_body)
        return false, string.format("HTTP %s: %s", tostring(code or status), raw_body ~= "" and raw_body or "Request failed")
    end

    if sink_file_path then
        return true, { path = sink_file_path }
    end

    if raw_body ~= "" then
        local ok_dec, decoded = pcall(JSON.decode, raw_body)
        if ok_dec then
            return true, decoded
        end
    end

    return true, { status = "ok" }
end

function Client.checkHealth(server_url, token)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("GET", base .. "/health", token, nil)
end

function Client.syncBook(server_url, token, payload)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/sync", token, payload)
end

function Client.syncDeviceCatalog(server_url, token, payload)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/device/catalog", token, payload)
end

function Client.syncReadingStats(server_url, token, payload)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/reading-stats/sync", token, payload)
end

function Client.getPendingTransfers(server_url, token, device_name)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    local query = "?status=pending"
    if device_name and device_name ~= "" then
        query = query .. "&device=" .. urlEncode(device_name)
    end
    return doRequest("GET", base .. "/api/v1/device/queue" .. query, token, nil)
end

function Client.downloadCalibreBook(server_url, token, calibre_book_id, fmt, target_path)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    local url = string.format("%s/api/v1/calibre/books/%s/download/%s", base, tostring(calibre_book_id), urlEncode(fmt))
    return doRequest("GET", url, token, nil, target_path)
end

function Client.ackTransfer(server_url, token, transfer_id)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/device/queue/" .. tostring(transfer_id) .. "/ack", token, {})
end

function Client.registerRemote(server_url, token, payload)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/device/remote", token, payload)
end

function Client.getLatestPlugin(server_url, token)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("GET", base .. "/api/v1/plugin/latest", token, nil)
end

function Client.downloadPluginZip(server_url, token, target_path)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("GET", base .. "/api/v1/plugin/download", token, nil, target_path)
end

function Client.getLatestPluginFromGitHub(repo)
    local clean_repo = normalizeUrl(repo)
    if clean_repo == "" then
        return false, "GitHub repository is not configured"
    end
    local api_url = "https://api.github.com/repos/" .. clean_repo .. "/releases/latest"
    local ok, data = doRequest("GET", api_url, nil, nil)
    if not ok or type(data) ~= "table" then
        return false, data
    end
    local tag = tostring(data.tag_name or ""):gsub("^v", "")
    if tag == "" then
        return false, "No version tag found in latest GitHub release"
    end
    local download_url = nil
    for _, asset in ipairs(data.assets or {}) do
        local name = tostring(asset.name or ""):lower()
        if name == "konotesia.koplugin.zip" or name:match("%.zip$") then
            download_url = tostring(asset.browser_download_url or "")
            if name == "konotesia.koplugin.zip" then
                break
            end
        end
    end
    if not download_url or download_url == "" then
        return false, "No plugin ZIP asset found in GitHub release v" .. tag
    end
    local body = tostring(data.body or "")
    local crc32 = body:match("[Cc][Rr][Cc]32:%s*([0-9a-fA-F]+)") or ""
    return true, {
        version = tag,
        download_url = download_url,
        crc32 = crc32:lower(),
        source = "github",
        repo = clean_repo,
    }
end

function Client.downloadUrl(url, target_path)
    if not url or url == "" then
        return false, "Download URL is empty"
    end
    return doRequest("GET", url, nil, nil, target_path)
end

function Client.reportError(server_url, token, payload)
    local base = normalizeUrl(server_url)
    if base == "" then
        return false, "Server URL is not configured"
    end
    return doRequest("POST", base .. "/api/v1/errors", token, payload)
end

return Client
