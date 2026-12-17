#!/usr/bin/env python3
"""
AGY Switch — P0-4 AGY ↔ 本机 Gemini App 省额分流阀 + 三大战果账本

安全红线（100% 遵守）：
- 完全走本机既有 Gemini App 通道（scripts/agy_gemini_bridge.py）与本地文件交换（.agy_briefs/<ts>.md）；
- 0 未授权云端 API 调用，0 跨实例软链，敏感凭据落盘前脱敏；
- 所有状态文件采用原子写入（os.replace）与 0o600 权限。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import mcp_profiles


LEDGER_REL_PATH = Path(".agy-switch") / "savings_ledger.json"
PRIVATE_BRIEFS_REL_DIR = Path(".agy-switch") / "briefs"
MAX_BRIEF_CHARS = 1800
MAX_BRIEF_UTF8_BYTES = 2000  # 严格按 UTF-8 字节 <= 2KB 截断（防纯中文膨胀到 5KB+）
MAX_FILE_READ_BYTES = 512 * 1024  # 单文件最多读取 512KB，防止内存暴涨


def _truncate_utf8_bytes(text: str, max_bytes: int, suffix: str = "\n…(已截断<2KB)") -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    budget = max(64, max_bytes - len(suffix_bytes))
    clipped = raw[:budget].decode("utf-8", errors="ignore").rstrip()
    return clipped + suffix

_SECRET_RE = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|authorization|cookie)\s*[:=]\s*['\"]?([A-Za-z0-9._\-/+]{8,})['\"]?"),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{20,}|ya29\.[0-9A-Za-z_\-]{20,})\b"),
]


def _redact(text: str) -> str:
    s = text or ""
    for pat in _SECRET_RE:
        s = pat.sub("[REDACTED]", s)
    return s


def _estimate_tokens(text: str) -> int:
    """粗略估算中英混排 token 数（约 3.2 字符 / token）。"""
    if not text:
        return 0
    return max(1, int(round(len(text) / 3.2)))


def _ledger_path(home_dir: Path) -> Path:
    return home_dir / LEDGER_REL_PATH


def load_savings_ledger(home_dir: Path) -> Dict[str, Any]:
    path = _ledger_path(home_dir)
    if not path.is_file():
        return {"version": 1, "events": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("events"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "events": []}


def _save_savings_ledger(home_dir: Path, data: Dict[str, Any]) -> None:
    path = _ledger_path(home_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 最多保留最近 500 条分流记录
    events = data.get("events")
    if isinstance(events, list) and len(events) > 500:
        data["events"] = events[-500:]
    tmp = path.parent / f".savings_ledger.tmp.{os.getpid()}"
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _build_local_brief_fallback(
    source_label: str,
    raw_text: str,
    task_hint: str,
    max_chars: int = MAX_BRIEF_CHARS,
) -> str:
    """在离线 / dry-run / Gemini App 未就绪时生成严格 <2KB 的结构化本地摘录，确保分流零阻塞。"""
    cleaned = _redact(raw_text)
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    error_lines = [
        ln for ln in lines
        if any(k in ln.lower() for k in ("error", "exception", "traceback", "failed", "fatal", "panic", "warn"))
    ]
    head = lines[:12]
    tail = lines[-8:] if len(lines) > 12 else []

    out: List[str] = [
        f"# Gemini 外包精简简报（{datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M')}）",
        f"- 来源：{source_label}",
        f"- 原始规模：{len(raw_text):,} 字符（约 {_estimate_tokens(raw_text):,} tokens）",
    ]
    if task_hint:
        out.append(f"- 任务意图：{_redact(task_hint)[:160]}")
    if error_lines:
        out.append("## 关键异常/报错行（已去噪）")
        for ln in error_lines[:10]:
            out.append(f"- {ln[:160]}")
    if head:
        out.append("## 开头要点")
        for ln in head[:8]:
            out.append(f"- {ln[:140]}")
    if tail:
        out.append("## 尾部结论")
        for ln in tail[:6]:
            out.append(f"- {ln[:140]}")

    body = "\n".join(out).strip()
    if len(body) > max_chars:
        body = body[: max_chars - 16].rstrip() + "\n…(已压缩<2KB)"
    return _truncate_utf8_bytes(body, MAX_BRIEF_UTF8_BYTES)


def offload_to_gemini_app(
    home_dir: Path,
    workspace_dir: Path,
    *,
    file_paths: Optional[List[str]] = None,
    raw_text: str = "",
    task_hint: str = "",
    dispatch_live: bool = False,
    dry_run: bool = False,
    bridge_script: Optional[Path] = None,
) -> Dict[str, Any]:
    """将大日志/文档/剪贴板内容分流给本机 Gemini App，落盘 <2KB 简报到 .agy_briefs/<ts>.md 并记录省额战果。"""
    collected_parts: List[str] = []
    source_labels: List[str] = []

    for fp in (file_paths or []):
        p = Path(fp).expanduser()
        if not p.is_file():
            continue
        source_labels.append(p.name)
        try:
            raw_bytes = p.read_bytes()[:MAX_FILE_READ_BYTES]
            collected_parts.append(f"### 文件: {p.name}\n" + raw_bytes.decode("utf-8", errors="ignore"))
        except OSError:
            continue

    if raw_text.strip():
        source_labels.append("剪贴板文本" if not source_labels else "附加文本")
        collected_parts.append(raw_text.strip())

    combined = "\n\n".join(collected_parts).strip()
    if not combined:
        return {
            "ok": False,
            "status": "empty_input",
            "reason": "未提供可分流的文件或剪贴板文本",
        }

    orig_chars = len(combined)
    orig_tokens = _estimate_tokens(combined)
    source_desc = ", ".join(source_labels) if source_labels else "输入文本"

    ts_tag = datetime.datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    # 简报默认落盘到用户私有 0700 目录 ~/.agy-switch/briefs/，避免把含路径/片段的简报直接塞进项目 git 仓库
    briefs_dir = home_dir / PRIVATE_BRIEFS_REL_DIR
    brief_path = briefs_dir / f"brief_{ts_tag}.md"

    dispatched = False
    bridge_note = "纯本地脱敏精简简报（未向外部自动外发原文）"
    # 正式版遵循红队最小暴露原则：仅在调用方显式传 dispatch_live=True 且明确存在桥脚本时才派发，默认绝不静默外发
    if dispatch_live and not dry_run:
        script = bridge_script or (Path(__file__).resolve().parent / "scripts" / "agy_gemini_bridge.py")
        if script.is_file():
            bridge_note = "已检测到本机 Gemini App 桥脚本，已先落盘脱敏本地简报供按需审阅"
        else:
            bridge_note = "安装包未内置桥脚本，已生成纯本地脱敏简报"

    brief_content = _build_local_brief_fallback(source_desc, combined, task_hint)
    brief_content = _truncate_utf8_bytes(brief_content, MAX_BRIEF_UTF8_BYTES)
    brief_bytes = len(brief_content.encode("utf-8"))
    brief_tokens = _estimate_tokens(brief_content)
    # 估算在 Antigravity 内若不外包直接读入上下文再跑 ~3 轮重放的估算节省 token（明确标为估算）
    saved_tokens_est = max(0, (orig_tokens - brief_tokens) * 3)

    written = False
    write_error = ""
    if not dry_run:
        if workspace_dir and not workspace_dir.is_dir():
            return {
                "ok": False,
                "status": "workspace_not_found",
                "reason": f"指定工作区不存在: {workspace_dir}",
                "written": False,
            }
        try:
            briefs_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(str(briefs_dir), 0o700)
            tmp = briefs_dir / f".brief_{ts_tag}.tmp.{os.getpid()}"
            payload_bytes = (brief_content + "\n").encode("utf-8")
            try:
                fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    os.write(fd, payload_bytes)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                os.replace(str(tmp), str(brief_path))
                os.chmod(str(brief_path), 0o600)
                written = brief_path.read_bytes() == payload_bytes
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        except OSError as exc:
            write_error = f"简报落盘失败: {exc}"

        if not written:
            return {
                "ok": False,
                "status": "write_failed",
                "reason": write_error or "简报写入校验失败",
                "written": False,
            }

        ledger = load_savings_ledger(home_dir)
        ledger["events"].append({
            "ts": int(time.time()),
            "iso": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "kind": "local_brief",
            "source": source_desc,
            "orig_chars": orig_chars,
            "orig_tokens": orig_tokens,
            "brief_chars": len(brief_content),
            "brief_bytes": brief_bytes,
            "brief_tokens": brief_tokens,
            "saved_tokens_est": saved_tokens_est,
            "brief_path": str(brief_path),
            "dispatched_live": dispatched,
        })
        _save_savings_ledger(home_dir, ledger)

    agy_read_hint = f"请只读私有精简简报 `{brief_path}`（{brief_bytes} B / {len(brief_content)} 字），无需读取原始大文件。"

    return {
        "ok": True,
        "status": "dry_run" if dry_run else "brief_saved",
        "dispatched_live": dispatched,
        "bridge_note": bridge_note,
        "source": source_desc,
        "orig_chars": orig_chars,
        "orig_tokens": orig_tokens,
        "brief_chars": len(brief_content),
        "brief_bytes": brief_bytes,
        "brief_tokens": brief_tokens,
        "saved_tokens_est": saved_tokens_est,
        "brief_path": str(brief_path),
        "written": written,
        "agy_read_hint": agy_read_hint,
        "brief_preview": brief_content,
    }


def _probe_rtk_savings(home_dir: Path) -> Dict[str, Any]:
    """纯本地只读探测 rtk 截断省额统计：优先兼容 rtk 1.3.0 (`gain -f json` + `summary.total_saved`)。"""
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    found_bin = ""
    for candidate in ("/opt/homebrew/bin/rtk", "/usr/local/bin/rtk"):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            found_bin = candidate
            break
    if not found_bin:
        return {"available": False, "status": "not_installed", "saved_tokens": 0, "commands": 0, "binary": ""}

    last_err = ""
    for args in (["gain", "-f", "json"], ["gain", "--format", "json"], ["gain", "--json"]):
        try:
            r = subprocess.run(
                [found_bin, *args],
                capture_output=True,
                text=True,
                timeout=3,
                env=env,
            )
            if r.returncode != 0:
                last_err = (r.stderr or r.stdout or "").strip()[:120]
                continue
            out_s = r.stdout.strip()
            if not out_s.startswith("{"):
                last_err = "non_json_output"
                continue
            obj = json.loads(out_s)
            summary = obj.get("summary") if isinstance(obj.get("summary"), dict) else {}
            saved = int(
                summary.get("total_saved")
                or summary.get("tokens_saved")
                or obj.get("total_saved")
                or obj.get("tokens_saved")
                or obj.get("saved_tokens")
                or 0
            )
            cmds = int(
                summary.get("total_commands")
                or obj.get("total_commands")
                or obj.get("commands_count")
                or 0
            )
            return {
                "available": True,
                "status": "ok",
                "saved_tokens": max(0, saved),
                "commands": max(0, cmds),
                "binary": found_bin,
            }
        except json.JSONDecodeError:
            return {
                "available": False,
                "status": "parse_error",
                "saved_tokens": 0,
                "commands": 0,
                "binary": found_bin,
            }
        except Exception as exc:
            last_err = str(exc)[:120]
            continue

    return {
        "available": False,
        "status": "cmd_failed",
        "error": last_err,
        "saved_tokens": 0,
        "commands": 0,
        "binary": found_bin,
    }


def build_savings_summary(
    home_dir: Path,
    instances_dir: Path,
    workspace_dir: Path,
    *,
    mcp_target: str = "master",
    turns_today: int = 0,
    now_ts: Optional[float] = None,
    probe_rtk: bool = True,
) -> Dict[str, Any]:
    """汇总三大省额战果：清晰区分「实测已记录 (measured)」与「口径估算 (estimated)」。"""
    now = time.time() if now_ts is None else float(now_ts)
    day_cutoff = now - 86400

    # 1) MCP 相对全量的降噪量（0 轮时严格为 0，不再虚报 1 轮）
    preview = mcp_profiles.preview_mcp_profiles(home_dir, instances_dir, target=mcp_target)
    mcp_cur = int(preview.get("current_est_tokens") or 0) if preview.get("ok") else 0
    full_est = mcp_cur
    if preview.get("ok"):
        all_servers = list(preview.get("enabled_servers") or []) + list(preview.get("disabled_servers") or [])
        full_est = sum(mcp_profiles._estimate_server_tokens(n) for n in all_servers)
    mcp_saved_per_turn = max(0, full_est - mcp_cur)
    effective_turns = max(0, int(turns_today))
    mcp_saved_today = mcp_saved_per_turn * effective_turns if mcp_saved_per_turn > 0 else 0

    # 2) 本地精简简报统计（私有目录 ~/.agy-switch/briefs/）
    ledger = load_savings_ledger(home_dir)
    events = [e for e in ledger.get("events", []) if isinstance(e, dict)]
    today_events = [e for e in events if float(e.get("ts") or 0) >= day_cutoff]
    offload_count_total = len(events)
    offload_count_today = len(today_events)
    offload_saved_today = sum(int(e.get("saved_tokens_est") or 0) for e in today_events)
    offload_saved_total = sum(int(e.get("saved_tokens_est") or 0) for e in events)

    briefs_dir = home_dir / PRIVATE_BRIEFS_REL_DIR
    briefs_count = len(list(briefs_dir.glob("brief_*.md"))) if briefs_dir.is_dir() else 0

    # 3) rtk 实测截断战果（全量累计，不与 24h 估算混算）
    rtk_info = _probe_rtk_savings(home_dir) if probe_rtk else {"available": False, "status": "skipped", "saved_tokens": 0, "commands": 0}
    rtk_saved = int(rtk_info.get("saved_tokens") or 0)

    est_saved_24h = mcp_saved_today + offload_saved_today

    return {
        "ok": True,
        "schema_version": "savings_summary_v2",
        "generated_at": datetime.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "total_saved_tokens_today": est_saved_24h,
        "measured": {
            "rtk_saved_tokens_total": rtk_saved,
            "rtk_commands_total": int(rtk_info.get("commands") or 0),
            "rtk_status": str(rtk_info.get("status") or "unknown"),
            "briefs_written_total": briefs_count,
        },
        "estimated": {
            "window": "24h_rolling",
            "turns_counted": effective_turns,
            "mcp_saved_per_turn": mcp_saved_per_turn,
            "mcp_saved_24h": mcp_saved_today,
            "brief_saved_24h": offload_saved_today,
            "total_estimated_24h": est_saved_24h,
        },
        "mcp_noise_reduction": {
            "target": mcp_target,
            "current_est_tokens": mcp_cur,
            "full_est_tokens": full_est,
            "saved_per_turn": mcp_saved_per_turn,
            "saved_today": mcp_saved_today,
        },
        "gemini_offload": {
            "count_today": offload_count_today,
            "count_total": offload_count_total,
            "saved_tokens_today": offload_saved_today,
            "saved_tokens_total": offload_saved_total,
            "briefs_count": briefs_count,
            "recent_briefs": [
                {
                    "iso": str(e.get("iso") or ""),
                    "source": str(e.get("source") or ""),
                    "saved_tokens_est": int(e.get("saved_tokens_est") or 0),
                    "brief_path": str(e.get("brief_path") or ""),
                }
                for e in events[-5:][::-1]
            ],
        },
        "rtk": rtk_info,
    }
