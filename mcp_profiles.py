#!/usr/bin/env python3
"""
AGY Switch — 场景化 MCP Profile 切换引擎（纯本地、只改 disabled 标志、零凭据拷贝、冲突感知原子回滚）

设计红线：
1. 绝不新增/删除任何 MCP 条目，绝不读取或复制 env/headers/token，仅切换已有条目的 `disabled` 布尔开关。
2. 绝不做无重启热切；切换后由用户按需重启目标客户端生效（返回 `requires_restart: true`）。
3. 0 字节配置、软链接、硬链接（st_nlink > 1）、非法 JSON、运行中的隔离账号一律拒绝写入。
4. 与 phase2_planner.py 共享同一把排他文件锁（`.agy-switch-mcp.lock`），每次写入均走单字节流 + `0o600` 快照备份 + 伴随元数据 + 原子 `os.replace` + 写后逐字节 SHA-256 核验 + 冲突感知回滚（回滚后回读验真）。
5. 操作主配置 `master` 时自动披露受影响的软链对照账号（如 `8-tomyi0701`）。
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
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


# 常见 MCP 单服务 Prompt 注入 Token 经验估算（仅作参考估算，非计费实测）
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


BUILTIN_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "light",
        "name": "轻装日常",
        "subtitle": "仅留文档与派单，大幅削减常驻 MCP 注入",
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

# P0-3 语义作战模式预设（eco-code / dev / full），与既有 BUILTIN_PROFILES 100% 兼容
ECO_CODE_PROFILE: Dict[str, Any] = {
    "id": "eco-code",
    "name": "Eco-Code 省额作战",
    "subtitle": "仅留 1-2 个极简核心工具，常驻底噪压在 <6K/轮",
    "enable_servers": ["context7", "agy-gemini-bridge"],
}
_PROFILE_MAP["eco-code"] = ECO_CODE_PROFILE
SEMANTIC_MODE_IDS: Tuple[str, ...] = ("eco-code", "dev", "full")
FULL_MODE_GUARD_MINUTES = 45

_SAFE_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
BACKUP_PREFIX = ".mcp_config.json.profile.bak."
META_FILENAME = ".mcp_config.json.profile.meta.json"
UNIFIED_LOCK_FILENAME = ".agy-switch-mcp.lock"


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
    t = str(target or "master").strip()
    if t == "master":
        return (home_dir / ".gemini" / "config" / "mcp_config.json", None)
    if not _SAFE_ACCOUNT_RE.match(t) or ".." in t:
        return (None, "blocked(invalid_target_account)")
    return (instances_dir / t / ".gemini" / "config" / "mcp_config.json", None)


def _resolve_lock_path(home_dir: Path, instances_dir: Path, target: str) -> Path:
    """与 phase2_planner.py 共享同一把排他锁（隔离账号锁在账号根，master 锁在 .gemini/config）。"""
    if target == "master":
        return home_dir / ".gemini" / "config" / UNIFIED_LOCK_FILENAME
    return (instances_dir / target).resolve(strict=True) / UNIFIED_LOCK_FILENAME


def _find_symlink_accounts_pointing_to(target_path: Path, instances_dir: Path) -> List[str]:
    """检测哪些隔离账号的 mcp_config.json 是指向 target_path 的符号链接。"""
    affected: List[str] = []
    if not instances_dir.is_dir():
        return affected
    try:
        resolved_target = target_path.resolve(strict=True)
    except OSError:
        return affected
    for child in sorted(instances_dir.iterdir()):
        if not child.is_dir():
            continue
        cfg = child / ".gemini" / "config" / "mcp_config.json"
        if cfg.is_symlink():
            try:
                if cfg.resolve(strict=True) == resolved_target:
                    affected.append(child.name)
            except OSError:
                continue
    return affected


def _check_target_safety(
    target_path: Path,
    allowed_root: Path,
) -> Tuple[bool, str, Optional[os.stat_result]]:
    try:
        resolved_root = allowed_root.resolve()
        parent_resolved = target_path.parent.resolve()
        parent_resolved.relative_to(resolved_root)
    except Exception:
        return (False, "blocked(path_escape)", None)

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


def _read_profile_meta(target_path: Path) -> Optional[Dict[str, Any]]:
    meta_path = target_path.parent / META_FILENAME
    if not meta_path.is_file() or meta_path.is_symlink():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_profile_meta(target_path: Path, meta: Dict[str, Any]) -> None:
    meta_path = target_path.parent / META_FILENAME
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".mcp_meta_tmp.", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        raw = (json.dumps(meta, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            os.write(tmp_fd, raw)
            os.fsync(tmp_fd)
        finally:
            os.close(tmp_fd)
        os.chmod(tmp_path, 0o600)
        os.replace(str(tmp_path), str(meta_path))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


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
    """只读预览目标账号/主配置下的 5 套场景 Profile 切换效果、预计估算省额与受影响软链账号。"""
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
    affected_symlinks = (
        _find_symlink_accounts_pointing_to(target_path, instances_dir)
        if target == "master"
        else []
    )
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
        "affected_symlink_accounts": affected_symlinks,
        "profiles": profiles_out,
        "generated_at": _now_iso(),
    }


def _atomic_write_with_verify(
    target_path: Path,
    new_bytes: bytes,
    orig_bytes: bytes,
    orig_mode: int,
    backup_path: Path,
    *,
    _test_hook_after_write_before_verify: Optional[Callable[[Path], None]] = None,
    _test_hook_force_post_verify_fail: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    """原子写盘 + 写后逐字节校验 + 冲突感知自动回滚（回滚后必须回读验真）。"""
    expected_sha = _sha256_bytes(new_bytes)
    orig_sha = _sha256_bytes(orig_bytes)

    bak_fd = os.open(str(backup_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(bak_fd, orig_bytes)
        os.fsync(bak_fd)
    finally:
        os.close(bak_fd)

    if _sha256_bytes(target_path.read_bytes()) != orig_sha:
        return (False, "blocked(concurrent_modification_before_write)", {})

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
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return (False, "error(atomic_replace_failed)", {})

    if _test_hook_after_write_before_verify is not None:
        _test_hook_after_write_before_verify(target_path)

    # 写后逐字节校验
    verify_ok = False
    actual_sha = ""
    try:
        actual_sha = _sha256_bytes(target_path.read_bytes())
        verify_ok = (actual_sha == expected_sha) and (not _test_hook_force_post_verify_fail)
    except Exception:
        verify_ok = False

    if verify_ok:
        return (True, "applied", {"after_sha256": actual_sha})

    # 冲突感知回滚：若写后已被其它进程并发改动，绝不覆盖！
    try:
        cur_sha = _sha256_bytes(target_path.read_bytes())
    except Exception:
        cur_sha = ""
    if cur_sha and cur_sha != expected_sha and cur_sha != orig_sha:
        return (
            False,
            "rollback_aborted(concurrent_modification_after_write)",
            {"observed_sha256": cur_sha},
        )

    # 无并发改动：尝试原子回滚并以回滚后回读验真为准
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
        restored_sha = _sha256_bytes(target_path.read_bytes())
        restored_mode = stat.S_IMODE(os.lstat(target_path).st_mode)
        if restored_sha == orig_sha and restored_mode == orig_mode:
            return (
                False,
                "rolled_back(post_verify_failed)",
                {"restored_exact_before_sha256": True, "restored_exact_before_mode": True},
            )
    except Exception:
        if rb_path.exists():
            try:
                rb_path.unlink()
            except OSError:
                pass
    return (
        False,
        "rollback_failed(post_verify_failed)",
        {"restored_exact_before_sha256": False},
    )


def apply_mcp_profile(
    home_dir: Path,
    instances_dir: Path,
    profile_id: str,
    target: str = "master",
    dry_run: bool = False,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]] = None,
    *,
    _test_hook_after_write_before_verify: Optional[Callable[[Path], None]] = None,
    _test_hook_force_post_verify_fail: bool = False,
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

    affected_symlinks = (
        _find_symlink_accounts_pointing_to(target_path, instances_dir)
        if target == "master"
        else []
    )
    lock_path = _resolve_lock_path(home_dir, instances_dir, target)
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
                "affected_symlink_accounts": affected_symlinks,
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
                "affected_symlink_accounts": affected_symlinks,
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

        ok, write_status, write_meta = _atomic_write_with_verify(
            target_path=target_path,
            new_bytes=new_bytes,
            orig_bytes=orig_bytes,
            orig_mode=orig_mode,
            backup_path=backup_path,
            _test_hook_after_write_before_verify=_test_hook_after_write_before_verify,
            _test_hook_force_post_verify_fail=_test_hook_force_post_verify_fail,
        )
        if not ok:
            return {
                "ok": False,
                "status": write_status,
                "writes_performed": 0,
                "profile_id": pid,
                "target": target,
                "affected_symlink_accounts": affected_symlinks,
                "rollback": write_meta,
                "generated_at": _now_iso(),
            }

        after_sha = _sha256_bytes(new_bytes)
        _write_profile_meta(target_path, {
            "backup_name": backup_path.name,
            "before_sha256": before_sha,
            "after_sha256": after_sha,
            "profile_id": pid,
            "applied_at": _now_iso(),
            "full_mode_started_ts": time.time() if pid == "full" else None,
        })

        return {
            "ok": True,
            "status": "applied",
            "writes_performed": 1,
            "requires_restart": True,
            "profile_id": pid,
            "profile_name": profile["name"],
            "target": target,
            "affected_symlink_accounts": affected_symlinks,
            "to_enable": delta["to_enable"],
            "to_disable": delta["to_disable"],
            "enabled_count": delta["enabled_count"],
            "disabled_count": delta["disabled_count"],
            "est_saved_tokens": delta["est_saved_tokens"],
            "before_sha256": before_sha,
            "after_sha256": after_sha,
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
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """冲突感知一键回滚：核对当前文件是否仍为上次切换产物（防覆盖后续修改），并以回滚后回读验真为准。"""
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

    affected_symlinks = (
        _find_symlink_accounts_pointing_to(target_path, instances_dir)
        if target == "master"
        else []
    )
    lock_path = _resolve_lock_path(home_dir, instances_dir, target)
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "status": "blocked(lock_busy)", "writes_performed": 0}

        bak_bytes = latest_bak.read_bytes()
        bak_sha = _sha256_bytes(bak_bytes)
        orig_mode = stat.S_IMODE(st.st_mode)
        cur_bytes = target_path.read_bytes()
        cur_sha = _sha256_bytes(cur_bytes)

        if cur_sha == bak_sha:
            return {
                "ok": True,
                "status": "noop",
                "writes_performed": 0,
                "affected_symlink_accounts": affected_symlinks,
                "restored_from": latest_bak.name,
                "generated_at": _now_iso(),
            }

        # 冲突检测：核对伴随元数据，确认当前磁盘文件仍为上次 Profile 切换产物
        if not force:
            meta = _read_profile_meta(target_path)
            expected_after = str((meta or {}).get("after_sha256") or "")
            expected_bak = str((meta or {}).get("backup_name") or "")
            if not expected_after or expected_bak != latest_bak.name or cur_sha != expected_after:
                return {
                    "ok": False,
                    "status": "blocked(concurrent_modification_since_apply)",
                    "writes_performed": 0,
                    "affected_symlink_accounts": affected_symlinks,
                    "reason": "检测到目标文件在最近一次 Profile 切换后已被手工或其它进程修改，拒绝盲目覆盖",
                    "current_sha256": cur_sha,
                    "expected_after_sha256": expected_after,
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

        # 回滚后必须回读验真
        verified_sha = _sha256_bytes(target_path.read_bytes())
        verified_mode = stat.S_IMODE(os.lstat(target_path).st_mode)
        if verified_sha != bak_sha or verified_mode != orig_mode:
            return {
                "ok": False,
                "status": "error(restore_post_verify_failed)",
                "writes_performed": 1,
                "expected_sha256": bak_sha,
                "actual_sha256": verified_sha,
                "generated_at": _now_iso(),
            }

        return {
            "ok": True,
            "status": "restored",
            "writes_performed": 1,
            "requires_restart": True,
            "affected_symlink_accounts": affected_symlinks,
            "restored_from": latest_bak.name,
            "after_sha256": verified_sha,
            "restored_verified": True,
            "generated_at": _now_iso(),
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


# MARK: - 三层资产分类 + 非互斥多选叠加 + 三处 MCP 幽灵缓存治理

_BASE_SERVER_HINTS: Dict[str, str] = {
    "context7": "框架文档查询底座",
    "memorygraph": "跨会话记忆底座",
    "codebase-memory-mcp": "代码图谱检索底座",
    "codegraph": "代码依赖图谱",
    "qmd": "本地文档检索（可与代码图谱二选一）",
}

_OVERLAY_PACK_HINTS: Dict[str, str] = {
    "chrome-devtools": "浏览器前端调试（建议下沉项目 .agents）",
    "cua-driver": "桌面原生 GUI 操控（建议下沉自动化仓库）",
    "desktop-commander": "终端与文件系统操控",
}

_CLI_SKILL_CANDIDATE_HINTS: Dict[str, str] = {
    "gflow": "已有原生 CLI，建议降级为 CLI+Skill",
    "notebooklm-mcp": "低频资料库，建议按需 Skill/CLI 触发",
    "agy-gemini-bridge": "已有本地脚本，建议按需调用",
    "jianying-official": "与 jianying-svip 重叠，建议合并降级为 CLI+Skill",
    "jianying-svip": "与 jianying-official 重叠，建议合并降级为 CLI+Skill",
}

_GHOST_CACHE_REL_DIRS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("antigravity", (".gemini", "antigravity", "mcp")),
    ("antigravity-ide", (".gemini", "antigravity-ide", "mcp")),
    ("antigravity-cli", (".gemini", "antigravity-cli", "mcp")),
)


def classify_mcp_layers(
    home_dir: Path,
    instances_dir: Path,
    target: str = "master",
) -> Dict[str, Any]:
    """将目标 mcp_config.json 拆分为：常驻底座 / 按需多选叠加包 / 可降级 CLI+Skill 候选。"""
    target_path, err = resolve_target_mcp_path(home_dir, instances_dir, target)
    if err or target_path is None:
        return {"ok": False, "status": err or "blocked(invalid_target)", "base_servers": [], "overlay_packs": [], "cli_skill_candidates": []}

    allowed_root = home_dir if target == "master" else instances_dir
    safe, status, _ = _check_target_safety(target_path, allowed_root)
    if not safe:
        return {"ok": False, "status": status, "base_servers": [], "overlay_packs": [], "cli_skill_candidates": []}

    try:
        data = json.loads(target_path.read_bytes().decode("utf-8"))
    except Exception:
        return {"ok": False, "status": "blocked(invalid_json)", "base_servers": [], "overlay_packs": [], "cli_skill_candidates": []}

    srvs = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(srvs, dict):
        return {"ok": False, "status": "blocked(invalid_schema)", "base_servers": [], "overlay_packs": [], "cli_skill_candidates": []}

    base_servers: List[Dict[str, Any]] = []
    overlay_packs: List[Dict[str, Any]] = []
    cli_skill_candidates: List[Dict[str, Any]] = []
    eager_count = 0

    for name in sorted(srvs.keys()):
        cfg = srvs[name]
        if not isinstance(cfg, dict):
            continue
        enabled = not bool(cfg.get("disabled", False))
        has_eager = bool(cfg.get("eager", False))
        if has_eager:
            eager_count += 1
        item = {
            "name": name,
            "enabled": enabled,
            "est_tokens": _estimate_server_tokens(name),
            "has_eager": has_eager,
        }
        if name in _BASE_SERVER_HINTS:
            item["hint"] = _BASE_SERVER_HINTS[name]
            item["layer"] = "base"
            base_servers.append(item)
        elif name in _CLI_SKILL_CANDIDATE_HINTS:
            item["hint"] = _CLI_SKILL_CANDIDATE_HINTS[name]
            item["layer"] = "cli_skill_candidate"
            cli_skill_candidates.append(item)
        else:
            item["hint"] = _OVERLAY_PACK_HINTS.get(name, "按需能力叠加包")
            item["layer"] = "overlay"
            overlay_packs.append(item)

    affected_symlinks = _find_symlink_accounts_pointing_to(target_path, instances_dir) if target == "master" else []
    return {
        "ok": True,
        "status": "ok",
        "target": target,
        "eager_count": eager_count,
        "affected_symlink_accounts": affected_symlinks,
        "base_servers": base_servers,
        "overlay_packs": overlay_packs,
        "cli_skill_candidates": cli_skill_candidates,
        "generated_at": _now_iso(),
    }


def toggle_mcp_servers(
    home_dir: Path,
    instances_dir: Path,
    *,
    enable: Optional[List[str]] = None,
    disable: Optional[List[str]] = None,
    target: str = "master",
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """非互斥多选叠加开关：仅切换指定 server 的 disabled 字段，复用统一锁 + 冲突感知回滚。"""
    en_set = {str(s).strip() for s in (enable or []) if str(s).strip()}
    dis_set = {str(s).strip() for s in (disable or []) if str(s).strip()}
    if not en_set and not dis_set:
        return {"ok": False, "status": "blocked(empty_toggle_request)", "writes_performed": 0}
    if en_set & dis_set:
        return {"ok": False, "status": "blocked(conflicting_toggle_names)", "writes_performed": 0}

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

    affected_symlinks = _find_symlink_accounts_pointing_to(target_path, instances_dir) if target == "master" else []
    lock_path = _resolve_lock_path(home_dir, instances_dir, target)
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "status": "blocked(lock_busy)", "writes_performed": 0}

        orig_bytes = target_path.read_bytes()
        orig_mode = stat.S_IMODE(st.st_mode)
        before_sha = _sha256_bytes(orig_bytes)
        try:
            data = json.loads(orig_bytes.decode("utf-8"))
        except Exception:
            return {"ok": False, "status": "blocked(invalid_json)", "writes_performed": 0}
        srvs = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(srvs, dict):
            return {"ok": False, "status": "blocked(invalid_schema)", "writes_performed": 0}

        new_data = copy.deepcopy(data)
        changed_en: List[str] = []
        changed_dis: List[str] = []
        for name in sorted(en_set):
            entry = new_data["mcpServers"].get(name)
            if isinstance(entry, dict) and bool(entry.get("disabled", False)):
                entry.pop("disabled", None)
                changed_en.append(name)
        for name in sorted(dis_set):
            entry = new_data["mcpServers"].get(name)
            if isinstance(entry, dict) and not bool(entry.get("disabled", False)):
                entry["disabled"] = True
                changed_dis.append(name)

        if not changed_en and not changed_dis:
            return {
                "ok": True,
                "status": "noop",
                "writes_performed": 0,
                "requires_restart": False,
                "affected_symlink_accounts": affected_symlinks,
                "generated_at": _now_iso(),
            }

        new_bytes = (json.dumps(new_data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = target_path.parent / f"{BACKUP_PREFIX}{ts}.{os.getpid()}"

        ok, write_status, write_meta = _atomic_write_with_verify(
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
                "rollback": write_meta,
                "generated_at": _now_iso(),
            }

        after_sha = _sha256_bytes(new_bytes)
        _write_profile_meta(target_path, {
            "backup_name": backup_path.name,
            "before_sha256": before_sha,
            "after_sha256": after_sha,
            "profile_id": "custom_toggle",
            "applied_at": _now_iso(),
        })
        return {
            "ok": True,
            "status": "applied",
            "writes_performed": 1,
            "requires_restart": True,
            "enabled": changed_en,
            "disabled": changed_dis,
            "affected_symlink_accounts": affected_symlinks,
            "after_sha256": after_sha,
            "backup_path": str(backup_path),
            "generated_at": _now_iso(),
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if path.is_file() and not path.is_symlink():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    if not path.is_dir() or path.is_symlink():
        return 0
    for root, _, files in os.walk(path):
        for fn in files:
            fp = Path(root) / fn
            if not fp.is_symlink():
                try:
                    total += fp.stat().st_size
                except OSError:
                    pass
    return total


def _collect_all_enabled_mcp_names(home_dir: Path, instances_dir: Path) -> set:
    active_names = set()
    candidates = [home_dir / ".gemini" / "config" / "mcp_config.json"]
    if instances_dir.is_dir():
        for child in instances_dir.iterdir():
            if child.is_dir():
                candidates.append(child / ".gemini" / "config" / "mcp_config.json")
    for cfg_path in candidates:
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        srvs = data.get("mcpServers") if isinstance(data, dict) else None
        if isinstance(srvs, dict):
            for k, v in srvs.items():
                if isinstance(v, dict) and not bool(v.get("disabled", False)):
                    active_names.add(str(k))
                    # Antigravity 缓存目录有时会把 plugin 前缀拼接成 <plugin>_<server>
                    active_names.add(str(k).replace("-", "_"))
    return active_names


def audit_mcp_ghost_caches(home_dir: Path, instances_dir: Path) -> Dict[str, Any]:
    """扫描 antigravity / antigravity-ide / antigravity-cli 三处 MCP 缓存中的孤立幽灵条目。"""
    active_names = _collect_all_enabled_mcp_names(home_dir, instances_dir)
    entries: List[Dict[str, Any]] = []
    total_bytes = 0

    for scope_name, rel_parts in _GHOST_CACHE_REL_DIRS:
        base_dir = home_dir.joinpath(*rel_parts)
        if not base_dir.is_dir() or base_dir.is_symlink():
            continue
        for child in sorted(base_dir.iterdir()):
            if child.is_symlink() or child.name.startswith("."):
                continue
            cname = child.name
            # 插件内置的 MCP 缓存通常包含前缀（如 agy-fast_fast、context-mode_ctx、claude-quota-saver_*），仅匹配非插件残余或已禁用精确同名
            is_active = (cname in active_names) or any(
                cname.endswith("_" + an) or cname.endswith("-" + an) for an in active_names
            )
            if not is_active and "_" not in cname:
                sz = _dir_size_bytes(child)
                total_bytes += sz
                entries.append({
                    "scope": scope_name,
                    "name": cname,
                    "path": str(child),
                    "bytes": sz,
                })

    return {
        "ok": True,
        "ghost_count": len(entries),
        "total_bytes": total_bytes,
        "entries": entries,
    }


def clean_mcp_ghost_caches(home_dir: Path, instances_dir: Path) -> Dict[str, Any]:
    """安全清理三处 MCP 缓存目录中的孤立幽灵条目（严格限定在 ~/.gemini/antigravity*/mcp 下）。"""
    import shutil
    audit = audit_mcp_ghost_caches(home_dir, instances_dir)
    cleaned: List[str] = []
    freed = 0
    allowed_roots = [home_dir.joinpath(*rel).resolve() for _, rel in _GHOST_CACHE_REL_DIRS if home_dir.joinpath(*rel).is_dir()]

    for entry in audit.get("entries") or []:
        p = Path(entry["path"])
        if p.is_symlink() or not p.exists():
            continue
        try:
            rp = p.resolve()
            if not any(rp.parent == ar for ar in allowed_roots):
                continue
            sz = int(entry.get("bytes") or 0)
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            cleaned.append(entry["name"])
            freed += sz
        except OSError:
            continue

    return {
        "ok": True,
        "cleaned_count": len(cleaned),
        "freed_bytes": freed,
        "cleaned_names": cleaned,
        "generated_at": _now_iso(),
    }


def estimate_active_mcp_schema_tokens(
    home_dir: Path,
    instances_dir: Path,
    target: str = "master",
    *,
    now_ts: Optional[float] = None,
    guard_minutes: int = FULL_MODE_GUARD_MINUTES,
) -> Dict[str, Any]:
    """静态估算当前目标隔离实例生效 MCP 的每轮固定底噪，并检测 Full 模式 45 分钟回落守卫。"""
    now = time.time() if now_ts is None else float(now_ts)
    target_path, err = resolve_target_mcp_path(home_dir, instances_dir, target)
    if err or target_path is None:
        return {
            "ok": False,
            "status": err or "blocked(invalid_target)",
            "target": target,
            "est_tokens_per_turn": 0,
            "semantic_mode": "unknown",
            "full_guard": {"active": False, "elapsed_min": 0, "should_remind_fallback": False},
        }

    allowed_root = home_dir if target == "master" else instances_dir
    safe, status, _ = _check_target_safety(target_path, allowed_root)
    if not safe:
        return {
            "ok": False,
            "status": status,
            "target": target,
            "est_tokens_per_turn": 0,
            "semantic_mode": "unknown",
            "full_guard": {"active": False, "elapsed_min": 0, "should_remind_fallback": False},
        }

    try:
        data = json.loads(target_path.read_bytes().decode("utf-8"))
    except Exception:
        return {
            "ok": False,
            "status": "blocked(invalid_json)",
            "target": target,
            "est_tokens_per_turn": 0,
            "semantic_mode": "unknown",
            "full_guard": {"active": False, "elapsed_min": 0, "should_remind_fallback": False},
        }

    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        return {
            "ok": False,
            "status": "blocked(invalid_schema)",
            "target": target,
            "est_tokens_per_turn": 0,
            "semantic_mode": "unknown",
            "full_guard": {"active": False, "elapsed_min": 0, "should_remind_fallback": False},
        }

    all_names, cur_enabled, cur_disabled = _extract_server_states(data)
    cur_tokens = sum(_estimate_server_tokens(n) for n in cur_enabled)
    eco_delta = _compute_profile_delta(all_names, cur_enabled, ECO_CODE_PROFILE)
    dev_delta = _compute_profile_delta(all_names, cur_enabled, _PROFILE_MAP["dev"])
    full_delta = _compute_profile_delta(all_names, cur_enabled, _PROFILE_MAP["full"])

    if eco_delta["is_active"]:
        semantic_mode = "eco-code"
    elif full_delta["is_active"]:
        semantic_mode = "full"
    elif dev_delta["is_active"]:
        semantic_mode = "dev"
    else:
        semantic_mode = "custom"

    meta = _read_profile_meta(target_path) or {}
    full_started = meta.get("full_mode_started_ts")
    is_full = semantic_mode == "full" or (
        meta.get("profile_id") == "full" and len(cur_disabled) == 0 and len(all_names) > 0
    )
    elapsed_min = 0
    should_remind = False
    if is_full and isinstance(full_started, (int, float)) and full_started > 0:
        elapsed_min = max(0, int((now - float(full_started)) // 60))
        should_remind = elapsed_min >= max(1, int(guard_minutes))

    est_save_to_eco = max(0, int(eco_delta["est_saved_tokens"]))
    guard_msg = (
        f"Full 重型模式已开启 {elapsed_min} 分钟：联调结束？一键退回 Eco-Code（省 ~{est_save_to_eco / 1000.0:.1f}K/轮）"
        if should_remind
        else ""
    )

    return {
        "ok": True,
        "status": "ok",
        "target": target,
        "est_tokens_per_turn": cur_tokens,
        "enabled_count": len(cur_enabled),
        "disabled_count": len(cur_disabled),
        "enabled_servers": cur_enabled,
        "semantic_mode": semantic_mode,
        "eco_est_tokens": max(0, cur_tokens - est_save_to_eco),
        "est_save_to_eco": est_save_to_eco,
        "full_guard": {
            "active": is_full,
            "elapsed_min": elapsed_min,
            "guard_minutes": int(guard_minutes),
            "should_remind_fallback": should_remind,
            "message": guard_msg,
        },
        "generated_at": _now_iso(),
    }
