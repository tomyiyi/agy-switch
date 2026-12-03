#!/usr/bin/env python3
"""AGY Switch SessionStart Hook: 仅在存在近期交接单或当前账号低余量时注入轻量提示（<80ms，正常情况零开销）。"""

import json
import sys
import time
from pathlib import Path


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    cwd = str(payload.get("cwd") or "").strip()
    if not cwd:
        wps = payload.get("workspacePaths") or []
        if isinstance(wps, list) and wps:
            cwd = str(wps[0] or "").strip()

    notes = []
    now = time.time()

    # 1. 检测 30 分钟内刚更新的交接单
    if cwd:
        ws = Path(cwd)
        for name in ("HANDOFF.md", "HANDOFF_AUTO.md"):
            fp = ws / name
            try:
                if fp.is_file() and (now - fp.stat().st_mtime) <= 1800:
                    notes.append(f"检测到近期交接单 {name}，请先阅读后再继续任务。")
                    break
            except Exception:
                pass

    # 2. 低成本检查当前运行账号余量（<=20% 时提示）
    try:
        repo_root = Path(__file__).resolve().parent.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        import server  # type: ignore

        state = server._read_state_snapshot()
        accounts, _, running_id, rec_ids = server.list_accounts(state)
        active = next((a for a in accounts if a["id"] == running_id), None)
        if active:
            cq = active.get("cockpit_quota") or {}
            g4 = cq.get("g4_neon_pct") if cq.get("g4_neon_pct") is not None else cq.get("g4_carbon_pct")
            if g4 is not None and g4 <= 20:
                rec = rec_ids[0] if rec_ids else ""
                tip = f"当前账号 {running_id} G4 余量仅剩 {g4}%"
                if rec:
                    tip += f"，建议切到 {rec} 接力"
                notes.append(tip + "。")
    except Exception:
        pass

    if not notes:
        sys.stdout.write("{}")
        return

    msg = "[AGY Switch] " + " ".join(notes)
    sys.stdout.write(json.dumps({
        "injectSteps": [
            {"systemMessage": {"systemMessage": msg}}
        ]
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
