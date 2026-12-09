#!/usr/bin/env python3
"""AGY <-> Gemini macOS App 本地零风控双向桥梁（CLI + MCP stdio 双模式）。

纯 Python 3.9+ 标准库，基于本机 cua-driver 后台无感操控原生 Gemini.app：
- 正向（AGY -> Gemini App）：不抢焦点发送任务、自动等待完成、提取完整回复。
- 反向（Gemini App -> AGY）：Gemini App 通过 desktop-commander / agy-fast 读写共享交接单或调用 agy CLI。
- 安全边界：不抓取 OAuth token、不做云端反代、不注入官方客户端二进制。
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REAL_HOME = "/Users/tom"
CUA_BIN = "/Users/tom/.local/bin/cua-driver"
CUA_SESSION = "agy-gemini-bridge"
BRIDGE_LOG = Path(REAL_HOME) / ".agy-switch" / "bridge_history.jsonl"
BRIDGE_LOCK = Path(REAL_HOME) / ".agy-switch" / "gemini_bridge.lock"
LANES_ROOT = Path(REAL_HOME) / "Desktop" / "workspace" / "gemini-lanes"
LANES_REGISTRY = LANES_ROOT / "lanes.json"


@contextlib.contextmanager
def _ui_lock(timeout_sec: float = 45.0):
    """全局排他文件锁：多个 Antigravity 对话并发派单时自动排队，防止抢输入框。"""
    BRIDGE_LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = BRIDGE_LOCK.open("a+", encoding="utf-8")
    deadline = time.time() + max(5.0, float(timeout_sec))
    acquired = False
    try:
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    raise TimeoutError("等待 Gemini App 派单队列锁超时")
                time.sleep(0.25)
        yield
    finally:
        if acquired:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        f.close()


def _cua_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["HOME"] = REAL_HOME
    return env


def _cua_call(tool: str, args: Dict[str, Any], timeout: float = 20.0) -> Dict[str, Any]:
    cmd = [CUA_BIN, "call", tool, json.dumps(args, ensure_ascii=False)]
    proc = subprocess.run(
        cmd,
        env=_cua_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 and not raw:
        raise RuntimeError(f"cua-driver {tool} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    try:
        return json.loads(raw)
    except Exception as e:
        raise RuntimeError(f"cua-driver {tool} invalid JSON: {e}; raw={raw[:400]}")


def _find_gemini_window(auto_launch: bool = False) -> Optional[Dict[str, Any]]:
    data = _cua_call("list_windows", {})
    windows = data.get("windows") or []
    candidates = [w for w in windows if w.get("app_name") == "Gemini" and (w.get("bounds") or {}).get("width", 0) > 200]
    if candidates:
        candidates.sort(key=lambda w: (bool(w.get("is_on_screen")), w.get("z_index") or 0), reverse=True)
        return candidates[0]
    if auto_launch:
        subprocess.Popen(["open", "-a", "Gemini"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(15):
            time.sleep(1.0)
            w = _find_gemini_window(auto_launch=False)
            if w:
                return w
    return None


def _get_tree(pid: int, window_id: int, max_elements: int = 220, timeout_ms: int = 6000) -> Tuple[str, str, Dict[str, Any]]:
    st = _cua_call(
        "get_window_state",
        {
            "session": CUA_SESSION,
            "pid": pid,
            "window_id": window_id,
            "include_screenshot": False,
            "max_elements": max_elements,
            "timeout_ms": timeout_ms,
        },
        timeout=25.0,
    )
    snap = str(st.get("snapshot_id") or "")
    tree = str(st.get("tree_markdown") or "")
    return snap, tree, st


def _find_token(snap: str, tree: str, pattern: str) -> Optional[str]:
    m = re.search(pattern, tree)
    if not m:
        return None
    return f"{snap}:{m.group(1)}"


def _parse_window_title(tree: str) -> str:
    m = re.search(r'AXWindow\s+"([^"]+)"', tree)
    return m.group(1) if m else ""


def _is_generating(tree: str) -> bool:
    if "id=stop_button" in tree or "AXButton (停止回答)" in tree:
        return True
    if "AXHeading (正在深入思考)" in tree:
        return True
    return False


def _extract_last_reply(tree: str) -> str:
    """从 Gemini App 无障碍树中提取最后一轮回复正文。"""
    lines = tree.splitlines()
    # 定位最后一个 Good response / Copy response 按钮之前的 AXStaticText 块
    anchor_idx = -1
    for i, line in enumerate(lines):
        if "id=thumb-up-unselected" in line or "id=copy-button" in line or "AXButton (Copy response)" in line:
            anchor_idx = i

    search_lines = lines[:anchor_idx] if anchor_idx > 0 else lines
    # 找最后一个 AXStaticText = "..."（跨多行）
    joined = "\n".join(search_lines)
    matches = list(re.finditer(r'AXStaticText\s*=\s*"((?:[^"\\]|\\.)*)"', joined, re.DOTALL))
    # 过滤掉极短的 UI 标签与免责声明
    ignore_prefixes = (
        "Gemini 是一款 AI 工具",
        "正在深入思考",
        "梳理你的研究步骤",
        "Running MCP tool",
        "Listing MCP servers",
    )
    candidates: List[str] = []
    for m in matches:
        txt = m.group(1).replace('\\"', '"').replace("\\n", "\n").strip()
        if len(txt) < 12:
            continue
        if any(txt.startswith(p) for p in ignore_prefixes):
            continue
        candidates.append(txt)

    if not candidates:
        # 兜底：若回复很短，返回最后一条非空 StaticText
        if matches:
            return matches[-1].group(1).replace('\\"', '"').strip()
        return ""
    return candidates[-1]


def _copy_last_reply_via_button(pid: int, wid: int, snap: str, tree: str) -> str:
    """点击最新一条回复的 Copy response 按钮以无截断抓取完整 Markdown（自动备份/还原剪贴板）。"""
    matches = list(re.finditer(r'\[(\d+)\]\s+AXButton\s+\(Copy response\)[^\n]*id=copy-button', tree))
    if not matches or not snap:
        return ""
    token = f"{snap}:{matches[-1].group(1)}"
    prev_clip: Optional[bytes] = None
    try:
        prev_clip = subprocess.run(["pbpaste"], capture_output=True, timeout=3).stdout
    except Exception:
        prev_clip = None
    try:
        subprocess.run(["pbcopy"], input=b"", timeout=3)
        res = _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": token})
        if res.get("status") == "refused" or res.get("error"):
            return ""
        time.sleep(0.45)
        copied = subprocess.run(["pbpaste"], capture_output=True, timeout=3).stdout.decode("utf-8", errors="replace").strip()
        return copied
    except Exception:
        return ""
    finally:
        if prev_clip is not None:
            try:
                subprocess.run(["pbcopy"], input=prev_clip, timeout=3)
            except Exception:
                pass


def _extract_reply_full(pid: int, wid: int, snap: str, tree: str) -> str:
    """优先用 Copy response 获取完整 Markdown，失败时回退到 AXStaticText 解析。"""
    if not _is_generating(tree):
        copied = _copy_last_reply_via_button(pid, wid, snap, tree)
        if copied:
            return copied
    return _extract_last_reply(tree)


def _append_log(record: Dict[str, Any]) -> None:
    try:
        BRIDGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        record["ts"] = datetime.now(timezone.utc).isoformat()
        with BRIDGE_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_lanes() -> Dict[str, Any]:
    if not LANES_REGISTRY.exists():
        return {"lanes": {}}
    try:
        return json.loads(LANES_REGISTRY.read_text(encoding="utf-8"))
    except Exception:
        return {"lanes": {}}


def _save_lanes(data: Dict[str, Any]) -> None:
    LANES_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = LANES_REGISTRY.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(LANES_REGISTRY)


def _parse_notebooks(tree: str) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for m in re.finditer(r'\[(\d+)\]\s+AXButton\s+\(([^)]+)\)\s+\[id=(notebooks/[^\s\]]+)', tree):
        items.append({"row": m.group(1), "name": m.group(2).strip(), "id": m.group(3).strip()})
    return items


def _parse_chats(tree: str) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for m in re.finditer(r'\[(\d+)\]\s+AXButton\s+\(([^)]+)\)\s+\[id=(sidebar\.conversation\.[^\s\]]+)', tree):
        items.append({"row": m.group(1), "title": m.group(2).strip(), "id": m.group(3).strip()})
    return items


def gemini_list_notebooks() -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=False)
    if not win:
        return {"ok": False, "error": "Gemini App 未运行"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=180)
    return {"ok": True, "snapshot_id": snap, "notebooks": _parse_notebooks(tree)}


def gemini_list_chats() -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=False)
    if not win:
        return {"ok": False, "error": "Gemini App 未运行"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=200)
    return {"ok": True, "snapshot_id": snap, "chats": _parse_chats(tree)}


def gemini_open_notebook(name_or_id: str) -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=True)
    if not win:
        return {"ok": False, "error": "无法定位或启动 Gemini App"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=180)
    target = None
    for nb in _parse_notebooks(tree):
        if nb["id"] == name_or_id or nb["name"] == name_or_id or name_or_id in nb["name"]:
            target = nb
            break
    if not target:
        return {"ok": False, "error": f"未找到笔记本: {name_or_id}"}
    _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": f"{snap}:{target['row']}"})
    time.sleep(0.6)
    return {"ok": True, "notebook": target}


def gemini_switch_chat(query_or_id: str) -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=True)
    if not win:
        return {"ok": False, "error": "无法定位或启动 Gemini App"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=200)
    target = None
    for ch in _parse_chats(tree):
        if ch["id"] == query_or_id or ch["title"] == query_or_id or query_or_id in ch["title"]:
            target = ch
            break
    if not target:
        return {"ok": False, "error": f"未找到对话: {query_or_id}"}
    _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": f"{snap}:{target['row']}"})
    time.sleep(0.6)
    return {"ok": True, "chat": target}


def gemini_create_notebook(name: str) -> Dict[str, Any]:
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "笔记本名称不能为空"}
    win = _find_gemini_window(auto_launch=True)
    if not win:
        return {"ok": False, "error": "无法定位或启动 Gemini App"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=180)
    # 幂等：已存在直接返回
    for nb in _parse_notebooks(tree):
        if nb["name"] == name:
            return {"ok": True, "existed": True, "notebook": nb}

    new_btn = _find_token(snap, tree, r'\[(\d+)\]\s+AXButton\s+\(新建笔记本\)\s+\[id=newNotebookRow')
    if not new_btn:
        return {"ok": False, "error": "未找到「新建笔记本」按钮"}
    _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": new_btn})
    time.sleep(0.6)

    snap2, tree2, _ = _get_tree(pid, wid, max_elements=180)
    field_token = _find_token(snap2, tree2, r'\[(\d+)\]\s+AXTextField[^\n]*输入笔记本名称')
    if not field_token:
        return {"ok": False, "error": "未找到新建笔记本名称输入框"}

    res = _cua_call(
        "run_steps",
        {
            "session": CUA_SESSION,
            "steps": [
                {
                    "tool": "type_text",
                    "args": {
                        "pid": pid,
                        "window_id": wid,
                        "element_token": field_token,
                        "text": name,
                        "delivery_mode": "background",
                    },
                }
            ],
            "observe": {"pid": pid, "window_id": wid, "include_screenshot": False, "max_elements": 180},
        },
        timeout=20.0,
    )
    if not res.get("ok"):
        return {"ok": False, "error": f"输入笔记本名称失败: {res}"}

    snap3, tree3, _ = _get_tree(pid, wid, max_elements=180)
    create_btn = _find_token(snap3, tree3, r'\[(\d+)\]\s+AXButton\s+\(创建\)\s+\[id=tab_stop_创建')
    if not create_btn:
        return {"ok": False, "error": "未找到「创建」按钮"}
    _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": create_btn})

    # 等待稳定 UUID notebooks/<uuid> 出现
    for _ in range(10):
        time.sleep(0.8)
        _, tree4, _ = _get_tree(pid, wid, max_elements=180)
        for nb in _parse_notebooks(tree4):
            if nb["name"] == name:
                return {"ok": True, "existed": False, "notebook": nb}
    return {"ok": True, "existed": False, "notebook": {"name": name, "id": ""}}


def gemini_init_lane(slug: str, name: str, brief: str = "") -> Dict[str, Any]:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (slug or "").strip()).strip("-").lower()
    if not slug or not name.strip():
        return {"ok": False, "error": "slug 和 name 不能为空"}
    lane_dir = LANES_ROOT / slug
    outbox_dir = lane_dir / "outbox"
    outbox_dir.mkdir(parents=True, exist_ok=True)
    brief_path = lane_dir / "BRIEF.md"
    if not brief_path.exists():
        brief_path.write_text(
            f"# {name} (`{slug}`)\n\n"
            f"- **本地目录**：`{lane_dir}`\n"
            f"- **产物落盘**：`{outbox_dir}`\n"
            f"- **职责说明**：{brief or '按本专题独立推进，长结果写入 outbox/ 并回传精简结论。'}\n",
            encoding="utf-8",
        )
    nb_res = gemini_create_notebook(name)
    nb = nb_res.get("notebook") or {}
    reg = _load_lanes()
    existing = (reg.get("lanes") or {}).get(slug) or {}
    reg.setdefault("lanes", {})[slug] = {
        "slug": slug,
        "name": name,
        "notebook_id": nb.get("id") or existing.get("notebook_id") or "",
        "workspace_dir": str(lane_dir),
        "outbox_dir": str(outbox_dir),
        "conversation_id": existing.get("conversation_id") or "",
        "brief": brief or existing.get("brief") or "",
    }
    _save_lanes(reg)
    return {"ok": bool(nb_res.get("ok")), "lane": reg["lanes"][slug], "notebook_existed": nb_res.get("existed", False)}


def gemini_status() -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=False)
    if not win:
        return {"ok": False, "running": False, "error": "Gemini App 未运行或无可见窗口"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=140)
    return {
        "ok": True,
        "running": True,
        "pid": pid,
        "window_id": wid,
        "title": _parse_window_title(tree),
        "generating": _is_generating(tree),
        "snapshot_id": snap,
    }


def gemini_new_chat(task_mode: bool = True) -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=True)
    if not win:
        return {"ok": False, "error": "无法定位或启动 Gemini App"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=140)
    btn = _find_token(snap, tree, r'\[(\d+)\]\s+AXButton\s+\(发起新对话\)')
    if not btn:
        return {"ok": False, "error": "未找到「发起新对话」按钮"}
    _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": btn})
    time.sleep(0.7)
    switched_task = False
    if task_mode:
        snap2, tree2, _ = _get_tree(pid, wid, max_elements=180)
        task_btn = _find_token(snap2, tree2, r'\[(\d+)\]\s+AXButton\s+\(任务\)\s+\[id=chat-input-mode-assign')
        if task_btn:
            _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": task_btn})
            time.sleep(0.5)
            switched_task = True
    return {"ok": True, "pid": pid, "window_id": wid, "action": "new_chat", "task_mode": switched_task}


def gemini_wait_reply(timeout_sec: int = 180) -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=False)
    if not win:
        return {"ok": False, "error": "Gemini App 未运行"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    started_at = time.time()
    deadline = started_at + max(10, int(timeout_sec))
    last_tree = ""
    while time.time() < deadline:
        snap_now, tree_now, _ = _get_tree(pid, wid, max_elements=1500, timeout_ms=8000)
        last_tree = tree_now
        if not _is_generating(tree_now):
            return {
                "ok": True,
                "completed": True,
                "elapsed_sec": round(time.time() - started_at, 1),
                "title": _parse_window_title(tree_now),
                "reply": _extract_reply_full(pid, wid, snap_now, tree_now),
            }
        time.sleep(3.0)
    return {
        "ok": True,
        "completed": False,
        "timed_out": True,
        "elapsed_sec": round(time.time() - started_at, 1),
        "reply": _extract_last_reply(last_tree) if last_tree else "",
    }


def gemini_read_last_reply() -> Dict[str, Any]:
    win = _find_gemini_window(auto_launch=False)
    if not win:
        return {"ok": False, "error": "Gemini App 未运行"}
    pid, wid = int(win["pid"]), int(win["window_id"])
    snap, tree, _ = _get_tree(pid, wid, max_elements=1500, timeout_ms=8000)
    return {
        "ok": True,
        "title": _parse_window_title(tree),
        "generating": _is_generating(tree),
        "reply": _extract_reply_full(pid, wid, snap, tree),
    }


def gemini_delegate(
    prompt: str,
    lane: str = "",
    new_chat: bool = False,
    wait: bool = True,
    timeout_sec: int = 180,
    save_as: str = "",
) -> Dict[str, Any]:
    prompt = (prompt or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt 不能为空"}

    # 阶段 1：排队持锁完成「切对话 -> 写入 -> 点击提交」，提交完立即释放锁允许下一单并发派发
    with _ui_lock(timeout_sec=60.0):
        win = _find_gemini_window(auto_launch=True)
        if not win:
            return {"ok": False, "error": "无法定位或启动 Gemini App"}
        pid, wid = int(win["pid"]), int(win["window_id"])

        lane_cfg = None
        prev_top_chat_id = ""
        if lane:
            reg = _load_lanes()
            lane_cfg = (reg.get("lanes") or {}).get(lane)
            if not lane_cfg:
                return {"ok": False, "error": f"未找到专题 lane: {lane}，请先运行 init-lane"}
            _, tree_pre, _ = _get_tree(pid, wid, max_elements=180)
            pre_chats = _parse_chats(tree_pre)
            prev_top_chat_id = pre_chats[0]["id"] if pre_chats else ""
            if (not new_chat) and lane_cfg.get("conversation_id"):
                sw = gemini_switch_chat(lane_cfg["conversation_id"])
                if not sw.get("ok"):
                    gemini_new_chat()
            else:
                gemini_new_chat()
            prompt = (
                f"【专题：{lane_cfg['name']} | 本地目录：{lane_cfg['workspace_dir']} | 产物目录：{lane_cfg['outbox_dir']}】\n"
                f"{prompt}"
            )
        elif new_chat:
            nc = gemini_new_chat()
            if not nc.get("ok"):
                return nc

        snap, tree, _ = _get_tree(pid, wid, max_elements=160)
        if _is_generating(tree):
            return {"ok": False, "error": "当前目标对话正在生成上一轮回复，请指定其他 lane 或设 new_chat=true"}

        prev_reply = _extract_last_reply(tree)
        input_token = _find_token(snap, tree, r'\[(\d+)\]\s+AXTextArea\b')
        if not input_token:
            return {"ok": False, "error": "未找到 Gemini App 输入框 (AXTextArea)"}

        send_token = _find_token(snap, tree, r'\[(\d+)\]\s+AXButton\s+\(提交\)')
        if not (send_token and prompt[:24] in tree):
            res = _cua_call(
                "run_steps",
                {
                    "session": CUA_SESSION,
                    "steps": [
                        {
                            "tool": "type_text",
                            "args": {
                                "pid": pid,
                                "window_id": wid,
                                "element_token": input_token,
                                "text": prompt,
                                "delivery_mode": "background",
                            },
                        }
                    ],
                    "observe": {"pid": pid, "window_id": wid, "include_screenshot": False},
                },
                timeout=20.0,
            )
            if not res.get("ok"):
                return {"ok": False, "error": f"输入文本失败: {res}"}

            obs_state = ((res.get("observation") or {}).get("state")) or {}
            snap2 = str(obs_state.get("snapshot_id") or "")
            diff_or_tree = str(obs_state.get("tree_diff") or obs_state.get("tree_markdown") or "")
            send_token = _find_token(snap2, diff_or_tree, r'\[(\d+)\]\s+AXButton\s+\(提交\)')
            if not send_token:
                snap2, tree2, _ = _get_tree(pid, wid, max_elements=160)
                send_token = _find_token(snap2, tree2, r'\[(\d+)\]\s+AXButton\s+\(提交\)') or _find_token(
                    snap2, tree2, r'\[(\d+)\]\s+AXButton[^\n]*id=send_button'
                )

        if not send_token:
            return {"ok": False, "error": "已输入文本，但未找到提交按钮 (send_button)"}

        click_res = _cua_call("click", {"session": CUA_SESSION, "pid": pid, "window_id": wid, "element_token": send_token})
        if click_res.get("status") == "refused" or click_res.get("error"):
            return {"ok": False, "error": f"点击提交按钮失败: {click_res}"}

        started_at = time.time()
        # 刚发完如果是新对话，稍等 1.5s 抓取新创建的 conversation_id 绑定到 lane
        bound_cid = lane_cfg.get("conversation_id", "") if lane_cfg else ""
        if lane_cfg and (new_chat or not bound_cid):
            time.sleep(1.5)
            _, tree_post, _ = _get_tree(pid, wid, max_elements=180)
            post_chats = _parse_chats(tree_post)
            if post_chats and post_chats[0]["id"] != prev_top_chat_id:
                bound_cid = post_chats[0]["id"]
                reg = _load_lanes()
                if lane in (reg.get("lanes") or {}):
                    reg["lanes"][lane]["conversation_id"] = bound_cid
                    reg["lanes"][lane]["conversation_title"] = post_chats[0]["title"]
                    _save_lanes(reg)

    if not wait:
        out = {
            "ok": True,
            "dispatched": True,
            "waiting": False,
            "lane": lane or None,
            "conversation_id": bound_cid or None,
            "pid": pid,
            "window_id": wid,
            "prompt_preview": prompt[:120],
        }
        _append_log({"event": "delegate_async", "lane": lane, "conversation_id": bound_cid, "prompt": prompt[:300]})
        return out

    # 阶段 2：无锁轮询等待生成结束（若期间切过别的对话，收菜时会自动切回 bound_cid）
    seen_generating = False
    deadline = started_at + max(15, int(timeout_sec))
    last_tree = ""
    while time.time() < deadline:
        time.sleep(3.0)
        with _ui_lock(timeout_sec=30.0):
            if bound_cid:
                _, t_chk, _ = _get_tree(pid, wid, max_elements=140)
                if not _is_generating(t_chk):
                    # 确保在目标对话上读状态
                    gemini_switch_chat(bound_cid)
            snap_now, tree_now, _ = _get_tree(pid, wid, max_elements=1500, timeout_ms=8000)
            gen = _is_generating(tree_now)
            reply_now = _extract_last_reply(tree_now)
            has_feedback_bar = ("id=thumb-up-unselected" in tree_now) or ("id=copy-button" in tree_now)
            done_now = (not gen) and (
                (seen_generating and (has_feedback_bar or reply_now))
                or (has_feedback_bar and reply_now and reply_now != prev_reply)
            )
            if done_now:
                reply_now = _extract_reply_full(pid, wid, snap_now, tree_now)
        last_tree = tree_now
        if gen:
            seen_generating = True
            continue
        if done_now:
            elapsed = round(time.time() - started_at, 1)
            chats_now = _parse_chats(tree_now)
            top_chat_id = bound_cid or (chats_now[0]["id"] if chats_now else "")
            saved_path = ""
            if save_as and lane_cfg and reply_now:
                out_p = Path(lane_cfg["outbox_dir"]) / Path(save_as).name
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(reply_now + "\n", encoding="utf-8")
                saved_path = str(out_p)
            out = {
                "ok": True,
                "completed": True,
                "elapsed_sec": elapsed,
                "lane": lane or None,
                "conversation_id": top_chat_id or None,
                "title": _parse_window_title(tree_now),
                "saved_path": saved_path or None,
                "reply": reply_now,
            }
            _append_log({
                "event": "delegate_done",
                "lane": lane,
                "elapsed_sec": elapsed,
                "prompt": prompt[:300],
                "reply_len": len(reply_now),
            })
            return out

    elapsed = round(time.time() - started_at, 1)
    partial = _extract_last_reply(last_tree) if last_tree else ""
    out = {
        "ok": True,
        "completed": False,
        "timed_out": True,
        "elapsed_sec": elapsed,
        "lane": lane or None,
        "conversation_id": bound_cid or None,
        "reply": partial,
        "note": "Gemini App 仍在后台执行，可稍后调用 gemini_collect 获取最终结果。",
    }
    _append_log({"event": "delegate_timeout", "lane": lane, "elapsed_sec": elapsed, "prompt": prompt[:300]})
    return out


def gemini_collect(lane: str, wait: bool = False, timeout_sec: int = 180, save_as: str = "") -> Dict[str, Any]:
    """按专题切回对应对话收菜：读取最新回复，可选等待完成并自动落盘到 outbox/。"""
    reg = _load_lanes()
    lane_cfg = (reg.get("lanes") or {}).get(lane)
    if not lane_cfg:
        return {"ok": False, "error": f"未找到专题 lane: {lane}"}
    cid = lane_cfg.get("conversation_id") or ""
    if not cid:
        return {"ok": False, "error": f"专题 {lane} 尚未绑定对话"}

    started_at = time.time()
    deadline = started_at + max(5, int(timeout_sec))
    while True:
        with _ui_lock(timeout_sec=30.0):
            win = _find_gemini_window(auto_launch=False)
            if not win:
                return {"ok": False, "error": "Gemini App 未运行"}
            pid, wid = int(win["pid"]), int(win["window_id"])
            sw = gemini_switch_chat(cid)
            if not sw.get("ok"):
                return sw
            snap, tree, _ = _get_tree(pid, wid, max_elements=1500, timeout_ms=8000)
            gen = _is_generating(tree)
            reply = _extract_reply_full(pid, wid, snap, tree) if not gen else _extract_last_reply(tree)
        if not gen or not wait or time.time() >= deadline:
            saved_path = ""
            if (not gen) and save_as and reply:
                out_p = Path(lane_cfg["outbox_dir"]) / Path(save_as).name
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(reply + "\n", encoding="utf-8")
                saved_path = str(out_p)
            return {
                "ok": True,
                "lane": lane,
                "conversation_id": cid,
                "generating": gen,
                "completed": not gen,
                "title": _parse_window_title(tree),
                "saved_path": saved_path or None,
                "reply": reply,
            }
        time.sleep(3.0)


def gemini_lanes_status() -> Dict[str, Any]:
    """汇总全部专题通道的实时状态（running / ready / idle / unbound）。"""
    reg = _load_lanes()
    lanes = reg.get("lanes") or {}
    win = _find_gemini_window(auto_launch=False)
    chats_by_id: Dict[str, str] = {}
    if win:
        with _ui_lock(timeout_sec=20.0):
            _, tree, _ = _get_tree(int(win["pid"]), int(win["window_id"]), max_elements=200)
        for ch in _parse_chats(tree):
            chats_by_id[ch["id"]] = ch["title"]

    summary: List[Dict[str, Any]] = []
    for slug, cfg in lanes.items():
        cid = cfg.get("conversation_id") or ""
        live_title = chats_by_id.get(cid, "")
        if not cid:
            st = "unbound"
        elif "进行中" in live_title:
            st = "running"
        elif "准备就绪" in live_title:
            st = "ready"
        elif cid in chats_by_id:
            st = "idle"
        else:
            st = "missing"
        summary.append({
            "slug": slug,
            "name": cfg.get("name", ""),
            "status": st,
            "conversation_id": cid,
            "live_title": live_title or cfg.get("conversation_title", ""),
            "outbox_dir": cfg.get("outbox_dir", ""),
        })
    return {"ok": True, "gemini_running": bool(win), "lanes": summary}


# ---------------- MCP JSON-RPC 2.0 stdio server ----------------

MCP_TOOLS = [
    {
        "name": "gemini_status",
        "description": "查看本机 Gemini macOS App 运行状态、当前对话标题以及是否正在生成回复。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_new_chat",
        "description": "在 Gemini macOS App 中后台点击「发起新对话」，开启干净上下文。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_read_last_reply",
        "description": "读取 Gemini macOS App 当前对话最后一轮的回复正文。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_delegate",
        "description": "把任务在后台（不抢焦点）派发给 Gemini macOS App 执行（消耗 Gemini Pro 独立额度，不消耗 Antigravity 额度），支持按 lane 自动路由到专属笔记本/对话并取回结果。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "要派发给 Gemini App 的完整明确指令。"},
                "lane": {"type": "string", "description": "可选专题 slug（如 ops-radar / competitions / storage-3tb / dev-worker），自动路由到对应笔记本与对话。"},
                "new_chat": {"type": "boolean", "description": "是否先新建对话再发送，默认 false。"},
                "wait": {"type": "boolean", "description": "是否等待回复完成并返回正文，默认 true；设为 false 可排队发送后立即返回实现多专题并发跑。"},
                "timeout_sec": {"type": "integer", "description": "等待超时秒数，默认 180。"},
                "save_as": {"type": "string", "description": "可选文件名（如 report.md），完成后自动保存到该 lane 的 outbox/ 目录。"},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_collect",
        "description": "切回指定 lane 的 Gemini App 专属对话收菜（读取最新回复，可选 wait=true 等它跑完并自动落盘到 outbox/）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lane": {"type": "string", "description": "专题 slug（如 ops-radar / storage-3tb / competitions / dev-worker）"},
                "wait": {"type": "boolean", "description": "若仍在生成中是否等待完成，默认 false"},
                "timeout_sec": {"type": "integer", "description": "等待超时秒数，默认 180"},
                "save_as": {"type": "string", "description": "可选文件名，完成后自动落盘到该 lane 的 outbox/"},
            },
            "required": ["lane"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_lanes_status",
        "description": "查看全部专题通道在 Gemini App 中的实时状态（running / ready / idle / unbound）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_init_lane",
        "description": "创建专题本地目录（~/Desktop/workspace/gemini-lanes/<slug>）并在 Gemini App 幂等创建同名笔记本，写入路由表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "英文短标识，如 ops-radar"},
                "name": {"type": "string", "description": "中文笔记本名称，如 01-云端运维与雷达"},
                "brief": {"type": "string", "description": "专题职责简述"},
            },
            "required": ["slug", "name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_list_notebooks",
        "description": "列出 Gemini App 左侧边栏全部笔记本及其 ID。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_list_chats",
        "description": "列出 Gemini App 左侧边栏全部对话及其 ID。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "gemini_switch_chat",
        "description": "后台切换到 Gemini App 中指定的对话（支持 conversation_id 或标题关键词）。",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "对话 ID 或标题关键词"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _handle_mcp_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if name == "gemini_status":
            res = gemini_status()
        elif name == "gemini_new_chat":
            res = gemini_new_chat()
        elif name == "gemini_read_last_reply":
            res = gemini_read_last_reply()
        elif name == "gemini_list_notebooks":
            res = gemini_list_notebooks()
        elif name == "gemini_list_chats":
            res = gemini_list_chats()
        elif name == "gemini_switch_chat":
            res = gemini_switch_chat(str(args.get("query") or ""))
        elif name == "gemini_init_lane":
            res = gemini_init_lane(
                slug=str(args.get("slug") or ""),
                name=str(args.get("name") or ""),
                brief=str(args.get("brief") or ""),
            )
        elif name == "gemini_delegate":
            res = gemini_delegate(
                prompt=str(args.get("prompt") or ""),
                lane=str(args.get("lane") or ""),
                new_chat=bool(args.get("new_chat", False)),
                wait=bool(args.get("wait", True)),
                timeout_sec=int(args.get("timeout_sec", 180)),
                save_as=str(args.get("save_as") or ""),
            )
        elif name == "gemini_collect":
            res = gemini_collect(
                lane=str(args.get("lane") or ""),
                wait=bool(args.get("wait", False)),
                timeout_sec=int(args.get("timeout_sec", 180)),
                save_as=str(args.get("save_as") or ""),
            )
        elif name == "gemini_lanes_status":
            res = gemini_lanes_status()
        else:
            return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
            "isError": not bool(res.get("ok", False)),
        }
    except Exception as e:
        return {"content": [{"type": "text", "text": f"Bridge error: {e}"}], "isError": True}


def _handle_rpc(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": str(params.get("protocolVersion") or "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agy-gemini-bridge", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        result = _handle_mcp_call(str(params.get("name") or ""), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _serve_mcp() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = _handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="AGY <-> Gemini App 本地双向桥梁")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="以 MCP stdio server 模式运行")
    sub.add_parser("status", help="查看 Gemini App 状态")
    sub.add_parser("read", help="读取 Gemini App 最后一轮回复")
    p_wait = sub.add_parser("wait", help="等待当前正在生成的回复完成并读取")
    p_wait.add_argument("--timeout", type=int, default=180, help="等待超时秒数")
    sub.add_parser("new-chat", help="在 Gemini App 新建对话")
    sub.add_parser("list-notebooks", help="列出全部笔记本")
    sub.add_parser("list-chats", help="列出全部对话")
    sub.add_parser("lanes-status", help="查看全部专题实时运行状态")
    p_col = sub.add_parser("collect", help="按专题收菜（读取或等待回复并可选落盘）")
    p_col.add_argument("--lane", required=True)
    p_col.add_argument("--wait", action="store_true")
    p_col.add_argument("--timeout", type=int, default=180)
    p_col.add_argument("--save-as", default="")
    p_nb = sub.add_parser("create-notebook", help="幂等创建笔记本")
    p_nb.add_argument("--name", required=True, help="笔记本名称")
    p_onb = sub.add_parser("open-notebook", help="打开指定笔记本")
    p_onb.add_argument("--target", required=True, help="笔记本名称或 ID")
    p_sw = sub.add_parser("switch-chat", help="切换对话")
    p_sw.add_argument("--query", required=True, help="对话 ID 或标题关键词")
    p_lane = sub.add_parser("init-lane", help="初始化专题目录 + 同名笔记本 + 路由表")
    p_lane.add_argument("--slug", required=True)
    p_lane.add_argument("--name", required=True)
    p_lane.add_argument("--brief", default="")
    p_del = sub.add_parser("delegate", help="后台派发任务给 Gemini App")
    p_del.add_argument("--prompt", required=True, help="派发指令")
    p_del.add_argument("--lane", default="", help="专题 slug（自动路由）")
    p_del.add_argument("--new-chat", action="store_true", help="先新建对话")
    p_del.add_argument("--no-wait", action="store_true", help="发送后立即返回不等待（支持多专题并发跑）")
    p_del.add_argument("--timeout", type=int, default=180, help="等待超时秒数")
    p_del.add_argument("--save-as", default="", help="完成后自动保存到该 lane 的 outbox/ 文件名")

    args = parser.parse_args()
    if args.cmd in (None, "mcp"):
        _serve_mcp()
        return
    if args.cmd == "status":
        print(json.dumps(gemini_status(), ensure_ascii=False, indent=2))
    elif args.cmd == "read":
        print(json.dumps(gemini_read_last_reply(), ensure_ascii=False, indent=2))
    elif args.cmd == "wait":
        print(json.dumps(gemini_wait_reply(timeout_sec=args.timeout), ensure_ascii=False, indent=2))
    elif args.cmd == "new-chat":
        print(json.dumps(gemini_new_chat(), ensure_ascii=False, indent=2))
    elif args.cmd == "list-notebooks":
        print(json.dumps(gemini_list_notebooks(), ensure_ascii=False, indent=2))
    elif args.cmd == "list-chats":
        print(json.dumps(gemini_list_chats(), ensure_ascii=False, indent=2))
    elif args.cmd == "lanes-status":
        print(json.dumps(gemini_lanes_status(), ensure_ascii=False, indent=2))
    elif args.cmd == "collect":
        print(json.dumps(gemini_collect(args.lane, wait=args.wait, timeout_sec=args.timeout, save_as=args.save_as), ensure_ascii=False, indent=2))
    elif args.cmd == "create-notebook":
        print(json.dumps(gemini_create_notebook(args.name), ensure_ascii=False, indent=2))
    elif args.cmd == "open-notebook":
        print(json.dumps(gemini_open_notebook(args.target), ensure_ascii=False, indent=2))
    elif args.cmd == "switch-chat":
        print(json.dumps(gemini_switch_chat(args.query), ensure_ascii=False, indent=2))
    elif args.cmd == "init-lane":
        print(json.dumps(gemini_init_lane(args.slug, args.name, args.brief), ensure_ascii=False, indent=2))
    elif args.cmd == "delegate":
        res = gemini_delegate(
            prompt=args.prompt,
            lane=args.lane,
            new_chat=args.new_chat,
            wait=not args.no_wait,
            timeout_sec=args.timeout,
            save_as=args.save_as,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
