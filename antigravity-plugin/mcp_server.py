#!/usr/bin/env python3
"""AGY Switch 官方 MCP App Server（纯 Python 3.9 标准库，零外部依赖）。"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

PLUGIN_DIR = Path(__file__).resolve().parent
SERVER_PY = PLUGIN_DIR.parent / "server.py"
COCKPIT_HTML = PLUGIN_DIR / "cockpit.html"
APP_URI = "ui://agy-switch/cockpit.html"
PYTHON_BIN = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable


def _run_server_cli(args: list, timeout: float = 10.0) -> Dict[str, Any]:
    try:
        out = subprocess.check_output(
            [PYTHON_BIN, str(SERVER_PY)] + args,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        ).decode("utf-8", errors="replace")
        return json.loads(out)
    except Exception as e:
        return {"error": str(e)}


def _build_cockpit_snapshot() -> Dict[str, Any]:
    st = _run_server_cli(["--cli-status"], timeout=8.0)
    an = _run_server_cli(["--cli-analytics", "--days", "7"], timeout=8.0)
    return {
        "status": st,
        "analytics": an,
    }


def _handle_tools_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "open_cockpit":
        snap = _build_cockpit_snapshot()
        st = snap.get("status") or {}
        run_id = st.get("running_id") or "未运行"
        recs = st.get("recommended_ids") or []
        summary = f"AGY Switch v{st.get('version', '7.0.0')} · 当前运行：{run_id} · 首选接力：{recs[0] if recs else '无'}"
        return {
            "content": [{"type": "text", "text": summary}],
            "structuredContent": snap,
        }

    if name == "cockpit_action":
        act = str((args or {}).get("action") or "refresh")
        if act == "refresh":
            snap = _build_cockpit_snapshot()
            return {"content": [{"type": "text", "text": "已刷新"}], "structuredContent": snap}
        if act == "handoff":
            res = _run_server_cli(["--cli-handoff"])
            snap = _build_cockpit_snapshot()
            snap["actionResult"] = res
            return {"content": [{"type": "text", "text": "已生成 HANDOFF_AUTO.md"}], "structuredContent": snap}
        if act == "cache_audit":
            res = _run_server_cli(["--cli-cache-audit"], timeout=15.0)
            return {"content": [{"type": "text", "text": "缓存扫描完成"}], "structuredContent": {"cacheAudit": res}}
        if act == "cache_clean":
            res = _run_server_cli(["--cli-cache-clean"], timeout=15.0)
            audit = _run_server_cli(["--cli-cache-audit"], timeout=15.0)
            return {"content": [{"type": "text", "text": "缓存清理完成"}], "structuredContent": {"actionResult": res, "cacheAudit": audit}}
        if act == "open_app":
            subprocess.Popen(["open", "/Applications/AGY Switch.app"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"content": [{"type": "text", "text": "已唤醒 AGY Switch"}], "structuredContent": {"ok": True}}
        return {"content": [{"type": "text", "text": f"未知操作: {act}"}], "isError": True}

    if name == "agy_fleet_snapshot":
        snap = _run_server_cli(["--cli-fleet-snapshot"], timeout=12.0)
        if "error" in snap:
            return {"content": [{"type": "text", "text": f"获取舰队快照失败: {snap['error']}"}], "isError": True}
        agy = snap.get("antigravity") or {}
        pool = agy.get("pool") or {}
        br = snap.get("browser_risk") or {}
        wl = snap.get("watch_locks") or {}
        summary = (
            f"AGY 运行: {agy.get('running_id') or '未运行'} "
            f"(可用 {pool.get('ready', 0)}/{pool.get('total', 0)}) · "
            f"观察锁 {wl.get('active_count', 0)} · "
            f"浏览器风控 {br.get('status', 'unknown')} (混登 {br.get('mixed_profile_count', 0)})"
        )
        return {
            "content": [{"type": "text", "text": summary}],
            "structuredContent": snap,
        }

    return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}


def handle_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None

    def ok(result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    if method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return ok({
            "protocolVersion": proto,
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "agy-switch-cockpit", "version": "7.2.0"},
        })

    if method == "ping":
        return ok({})

    if method == "resources/list":
        return ok({
            "resources": [
                {
                    "uri": APP_URI,
                    "name": "AGY Switch Cockpit",
                    "description": "AGY Switch 多账号池与 512K 上下文实时驾驶舱",
                    "mimeType": "text/html;profile=mcp-app",
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        })

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri != APP_URI:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": f"Resource not found: {uri}"}}
        html = COCKPIT_HTML.read_text(encoding="utf-8") if COCKPIT_HTML.is_file() else "<html><body>cockpit.html missing</body></html>"
        return ok({
            "contents": [
                {
                    "uri": APP_URI,
                    "mimeType": "text/html;profile=mcp-app",
                    "text": html,
                }
            ]
        })

    if method == "tools/list":
        return ok({
            "tools": [
                {
                    "name": "open_cockpit",
                    "description": "打开 AGY Switch 驾驶舱，查看全账号池 G4 余量、512K 上下文与代理 IP 状态。",
                    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "_meta": {
                        "ui": {"resourceUri": APP_URI},
                        "com.google.antigravity/ui": {
                            "entrypoints": [
                                {"type": "aux_pane", "title": "AGY 驾驶舱"},
                                {"type": "global", "title": "AGY 驾驶舱"},
                            ]
                        },
                    },
                },
                {
                    "name": "cockpit_action",
                    "description": "App-only action bridge for AGY Switch Cockpit.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"action": {"type": "string"}},
                        "required": ["action"],
                    },
                    "_meta": {"ui": {"visibility": ["app"]}},
                },
                {
                    "name": "agy_fleet_snapshot",
                    "description": "获取 AGY Switch 全舰队统一只读快照（Antigravity 账号池、Gemini 原生槽位与冷却、6 条专题 Lane、48h 观察锁与浏览器多号混登预警）。",
                    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                },
            ]
        })

    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        return ok(_handle_tools_call(tname, targs))

    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except Exception as e:
            sys.stderr.write(f"[agy-switch-mcp] {e}\n")


if __name__ == "__main__":
    main()
