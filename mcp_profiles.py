#!/usr/bin/env python3
"""
AGY Switch — 场景化 MCP Profile 切换引擎（纯本地、只改 disabled 标志、零凭据拷贝、可原子回滚）

设计红线：
1. 绝不新增/删除任何 MCP 条目，绝不读取或复制 env/headers/token，仅切换已有条目的 `disabled` 布尔开关。
2. 绝不做无重启热切；切换后由用户按需重启目标客户端生效（返回 `requires_restart: true`）。
3. 0 字节配置、软链接、硬链接（st_nlink > 1）、非法 JSON、运行中的隔离账号一律拒绝写入。
4. 每次写入均走排他文件锁 + 同目录 `0o600` 快照备份 + 原子 `os.replace` + 写后逐字节 SHA-256 核验，并支持一键恢复最近快照。
"""

from __future__ import annotations

import copy
import datetime
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


# 常见 MCP 单服务 Prompt 注入 Token 经验估算（仅用于 UI 展示预计节省量，非计费接口）
SERVER_TOKEN_ESTIMATES: Dict[str, int] = {
    "chrome-devtools": 2200,
    "codebase-memory-mcp": 1800,
    "jianying-official": 1600,
    "jianying-svip": 1600,
    "cua-driver": 1500,
    "notebooklm-mcp": 1400,
    "desktop-commander": 1400,
    "memorygraph": 1100,
    "codegraph": 1100,
    "gflow": 900,
    "qmd": 850,
    "context7": 450,
    "agy-gemini-bridge": 400,
}
DEFAULT_SERVER_TOKEN_ESTIMATE = 1000


# 5 套内置场景 Profile（enable_servers=None 表示全开）
BUILTIN_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "light",
        "name": "轻装日常",
        "subtitle": "仅留文档与派单，省 ~80% MCP 额度",
        "enable_servers": ["context7", "agy-gemini-bridge"],
    },
    {
        "id": "dev",
        "name": "程序开发",
        "subtitle": "代码图谱 + 浏览器调试 + 文档",
        "enable_servers": [
            "context7",
            "codebase-memory-mcp",
            "chrome-devtools",
            "codegraph",
            "memorygraph",
            "agy-gemini-bridge",
        ],
    },
    {
        "id": "design",
        "name": "设计与视频",
        "subtitle": "浏览器 + 剪映 + 桌面操控",
        "enable_servers": [
            "chrome-devtools",
            "jianying-official",
            "jianying-svip",
            "cua-driver",
            "context7",
        ],
    },
    {
        "id": "work",
        "name": "工作与资料",
        "subtitle": "知识库 + 本地检索 + 桌面自动化",
        "enable_servers": [
            "notebooklm-mcp",
            "qmd",
            "memorygraph",
            "cua-driver",
            "gflow",
            "agy-gemini-bridge",
            "desktop-commander",
        ],
    },
    {
        "id": "full",
        "name": "全量恢复",
        "subtitle": "恢复启用全部已安装 MCP",
        "enable_servers": None,
    },
]

_PROFILE_MAP: Dict[str, Dict[str, Any]] = {p["id"]: p for p in BUILTIN_PROFILES}
_SAFE_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
BACKUP_PREFIX = ".mcp_config.json.profile.bak."


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _estimate_server_tokens(server_name: str) -> int:
    return int(SERVER_TOKEN_ESTIMATES.get(server_name, DEFAULT_SERVER_TOKEN_ESTIMATE))


def resolve_target_mcp_path(
    home_dir: Path,
    instances_dir: Path,
    target: str = "master",
) -> Tuple[Optional[Path], Optional[str]]:
    """解析目标 mcp_config.json 路径，拒绝越界路径。"""
    t = str(target or "master").strip()
    if t == "master":
        return (home_dir / ".gemini" / "config" / "mcp_config.json", None)
    if not _SAFE_ACCOUNT_RE.match(t) or ".." in t:
        return (None, "blocked(invalid_target_account)")
    return (instances_dir / t / ".gemini" / "config" / "mcp_config.json", None)


def _check_target_safety(
    target_path: Path,
    allowed_root: Path,
) -> Tuple[bool, str, Optional[os.stat_result]]:
    """校验目标路径无父目录逃逸、非软链、非硬链、非空文件。"""
    try:
        resolved_root = allowed_root.resolve()
        parent_resolved = target_path.parent.resolve()
        parent_resolved.relative_to(resolved_root)
    except Exception:
        return (False, "blocked(path_escape)", None)

    # 检查从 allowed_root 到 target_path.parent 中间是否包含符号链接
    cur = target_path.parent
    while True:
        if cur.is_symlink():
            return (False, "blocked(parent_symlink)", None)
        if cur == allowed_root or cur.parent == cur:
            break
        cur = cur.parent

    if not target_path.exists() and not target_path.is_symlink():
        return (False, "blocked(missing_config)", None)

    try:
        st = os.lstat(target_path)
    except OSError:
        return (False, "blocked(stat_failed)", None)

    if stat.S_ISLNK(st.st_mode):
        return (False, "blocked(symlink_target)", None)
    if not stat.S_ISREG(st.st_mode):
        return (False, "blocked(not_regular_file)", None)
    if st.st_nlink > 1:
        return (False, "blocked(hardlink_shared_target)", None)
    if st.st_size == 0:
        return (False, "blocked(empty_config)", None)
    return (True, "ok", st)


def _find_latest_backup(target_path: Path) -> Optional[Path]:
    parent = target_path.parent
    if not parent.is_dir():
        return None
    candidates = [
        p for p in parent.iterdir()
        if p.name.startswith(BACKUP_PREFIX) and p.is_file() and not p.is_symlink()
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.name, reverse=True)
    return candidates[0]


def _extract_server_states(data: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
    srvs = data.get("mcpServers")
    if not isinstance(srvs, dict):
        return ([], [], [])
    all_names: List[str] = []
    enabled: List[str] = []
    disabled: List[str] = []
    for k in sorted(srvs.keys()):
        v = srvs[k]
        if not isinstance(v, dict):
            continue
        all_names.append(k)
        if bool(v.get("disabled", False)):
            disabled.append(k)
        else:
            enabled.append(k)
    return (all_names, enabled, disabled)


def _compute_profile_delta(
    all_names: List[str],
    cur_enabled: List[str],
    profile: Dict[str, Any],
) -> Dict[str, Any]:
    enable_list = profile["enable_servers"]
    cur_enabled_set = set(cur_enabled)
    if enable_list is None:
        target_enabled = list(all_names)
    else:
        allow_set = set(enable_list)
        target_enabled = [n for n in all_names if n in allow_set]
    target_enabled_set = set(target_enabled)
    target_disabled = [n for n in all_names if n not in target_enabled_set]

    to_enable = [n for n in target_enabled if n not in cur_enabled_set]
    to_disable = [n for n in cur_enabled if n not in target_enabled_set]

    cur_tokens = sum(_estimate_server_tokens(n) for n in cur_enabled)
    next_tokens = sum(_estimate_server_tokens(n) for n in target_enabled)
    saved_tokens = cur_tokens - next_tokens

    return {
        "id": profile["id"],
        "name": profile["name"],
        "subtitle": profile["subtitle"],
        "enabled_count": len(target_enabled),
        "disabled_count": len(target_disabled),
        "enabled_servers": target_enabled,
        "to_enable": to_enable,
        "to_disable": to_disable,
        "est_tokens": next_tokens,
        "est_saved_tokens": saved_tokens,
        "is_active": (target_enabled_set == cur_enabled_set),
    }


def preview_mcp_profiles(
    home_dir: Path,
    instances_dir: Path,
    target: str = "master",
) -> Dict[str, Any]:
    """只读预览目标账号/主配置下的 5 套场景 Profile 切换效果与预计省额。"""
    target_path, err = resolve_target_mcp_path(home_dir, instances_dir, target)
    if err or target_path is None:
        return {"ok": False, "status": err or "blocked(invalid_target)", "target": target}

    allowed_root = home_dir if target == "master" else instances_dir
    safe, status, _ = _check_target_safety(target_path, allowed_root)
    if not safe:
        return {
            "ok": False,
            "status": status,
            "target": target,
            "target_path": str(target_path),
            "profiles": [],
        }

    try:
        raw = target_path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {
            "ok": False,
            "status": "blocked(invalid_json)",
            "target": target,
            "target_path": str(target_path),
            "profiles": [],
        }

    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        return {
            "ok": False,
            "status": "blocked(invalid_schema)",
            "target": target,
            "target_path": str(target_path),
            "profiles": [],
        }

    all_names, cur_enabled, cur_disabled = _extract_server_states(data)
    cur_tokens = sum(_estimate_server_tokens(n) for n in cur_enabled)
    profiles_out = [_compute_profile_delta(all_names, cur_enabled, p) for p in BUILTIN_PROFILES]

    active_id = "custom"
    for p_out in profiles_out:
        if p_out["is_active"]:
            active_id = p_out["id"]
            break

    latest_bak = _find_latest_backup(target_path)
    return {
        "ok": True,
        "status": "ok",
        "target": target,
        "target_path": str(target_path),
        "total_servers": len(all_names),
        "enabled_count": len(cur_enabled),
        "disabled_count": len(cur_disabled),
        "enabled_servers": cur_enabled,
        "disabled_servers": cur_disabled,
        "current_est_tokens": cur_tokens,
        "active_profile_id": active_id,
        "has_backup": latest_bak is not None,
        "last_backup_name": latest_bak.name if latest_bak else "",
        "profiles": profiles_out,
        "generated_at": _now_iso(),
    }


def _atomic_write_with_verify(
    target_path: Path,
    new_bytes: bytes,
    orig_bytes: bytes,
    orig_mode: int,
    backup_path: Path,
) -> Tuple[bool, str]:
    """原子写盘 + 写后逐字节校验 + 异常自动回滚。"""
    expected_sha = _sha256_bytes(new_bytes)
    orig_sha = _sha256_bytes(orig_bytes)

    # 先写 0o600 备份快照
    bak_fd = os.open(str(backup_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(bak_fd, orig_bytes)
        os.fsync(bak_fd)
    finally:
        os.close(bak_fd)

    # 写入前二次比对，防止并发修改
    if _sha256_bytes(target_path.read_bytes()) != orig_sha:
        return (False, "blocked(concurrent_modification_before_write)")

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".mcp_profile_tmp.", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        try:
            os.write(tmp_fd, new_bytes)
            os.fsync(tmp_fd)
        finally:
            os.close(tmp_fd)
        os.chmod(tmp_path, orig_mode)
        os.replace(str(tmp_path), str(target_path))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        return (False, "error(atomic_replace_failed)")

    # 写后逐字节校验
    try:
        actual_sha = _sha256_bytes(target_path.read_bytes())
        if actual_sha != expected_sha:
            raise ValueError("post_verify_mismatch")
    except Exception:
        # 自动回滚
        rb_fd, rb_name = tempfile.mkstemp(prefix=".mcp_profile_rb.", dir=str(target_path.parent))
        rb_path = Path(rb_name)
        try:
            try:
                os.write(rb_fd, orig_bytes)
                os.fsync(rb_fd)
            finally:
                os.close(rb_fd)
            os.chmod(rb_path, orig_mode)
            os.replace(str(rb_path), str(target_path))
        except Exception:
            pass
        return (False, "rolled_back(post_verify_failed)")

    return (True, "applied")


def apply_mcp_profile(
    home_dir: Path,
    instances_dir: Path,
    profile_id: str,
    target: str = "master",
    dry_run: bool = False,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """将指定场景 Profile 原子落盘到目标 mcp_config.json（仅切换 disabled 字段）。"""
    pid = str(profile_id or "").strip()
    if pid not in _PROFILE_MAP:
        return {
            "ok": False,
            "status": "blocked(unknown_profile)",
            "writes_performed": 0,
            "profile_id": pid,
            "target": target,
        }
    profile = _PROFILE_MAP[pid]

    target_path, err = resolve_target_mcp_path(home_dir, instances_dir, target)
    if err or target_path is None:
        return {
            "ok": False,
            "status": err or "blocked(invalid_target)",
            "writes_performed": 0,
            "profile_id": pid,
            "target": target,
        }

    # 隔离账号强制空闲校验
    if target != "master":
        if is_instance_active_fn is None:
            return {
                "ok": False,
                "status": "blocked(idle_state_unproven)",
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }
        try:
            active, reason = is_instance_active_fn(target)
        except Exception:
            return {
                "ok": False,
                "status": "blocked(idle_state_unproven)",
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }
        if active:
            return {
                "ok": False,
                "status": "blocked(instance_active)",
                "reason": reason,
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }

    allowed_root = home_dir if target == "master" else instances_dir
    safe, status, st = _check_target_safety(target_path, allowed_root)
    if not safe or st is None:
        return {
            "ok": False,
            "status": status,
            "writes_performed": 0,
            "profile_id": pid,
            "target": target,
            "target_path": str(target_path),
        }

    lock_path = target_path.parent / ".agy_profile.lock"
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {
                "ok": False,
                "status": "blocked(lock_busy)",
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }

        orig_bytes = target_path.read_bytes()
        orig_mode = stat.S_IMODE(st.st_mode)
        before_sha = _sha256_bytes(orig_bytes)

        try:
            data = json.loads(orig_bytes.decode("utf-8"))
        except Exception:
            return {
                "ok": False,
                "status": "blocked(invalid_json)",
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }

        if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
            return {
                "ok": False,
                "status": "blocked(invalid_schema)",
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
            }

        all_names, cur_enabled, _ = _extract_server_states(data)
        delta = _compute_profile_delta(all_names, cur_enabled, profile)

        if delta["is_active"]:
            return {
                "ok": True,
                "status": "noop",
                "writes_performed": 0,
                "requires_restart": False,
                "profile_id": pid,
                "profile_name": profile["name"],
                "target": target,
                "enabled_count": delta["enabled_count"],
                "disabled_count": delta["disabled_count"],
                "est_saved_tokens": 0,
                "before_sha256": before_sha,
                "after_sha256": before_sha,
                "generated_at": _now_iso(),
            }

        if dry_run:
            return {
                "ok": True,
                "status": "planned",
                "dry_run": True,
                "writes_performed": 0,
                "requires_restart": True,
                "profile_id": pid,
                "profile_name": profile["name"],
                "target": target,
                "to_enable": delta["to_enable"],
                "to_disable": delta["to_disable"],
                "enabled_count": delta["enabled_count"],
                "disabled_count": delta["disabled_count"],
                "est_saved_tokens": delta["est_saved_tokens"],
                "before_sha256": before_sha,
                "generated_at": _now_iso(),
            }

        new_data = copy.deepcopy(data)
        target_enabled_set = set(delta["enabled_servers"])
        for k, v in new_data["mcpServers"].items():
            if not isinstance(v, dict):
                continue
            if k in target_enabled_set:
                v.pop("disabled", None)
            else:
                v["disabled"] = True

        new_bytes = (json.dumps(new_data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = target_path.parent / f"{BACKUP_PREFIX}{ts}.{os.getpid()}"

        ok, write_status = _atomic_write_with_verify(
            target_path=target_path,
            new_bytes=new_bytes,
            orig_bytes=orig_bytes,
            orig_mode=orig_mode,
            backup_path=backup_path,
        )
        if not ok:
            return {
                "ok": False,
                "status": write_status,
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
                "generated_at": _now_iso(),
            }

        return {
            "ok": True,
            "status": "applied",
            "writes_performed": 1,
            "requires_restart": True,
            "profile_id": pid,
            "profile_name": profile["name"],
            "target": target,
            "to_enable": delta["to_enable"],
            "to_disable": delta["to_disable"],
            "enabled_count": delta["enabled_count"],
            "disabled_count": delta["disabled_count"],
            "est_saved_tokens": delta["est_saved_tokens"],
            "before_sha256": before_sha,
            "after_sha256": _sha256_bytes(new_bytes),
            "backup_path": str(backup_path),
            "generated_at": _now_iso(),
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def restore_last_mcp_profile_backup(
    home_dir: Path,
    instances_dir: Path,
    target: str = "master",
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """一键回滚到最近一次 Profile 切换前备份的完整字节。"""
    target_path, err = resolve_target_mcp_path(home_dir, instances_dir, target)
    if err or target_path is None:
        return {"ok": False, "status": err or "blocked(invalid_target)", "writes_performed": 0}

    if target != "master":
        if is_instance_active_fn is None:
            return {"ok": False, "status": "blocked(idle_state_unproven)", "writes_performed": 0}
        active, reason = is_instance_active_fn(target)
        if active:
            return {"ok": False, "status": "blocked(instance_active)", "reason": reason, "writes_performed": 0}

    allowed_root = home_dir if target == "master" else instances_dir
    safe, status, st = _check_target_safety(target_path, allowed_root)
    if not safe or st is None:
        return {"ok": False, "status": status, "writes_performed": 0}

    latest_bak = _find_latest_backup(target_path)
    if latest_bak is None:
        return {"ok": False, "status": "blocked(no_backup_found)", "writes_performed": 0}

    lock_path = target_path.parent / ".agy_profile.lock"
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "status": "blocked(lock_busy)", "writes_performed": 0}

        bak_bytes = latest_bak.read_bytes()
        orig_mode = stat.S_IMODE(st.st_mode)
        cur_bytes = target_path.read_bytes()
        if _sha256_bytes(cur_bytes) == _sha256_bytes(bak_bytes):
            return {
                "ok": True,
                "status": "noop",
                "writes_performed": 0,
                "restored_from": latest_bak.name,
                "generated_at": _now_iso(),
            }

        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".mcp_restore_tmp.", dir=str(target_path.parent))
        tmp_path = Path(tmp_name)
        try:
            try:
                os.write(tmp_fd, bak_bytes)
                os.fsync(tmp_fd)
            finally:
                os.close(tmp_fd)
            os.chmod(tmp_path, orig_mode)
            os.replace(str(tmp_path), str(target_path))
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            return {"ok": False, "status": "error(restore_failed)", "writes_performed": 0}

        return {
            "ok": True,
            "status": "restored",
            "writes_performed": 1,
            "requires_restart": True,
            "restored_from": latest_bak.name,
            "after_sha256": _sha256_bytes(bak_bytes),
            "generated_at": _now_iso(),
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)
