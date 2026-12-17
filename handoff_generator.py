#!/usr/bin/env python3
"""
AGY Switch — 切号前自动无损交接生成器（Smart HANDOFF）

安全红线（100% 遵守）：
- 绝不跨隔离实例软链 `brain/` 或 `projects/`；
- 仅纯本地只读提取旧实例最新 `transcript.jsonl` 尾部摘要 + 目标工作区 `git status/diff --stat`；
- 在用户工作区原子写入严格 <= 800 字的纯文本 `.agy_handoff.md`，并输出极简冷启动恢复提示词（用于一键写入剪贴板）。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


MAX_HANDOFF_CHARS = 800
MAX_HANDOFF_UTF8_BYTES = 2000


def _truncate_utf8_bytes(text: str, max_bytes: int, suffix: str = "\n…(已截断≤2KB)") -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    budget = max(32, max_bytes - len(suffix_bytes))
    clipped = raw[:budget].decode("utf-8", errors="ignore").rstrip()
    return clipped + suffix

# 敏感片段脱敏正则（绝不把任何密钥/Token/Cookie 写进交接文件）
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|authorization|cookie)\s*[:=]\s*['\"]?([A-Za-z0-9._\-/+]{8,})['\"]?"),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{20,}|ya29\.[0-9A-Za-z_\-]{20,})\b"),
]


def _redact_text(text: str) -> str:
    s = text or ""
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s


def _clean_snippet(text: str, max_len: int = 120) -> str:
    s = _redact_text(text)
    s = re.sub(r"<[^>]{1,40}>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        return s[: max_len - 1] + "…"
    return s


def _find_latest_transcript(instance_dir: Path) -> Optional[Path]:
    brain_dir = instance_dir / ".gemini" / "antigravity" / "brain"
    if not brain_dir.is_dir():
        return None
    latest: Optional[Tuple[float, Path]] = None
    try:
        for child in brain_dir.iterdir():
            if not child.is_dir():
                continue
            p = child / ".system_generated" / "logs" / "transcript.jsonl"
            if not p.is_file():
                continue
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if latest is None or mt > latest[0]:
                latest = (mt, p)
    except OSError:
        return None
    return latest[1] if latest else None


def _extract_transcript_tail(
    transcript_path: Optional[Path],
    max_user_items: int = 3,
    max_tools: int = 5,
) -> Dict[str, Any]:
    if not transcript_path or not transcript_path.is_file():
        return {"user_goals": [], "last_reply": "", "recent_tools": [], "session_id": ""}

    user_goals: List[str] = []
    last_reply = ""
    recent_tools: List[str] = []

    try:
        # 仅读尾部最多 256KB，防止大日志阻塞切号
        size = transcript_path.stat().st_size
        with transcript_path.open("rb") as fb:
            if size > 262_144:
                fb.seek(size - 262_144)
                fb.readline()
            raw_lines = fb.read().decode("utf-8", errors="ignore").splitlines()
    except OSError:
        raw_lines = []

    for line in raw_lines:
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        t = str(rec.get("type") or "").upper()
        role = str(rec.get("role") or "").lower()
        content = rec.get("content")
        if isinstance(content, list):
            content = " ".join(
                str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("text")
            )
        if not isinstance(content, str):
            content = ""

        if t == "USER_INPUT" or role == "user":
            cleaned = _clean_snippet(content, 90)
            if cleaned and cleaned != "/compact":
                user_goals.append(cleaned)
        elif t == "PLANNER_RESPONSE" or role == "assistant":
            cleaned = _clean_snippet(content, 130)
            if cleaned:
                last_reply = cleaned
            tcs = rec.get("tool_calls")
            if isinstance(tcs, list):
                for tc in tcs:
                    if isinstance(tc, dict) and tc.get("name"):
                        nm = str(tc["name"])
                        if nm not in recent_tools:
                            recent_tools.append(nm)

    return {
        "user_goals": user_goals[-max_user_items:],
        "last_reply": last_reply,
        "recent_tools": recent_tools[-max_tools:],
        "session_id": transcript_path.parent.parent.parent.name,
    }


def _collect_git_snapshot(workspace_dir: Path) -> Dict[str, Any]:
    if not workspace_dir.is_dir():
        return {"is_git": False, "branch": "", "status_lines": [], "diff_stat": ""}
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"

    def _run_git(args: List[str]) -> str:
        try:
            r = subprocess.run(
                ["git", "-C", str(workspace_dir), *args],
                capture_output=True,
                text=True,
                timeout=4,
                env=env,
            )
            return r.stdout.strip() if r.returncode == 0 else ""
        except Exception:
            return ""

    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    if not branch:
        return {"is_git": False, "branch": "", "status_lines": [], "diff_stat": ""}

    status_raw = _run_git(["status", "--short"])
    status_lines = [ln.strip() for ln in status_raw.splitlines() if ln.strip()][:8]
    diff_stat_raw = _run_git(["diff", "--stat"])
    diff_lines = [ln.strip() for ln in diff_stat_raw.splitlines() if ln.strip()]
    diff_summary = diff_lines[-1] if diff_lines else "工作区无未提交 diff"
    return {
        "is_git": True,
        "branch": branch,
        "status_lines": status_lines,
        "diff_stat": diff_summary,
    }


def generate_handoff(
    instance_dir: Path,
    workspace_dir: Path,
    *,
    from_account: str = "",
    to_account: str = "",
    write_file: bool = True,
    max_chars: int = MAX_HANDOFF_CHARS,
    max_bytes: int = MAX_HANDOFF_UTF8_BYTES,
    private_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成严格 <=800 字且 <=2KB UTF-8 的私有 0600 交接单，写后回读验真。"""
    ts_str = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    latest_tp = _find_latest_transcript(instance_dir)
    tail = _extract_transcript_tail(latest_tp)
    git_info = _collect_git_snapshot(workspace_dir)

    from_lbl = from_account or instance_dir.name
    to_lbl = to_account or "下一个可用账号"

    lines: List[str] = [
        f"# AGY 无损交接 ({ts_str})",
        f"- 切号：{from_lbl} → {to_lbl}",
        f"- 来源会话：`{tail['session_id'] or 'unknown'}`",
        f"- 工作区：`{workspace_dir}`" + (f" (`{git_info['branch']}`)" if git_info["branch"] else ""),
    ]

    if git_info["is_git"]:
        lines.append(f"- Git 改动：{git_info['diff_stat']}")
        if git_info["status_lines"]:
            files_brief = ", ".join(ln.split()[-1] for ln in git_info["status_lines"][:6])
            lines.append(f"- 涉及文件：{files_brief}")

    if tail["user_goals"]:
        lines.append("- 最近目标：")
        for g in tail["user_goals"]:
            lines.append(f"  - {g}")

    if tail["last_reply"]:
        lines.append(f"- 上一步进展：{tail['last_reply']}")

    if tail["recent_tools"]:
        lines.append(f"- 最近工具：{', '.join(tail['recent_tools'])}")

    lines.append("- 续接要求：直接读取本文件续做，不要全仓重扫；优先改动上述涉及文件。")

    content = "\n".join(lines).strip()
    limit_chars = max(200, int(max_chars))
    if len(content) > limit_chars:
        content = content[: limit_chars - 12].rstrip() + "\n…(已截断≤800字)"
    content = _truncate_utf8_bytes(content, max(256, int(max_bytes)))

    # 优先写入私有 0700 目录（防污染项目 git 工作区），未传 private_dir 时兼容原工作区路径
    if private_dir is not None:
        target_dir = private_dir
        handoff_path = target_dir / "latest_handoff.md"
    else:
        target_dir = workspace_dir
        handoff_path = workspace_dir / ".agy_handoff.md"

    written = False
    verified = False
    write_error = ""
    if write_file:
        if private_dir is not None:
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                os.chmod(str(target_dir), 0o700)
            except OSError as exc:
                write_error = f"无法创建私有交接目录: {exc}"
        if not write_error and not target_dir.is_dir():
            write_error = f"目标目录不存在: {target_dir}"
        if not write_error:
            tmp_path = target_dir / f".agy_handoff.tmp.{os.getpid()}"
            payload_bytes = (content + "\n").encode("utf-8")
            try:
                fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    os.write(fd, payload_bytes)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                os.replace(str(tmp_path), str(handoff_path))
                os.chmod(str(handoff_path), 0o600)
                written = True
                # 写后回读验真
                verified = handoff_path.read_bytes() == payload_bytes
            except OSError as exc:
                write_error = f"写入交接单失败: {exc}"
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    cold_start_prompt = (
        f"请只读 `{handoff_path}` 后直接续做当前任务（不要重扫整个代码库，直接围绕交接文件中列出的目标与改动文件推进）。"
    )

    ok = (not write_file) or (written and verified)
    return {
        "ok": ok,
        "status": "written" if (written and verified) else ("dry_run" if not write_file else "write_failed"),
        "error": write_error,
        "handoff_path": str(handoff_path),
        "written": written,
        "verified": verified,
        "char_count": len(content),
        "byte_count": len(content.encode("utf-8")),
        "max_chars": limit_chars,
        "max_bytes": int(max_bytes),
        "content": content,
        "cold_start_prompt": cold_start_prompt,
        "from_account": from_lbl,
        "to_account": to_lbl,
        "workspace": str(workspace_dir),
        "source_session_id": tail["session_id"],
        "git_branch": git_info["branch"],
    }
