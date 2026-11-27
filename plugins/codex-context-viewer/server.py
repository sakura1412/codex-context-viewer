"""Local stdio MCP server for the Codex usage panel."""
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
from uuid import UUID

from resources.collector import Collector, read_live_quota

APP_NAME = "codex-context-viewer"
APP_VERSION = "2.0.0"
RESOURCE = "ui://codex-context-viewer/usage.html"
MIME = "text/html;profile=mcp-app"
ASSETS = Path(__file__).with_name("resources")
META = "codex-context-viewer"
SUPPORTED_MCP = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")

RESOURCE_DESCRIPTOR = {
    "uri": RESOURCE, "name": "Codex 用量看板", "mimeType": MIME,
    "_meta": {"ui": {"prefersBorder": False}},
}
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}


def opener(name, title, entrypoint):
    return {
        "name": name, "title": title,
        "description": "在 Codex 内打开本地用量看板。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": READ_ONLY,
        "_meta": {
            "ui": {"resourceUri": RESOURCE, "visibility": ["app"]},
            "openai/ui": {"entrypoints": [{"type": entrypoint}]},
        },
    }


TOOLS = [
    opener("open_overview", "用量统计", "global"),
    opener("open_session_panel", "会话用量", "thread"),
    {
        "name": "read_usage_snapshot",
        "description": "供看板读取本机统计和最近额度快照。",
        "inputSchema": {
            "type": "object",
            "properties": {"refreshQuota": {"type": "boolean", "default": False}},
            "additionalProperties": False,
        },
        "annotations": {**READ_ONLY, "openWorldHint": True},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


@lru_cache(maxsize=1)
def app_html():
    html = (ASSETS / "index.html").read_text(encoding="utf-8")
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    scripts = [(ASSETS / source).read_text(encoding="utf-8")
               for source in ("dashboard.js", "bridge.js")]
    return html.replace("<!-- dashboard-style -->", "<style>" + css + "</style>").replace(
        "<!-- dashboard-scripts -->", "\n".join("<script>" + script + "</script>" for script in scripts)
    )


def codex_cli():
    candidates = [
        os.environ.get("CODEX_CLI_PATH"), shutil.which("codex"),
        Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        Path("/Applications/Codex.app/Contents/Resources/codex"),
        Path("/opt/homebrew/bin/codex"), Path.home() / ".local" / "bin" / "codex",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def merged_rates(records, live):
    rates = {}
    for record in (*records, *live):
        key = record["id"]
        if key not in rates or record["at"] >= rates[key]["at"]:
            rates[key] = record
    return sorted(rates.values(), key=lambda row: (row["id"] != "codex", row["id"]))


def tool_result(text, metadata=None, error=False):
    result = {"content": [{"type": "text", "text": text}]}
    if metadata is not None:
        result["_meta"] = {META: metadata}
    if error:
        result["isError"] = True
    return result


def current_thread(params):
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return None
    thread = meta.get("threadId")
    if not isinstance(thread, str):
        return None
    try:
        return str(UUID(thread))
    except ValueError:
        return None


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class MeterServer:
    def __init__(self, home):
        self.collector = Collector(home)
        self.live_rates = []
        self.quota_status = None
        self.last_quota_attempt = -math.inf

    def snapshot(self, refresh_quota=False, thread_id=None):
        if refresh_quota and time.monotonic() - self.last_quota_attempt > 15:
            self.last_quota_attempt = time.monotonic()
            binary = codex_cli()
            result = read_live_quota(binary) if binary else {
                "quotaStatus": "找不到 Codex CLI，当前显示本地额度快照。",
            }
            self.live_rates = result.get("rates", self.live_rates)
            self.quota_status = result["quotaStatus"]
        snapshot = self.collector.snapshot(thread_id)
        snapshot["rates"] = merged_rates(snapshot["rates"], self.live_rates)
        if self.quota_status:
            snapshot["quotaStatus"] = self.quota_status
        return snapshot

    def call_tool(self, params):
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "arguments must be an object")
        initial_tab = {"open_overview": "history", "open_session_panel": "context"}.get(name)
        if initial_tab is not None and arguments:
            raise RpcError(-32602, "This entrypoint accepts no arguments")
        if name == "read_usage_snapshot":
            if arguments.keys() - {"refreshQuota"} or not isinstance(arguments.get("refreshQuota", False), bool):
                raise RpcError(-32602, "refreshQuota must be boolean")
        elif initial_tab is None:
            raise RpcError(-32602, "Unknown tool")
        thread_id = current_thread(params) if initial_tab != "history" else None
        try:
            snapshot = self.snapshot(refresh_quota=arguments.get("refreshQuota", False), thread_id=thread_id)
        except (OSError, ValueError) as error:
            print(f"Cannot read local usage: {type(error).__name__}", file=sys.stderr)
            return tool_result("读取本地用量失败。", error=True)
        data = {"snapshot": snapshot}
        if initial_tab is not None:
            data["initialTab"] = initial_tab
        if thread_id is not None:
            data["threadId"] = thread_id
        return tool_result("用量已在 Codex 插件面板中显示。", data)

    def dispatch(self, method, params):
        if method == "initialize":
            requested = params.get("protocolVersion")
            return {
                "protocolVersion": requested if requested in SUPPORTED_MCP else SUPPORTED_MCP[-1],
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": APP_NAME, "title": "Codex 用量统计", "version": APP_VERSION},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            return self.call_tool(params)
        if method == "resources/list":
            return {"resources": [RESOURCE_DESCRIPTOR]}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/read":
            if params.get("uri") != RESOURCE:
                raise RpcError(-32002, "Resource not found")
            return {"contents": [{
                "uri": RESOURCE, "mimeType": MIME, "text": app_html(),
                "_meta": RESOURCE_DESCRIPTOR["_meta"],
            }]}
        raise RpcError(-32601, "Method not found")

    def respond(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if "id" not in request:
            return None
        envelope = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise RpcError(-32602, "params must be an object")
            return {**envelope, "result": self.dispatch(request.get("method"), params)}
        except RpcError as error:
            return {**envelope, "error": {"code": error.code, "message": str(error)}}
        except (OSError, ValueError, TypeError) as error:
            print(f"MCP request failed: {type(error).__name__}", file=sys.stderr)
            return {**envelope, "error": {"code": -32603, "message": "Internal error"}}


def main():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    server = MeterServer(home)
    for line in sys.stdin.buffer:
        try:
            reply = server.respond(json.loads(line))
        except (ValueError, UnicodeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=True, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
