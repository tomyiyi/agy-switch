"""AGY Switch 二期 Step 1/2：一号一机只读 dry-run 规划器 + 沙盒原子写入与回滚执行器（纯 Python 标准库，兼容 Python 3.9+）。

严格红线：
1. dry-run 入口全程严格只读（writes_performed = 0），绝不改写任何账号文件、软链、config.json 或 sidecars；
2. Step 2 执行器默认锁定沙盒模式（allow_production = False），拒绝写入生产实例目录；
3. 路径防逃逸：逐级校验父目录软链、目标软链、硬链（st_nlink > 1）与主模板同 inode；
4. 递归凭据深检：递归检查所有嵌套 dict/list/str（含 sandboxConfig/args/URL/env/headers），绝不打印凭据明文；
5. 对 0 字节空文件严格返回 blocked(empty_config)，绝不当 '{}' 处理；
6. 写入前加实例级排他锁并二次核验 (st_dev, st_ino, sha256) 与条目摘要；写入前落同目录 0600 字节快照；
7. 回滚安全：仅当磁盘当前 SHA-256 仍等于刚写入版本时才自动回滚，发现并发改动立即中止并报告冲突；
8. 导入端强门禁：严格拒收草案（status != approved）、混批（snapshot_id 不一致）与哈希不符；绝不启动 codex CLI。
"""

from __future__ import annotations

import copy
import datetime
import fcntl
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|key|password|passwd|auth|cookie|credential|bearer|private)",
    re.I,
)
_CREDENTIAL_URL_RE = re.compile(r"https?://[^/\s:@]+:[^/\s@]+@", re.I)
_CREDENTIAL_VALUE_RE = re.compile(
    r"(?:^|[\s=:'\"])("
    r"ghp_[A-Za-z0-9]{12,}"
    r"|gho_[A-Za-z0-9]{12,}"
    r"|github_pat_[A-Za-z0-9_]{12,}"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|xox[baprs]-[0-9A-Za-z-]{10,}"
    r"|Bearer\s+[A-Za-z0-9._-]{8,}"
    r")",
    re.I,
)
_CREDENTIAL_ARG_RE = re.compile(
    r"^--?(?:api[-_]?key|token|access[-_]?token|auth[-_]?token|secret|password|passwd|bearer|credential)(?:=.*)?$",
    re.I,
)
_ALLOWED_NON_CRED_ENV_KEYS = {"HOME", "TMPDIR", "PATH", "LANG", "LC_ALL"}


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _read_json_strict(path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """返回 (dict_or_none, status)：ok | missing | empty_config | parse_error。"""
    if not path.is_file():
        return None, "missing"
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None, "parse_error"
    if not raw.strip():
        return None, "empty_config"
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data, "ok"
        return None, "parse_error"
    except Exception:
        return None, "parse_error"


def _canonical_entry_sha256(entry: Any) -> str:
    raw = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _entry_has_credentials(entry: Any) -> Tuple[bool, List[str]]:
    """递归深检单条 MCP 配置（所有嵌套 dict/list/str），绝不返回任何敏感值明文。"""
    if not isinstance(entry, dict):
        return True, ["invalid_entry_type"]
    reasons: List[str] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for raw_k in sorted(node.keys(), key=lambda x: str(x)):
                k = str(raw_k)
                child_path = f"{path}.{k}" if path else k
                val = node[raw_k]
                if _SENSITIVE_KEY_RE.search(k):
                    reasons.append(f"sensitive_field:{child_path}")
                if k == "env" and isinstance(val, dict) and val:
                    for raw_ek in sorted(val.keys(), key=lambda x: str(x)):
                        ek = str(raw_ek)
                        if _SENSITIVE_KEY_RE.search(ek) or ek not in _ALLOWED_NON_CRED_ENV_KEYS:
                            reasons.append(f"env_key:{child_path}.{ek}")
                if k == "headers" and isinstance(val, dict) and val:
                    reasons.append(f"headers_present:{child_path}")
                _walk(val, child_path)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
        elif isinstance(node, str):
            s = node.strip()
            if not s:
                return
            if _CREDENTIAL_URL_RE.search(s):
                reasons.append(f"credential_url:{path}")
            if _CREDENTIAL_VALUE_RE.search(s):
                reasons.append(f"credential_pattern:{path}")
            if _CREDENTIAL_ARG_RE.match(s):
                reasons.append(f"credential_arg:{path}")

    _walk(entry, "")
    # 去重保序
    deduped = list(dict.fromkeys(reasons))
    return bool(deduped), deduped


def _is_within_dir(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _verify_target_containment_and_links(
    instances_root: Path,
    account_id: str,
    master_path: Path,
) -> Dict[str, Any]:
    """逐级校验账号目录及父目录无软链逃逸、目标非软链且非硬链、不与主模板共享 inode。"""
    if not instances_root.exists():
        return {"ok": False, "status": "blocked(instances_root_not_found)", "reason": "实例根目录不存在"}
    try:
        instances_root_res = instances_root.resolve(strict=True)
    except OSError:
        return {"ok": False, "status": "blocked(instances_root_invalid)", "reason": "实例根目录无法解析"}

    account_root = instances_root / account_id
    gemini_dir = account_root / ".gemini"
    config_dir = gemini_dir / "config"
    target_mcp_path = config_dir / "mcp_config.json"

    if not account_root.exists() and not account_root.is_symlink():
        return {"ok": False, "status": "blocked(account_not_found)", "reason": f"账号目录不存在: {account_id}"}

    # 1. 逐级检查父目录本身是否为软链或逃逸出 instances_root / account_root
    for seg_name, seg_path in (
        ("account_root", account_root),
        (".gemini", gemini_dir),
        (".gemini/config", config_dir),
    ):
        if seg_path.is_symlink():
            return {
                "ok": False,
                "status": "blocked(parent_symlink_escape)",
                "reason": f"父目录 {seg_name} 为软链，拒绝沿软链穿透写入",
                "symlink_segment": seg_name,
            }
        if not seg_path.is_dir():
            return {
                "ok": False,
                "status": "blocked(account_not_found)",
                "reason": f"父目录缺失: {seg_name}",
            }
        try:
            seg_res = seg_path.resolve(strict=True)
        except OSError:
            return {"ok": False, "status": "blocked(path_escape)", "reason": f"父目录无法解析: {seg_name}"}
        if not _is_within_dir(seg_res, instances_root_res):
            return {
                "ok": False,
                "status": "blocked(parent_symlink_escape)",
                "reason": f"父目录 {seg_name} 解析后逃逸出实例根目录",
                "symlink_segment": seg_name,
            }

    account_root_res = account_root.resolve(strict=True)
    config_dir_res = config_dir.resolve(strict=True)
    if not _is_within_dir(config_dir_res, account_root_res):
        return {
            "ok": False,
            "status": "blocked(parent_symlink_escape)",
            "reason": "config 目录逃逸出当前账号实例根目录",
            "symlink_segment": ".gemini/config",
        }

    # 2. 检查目标 mcp_config.json 本身软链 / 存在性 / 硬链 / 与主模板共享 inode
    if target_mcp_path.is_symlink():
        return {
            "ok": False,
            "status": "blocked(symlink_to_master)",
            "reason": "目标账号 mcp_config.json 为软链（如 8 号对照实例），拒绝改写软链目标",
            "is_symlink": True,
        }
    if not target_mcp_path.exists():
        return {"ok": False, "status": "blocked(missing)", "reason": "目标账号 mcp_config.json 不存在"}

    try:
        st = os.lstat(target_mcp_path)
    except OSError:
        return {"ok": False, "status": "blocked(stat_error)", "reason": "无法读取目标文件元数据"}

    if not stat.S_ISREG(st.st_mode):
        return {"ok": False, "status": "blocked(not_regular_file)", "reason": "目标 mcp_config.json 不是普通文件"}

    if st.st_nlink > 1:
        return {
            "ok": False,
            "status": "blocked(hardlink_shared_target)",
            "reason": f"目标 mcp_config.json 硬链计数 st_nlink={st.st_nlink} > 1，存在跨实例/主模板共享风险",
            "st_nlink": st.st_nlink,
        }

    try:
        target_res = target_mcp_path.resolve(strict=True)
    except OSError:
        return {"ok": False, "status": "blocked(path_escape)", "reason": "目标文件真实路径无法解析"}
    if not _is_within_dir(target_res, account_root_res):
        return {"ok": False, "status": "blocked(path_escape)", "reason": "目标文件真实路径逃逸出实例根目录"}

    if master_path.exists():
        try:
            mst = os.stat(master_path)
            if (st.st_dev, st.st_ino) == (mst.st_dev, mst.st_ino):
                return {
                    "ok": False,
                    "status": "blocked(shared_inode_with_master)",
                    "reason": "目标文件与主模板共享同一 inode，拒绝写入",
                }
        except OSError:
            pass

    return {
        "ok": True,
        "account_root": account_root_res,
        "config_dir": config_dir_res,
        "target_mcp_path": target_res,
        "target_cfg_path": config_dir_res / "config.json",
        "file_identity": {
            "st_dev": st.st_dev,
            "st_ino": st.st_ino,
            "st_nlink": st.st_nlink,
            "st_size": st.st_size,
            "sha256": _file_sha256(target_res),
        },
    }


def plan_single_account_mcp_dry_run(
    home_dir: Path,
    instances_root: Path,
    account_id: str,
    server_name: str,
) -> Dict[str, Any]:
    """M5 单号只读 dry-run：规划单条明确受管、无凭据的 MCP 条目，零写入并验证前后哈希零变动。"""
    acc_id = (account_id or "").strip()
    srv_name = (server_name or "").strip()
    if not acc_id or "/" in acc_id or ".." in acc_id:
        return {"ok": False, "dry_run": True, "writes_performed": 0, "status": "blocked(invalid_account_id)"}
    if not srv_name:
        return {"ok": False, "dry_run": True, "writes_performed": 0, "status": "blocked(invalid_server_name)"}

    master_path = home_dir / ".gemini" / "config" / "mcp_config.json"
    inst_dir = instances_root / acc_id / ".gemini" / "config"
    target_mcp_path = inst_dir / "mcp_config.json"
    target_cfg_path = inst_dir / "config.json"

    # 记录规划前哈希（原件 + config.json）
    before_mcp_sha = _file_sha256(target_mcp_path)
    before_cfg_sha = _file_sha256(target_cfg_path)
    is_symlink = target_mcp_path.is_symlink()

    def _finalize(payload: Dict[str, Any]) -> Dict[str, Any]:
        after_mcp_sha = _file_sha256(target_mcp_path)
        after_cfg_sha = _file_sha256(target_cfg_path)
        payload["dry_run"] = True
        payload["writes_performed"] = 0
        payload["generated_at"] = _now_iso()
        payload["target_account"] = acc_id
        payload["managed_server"] = srv_name
        payload["integrity_proof"] = {
            "mcp_is_symlink": is_symlink,
            "mcp_before_sha256": before_mcp_sha,
            "mcp_after_sha256": after_mcp_sha,
            "mcp_unchanged": before_mcp_sha == after_mcp_sha,
            "config_json_before_sha256": before_cfg_sha,
            "config_json_after_sha256": after_cfg_sha,
            "config_json_unchanged": before_cfg_sha == after_cfg_sha,
        }
        return payload

    containment = _verify_target_containment_and_links(instances_root, acc_id, master_path)
    if not containment["ok"]:
        return _finalize({
            "ok": False,
            "status": containment["status"],
            "reason": containment.get("reason", "目标路径或链接安全校验未通过"),
        })

    target_mcp_path = containment["target_mcp_path"]
    target_cfg_path = containment["target_cfg_path"]
    file_identity = containment["file_identity"]

    target_data, target_status = _read_json_strict(target_mcp_path)
    if target_status == "empty_config":
        return _finalize({
            "ok": False,
            "status": "blocked(empty_config)",
            "reason": "目标账号 mcp_config.json 为 0 字节空文件，已拦截且不当作 {} 处理，请先核对原机历史记录",
        })
    if target_status != "ok" or target_data is None:
        return _finalize({
            "ok": False,
            "status": f"blocked({target_status})",
            "reason": f"目标账号 mcp_config.json 状态异常: {target_status}",
        })

    master_data, master_status = _read_json_strict(master_path)
    if master_status != "ok" or master_data is None:
        return _finalize({
            "ok": False,
            "status": f"blocked(master_{master_status})",
            "reason": f"主模板 mcp_config.json 状态异常: {master_status}",
        })

    master_servers = master_data.get("mcpServers")
    if not isinstance(master_servers, dict) or srv_name not in master_servers:
        return _finalize({
            "ok": False,
            "status": "blocked(server_not_in_master)",
            "reason": f"主模板中不存在受管 MCP 条目: {srv_name}",
        })

    desired_entry = master_servers[srv_name]
    has_creds, cred_reasons = _entry_has_credentials(desired_entry)
    if has_creds:
        return _finalize({
            "ok": False,
            "status": "blocked(contains_credentials)",
            "reason": "目标 MCP 条目包含敏感字段或非白名单 env，首轮试点仅允许无凭据受管条目",
            "credential_flags": cred_reasons,
        })

    # 校验 target schema（拒绝未知根结构）
    target_servers = target_data.get("mcpServers")
    if target_servers is None or not isinstance(target_servers, dict):
        return _finalize({
            "ok": False,
            "status": "blocked(unknown_schema)",
            "reason": "目标账号 mcp_config.json 缺少合法 mcpServers 对象",
        })

    # 内存模拟第一遍合并（绝不落盘）
    existing_entry = target_servers.get(srv_name)
    if existing_entry is None:
        action = "add"
        changed_fields = sorted(desired_entry.keys())
    elif existing_entry == desired_entry:
        action = "noop"
        changed_fields = []
    else:
        action = "update"
        all_keys = sorted(set(desired_entry.keys()) | set(existing_entry.keys() if isinstance(existing_entry, dict) else []))
        changed_fields = [
            k for k in all_keys
            if (existing_entry.get(k) if isinstance(existing_entry, dict) else None) != desired_entry.get(k)
        ]

    simulated = copy.deepcopy(target_data)
    simulated["mcpServers"][srv_name] = copy.deepcopy(desired_entry)
    simulated_bytes = (json.dumps(simulated, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    simulated_sha = hashlib.sha256(simulated_bytes).hexdigest()

    # 内存模拟第二遍合并验证幂等性（second_pass_diff_count 必须为 0）
    second_pass = copy.deepcopy(simulated)
    second_pass["mcpServers"][srv_name] = copy.deepcopy(desired_entry)
    second_pass_diff_count = 0 if second_pass == simulated else 1

    preserved_other_servers = sorted(k for k in target_servers.keys() if k != srv_name)
    desired_entry_sha = _canonical_entry_sha256(desired_entry)
    return _finalize({
        "ok": True,
        "status": "planned",
        "action": action,
        "desired_entry_sha256": desired_entry_sha,
        "target_file_identity": file_identity,
        "planned_redacted_diff": {
            "server": srv_name,
            "action": action,
            "changed_fields": changed_fields,
            "preserved_other_servers": preserved_other_servers,
            "preserved_root_keys": sorted(k for k in target_data.keys() if k != "mcpServers"),
        },
        "simulated_result_sha256": simulated_sha,
        "idempotent_second_pass_diff_count": second_pass_diff_count,
    })


def _atomic_write_bytes_with_mode(target_path: Path, data: bytes, mode: int = 0o600) -> Tuple[int, int]:
    """在目标同目录创建临时文件，写入 + fsync + 设定精确权限 + 原子 os.replace，返回写入后 (st_dev, st_ino)。"""
    parent = target_path.parent
    safe_mode = (mode & 0o777) or 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.tmp.", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, safe_mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp_st = os.lstat(tmp_path)
        os.replace(tmp_path, target_path)
        return tmp_st.st_dev, tmp_st.st_ino
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _atomic_write_bytes_0600(target_path: Path, data: bytes) -> Tuple[int, int]:
    return _atomic_write_bytes_with_mode(target_path, data, mode=0o600)


def _create_same_dir_snapshot_0600(target_path: Path, raw_bytes: bytes) -> Path:
    """在目标同目录创建 0600 字节级快照并 fsync，返回快照路径。"""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    snap_path = target_path.parent / f".{target_path.name}.bak.{stamp}.{os.getpid()}"
    fd = os.open(str(snap_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(snap_path, 0o600)
    except Exception:
        try:
            if snap_path.exists():
                snap_path.unlink()
        except OSError:
            pass
        raise
    return snap_path


def _check_idle_strict(
    acc_id: str,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]],
    require_idle_proof: bool,
) -> Tuple[bool, str, str]:
    """返回 (is_idle_ok, block_status, reason)。无法证明空闲时在严格模式下直接拒绝。"""
    if is_instance_active_fn is None:
        if require_idle_proof:
            return False, "blocked(idle_state_unproven)", "未提供实例空闲证明函数，拒绝写入"
        return True, "", ""
    try:
        res = is_instance_active_fn(acc_id)
        if not isinstance(res, tuple) or len(res) != 2 or not isinstance(res[0], bool):
            return False, "blocked(idle_state_unproven)", "实例空闲检查返回格式非法，无法证明空闲"
        active, active_reason = res
    except Exception as exc:
        return False, "blocked(idle_state_unproven)", f"实例空闲检查异常，无法证明空闲: {exc}"
    if active:
        return False, "blocked(instance_active)", f"目标实例当前处于活跃状态: {active_reason}"
    return True, "", ""


def apply_single_account_mcp_sandboxed(
    home_dir: Path,
    instances_root: Path,
    account_id: str,
    server_name: str,
    *,
    expected_entry_sha256: str = "",
    expected_before_sha256: str = "",
    add_only: bool = True,
    allow_production: bool = False,
    require_idle_proof: bool = False,
    production_instances_root: Optional[Path] = None,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]] = None,
    _test_hook_before_write: Optional[Callable[[Path], None]] = None,
    _test_hook_before_replace: Optional[Callable[[Path], None]] = None,
    _test_hook_after_write_before_verify: Optional[Callable[[Path], None]] = None,
    _test_hook_force_post_verify_fail: bool = False,
    _test_hook_post_verify_exception: bool = False,
) -> Dict[str, Any]:
    """二期 Step 2：带实例锁、单次字节流校验、0600 快照、完整字节核验、原权限恢复与冲突感知回滚的写入器。

    默认 allow_production=False，严格拒绝写入生产实例目录。
    """
    acc_id = (account_id or "").strip()
    srv_name = (server_name or "").strip()

    # 0. 默认禁止生产路径
    prod_root = production_instances_root or (Path.home() / ".antigravity_multi_instances")
    if not allow_production:
        try:
            inst_res = instances_root.resolve(strict=False)
            prod_res = prod_root.resolve(strict=False)
            if inst_res == prod_res or _is_within_dir(inst_res, prod_res):
                return {
                    "ok": False,
                    "dry_run": False,
                    "writes_performed": 0,
                    "target_account": acc_id,
                    "managed_server": srv_name,
                    "status": "blocked(production_write_disabled_in_sandbox_mode)",
                    "reason": "Step 2 沙盒模式禁止直接写入生产实例目录",
                    "generated_at": _now_iso(),
                }
        except OSError:
            pass

    # 1. 先执行完整的只读规划与路径/凭据/空文件护栏校验
    plan = plan_single_account_mcp_dry_run(home_dir, instances_root, acc_id, srv_name)
    if not plan.get("ok"):
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "status": plan.get("status", "blocked(plan_failed)"),
            "reason": plan.get("reason", "只读前置规划未通过"),
            "credential_flags": plan.get("credential_flags", []),
            "integrity_proof": plan.get("integrity_proof", {}),
            "generated_at": _now_iso(),
        }

    desired_entry_sha = str(plan.get("desired_entry_sha256") or "")
    if expected_entry_sha256 and expected_entry_sha256.strip() != desired_entry_sha:
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "status": "blocked(entry_digest_mismatch)",
            "reason": "主模板条目摘要与已签发摘要不一致，拒绝写入",
            "expected_entry_sha256": expected_entry_sha256.strip(),
            "actual_entry_sha256": desired_entry_sha,
            "generated_at": _now_iso(),
        }

    planned_before_sha = str((plan.get("integrity_proof") or {}).get("mcp_before_sha256") or "")
    if expected_before_sha256 and expected_before_sha256.strip() != planned_before_sha:
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "status": "blocked(target_baseline_sha256_mismatch)",
            "reason": "目标文件基线 SHA-256 与已批准基线不一致，拒绝写入",
            "expected_before_sha256": expected_before_sha256.strip(),
            "actual_before_sha256": planned_before_sha,
            "generated_at": _now_iso(),
        }

    action = str(plan.get("action") or "")
    if action == "noop":
        return {
            "ok": True,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "action": "noop",
            "status": "noop",
            "desired_entry_sha256": desired_entry_sha,
            "disk_write_verified": True,
            "app_runtime_verified": False,
            "integrity_proof": plan.get("integrity_proof", {}),
            "generated_at": _now_iso(),
        }

    if add_only and action != "add":
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "action": action,
            "status": "blocked(overwrite_forbidden_in_add_only_mode)",
            "reason": f"首轮试点仅允许 add-only 新增，拒绝执行 {action}",
            "generated_at": _now_iso(),
        }

    # 2. 锁前实例空闲校验
    idle_ok, idle_st, idle_reason = _check_idle_strict(acc_id, is_instance_active_fn, require_idle_proof)
    if not idle_ok:
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": srv_name,
            "status": idle_st,
            "reason": idle_reason,
            "generated_at": _now_iso(),
        }

    master_path = home_dir / ".gemini" / "config" / "mcp_config.json"
    planned_identity = plan.get("target_file_identity") or {}
    before_cfg_sha = str((plan.get("integrity_proof") or {}).get("config_json_before_sha256") or "")
    account_root = (instances_root / acc_id).resolve(strict=True)
    lock_path = account_root / ".agy-switch-mcp.lock"

    # 3. 获取实例级排他锁（非阻塞，防止并发写入）
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(instance_lock_busy)",
                "reason": "目标实例写入锁被占用，拒绝并发修改",
                "generated_at": _now_iso(),
            }

        # 3.5 持锁后二次空闲证明（防止拿锁间隙实例被拉起）
        idle_ok2, idle_st2, idle_reason2 = _check_idle_strict(acc_id, is_instance_active_fn, require_idle_proof)
        if not idle_ok2:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": idle_st2,
                "reason": idle_reason2,
                "generated_at": _now_iso(),
            }

        # 供单测/演练注入“写入前并发改动”
        if _test_hook_before_write is not None:
            _test_hook_before_write(account_root / ".gemini" / "config" / "mcp_config.json")

        # 4. 写入前二次路径/硬链/目录身份与目标文件单次字节流读取
        recheck = _verify_target_containment_and_links(instances_root, acc_id, master_path)
        if not recheck.get("ok"):
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": recheck.get("status", "blocked(recheck_failed)"),
                "reason": recheck.get("reason", "写入前二次路径校验失败"),
                "generated_at": _now_iso(),
            }

        target_mcp_path: Path = recheck["target_mcp_path"]
        target_cfg_path: Path = recheck["target_cfg_path"]
        config_dir_path: Path = recheck["config_dir"]
        dir_st = os.lstat(config_dir_path)
        anchored_dir_id = (dir_st.st_dev, dir_st.st_ino)

        # 单次打开并读取同一份已核验字节（不再重复读盘）
        with open(target_mcp_path, "rb") as tf:
            fst = os.fstat(tf.fileno())
            before_bytes = tf.read()
        before_mode = stat.S_IMODE(fst.st_mode)
        before_sha = hashlib.sha256(before_bytes).hexdigest()

        if (
            fst.st_dev != planned_identity.get("st_dev")
            or fst.st_ino != planned_identity.get("st_ino")
            or before_sha != planned_identity.get("sha256")
            or (expected_before_sha256 and before_sha != expected_before_sha256.strip())
        ):
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(concurrent_modification_before_write)",
                "reason": "写入前检测到目标文件被并发修改（st_dev/st_ino/sha256 不一致），已中止且零覆写",
                "generated_at": _now_iso(),
            }

        # 从同一份 before_bytes 解析 JSON
        try:
            target_data = json.loads(before_bytes.decode("utf-8"))
        except Exception:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(parse_error)",
                "reason": "写入前目标文件 JSON 解析失败",
                "generated_at": _now_iso(),
            }
        if not isinstance(target_data, dict) or not isinstance(target_data.get("mcpServers"), dict):
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(unknown_schema)",
                "reason": "写入前目标文件缺少合法 mcpServers 对象",
                "generated_at": _now_iso(),
            }
        if add_only and srv_name in target_data["mcpServers"]:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(entry_already_exists_before_write)",
                "reason": "写入前发现目标条目已存在，add-only 模式下拒绝覆写",
                "generated_at": _now_iso(),
            }

        master_data, m_st = _read_json_strict(master_path)
        if m_st != "ok" or not isinstance(master_data, dict):
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(master_recheck_failed)",
                "reason": "写入前主模板不可读取",
                "generated_at": _now_iso(),
            }
        master_servers = master_data.get("mcpServers") if isinstance(master_data.get("mcpServers"), dict) else {}
        if srv_name not in master_servers:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(server_not_in_master)",
                "reason": "写入前主模板中已缺失目标条目",
                "generated_at": _now_iso(),
            }
        desired_entry = master_servers[srv_name]
        if _canonical_entry_sha256(desired_entry) != desired_entry_sha:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(master_entry_changed_before_write)",
                "reason": "写入前主模板条目发生变动，已中止写入",
                "generated_at": _now_iso(),
            }

        # 5. 从同一份 before_bytes 生成同目录 0600 字节级快照
        snap_path = _create_same_dir_snapshot_0600(target_mcp_path, before_bytes)
        snap_mode = stat.S_IMODE(os.stat(snap_path).st_mode)
        snap_sha = _file_sha256(snap_path)
        if snap_sha != before_sha or snap_mode != 0o600:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(snapshot_verification_failed)",
                "reason": "写入前快照校验失败，未修改原文件",
                "generated_at": _now_iso(),
            }

        # 6. 从同一份已核验内存对象生成候选字节、JSON 二次校验
        updated = copy.deepcopy(target_data)
        updated["mcpServers"][srv_name] = copy.deepcopy(desired_entry)
        written_bytes = (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        parsed_check = json.loads(written_bytes.decode("utf-8"))
        if not isinstance(parsed_check, dict) or parsed_check.get("mcpServers", {}).get(srv_name) != desired_entry:
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(serialized_json_invalid)",
                "reason": "序列化结果自检失败",
                "generated_at": _now_iso(),
            }
        written_sha = hashlib.sha256(written_bytes).hexdigest()

        # 供单测注入“替换前最后瞬间并发改动”
        if _test_hook_before_replace is not None:
            _test_hook_before_replace(target_mcp_path)

        # 6.5 替换前最后一次磁盘核验：目录身份 + 目标身份 + 精确字节摘要 + 条目仍不存在
        final_dir_st = os.lstat(config_dir_path)
        final_tgt_st = os.lstat(target_mcp_path)
        final_tgt_sha = _file_sha256(target_mcp_path)
        if (
            (final_dir_st.st_dev, final_dir_st.st_ino) != anchored_dir_id
            or (final_tgt_st.st_dev, final_tgt_st.st_ino) != (fst.st_dev, fst.st_ino)
            or final_tgt_sha != before_sha
        ):
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 0,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "blocked(concurrent_modification_before_replace)",
                "reason": "原子替换前最后核验发现目录或目标文件发生变动，已中止且零覆写",
                "snapshot": {"path": str(snap_path), "mode": oct(snap_mode), "sha256": snap_sha},
                "generated_at": _now_iso(),
            }

        # 保留原文件权限执行原子替换，记录刚写入文件的 (st_dev, st_ino)
        written_dev, written_ino = _atomic_write_bytes_with_mode(target_mcp_path, written_bytes, mode=before_mode)

        # 供单测/演练注入“写入后被并发改写”
        if _test_hook_after_write_before_verify is not None:
            _test_hook_after_write_before_verify(target_mcp_path)

        # 7. 写入后独立核验（完整字节 SHA-256 + JSON 结构 + config.json + 异常捕获）
        post_verify_errors: List[str] = []
        after_cfg_sha = ""
        try:
            if _test_hook_post_verify_exception:
                raise RuntimeError("simulated_post_verify_exception")
            if _test_hook_force_post_verify_fail:
                post_verify_errors.append("forced_post_verify_failure_for_rehearsal")

            after_bytes = target_mcp_path.read_bytes()
            after_exact_sha = hashlib.sha256(after_bytes).hexdigest()
            if after_exact_sha != written_sha:
                post_verify_errors.append("full_bytes_sha256_mismatch_after_write")

            after_data = json.loads(after_bytes.decode("utf-8"))
            after_cfg_sha = _file_sha256(target_cfg_path)
            if not isinstance(after_data, dict):
                post_verify_errors.append("post_read_not_dict")
            else:
                after_servers = after_data.get("mcpServers")
                if not isinstance(after_servers, dict):
                    post_verify_errors.append("missing_mcpServers_after_write")
                else:
                    expected_keys = set(target_data["mcpServers"].keys()) | {srv_name}
                    if set(after_servers.keys()) != expected_keys:
                        post_verify_errors.append("server_keys_mismatch_after_write")
                    if after_servers.get(srv_name) != desired_entry:
                        post_verify_errors.append("managed_server_mismatch_after_write")
                    for other_k, other_v in target_data["mcpServers"].items():
                        if other_k != srv_name and after_servers.get(other_k) != other_v:
                            post_verify_errors.append(f"other_server_mutated:{other_k}")
                for root_k, root_v in target_data.items():
                    if root_k != "mcpServers" and after_data.get(root_k) != root_v:
                        post_verify_errors.append(f"root_key_mutated:{root_k}")
            if after_cfg_sha != before_cfg_sha:
                post_verify_errors.append("config_json_mutated")
        except Exception as exc:
            post_verify_errors.append(f"post_verify_exception:{exc}")

        if post_verify_errors:
            # 8. 安全回滚：必须同时验证目录身份 + 刚写入文件 (st_dev, st_ino) + 精确字节 SHA-256
            try:
                rb_dir_st = os.lstat(config_dir_path)
                rb_tgt_st = os.lstat(target_mcp_path)
                current_disk_sha = _file_sha256(target_mcp_path)
                same_written_file = (
                    (rb_dir_st.st_dev, rb_dir_st.st_ino) == anchored_dir_id
                    and (rb_tgt_st.st_dev, rb_tgt_st.st_ino) == (written_dev, written_ino)
                    and current_disk_sha == written_sha
                )
            except OSError:
                current_disk_sha = ""
                same_written_file = False

            if same_written_file:
                snap_bytes = snap_path.read_bytes()
                _atomic_write_bytes_with_mode(target_mcp_path, snap_bytes, mode=before_mode)
                restored_sha = _file_sha256(target_mcp_path)
                restored_mode = stat.S_IMODE(os.lstat(target_mcp_path).st_mode)
                return {
                    "ok": False,
                    "dry_run": False,
                    "writes_performed": 1,
                    "target_account": acc_id,
                    "managed_server": srv_name,
                    "status": "rolled_back(post_verify_failed)",
                    "disk_write_verified": False,
                    "app_runtime_verified": False,
                    "post_verify_errors": post_verify_errors,
                    "snapshot": {"path": str(snap_path), "mode": oct(snap_mode), "sha256": snap_sha},
                    "rollback": {
                        "performed": True,
                        "conflict_detected": False,
                        "before_sha256": before_sha,
                        "written_sha256": written_sha,
                        "restored_sha256": restored_sha,
                        "restored_exact_before_sha256": restored_sha == before_sha,
                        "before_mode": oct(before_mode),
                        "restored_mode": oct(restored_mode),
                        "restored_exact_before_mode": restored_mode == before_mode,
                    },
                    "generated_at": _now_iso(),
                }
            return {
                "ok": False,
                "dry_run": False,
                "writes_performed": 1,
                "target_account": acc_id,
                "managed_server": srv_name,
                "status": "rollback_aborted(concurrent_modification_after_write)",
                "reason": "写入后核验失败且检测到文件身份或字节摘要已被其它进程并发修改，为防覆盖已中止回滚并保留快照",
                "disk_write_verified": False,
                "app_runtime_verified": False,
                "post_verify_errors": post_verify_errors,
                "snapshot": {"path": str(snap_path), "mode": oct(snap_mode), "sha256": snap_sha},
                "rollback": {
                    "performed": False,
                    "conflict_detected": True,
                    "expected_written_sha256": written_sha,
                    "actual_disk_sha256": current_disk_sha,
                },
                "generated_at": _now_iso(),
            }

        after_mode = stat.S_IMODE(os.lstat(target_mcp_path).st_mode)
        return {
            "ok": True,
            "dry_run": False,
            "writes_performed": 1,
            "target_account": acc_id,
            "managed_server": srv_name,
            "action": "add",
            "status": "applied",
            "disk_write_verified": True,
            "app_runtime_verified": False,
            "next_runtime_verification_step": f"请在空闲状态下启动账号 {acc_id}，核验 {srv_name} 实际加载并执行一次无敏感数据的只读调用",
            "desired_entry_sha256": desired_entry_sha,
            "snapshot": {"path": str(snap_path), "mode": oct(snap_mode), "sha256": snap_sha},
            "integrity_proof": {
                "mcp_before_sha256": before_sha,
                "mcp_expected_written_sha256": written_sha,
                "mcp_after_sha256": _file_sha256(target_mcp_path),
                "mcp_full_bytes_matched": _file_sha256(target_mcp_path) == written_sha,
                "mcp_before_mode": oct(before_mode),
                "mcp_after_mode": oct(after_mode),
                "mcp_mode_preserved": after_mode == before_mode,
                "config_json_before_sha256": before_cfg_sha,
                "config_json_after_sha256": after_cfg_sha,
                "config_json_unchanged": before_cfg_sha == after_cfg_sha,
                "preserved_other_servers": sorted(k for k in target_data["mcpServers"].keys() if k != srv_name),
            },
            "generated_at": _now_iso(),
        }
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(lock_fd)
        except OSError:
            pass


_PILOT_ALLOWED_ACCOUNT = "3-rewihbhsuh"
_VERIFIED_M5_PILOT_ACCOUNTS = ("3-rewihbhsuh", "6-tomyi0705", "10-sutftdywy")
_PILOT_ALLOWED_SERVER = "context7"


def make_strict_instance_idle_probe(
    instances_root: Path,
    *,
    ps_runner: Optional[Callable[[], Tuple[int, str, str]]] = None,
    active_turn_window_sec: float = 60.0,
) -> Callable[[str], Tuple[bool, str]]:
    """构造无缓存、全量扫描实时进程与实例日志的严格空闲探针。

    任意探测超时、非零退出码或目录/日志不可读时抛出 RuntimeError，
    由上层 _check_idle_strict 严格转换为 blocked(idle_state_unproven) 拒写。
    """
    def _default_ps() -> Tuple[int, str, str]:
        cp = subprocess.run(
            ["/bin/ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        return cp.returncode, cp.stdout or "", cp.stderr or ""

    runner = ps_runner or _default_ps

    def _probe(acc_id: str) -> Tuple[bool, str]:
        inst_path = (instances_root / acc_id).resolve(strict=True)
        inst_str = str(inst_path)
        inst_marker = f"/.antigravity_multi_instances/{acc_id}"
        my_pid = os.getpid()

        # 1. 无缓存全量扫描所有进程（绝不止取第一个匹配实例）
        try:
            rc, out, err = runner()
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"ps_probe_timeout:{exc}")
        except Exception as exc:
            raise RuntimeError(f"ps_probe_error:{exc}")
        if rc != 0 or not out.strip():
            raise RuntimeError(f"ps_probe_nonzero:rc={rc}:{(err or '').strip()[:120]}")

        matched_pids: List[str] = []
        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            pid_s, cmd = parts[0], parts[1]
            if not pid_s.isdigit():
                continue
            if int(pid_s) == my_pid:
                continue
            # 跳过明显只读命令行查询本身（但不豁免任何挂载/指向该实例目录的进程或子代理）
            if inst_str in cmd or inst_marker in cmd or f"ANTIGRAVITY_CREDENTIAL_SCOPE={acc_id}" in cmd:
                matched_pids.append(pid_s)
        if matched_pids:
            return True, f"running_pids_for_{acc_id}={','.join(matched_pids[:5])}"

        # 2. 核对实例 brain 日志目录可读性与最近 60s 活跃对话
        brain_dir = inst_path / ".gemini" / "antigravity" / "brain"
        if brain_dir.exists():
            if not os.access(brain_dir, os.R_OK | os.X_OK):
                raise RuntimeError("brain_dir_unreadable")
            now_ts = time.time()
            for tr in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
                try:
                    st = tr.stat()
                except OSError as exc:
                    raise RuntimeError(f"transcript_stat_failed:{exc}")
                age = now_ts - st.st_mtime
                if age <= active_turn_window_sec:
                    return True, f"active_transcript={tr.parent.parent.parent.name}:age={round(age, 1)}s"

        return False, "strict_idle_verified_live_ps_and_brain"

    return _probe


def apply_m5_verified_account_context7(
    home_dir: Path,
    instances_root: Path,
    account_id: str,
    *,
    expected_entry_sha256: str,
    expected_before_sha256: str,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]],
    arch_override: Optional[str] = None,
) -> Dict[str, Any]:
    """专用受限生产入口：仅允许 M5(arm64) 下已审计的非空非软链白名单账号（3/6/10号）+ context7 + add-only。"""
    acc_id = (account_id or "").strip()
    if acc_id not in _VERIFIED_M5_PILOT_ACCOUNTS:
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": _PILOT_ALLOWED_SERVER,
            "status": "blocked(account_not_in_verified_pilot_allowlist)",
            "reason": f"账号 {acc_id} 不在已审计非空非软链白名单内（禁止触碰 0 字节空文件或 8 号对照软链）",
            "generated_at": _now_iso(),
        }
    arch = (arch_override or platform.machine() or "").strip().lower()
    if arch != "arm64":
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": _PILOT_ALLOWED_SERVER,
            "status": "blocked(unsupported_arch_for_m5_pilot)",
            "reason": f"本入口仅允许在 M5 arm64 主机运行（当前架构: {arch}）",
            "generated_at": _now_iso(),
        }
    if not (expected_entry_sha256 or "").strip() or not (expected_before_sha256 or "").strip():
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": _PILOT_ALLOWED_SERVER,
            "status": "blocked(missing_required_approval_binding)",
            "reason": "专用正式入口强制要求同时绑定 expected_entry_sha256 与 expected_before_sha256，缺项即拒绝",
            "generated_at": _now_iso(),
        }
    if is_instance_active_fn is None:
        return {
            "ok": False,
            "dry_run": False,
            "writes_performed": 0,
            "target_account": acc_id,
            "managed_server": _PILOT_ALLOWED_SERVER,
            "status": "blocked(idle_state_unproven)",
            "reason": "专用正式入口强制要求实时空闲检测证明，未提供检测器即拒绝",
            "generated_at": _now_iso(),
        }

    return apply_single_account_mcp_sandboxed(
        home_dir,
        instances_root,
        acc_id,
        _PILOT_ALLOWED_SERVER,
        expected_entry_sha256=expected_entry_sha256.strip(),
        expected_before_sha256=expected_before_sha256.strip(),
        add_only=True,
        allow_production=True,
        require_idle_proof=True,
        production_instances_root=instances_root,
        is_instance_active_fn=is_instance_active_fn,
    )


def apply_m5_pilot_account3_context7(
    home_dir: Path,
    instances_root: Path,
    *,
    expected_entry_sha256: str,
    expected_before_sha256: str,
    is_instance_active_fn: Optional[Callable[[str], Tuple[bool, str]]],
    arch_override: Optional[str] = None,
) -> Dict[str, Any]:
    """专用受限生产入口：硬限定 M5(arm64) / 3-rewihbhsuh / context7 / add-only，缺任何绑定或空闲证明即拒绝。"""
    return apply_m5_verified_account_context7(
        home_dir,
        instances_root,
        _PILOT_ALLOWED_ACCOUNT,
        expected_entry_sha256=expected_entry_sha256,
        expected_before_sha256=expected_before_sha256,
        is_instance_active_fn=is_instance_active_fn,
        arch_override=arch_override,
    )


def _manifest_contains_codex(man: Dict[str, Any]) -> bool:
    for section in ("brew_common", "npm_global", "uv_tools", "standalone_clis", "text_scripts_whitelist"):
        items = man.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                vals = [str(v).strip().lower() for v in item.values() if isinstance(v, str)]
                if any(v == "codex" or v.endswith("/codex") for v in vals):
                    return True
            elif isinstance(item, str) and item.strip().lower() == "codex":
                return True
    return False


def approve_cli_manifest_bundle(manifest_dir: Path) -> Dict[str, Any]:
    """将已核验的 cli-manifest.draft.json 原子定稿为 cli-manifest.approved.json 并更新 latest-snapshot.json。"""
    marker_path = manifest_dir / "latest-snapshot.json"
    inv_path = manifest_dir / "cli-inventory.json"
    draft_path = manifest_dir / "cli-manifest.draft.json"
    approved_path = manifest_dir / "cli-manifest.approved.json"

    marker, m_st = _read_json_strict(marker_path)
    if m_st != "ok" or not isinstance(marker, dict):
        return {"ok": False, "status": f"rejected(marker_{m_st})", "reason": "latest-snapshot.json 不可读"}
    inv, i_st = _read_json_strict(inv_path)
    if i_st != "ok" or not isinstance(inv, dict):
        return {"ok": False, "status": f"rejected(inventory_{i_st})", "reason": "cli-inventory.json 不可读"}
    draft, d_st = _read_json_strict(draft_path)
    if d_st != "ok" or not isinstance(draft, dict):
        return {"ok": False, "status": f"rejected(draft_{d_st})", "reason": "cli-manifest.draft.json 不可读"}

    snap_m = str(marker.get("snapshot_id") or "").strip()
    snap_i = str(inv.get("snapshot_id") or "").strip()
    snap_d = str(draft.get("snapshot_id") or "").strip()
    if not snap_m or not (snap_m == snap_i == snap_d):
        return {"ok": False, "status": "rejected(mixed_batch_snapshot_mismatch)", "reason": "草案三文件 snapshot_id 不一致"}

    files_meta = marker.get("files") if isinstance(marker.get("files"), dict) else {}
    inv_sha = _file_sha256(inv_path)
    draft_sha = _file_sha256(draft_path)
    for fname, actual in (("cli-inventory.json", inv_sha), ("cli-manifest.draft.json", draft_sha)):
        exp = str(((files_meta.get(fname) or {}).get("sha256")) or "").strip()
        if not exp or exp != actual:
            return {"ok": False, "status": "rejected(sha256_mismatch)", "reason": f"草案校验和不匹配: {fname}"}

    if _manifest_contains_codex(draft):
        return {"ok": False, "status": "rejected(static_only_cli_forbidden)", "reason": "草案包含禁止同步项 codex，拒绝批准"}

    approved_at = _now_iso()
    approved_doc = copy.deepcopy(draft)
    approved_doc["status"] = "approved"
    approved_doc["approved_at"] = approved_at
    approved_bytes = (json.dumps(approved_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    approved_sha = hashlib.sha256(approved_bytes).hexdigest()
    _atomic_write_bytes_with_mode(approved_path, approved_bytes, mode=0o600)

    new_marker = copy.deepcopy(marker)
    new_marker["status"] = "approved"
    new_marker["approved_at"] = approved_at
    new_files = copy.deepcopy(files_meta)
    new_files["cli-inventory.json"] = {"sha256": inv_sha}
    new_files["cli-manifest.draft.json"] = {"sha256": draft_sha}
    new_files["cli-manifest.approved.json"] = {"sha256": approved_sha}
    new_marker["files"] = new_files
    marker_bytes = (json.dumps(new_marker, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes_with_mode(marker_path, marker_bytes, mode=0o600)

    verify = validate_manifest_bundle(manifest_dir, manifest_filename="cli-manifest.approved.json")
    if not verify.get("ok"):
        return {"ok": False, "status": "rejected(post_approve_verify_failed)", "verify": verify}

    return {
        "ok": True,
        "status": "approved",
        "snapshot_id": snap_m,
        "approved_at": approved_at,
        "approved_manifest_path": str(approved_path),
        "approved_manifest_sha256": approved_sha,
        "counts": {
            "brew_common": len(approved_doc.get("brew_common") or []),
            "npm_global": len(approved_doc.get("npm_global") or []),
            "uv_tools": len(approved_doc.get("uv_tools") or []),
            "standalone_clis": len(approved_doc.get("standalone_clis") or []),
        },
    }


def build_governance_snapshot(
    home_dir: Path,
    instances_root: Path,
    manifest_dir: Path,
    *,
    days: int = 1,
) -> Dict[str, Any]:
    """为 AGY Switch 原生 UI 生成轻量纯只读治理快照（爆额红绿灯 + 20K水位 + MCP漂移 + CLI清单状态）。"""
    import audit_engine

    acc_audit = audit_engine.audit_accounts_and_cli(home_dir, instances_root)
    burn = audit_engine.audit_session_burn(home_dir, instances_root, days=days)

    accounts_list: List[Dict[str, Any]] = []
    aligned_cnt = 0
    drift_cnt = 0
    empty_cnt = 0
    symlink_cnt = 0
    parse_err_cnt = 0

    pool_budget = int(getattr(audit_engine, "CUSTOMIZATION_POOL_LIMIT_TOKENS", 20000))
    max_pool_used = 0
    max_pool_pct = 0.0
    max_skills_cnt = 0
    max_mcp_tools = 0
    over_safe_accounts: List[str] = []

    for item in acc_audit.get("accounts") or []:
        if not isinstance(item, dict):
            continue
        acc_id = str(item.get("account_id") or "")
        mcp_info = item.get("mcp_config") if isinstance(item.get("mcp_config"), dict) else {}
        pool_info = item.get("budget_estimate") if isinstance(item.get("budget_estimate"), dict) else {}
        st = str(mcp_info.get("status") or "unknown")
        is_sym = bool(mcp_info.get("is_symlink"))
        missing_n = len(mcp_info.get("missing_vs_master") or [])
        extra_n = len(mcp_info.get("extra_vs_master") or [])
        diff_n = len(mcp_info.get("config_mismatches") or {})
        srv_cnt = int(mcp_info.get("server_count") or 0)

        p_used = int(pool_info.get("pool_used_tokens_est") or 0)
        p_pct = float(pool_info.get("pool_used_pct_est") or 0.0)
        if p_used >= max_pool_used:
            max_pool_used = p_used
            max_pool_pct = p_pct
            max_skills_cnt = int(pool_info.get("active_skills_count") or 0)
            max_mcp_tools = int(pool_info.get("mcp_total_tools") or 0)
        if pool_info.get("over_safe_headroom"):
            over_safe_accounts.append(acc_id)

        if st in ("empty_config", "blocked(empty_config)"):
            empty_cnt += 1
            badge = "empty_blocked"
        elif st in ("parse_error", "blocked(parse_error)"):
            parse_err_cnt += 1
            badge = "parse_error"
        elif is_sym:
            symlink_cnt += 1
            badge = "symlink_ctrl"
        elif missing_n == 0 and extra_n == 0 and diff_n == 0:
            aligned_cnt += 1
            badge = "aligned"
        else:
            drift_cnt += 1
            badge = "drift"

        accounts_list.append({
            "account_id": acc_id,
            "badge": badge,
            "mcp_status": st,
            "is_symlink": is_sym,
            "server_count": srv_cnt,
            "missing_count": missing_n,
            "extra_count": extra_n,
            "diff_count": diff_n,
            "pool_used_tokens_est": p_used,
        })

    # CLI 清单包只读状态（不重跑慢速全机 subprocess 扫描）
    marker, m_st = _read_json_strict(manifest_dir / "latest-snapshot.json")
    approved_v = validate_manifest_bundle(manifest_dir, manifest_filename="cli-manifest.approved.json")
    cli_manifest_state: Dict[str, Any] = {
        "manifest_dir": str(manifest_dir),
        "marker_status": str((marker or {}).get("status") or m_st),
        "snapshot_id": str((marker or {}).get("snapshot_id") or ""),
        "generated_at": str((marker or {}).get("generated_at") or ""),
        "approved_verified": bool(approved_v.get("ok")),
        "approved_check_status": str(approved_v.get("status") or ""),
        "brew_count": 0,
        "npm_count": 0,
        "uv_count": 0,
        "standalone_count": 0,
    }
    man_obj = approved_v.get("manifest") if approved_v.get("ok") else None
    if not isinstance(man_obj, dict):
        draft_obj, d_st = _read_json_strict(manifest_dir / "cli-manifest.draft.json")
        if d_st == "ok" and isinstance(draft_obj, dict):
            man_obj = draft_obj
    if isinstance(man_obj, dict):
        cli_manifest_state["brew_count"] = len(man_obj.get("brew_common") or [])
        cli_manifest_state["npm_count"] = len(man_obj.get("npm_global") or [])
        cli_manifest_state["uv_count"] = len(man_obj.get("uv_tools") or [])
        cli_manifest_state["standalone_count"] = len(man_obj.get("standalone_clis") or [])

    top_sessions: List[Dict[str, Any]] = []
    max_ctx = 0
    total_switches = 0
    total_img_mentions = 0
    for s in (burn.get("top_sessions") or []):
        if not isinstance(s, dict):
            continue
        pk = int(s.get("peak_context_tokens") or 0)
        if pk > max_ctx:
            max_ctx = pk
        sw = int(s.get("model_switches") or 0)
        im = int(s.get("image_path_mentions_in_large_ctx") or 0)
        total_switches += sw
        total_img_mentions += im
        if len(top_sessions) < 6:
            top_sessions.append({
                "account_id": str(s.get("account_id") or ""),
                "conversation_id": str(s.get("conv_id") or s.get("conversation_id") or "")[:12],
                "active_risk": str(s.get("active_risk") or "green"),
                "historical_peak_risk": str(s.get("historical_peak_risk") or "green"),
                "latest_context_tokens": int(s.get("last_context_tokens") or 0),
                "peak_context_tokens": pk,
                "model_switch_count": sw,
                "image_mentions": im,
            })

    import mcp_profiles as _mp

    # 三栏耗额归因启发式权重（缓存击穿 vs 上下文/插图膨胀 vs 静态 20K 池）
    active_red = int(burn.get("active_red_count") or 0)
    active_yellow = int(burn.get("active_yellow_count") or 0)
    w_cache = max(1, active_red * 12 + active_yellow * 5 + total_switches * 3)
    w_bloat = max(1, total_img_mentions * 2 + (max_ctx // 25000))
    w_static = max(1, max_pool_used // 1500)
    w_total = w_cache + w_bloat + w_static
    cache_pct = round(w_cache * 100.0 / w_total, 1)
    bloat_pct = round(w_bloat * 100.0 / w_total, 1)
    static_pct = round(max(0.0, 100.0 - cache_pct - bloat_pct), 1)

    # 20K 定制池 4 段拆解（Skills / MCP / Rules / Plugins 启发式拆分）
    skills_tok = max_skills_cnt * 45
    mcp_tok = max(0, max_mcp_tools * 16)
    plugins_dir = home_dir / ".gemini" / "config" / "plugins"
    plugins_cnt = sum(1 for p in plugins_dir.iterdir() if p.is_dir() and not p.name.startswith(".")) if plugins_dir.is_dir() else 0
    plugins_tok = plugins_cnt * 280
    rules_tok = max(0, max_pool_used - skills_tok - mcp_tok - plugins_tok)

    return {
        "ok": True,
        "generated_at": _now_iso(),
        "audit_days": days,
        "burn": {
            "overall_light": str(burn.get("overall_light") or "green"),
            "active_red_count": active_red,
            "active_yellow_count": active_yellow,
            "peak_red_count": int(burn.get("historical_peak_red_count") or 0),
            "max_context_tokens": max_ctx,
            "total_model_switches": total_switches,
            "total_image_mentions": total_img_mentions,
            "attribution": {
                "cache_thrash_pct": cache_pct,
                "context_image_bloat_pct": bloat_pct,
                "static_pool_pct": static_pct,
            },
            "top_sessions": top_sessions,
        },
        "pool": {
            "budget_tokens": pool_budget,
            "estimated_tokens": max_pool_used,
            "usage_pct": round(max_pool_pct, 1),
            "over_budget": max_pool_used > pool_budget,
            "over_safe_accounts_count": len(over_safe_accounts),
            "skills_count": max_skills_cnt,
            "mcp_servers_count": len(acc_audit.get("master_mcp_servers") or []),
            "mcp_tools_count": max_mcp_tools,
            "plugins_count": plugins_cnt,
            "breakdown": {
                "mcp_tokens": mcp_tok,
                "skills_tokens": skills_tok,
                "plugins_tokens": plugins_tok,
                "rules_tokens": rules_tok,
            },
        },
        "mcp_drift": {
            "total_accounts": len(accounts_list),
            "aligned_count": aligned_cnt,
            "drift_count": drift_cnt,
            "empty_blocked_count": empty_cnt,
            "symlink_ctrl_count": symlink_cnt,
            "parse_error_count": parse_err_cnt,
            "accounts": accounts_list,
        },
        "cli_manifest": cli_manifest_state,
        "mcp_profiles": _mp.preview_mcp_profiles(home_dir, instances_root, target="master"),
        "mcp_layers": _mp.classify_mcp_layers(home_dir, instances_root, target="master"),
        "ghost_caches": _mp.audit_mcp_ghost_caches(home_dir, instances_root),
    }


def run_step2_sandbox_rehearsal(real_home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """在纯临时沙盒目录中执行 Step 2 全套护栏与写入/幂等/并发/回滚演练（零生产写入）。"""
    # 若本机主模板含 context7，仅只读提取其条目（若含凭据则改用默认无凭据样本）
    sample_entry: Dict[str, Any] = {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]}
    if real_home_dir is not None:
        m_data, m_st = _read_json_strict(real_home_dir / ".gemini" / "config" / "mcp_config.json")
        if m_st == "ok" and isinstance(m_data, dict):
            c7 = (m_data.get("mcpServers") or {}).get("context7")
            if isinstance(c7, dict):
                has_c, _ = _entry_has_credentials(c7)
                if not has_c:
                    sample_entry = copy.deepcopy(c7)

    expected_sha = _canonical_entry_sha256(sample_entry)
    results: Dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="agy_step2_rehearsal_") as tmp:
        root = Path(tmp)
        home = root / "home"
        instances = home / ".antigravity_multi_instances"
        master_mcp = home / ".gemini" / "config" / "mcp_config.json"
        master_mcp.parent.mkdir(parents=True, exist_ok=True)
        master_mcp.write_text(
            json.dumps({
                "mcpServers": {
                    "context7": sample_entry,
                    "nested-secret": {
                        "command": "node",
                        "args": ["srv.js"],
                        "sandboxConfig": {"nested": {"apiToken": "ghp_fakeSecretTokenValue123456"}},
                    },
                }
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        def _make_acc(acc_id: str, mcp_obj: Dict[str, Any]) -> Path:
            cfg_dir = instances / acc_id / ".gemini" / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (cfg_dir / "mcp_config.json").write_text(
                json.dumps(mcp_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            (cfg_dir / "config.json").write_text(
                json.dumps({"plugins": {}, "sidecars": {"id-1": {"uuid": "keep-me"}}}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return cfg_dir

        # Case 1: 父目录 config/ 软链逃逸
        outside = root / "outside_config"
        outside.mkdir(parents=True, exist_ok=True)
        (outside / "mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (instances / "acc-parent-sym" / ".gemini").mkdir(parents=True, exist_ok=True)
        os.symlink(outside, instances / "acc-parent-sym" / ".gemini" / "config")
        r1 = apply_single_account_mcp_sandboxed(home, instances, "acc-parent-sym", "context7", expected_entry_sha256=expected_sha)
        results["parent_symlink_escape"] = {"passed": (not r1["ok"]) and r1["status"] == "blocked(parent_symlink_escape)", "status": r1["status"], "writes_performed": r1["writes_performed"]}

        # Case 2: 硬链共享目标
        c2 = _make_acc("acc-hardlink", {"mcpServers": {"codegraph": {"command": "cg"}}})
        os.link(c2 / "mcp_config.json", root / "hardlink_alias.json")
        r2 = apply_single_account_mcp_sandboxed(home, instances, "acc-hardlink", "context7", expected_entry_sha256=expected_sha)
        results["hardlink_shared_target"] = {"passed": (not r2["ok"]) and r2["status"] == "blocked(hardlink_shared_target)", "status": r2["status"], "writes_performed": r2["writes_performed"]}

        # Case 3: sandboxConfig 深层嵌套假 token
        _make_acc("acc-nested-cred", {"mcpServers": {"codegraph": {"command": "cg"}}})
        r3 = apply_single_account_mcp_sandboxed(home, instances, "acc-nested-cred", "nested-secret")
        r3_dump = json.dumps(r3, ensure_ascii=False)
        results["nested_credential_blocked"] = {
            "passed": (not r3["ok"]) and r3["status"] == "blocked(contains_credentials)" and ("ghp_fakeSecretTokenValue123456" not in r3_dump),
            "status": r3["status"],
            "credential_flags": r3.get("credential_flags", []),
            "secret_leaked": "ghp_fakeSecretTokenValue123456" in r3_dump,
        }

        # Case 4: 正常沙盒 add + 第二轮零写入 noop
        _make_acc("acc-normal", {"mcpServers": {"codegraph": {"command": "cg"}}})
        r4a = apply_single_account_mcp_sandboxed(home, instances, "acc-normal", "context7", expected_entry_sha256=expected_sha)
        r4b = apply_single_account_mcp_sandboxed(home, instances, "acc-normal", "context7", expected_entry_sha256=expected_sha)
        results["sandbox_add_and_noop"] = {
            "passed": bool(r4a["ok"] and r4a["status"] == "applied" and r4a["writes_performed"] == 1 and r4a["snapshot"]["mode"] == "0o600" and r4a["integrity_proof"]["config_json_unchanged"] and r4b["ok"] and r4b["status"] == "noop" and r4b["writes_performed"] == 0),
            "first_pass_status": r4a["status"],
            "first_pass_writes": r4a["writes_performed"],
            "snapshot_mode": (r4a.get("snapshot") or {}).get("mode", ""),
            "second_pass_status": r4b["status"],
            "second_pass_writes": r4b["writes_performed"],
        }

        # Case 5: 写入前并发改动 -> 拒绝且零覆写
        c5 = _make_acc("acc-race-before", {"mcpServers": {"codegraph": {"command": "cg"}}})
        external_content = '{"mcpServers": {"codegraph": {"command": "cg"}, "other": {"command": "ext"}}}\n'
        def _mutate_before(p: Path) -> None:
            p.write_text(external_content, encoding="utf-8")
        r5 = apply_single_account_mcp_sandboxed(home, instances, "acc-race-before", "context7", expected_entry_sha256=expected_sha, _test_hook_before_write=_mutate_before)
        results["concurrent_mod_before_write"] = {
            "passed": (not r5["ok"]) and r5["status"] == "blocked(concurrent_modification_before_write)" and r5["writes_performed"] == 0 and (c5 / "mcp_config.json").read_text(encoding="utf-8") == external_content,
            "status": r5["status"],
            "writes_performed": r5["writes_performed"],
            "external_write_preserved": (c5 / "mcp_config.json").read_text(encoding="utf-8") == external_content,
        }

        # Case 6: 写入后核验失败（无并发改动）-> 自动回滚恢复原 SHA-256
        c6 = _make_acc("acc-rollback-ok", {"mcpServers": {"codegraph": {"command": "cg"}}})
        orig_sha6 = _file_sha256(c6 / "mcp_config.json")
        r6 = apply_single_account_mcp_sandboxed(home, instances, "acc-rollback-ok", "context7", expected_entry_sha256=expected_sha, _test_hook_force_post_verify_fail=True)
        results["post_verify_fail_clean_rollback"] = {
            "passed": (not r6["ok"]) and r6["status"] == "rolled_back(post_verify_failed)" and bool((r6.get("rollback") or {}).get("restored_exact_before_sha256")) and _file_sha256(c6 / "mcp_config.json") == orig_sha6,
            "status": r6["status"],
            "restored_exact_before_sha256": _file_sha256(c6 / "mcp_config.json") == orig_sha6,
        }

        # Case 7: 写入后核验失败且文件被其它进程并发改动 -> 中止回滚不覆盖
        c7 = _make_acc("acc-rollback-conflict", {"mcpServers": {"codegraph": {"command": "cg"}}})
        concurrent_after = '{"mcpServers": {"codegraph": {"command": "cg"}, "concurrent_writer": {"command": "keep"}}}\n'
        def _mutate_after(p: Path) -> None:
            p.write_text(concurrent_after, encoding="utf-8")
        r7 = apply_single_account_mcp_sandboxed(home, instances, "acc-rollback-conflict", "context7", expected_entry_sha256=expected_sha, _test_hook_after_write_before_verify=_mutate_after, _test_hook_force_post_verify_fail=True)
        results["post_verify_fail_conflict_abort"] = {
            "passed": (not r7["ok"]) and r7["status"] == "rollback_aborted(concurrent_modification_after_write)" and (c7 / "mcp_config.json").read_text(encoding="utf-8") == concurrent_after,
            "status": r7["status"],
            "concurrent_writer_preserved": (c7 / "mcp_config.json").read_text(encoding="utf-8") == concurrent_after,
        }

        # Case 8: 默认沙盒模式拒绝生产路径
        prod_path = (real_home_dir or Path.home()) / ".antigravity_multi_instances"
        r8 = apply_single_account_mcp_sandboxed(home, prod_path, "3-rewihbhsuh", "context7", expected_entry_sha256=expected_sha, production_instances_root=prod_path)
        results["production_path_blocked_by_default"] = {
            "passed": (not r8["ok"]) and r8["status"] == "blocked(production_write_disabled_in_sandbox_mode)" and r8["writes_performed"] == 0,
            "status": r8["status"],
            "writes_performed": r8["writes_performed"],
        }

        # Case 9: 专用正式入口缺绑定/缺空闲证明一律拒写
        _make_acc("3-rewihbhsuh", {"mcpServers": {"codegraph": {"command": "cg"}}})
        r9a = apply_m5_pilot_account3_context7(
            home, instances, expected_entry_sha256="", expected_before_sha256="abc", is_instance_active_fn=lambda _: (False, ""), arch_override="arm64"
        )
        r9b = apply_m5_pilot_account3_context7(
            home, instances, expected_entry_sha256=expected_sha, expected_before_sha256=_file_sha256(instances / "3-rewihbhsuh" / ".gemini" / "config" / "mcp_config.json"), is_instance_active_fn=None, arch_override="arm64"
        )
        results["pilot_entry_strict_bindings"] = {
            "passed": (not r9a["ok"]) and r9a["status"] == "blocked(missing_required_approval_binding)" and (not r9b["ok"]) and r9b["status"] == "blocked(idle_state_unproven)" and r9a["writes_performed"] == 0 and r9b["writes_performed"] == 0,
            "missing_binding_status": r9a["status"],
            "missing_idle_proof_status": r9b["status"],
        }

        # Case 10: 写后核验抛异常 -> 干净回滚且恢复原文件权限 0o644
        c10 = _make_acc("acc-exc-mode", {"mcpServers": {"codegraph": {"command": "cg"}}})
        p10 = c10 / "mcp_config.json"
        os.chmod(p10, 0o644)
        orig_sha10 = _file_sha256(p10)
        r10 = apply_single_account_mcp_sandboxed(
            home, instances, "acc-exc-mode", "context7",
            expected_entry_sha256=expected_sha,
            _test_hook_post_verify_exception=True,
        )
        restored_mode10 = stat.S_IMODE(os.lstat(p10).st_mode)
        results["post_verify_exception_rollback_and_mode"] = {
            "passed": (not r10["ok"]) and r10["status"] == "rolled_back(post_verify_failed)" and _file_sha256(p10) == orig_sha10 and restored_mode10 == 0o644 and bool((r10.get("rollback") or {}).get("restored_exact_before_mode")),
            "status": r10["status"],
            "restored_mode": oct(restored_mode10),
            "restored_exact_before_sha256": _file_sha256(p10) == orig_sha10,
        }

    all_passed = all(bool(v.get("passed")) for v in results.values())
    return {
        "ok": all_passed,
        "sandbox_only": True,
        "production_writes_performed": 0,
        "managed_server": "context7",
        "desired_entry_sha256": expected_sha,
        "cases_total": len(results),
        "cases_passed": sum(1 for v in results.values() if v.get("passed")),
        "cases": results,
        "generated_at": _now_iso(),
    }


def validate_manifest_bundle(
    manifest_dir: Path,
    manifest_filename: str = "cli-manifest.approved.json",
) -> Dict[str, Any]:
    """二期导入端强门禁：严格拒收草案、混批（snapshot_id 不一致）与 SHA-256 不符。"""
    marker_path = manifest_dir / "latest-snapshot.json"
    inv_path = manifest_dir / "cli-inventory.json"
    man_path = manifest_dir / manifest_filename

    marker, m_st = _read_json_strict(marker_path)
    if m_st != "ok" or marker is None:
        return {"ok": False, "status": f"rejected(marker_{m_st})", "reason": f"完成标记不可用: {marker_path.name}"}

    inv, i_st = _read_json_strict(inv_path)
    if i_st != "ok" or inv is None:
        return {"ok": False, "status": f"rejected(inventory_{i_st})", "reason": f"盘点清单不可用: {inv_path.name}"}

    man, f_st = _read_json_strict(man_path)
    if f_st != "ok" or man is None:
        return {"ok": False, "status": f"rejected(manifest_{f_st})", "reason": f"安装清单不可用: {man_path.name}"}

    # 1. 严格拒收草案
    man_status = str(man.get("status") or "").strip()
    marker_status = str(marker.get("status") or "").strip()
    if man_status != "approved" or marker_status != "approved":
        return {
            "ok": False,
            "status": "rejected(draft_not_approved)",
            "reason": f"导入端拒绝非批准清单（manifest.status={man_status}, marker.status={marker_status}）",
        }

    # 2. 严格拒收混批（snapshot_id 必须三方完全一致）
    snap_marker = str(marker.get("snapshot_id") or "").strip()
    snap_inv = str(inv.get("snapshot_id") or "").strip()
    snap_man = str(man.get("snapshot_id") or "").strip()
    if not snap_marker or not (snap_marker == snap_inv == snap_man):
        return {
            "ok": False,
            "status": "rejected(mixed_batch_snapshot_mismatch)",
            "reason": f"三文件 snapshot_id 不一致（marker={snap_marker}, inventory={snap_inv}, manifest={snap_man}）",
        }

    # 3. 严格校验 SHA-256
    files_meta = marker.get("files") if isinstance(marker.get("files"), dict) else {}
    for fname, fpath in (("cli-inventory.json", inv_path), (manifest_filename, man_path)):
        expected_sha = str(((files_meta.get(fname) or {}).get("sha256")) or "").strip()
        actual_sha = _file_sha256(fpath)
        if not expected_sha or actual_sha != expected_sha:
            return {
                "ok": False,
                "status": "rejected(sha256_mismatch)",
                "reason": f"文件校验和不匹配: {fname}",
                "file": fname,
            }

    return {
        "ok": True,
        "status": "verified",
        "snapshot_id": snap_marker,
        "manifest": man,
        "inventory": inv,
    }


def plan_intel_cli_dry_run(
    manifest_dir: Path,
    cli_name: str,
    manifest_filename: str = "cli-manifest.approved.json",
    target_arch: str = "x86_64",
) -> Dict[str, Any]:
    """黑苹果单机单 CLI 只读 dry-run：不执行安装，不携带 M5 账号配置，仅生成原生安装与双入口验证计划。"""
    cli_key = (cli_name or "").strip()
    if not cli_key:
        return {"ok": False, "dry_run": True, "writes_performed": 0, "status": "rejected(empty_cli_name)"}
    if cli_key.lower() == "codex":
        return {
            "ok": False,
            "dry_run": True,
            "writes_performed": 0,
            "status": "rejected(static_only_cli_forbidden)",
            "reason": "codex 属于禁止探测/安装的静态项",
        }

    v = validate_manifest_bundle(manifest_dir, manifest_filename=manifest_filename)
    if not v["ok"]:
        return {
            "ok": False,
            "dry_run": True,
            "writes_performed": 0,
            "generated_at": _now_iso(),
            "cli_name": cli_key,
            "target_arch": target_arch,
            **v,
        }

    man = v["manifest"]
    brew_list = man.get("brew_common") if isinstance(man.get("brew_common"), list) else []
    matched = None
    for item in brew_list:
        if not isinstance(item, dict):
            continue
        if item.get("formula") == cli_key or item.get("binary") == cli_key:
            matched = item
            break

    if not matched:
        return {
            "ok": False,
            "dry_run": True,
            "writes_performed": 0,
            "generated_at": _now_iso(),
            "snapshot_id": v["snapshot_id"],
            "cli_name": cli_key,
            "target_arch": target_arch,
            "status": "rejected(cli_not_in_approved_brew_list)",
            "reason": f"已批准 Homebrew 清单中未找到: {cli_key}",
        }

    formula = str(matched.get("formula") or cli_key)
    binary = str(matched.get("binary") or cli_key)
    verified_ver = str(matched.get("verified_version") or "unknown")
    verify_cmd = str(matched.get("verify_cmd") or f"{binary} --version")
    brew_prefix = "/usr/local" if target_arch == "x86_64" else "/opt/homebrew"
    expected_bin = f"{brew_prefix}/bin/{binary}"

    return {
        "ok": True,
        "dry_run": True,
        "writes_performed": 0,
        "generated_at": _now_iso(),
        "snapshot_id": v["snapshot_id"],
        "status": "planned",
        "target_arch": target_arch,
        "carries_m5_account_config": False,
        "cli": {
            "formula": formula,
            "binary": binary,
            "source": "homebrew_native",
            "source_verified_version_on_m5": verified_ver,
            "expected_target_path": expected_bin,
        },
        "plan_steps": [
            f"1. 预检原生 Homebrew 架构: {brew_prefix}/bin/brew config | grep -E 'CPU|HOMEBREW_PREFIX'",
            f"2. 只读检查是否已安装: {brew_prefix}/bin/brew list --versions {formula} || true",
            f"3. 批准后原生安装（本轮不执行）: {brew_prefix}/bin/brew install {formula}",
            f"4. 核验真实二进制架构必须含 {target_arch}: file -L {expected_bin}",
            f"5. 交互 Shell 入口验证: {expected_bin} --version ({verify_cmd})",
            f"6. launchd 最小 PATH 入口验证: env -i PATH=/usr/local/bin:/usr/bin:/bin {expected_bin} --version",
        ],
        "rollback_plan": [
            f"若安装前不存在: {brew_prefix}/bin/brew uninstall {formula}",
            f"若安装前已有旧版: {brew_prefix}/bin/brew switch 或保留原 Cellar 版本并恢复软链",
        ],
    }


def evaluate_compact_inflection(
    *,
    context_tokens: int,
    recent_tool_deltas: Optional[List[int]] = None,
    active_images: int = 0,
    had_cache_miss: bool = False,
    cache_ttl_state: str = "warm",
) -> Dict[str, Any]:
    """黄金 /compact 拐点判定算法（纯本地数学计算，零网络）。

    避免 30K-40K 过早压缩打碎 0.1x 热缓存，也避免拖到 150K 才滞后告警。
    返回三态: hold / suggest / urgent + 定制化 /compact 提示词。
    """
    ctx = max(0, int(context_tokens))
    deltas = [max(0, int(x)) for x in (recent_tool_deltas or [])][-3:]
    avg_delta = (sum(deltas) / float(len(deltas))) if deltas else 0.0
    imgs = max(0, int(active_images))
    ttl_cold = str(cache_ttl_state or "").lower() == "cold"

    # 预期继续硬撑 5 轮的 WBU 成本 vs 立刻 /compact 的一次性成本
    first_turn_factor = 1.25 if (had_cache_miss or ttl_cold) else 0.10
    continue_5_turns_wbu = (
        ctx * (first_turn_factor + 4 * 0.10)
        + avg_delta * 10.0  # 滚雪球重放
        + imgs * 2000.0 * 0.10 * 5
    )
    compact_once_wbu = ctx * 0.10 + 5.0 * 1500.0  # 压缩摘要 ~1.5K output

    triggers: List[str] = []
    if had_cache_miss or ttl_cold:
        triggers.append("已触发缓存冷却/重建（趁冷压缩零额外打碎损失）")
    if avg_delta > 6000:
        triggers.append(f"近 3 轮平均工具输出增量 {avg_delta / 1000.0:.1f}K/轮（滚雪球加速）")
    if imgs > 2:
        triggers.append(f"上下文滞留 {imgs} 张截图反复重放")

    if ctx >= 115_000 or (ctx >= 75_000 and len(triggers) >= 2) or (ctx >= 60_000 and imgs >= 3):
        state = "urgent"
        headline = f"强烈建议立刻 /compact（上下文 {ctx // 1000}K）"
    elif ctx >= 75_000 and (len(triggers) >= 1 or continue_5_turns_wbu > compact_once_wbu * 1.35):
        state = "suggest"
        headline = f"黄金 /compact 拐点（上下文 {ctx // 1000}K · 省额盈亏比最优）"
    else:
        state = "hold"
        if ctx < 45_000:
            headline = f"保持热缓存（{ctx // 1000}K），暂不建议过早压缩"
        else:
            headline = f"上下文 {ctx // 1000}K 仍在安全区，继续推进"

    saved_wbu_est = max(0.0, round(continue_5_turns_wbu - compact_once_wbu, 1))

    focus_clauses: List[str] = [
        "保留当前正在修改的文件路径、关键结论、未完成待办与验收命令",
    ]
    if imgs > 0:
        focus_clauses.append("丢弃所有历史截图与图片上下文")
    if avg_delta > 4000:
        focus_clauses.append("丢弃冗长构建日志、命令行输出与已读完的大段源码原文")
    else:
        focus_clauses.append("压缩已结束的探索过程")

    compact_prompt = "/compact " + "；".join(focus_clauses) + "。"

    return {
        "ok": True,
        "state": state,
        "headline": headline,
        "context_tokens": ctx,
        "avg_recent_tool_delta": round(avg_delta, 1),
        "active_images": imgs,
        "triggers": triggers,
        "continue_5_turns_wbu": round(continue_5_turns_wbu, 1),
        "compact_once_wbu": round(compact_once_wbu, 1),
        "estimated_wbu_savings": saved_wbu_est,
        "compact_prompt": compact_prompt,
    }
