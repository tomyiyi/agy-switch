"""AGY Switch 一期只读体检引擎（纯 Python 标准库，兼容 Python 3.9+）。

能力边界（严格只读、零风控、零敏感值输出）：
1. 交叉盘点全部隔离账号 + 主目录 + agy CLI 的 MCP 脱敏字段差异 / Skills 软链 / 插件开关差异
   与 20K 定制池估算水位；对 ~/.codex/skills、~/.mirasim/skills 做静态只读目录盘点。
2. 三仪表会话爆额体检（按事件 created_at 与本地时区过滤今日轮次、step_index 去重、
   区分当前活跃风险 vs 历史峰值、缺失缓存字段标未知、切模型标疑似缓存未命中、图片标路径线索）。
3. 拆分导出全机盘点（cli-inventory.json）与脱敏安装草案（cli-manifest.draft.json），
   目录 0700 / 文件 0600，附同批次 snapshot_id 与 SHA-256 完成标记；严禁执行 codex 子进程。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

CUSTOMIZATION_POOL_LIMIT_TOKENS = 20000
CUSTOMIZATION_POOL_SAFE_HEADROOM_PCT = 25
CUSTOMIZATION_POOL_SAFE_TOKENS = int(
    CUSTOMIZATION_POOL_LIMIT_TOKENS * (100 - CUSTOMIZATION_POOL_SAFE_HEADROOM_PCT) / 100
)

DEFAULT_WARN_CONTEXT_TOKENS = 120000
DEFAULT_DANGER_CONTEXT_TOKENS = 150000

_MACH_O_MAGICS = (
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xca\xfe\xba\xbf",
)

_SENSITIVE_KEY_RE = re.compile(r"(token|secret|key|password|passwd|auth|cookie|credential)", re.I)

# 严禁启动子进程的外部 CLI：仅静态检查存在性，版本固定 unknown，不纳入待安装草案
_STATIC_ONLY_CLIS = ("codex",)

# 可安全做版本探测的独立 CLI（仅限位于可信目录内）
_TRACKED_STANDALONE_CLIS = (
    ("agy", ["--version"], "official-installer"),
    ("claude", ["--version"], "official-installer"),
    ("gflow", ["--version"], "uv-or-standalone"),
    ("cua-driver", ["--version"], "official-installer"),
)

# (Homebrew formula 名称, 命令名)
_TRACKED_BREW_CLIS = (
    ("gemini-cli", "gemini"),
    ("orca", "orca"),
    ("gh", "gh"),
    ("rtk", "rtk"),
    ("qmd", "qmd"),
    ("uv", "uv"),
    ("node", "node"),
    ("bun", "bun"),
    ("jq", "jq"),
    ("ripgrep", "rg"),
)

_MCP_COMPARE_FIELDS = ("command", "args", "url", "disabled", "type", "transport", "enabledTools")


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _read_json_dict_strict(path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """返回 (dict_or_none, status)。
    status 取值：'ok' | 'missing' | 'empty_config' | 'parse_error'。
    0 字节或纯空白文件返回 (None, 'empty_config')，绝不当 '{}' 处理。
    """
    if not path.is_file():
        return None, "missing"
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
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


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _atomic_write_json_private(path: Path, data: Dict[str, Any]) -> str:
    """以 0700 父目录 + 0600 文件权限原子落盘 JSON，并返回内容 SHA-256。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, path)
    return _sha256_bytes(payload)


def _inspect_path_link(path: Path) -> Dict[str, Any]:
    """检查路径是软链/文件/目录、实际落点、是否断链或循环链。"""
    info: Dict[str, Any] = {
        "exists": False,
        "kind": "missing",
        "is_symlink": path.is_symlink(),
        "link_target": "",
        "resolved": "",
        "broken_symlink": False,
        "loop_symlink": False,
    }
    if path.is_symlink():
        try:
            info["link_target"] = os.readlink(path)
        except OSError:
            info["link_target"] = ""
        try:
            resolved = path.resolve(strict=True)
            info["resolved"] = str(resolved)
            info["exists"] = True
            info["kind"] = "dir" if resolved.is_dir() else "file"
        except RuntimeError:
            info["loop_symlink"] = True
            info["broken_symlink"] = True
            info["kind"] = "loop_symlink"
        except OSError:
            info["broken_symlink"] = True
            info["kind"] = "broken_symlink"
        return info

    if path.exists():
        info["exists"] = True
        info["kind"] = "dir" if path.is_dir() else "file"
        try:
            info["resolved"] = str(path.resolve())
        except OSError:
            info["resolved"] = str(path)
    return info


def _list_skill_names(skills_dir: Path) -> List[str]:
    if not skills_dir.is_dir():
        return []
    names: List[str] = []
    try:
        for entry in sorted(os.scandir(skills_dir), key=lambda e: e.name):
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir(follow_symlinks=True) and (Path(entry.path) / "SKILL.md").is_file():
                    names.append(entry.name)
            except OSError:
                continue
    except OSError:
        return []
    return names


def _estimate_skills_menu_tokens(skill_dirs: List[Path]) -> Tuple[int, int]:
    """估算 Skills 渐进式披露菜单（name + description）占用的 token 数。"""
    seen: Set[str] = set()
    total_chars = 0
    for sroot in skill_dirs:
        if not sroot.is_dir():
            continue
        try:
            entries = sorted(os.scandir(sroot), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            sm = Path(entry.path) / "SKILL.md"
            try:
                if not sm.is_file():
                    continue
                real_key = str(sm.resolve())
                if real_key in seen:
                    continue
                seen.add(real_key)
                head = sm.read_text(encoding="utf-8", errors="ignore")[:2000]
                m = re.search(r"description:\s*(.+?)(?:\n[a-zA-Z_-]+:|\n---)", head, re.S)
                desc = m.group(1).strip() if m else ""
                total_chars += len(entry.name) + min(len(desc), 320) + 80
            except OSError:
                continue
    return len(seen), max(0, int(round(total_chars / 3.0)))


def _inspect_mcp_schema_dir(mcp_dir: Path) -> Dict[str, Any]:
    """估算 Antigravity MCP schema 目录的 Lazy vs Full 工具开销（按服务倒序）。"""
    servers: List[Dict[str, Any]] = []
    total_tools = 0
    total_lazy_bytes = 0
    total_full_bytes = 0
    cache_present = mcp_dir.is_dir()
    if cache_present:
        try:
            for entry in sorted(os.scandir(mcp_dir), key=lambda e: e.name):
                if not entry.is_dir():
                    continue
                srv_path = Path(entry.path)
                tool_files = [f for f in srv_path.glob("*.json") if f.is_file()]
                full_b = 0
                lazy_b = len(entry.name) + 10
                for tf in tool_files:
                    try:
                        full_b += tf.stat().st_size
                    except OSError:
                        pass
                    lazy_b += max(1, len(tf.stem)) + 2
                total_tools += len(tool_files)
                total_lazy_bytes += lazy_b
                total_full_bytes += full_b
                servers.append({
                    "server": entry.name,
                    "tool_count": len(tool_files),
                    "lazy_tokens_est": max(0, int(round(lazy_b / 4.0))),
                    "full_schema_tokens_est": max(0, int(round(full_b / 4.0))),
                })
        except OSError:
            pass
    servers.sort(key=lambda x: (-x["tool_count"], x["server"]))
    return {
        "cache_present": cache_present and len(servers) > 0,
        "server_count": len(servers),
        "total_tools": total_tools,
        "lazy_tokens_est": max(0, int(round(total_lazy_bytes / 4.0))),
        "full_schema_tokens_est": max(0, int(round(total_full_bytes / 4.0))),
        "top_heavy_servers": servers[:8],
    }


def _diff_mcp_server_configs_redacted(
    master_servers: Dict[str, Any],
    inst_servers: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """对同名 MCP 做脱敏字段比对：仅返回差异字段名与差异类型，绝不输出任何配置值或 env 值。"""
    mismatches: List[Dict[str, Any]] = []
    common = sorted(set(master_servers.keys()) & set(inst_servers.keys()))
    for srv in common:
        m_cfg = master_servers.get(srv)
        i_cfg = inst_servers.get(srv)
        if not isinstance(m_cfg, dict) or not isinstance(i_cfg, dict):
            if type(m_cfg) is not type(i_cfg):
                mismatches.append({"server": srv, "diff_fields": ["root_type"]})
            continue
        diff_fields: List[str] = []
        for field in _MCP_COMPARE_FIELDS:
            if m_cfg.get(field) != i_cfg.get(field):
                diff_fields.append(field)
        m_env = m_cfg.get("env") if isinstance(m_cfg.get("env"), dict) else {}
        i_env = i_cfg.get("env") if isinstance(i_cfg.get("env"), dict) else {}
        if sorted(m_env.keys()) != sorted(i_env.keys()):
            diff_fields.append("env_keys")
        elif any((m_env.get(k) != i_env.get(k)) for k in m_env):
            diff_fields.append("env_values_differ")
        if diff_fields:
            mismatches.append({"server": srv, "diff_fields": diff_fields})
    return mismatches


def _iter_instance_roots(home_dir: Path, instances_root: Path) -> List[Tuple[str, Path]]:
    roots: List[Tuple[str, Path]] = []
    if instances_root.is_dir():
        for d in sorted(instances_root.iterdir(), key=lambda p: p.name):
            if d.is_dir() and not d.name.startswith("."):
                roots.append((d.name, d))
    return roots


def _static_count_external_skills(skills_dir: Path) -> Dict[str, Any]:
    """纯静态只读盘点其他产品（Codex / Mirasim）的 skills 目录，不启动任何外部 CLI。"""
    link_info = _inspect_path_link(skills_dir)
    if not link_info["exists"] or link_info["kind"] != "dir":
        return {
            "path": str(skills_dir),
            "exists": False,
            "skill_dir_count": 0,
            "scope": "separate_product_static_only",
        }
    count = 0
    try:
        for entry in os.scandir(skills_dir):
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=True):
                count += 1
    except OSError:
        pass
    return {
        "path": str(skills_dir),
        "exists": True,
        "resolved": link_info["resolved"],
        "skill_dir_count": count,
        "scope": "separate_product_static_only",
        "warning": "exceeds_recommended_limit" if count > 100 else "",
    }


def audit_accounts_and_cli(
    home_dir: Path,
    instances_root: Path,
    workspace_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """一期核心 1：交叉只读体检全部隔离账号 + 主目录 + agy CLI + 外部 skills 目录。"""
    home_gemini = home_dir / ".gemini"
    master_mcp_path = home_gemini / "config" / "mcp_config.json"
    master_mcp_data, master_mcp_status = _read_json_dict_strict(master_mcp_path)
    master_mcp_err = master_mcp_status in ("parse_error", "empty_config")
    master_mcp_dict = (master_mcp_data or {}).get("mcpServers") if isinstance((master_mcp_data or {}).get("mcpServers"), dict) else {}
    master_mcp_servers = sorted(master_mcp_dict.keys())

    cfg_skills_dir = home_gemini / "config" / "skills"
    agy_skills_dir = home_gemini / "antigravity" / "skills"
    cfg_skills = set(_list_skill_names(cfg_skills_dir))
    agy_skills = set(_list_skill_names(agy_skills_dir))
    skills_roots_diff = {
        "config_skills_path": str(cfg_skills_dir),
        "antigravity_skills_path": str(agy_skills_dir),
        "same_resolved_target": (
            cfg_skills_dir.exists()
            and agy_skills_dir.exists()
            and str(cfg_skills_dir.resolve()) == str(agy_skills_dir.resolve())
        ),
        "config_skills_count": len(cfg_skills),
        "antigravity_skills_count": len(agy_skills),
        "only_in_config_skills": sorted(cfg_skills - agy_skills),
        "only_in_antigravity_skills": sorted(agy_skills - cfg_skills),
        "shared_count": len(cfg_skills & agy_skills),
    }

    plugins_root = home_gemini / "config" / "plugins"
    plugin_catalog: Dict[str, Dict[str, Any]] = {}
    if plugins_root.is_dir():
        for entry in sorted(plugins_root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            sk_cnt = len(list(entry.glob("skills/*/SKILL.md")))
            ru_bytes = sum(
                (md.stat().st_size for md in (entry / "rules").glob("*.md") if md.is_file())
            ) if (entry / "rules").is_dir() else 0
            plugin_catalog[entry.name] = {
                "skills_count": sk_cnt,
                "rules_tokens_est": max(0, int(round(ru_bytes / 3.0))),
            }

    accounts_report: List[Dict[str, Any]] = []
    skills_target_groups: Dict[str, List[str]] = defaultdict(list)
    mcp_drift_accounts: List[str] = []
    mcp_config_mismatch_accounts: List[str] = []
    empty_config_accounts: List[str] = []
    parse_error_accounts: List[str] = []
    broken_links: List[Dict[str, str]] = []
    pool_over_safe_accounts: List[str] = []

    for inst_name, inst_root in _iter_instance_roots(home_dir, instances_root):
        gdir = inst_root / ".gemini"
        mcp_path = gdir / "config" / "mcp_config.json"
        mcp_link = _inspect_path_link(mcp_path)
        mcp_data, mcp_status = _read_json_dict_strict(mcp_path)
        mcp_parse_err = mcp_status == "parse_error"
        mcp_is_empty = mcp_status == "empty_config"

        if mcp_is_empty:
            empty_config_accounts.append(inst_name)
            inst_mcp_dict = {}
            inst_mcps = []
            missing_mcps = []
            extra_mcps = []
            config_mismatches = []
            mcp_effective_status = "blocked(empty_config)"
        elif mcp_parse_err:
            inst_mcp_dict = {}
            inst_mcps = []
            missing_mcps = []
            extra_mcps = []
            config_mismatches = []
            mcp_effective_status = "blocked(parse_error)"
        else:
            inst_mcp_dict = (mcp_data or {}).get("mcpServers") if isinstance((mcp_data or {}).get("mcpServers"), dict) else {}
            inst_mcps = sorted(inst_mcp_dict.keys())
            missing_mcps = sorted(set(master_mcp_servers) - set(inst_mcps))
            extra_mcps = sorted(set(inst_mcps) - set(master_mcp_servers))
            config_mismatches = _diff_mcp_server_configs_redacted(master_mcp_dict, inst_mcp_dict)
            mcp_effective_status = "ok" if not (missing_mcps or extra_mcps or config_mismatches) else "drift"

        if mcp_effective_status == "drift" or mcp_parse_err:
            mcp_drift_accounts.append(inst_name)
        if config_mismatches:
            mcp_config_mismatch_accounts.append(inst_name)

        skills_link = _inspect_path_link(gdir / "config" / "skills")
        plugins_link = _inspect_path_link(gdir / "config" / "plugins")
        rules_link = _inspect_path_link(gdir / "config" / "rules")
        for label, lk in (
            ("mcp_config.json", mcp_link),
            ("config/skills", skills_link),
            ("config/plugins", plugins_link),
            ("config/rules", rules_link),
        ):
            if lk["broken_symlink"] or lk["loop_symlink"]:
                broken_links.append({"account": inst_name, "item": label, "target": lk["link_target"]})

        resolved_sk = skills_link["resolved"] or skills_link["kind"]
        skills_target_groups[resolved_sk].append(inst_name)

        cfg_data, cfg_status = _read_json_dict_strict(gdir / "config" / "config.json")
        cfg_parse_err = cfg_status in ("parse_error", "empty_config")
        if mcp_parse_err or cfg_parse_err:
            parse_error_accounts.append(inst_name)
        plugins_cfg = (cfg_data or {}).get("plugins") if isinstance((cfg_data or {}).get("plugins"), dict) else {}
        enabled_plugins = sorted(
            k for k, v in plugins_cfg.items() if isinstance(v, dict) and v.get("enabled")
        )
        sidecars_obj = (cfg_data or {}).get("sidecars")
        sidecars_count = len(sidecars_obj) if isinstance(sidecars_obj, (dict, list)) else 0

        skill_scan_dirs: List[Path] = [gdir / "config" / "skills", gdir / "antigravity" / "builtin" / "skills"]
        if workspace_dir and (workspace_dir / ".agents" / "skills").is_dir():
            skill_scan_dirs.append(workspace_dir / ".agents" / "skills")
        plugin_skills_total = 0
        for pname in enabled_plugins:
            p_sk = gdir / "config" / "plugins" / pname / "skills"
            if p_sk.is_dir():
                skill_scan_dirs.append(p_sk)
                plugin_skills_total += plugin_catalog.get(pname, {}).get("skills_count", 0)
        active_skills_count, skills_menu_tokens_est = _estimate_skills_menu_tokens(skill_scan_dirs)
        mcp_schema_info = _inspect_mcp_schema_dir(gdir / "antigravity" / "mcp")

        pool_used_est = skills_menu_tokens_est + mcp_schema_info["lazy_tokens_est"]
        pool_pct_est = round(pool_used_est / CUSTOMIZATION_POOL_LIMIT_TOKENS * 100.0, 1)
        if pool_used_est > CUSTOMIZATION_POOL_SAFE_TOKENS:
            pool_over_safe_accounts.append(inst_name)

        rules_bytes = 0
        for rp in (gdir / "GEMINI.md", (workspace_dir / "AGENTS.md") if workspace_dir else None):
            if rp and rp.is_file():
                try:
                    rules_bytes += rp.stat().st_size
                except OSError:
                    pass
        for pname in enabled_plugins:
            rules_bytes += plugin_catalog.get(pname, {}).get("rules_tokens_est", 0) * 3
        rules_tokens_est = max(0, int(round(rules_bytes / 3.0)))

        accounts_report.append({
            "account_id": inst_name,
            "parse_errors": {
                "mcp_config": mcp_parse_err,
                "mcp_config_empty": mcp_is_empty,
                "config_json": cfg_parse_err,
            },
            "mcp_config": {
                "status": mcp_effective_status,
                "is_symlink": mcp_link["is_symlink"],
                "resolved": mcp_link["resolved"],
                "server_count": len(inst_mcps),
                "servers": inst_mcps,
                "missing_vs_master": missing_mcps,
                "extra_vs_master": extra_mcps,
                "config_mismatches": config_mismatches,
            },
            "skills_link": {
                "is_symlink": skills_link["is_symlink"],
                "resolved": skills_link["resolved"],
                "broken": skills_link["broken_symlink"],
            },
            "plugins": {
                "enabled_count": len(enabled_plugins),
                "enabled": enabled_plugins,
                "plugin_skills_count": plugin_skills_total,
                "sidecars_present_count": sidecars_count,
            },
            "budget_estimate": {
                "estimated": True,
                "mcp_cache_present": mcp_schema_info["cache_present"],
                "coverage_note": "skills_menu + lazy_mcp_names (workflows/custom_subagents not fully observable statically)",
                "customization_pool_limit": CUSTOMIZATION_POOL_LIMIT_TOKENS,
                "safe_target_tokens": CUSTOMIZATION_POOL_SAFE_TOKENS,
                "active_skills_count": active_skills_count,
                "skills_menu_tokens_est": skills_menu_tokens_est,
                "mcp_lazy_tokens_est": mcp_schema_info["lazy_tokens_est"],
                "mcp_total_tools": mcp_schema_info["total_tools"],
                "pool_used_tokens_est": pool_used_est,
                "pool_used_pct_est": pool_pct_est,
                "over_safe_headroom": pool_used_est > CUSTOMIZATION_POOL_SAFE_TOKENS,
                "rules_tokens_est": rules_tokens_est,
                "top_heavy_mcp_servers": mcp_schema_info["top_heavy_servers"][:5],
            },
        })

    agy_env_file = home_dir / ".agy-switch" / "agy_cli_env.sh"
    agy_bin_local = home_dir / ".local" / "bin" / "agy"
    agy_bin_gemini = home_gemini / "bin" / "agy"
    agy_settings, agy_settings_status = _read_json_dict_strict(home_gemini / "settings.json")
    agy_settings_err = agy_settings_status in ("parse_error", "empty_config")
    agy_cli_info = {
        "local_bin_exists": agy_bin_local.exists(),
        "gemini_bin_exists": agy_bin_gemini.exists(),
        "env_scope_file_exists": agy_env_file.is_file(),
        "home_settings_parse_error": agy_settings_err,
        "home_settings_mcp_servers": sorted(((agy_settings or {}).get("mcpServers") or {}).keys()),
        "master_mcp_servers": master_mcp_servers,
    }

    external_products = {
        "codex_skills": _static_count_external_skills(home_dir / ".codex" / "skills"),
        "mirasim_skills": _static_count_external_skills(home_dir / ".mirasim" / "skills"),
    }

    return {
        "ok": True,
        "generated_at": _now_iso(),
        "read_only": True,
        "master_mcp_path": str(master_mcp_path),
        "master_mcp_parse_error": master_mcp_err,
        "master_mcp_servers": master_mcp_servers,
        "account_count": len(accounts_report),
        "drift_summary": {
            "mcp_drift_count": len(mcp_drift_accounts),
            "mcp_drift_accounts": mcp_drift_accounts,
            "mcp_config_mismatch_count": len(mcp_config_mismatch_accounts),
            "mcp_config_mismatch_accounts": mcp_config_mismatch_accounts,
            "empty_config_count": len(empty_config_accounts),
            "empty_config_accounts": empty_config_accounts,
            "parse_error_count": len(parse_error_accounts),
            "parse_error_accounts": parse_error_accounts,
            "skills_target_group_count": len(skills_target_groups),
            "skills_target_groups": dict(skills_target_groups),
            "broken_links_count": len(broken_links),
            "broken_links": broken_links,
            "pool_over_safe_count": len(pool_over_safe_accounts),
            "pool_over_safe_accounts": pool_over_safe_accounts,
        },
        "skills_roots_diff": skills_roots_diff,
        "agy_cli": agy_cli_info,
        "external_products": external_products,
        "accounts": accounts_report,
    }


def _parse_event_timestamp(raw: Any) -> Optional[float]:
    """解析事件 created_at（ISO-8601 UTC/带时区字符串或数字时间戳）为 epoch 秒。"""
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        return dt.timestamp()
    except Exception:
        return None


def audit_session_burn(
    home_dir: Path,
    instances_root: Path,
    days: int = 1,
    warn_tokens: int = DEFAULT_WARN_CONTEXT_TOKENS,
    danger_tokens: int = DEFAULT_DANGER_CONTEXT_TOKENS,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """一期核心 2：三仪表会话爆额红绿灯（按事件时间精确过滤、去重、活跃风险与历史峰值分列）。"""
    days = max(1, min(int(days), 30))
    now_val = float(now_ts) if now_ts is not None else time.time()
    local_tz = datetime.datetime.now().astimezone().tzinfo
    now_dt = datetime.datetime.fromtimestamp(now_val, tz=local_tz)
    if days == 1:
        midnight_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        cutoff_ts = midnight_dt.timestamp()
    else:
        cutoff_ts = now_val - days * 86400

    roots: List[Tuple[str, Path]] = []
    for inst_name, inst_root in _iter_instance_roots(home_dir, instances_root):
        roots.append((inst_name, inst_root / ".gemini" / "antigravity" / "brain"))
    roots.append(("main", home_dir / ".gemini" / "antigravity" / "brain"))

    sessions: List[Dict[str, Any]] = []
    totals = {
        "calls": 0,
        "uncached_input_tokens": 0,
        "cache_read_tokens": 0,
        "cache_field_missing_calls": 0,
        "output_tokens": 0,
        "suspected_cache_miss_events": 0,
        "suspected_cache_miss_tokens": 0,
        "image_path_mentions_in_large_ctx": 0,
        "malformed_lines_skipped": 0,
        "unknown_timestamp_events": 0,
    }

    for inst_name, brain_dir in roots:
        if not brain_dir.is_dir():
            continue
        try:
            conv_entries = list(os.scandir(brain_dir))
        except OSError:
            continue
        for entry in conv_entries:
            if not entry.is_dir():
                continue
            tpath = Path(entry.path) / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                st = tpath.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff_ts:
                continue

            calls = 0
            uncached_in = 0
            cache_read = 0
            cache_missing_calls = 0
            out_tok = 0
            peak_ctx = 0
            last_ctx = 0
            prev_model = ""
            models_used: List[str] = []
            model_switches = 0
            suspected_miss_events = 0
            suspected_miss_tokens = 0
            img_mentions_total = 0
            img_mentions_large = 0
            malformed_lines = 0
            unknown_ts_events = 0
            seen_event_ids: Set[Any] = set()

            try:
                with open(tpath, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        line_stripped = line.strip()
                        if not line_stripped:
                            continue
                        try:
                            obj = json.loads(line_stripped)
                        except Exception:
                            malformed_lines += 1
                            continue
                        if not isinstance(obj, dict):
                            malformed_lines += 1
                            continue

                        ev_ts = _parse_event_timestamp(obj.get("created_at"))
                        if ev_ts is None:
                            if obj.get("type") == "PLANNER_RESPONSE":
                                unknown_ts_events += 1
                            continue
                        if ev_ts < cutoff_ts:
                            continue

                        ev_id = obj.get("step_index")
                        if ev_id is not None:
                            dedup_key = (obj.get("type"), ev_id)
                            if dedup_key in seen_event_ids:
                                continue
                            seen_event_ids.add(dedup_key)

                        if ".png" in line_stripped or ".jpg" in line_stripped or ".webp" in line_stripped or "image/" in line_stripped:
                            img_mentions_total += 1
                            if last_ctx >= danger_tokens:
                                img_mentions_large += 1

                        if obj.get("type") != "PLANNER_RESPONSE":
                            continue

                        calls += 1
                        inp = int(obj.get("input_tokens") or 0)
                        has_cache_field = "cache_read_tokens" in obj and obj.get("cache_read_tokens") is not None
                        cr = int(obj.get("cache_read_tokens") or 0) if has_cache_field else 0
                        if not has_cache_field:
                            cache_missing_calls += 1
                        out = int(obj.get("output_tokens") or 0)
                        ctx = inp + cr
                        uncached_in += inp
                        cache_read += cr
                        out_tok += out
                        last_ctx = ctx
                        if ctx > peak_ctx:
                            peak_ctx = ctx

                        model = str(obj.get("model") or "unknown")
                        if model not in models_used:
                            models_used.append(model)
                        if prev_model and model != prev_model:
                            model_switches += 1
                            if has_cache_field and cr == 0 and inp >= 50000:
                                suspected_miss_events += 1
                                suspected_miss_tokens += inp
                        prev_model = model
            except OSError:
                continue

            totals["malformed_lines_skipped"] += malformed_lines
            totals["unknown_timestamp_events"] += unknown_ts_events
            if calls == 0:
                continue

            known_cache_calls = calls - cache_missing_calls
            total_in = uncached_in + cache_read
            cache_hit_pct: Optional[float] = (
                round((cache_read / total_in * 100.0), 1)
                if (known_cache_calls > 0 and total_in > 0)
                else None
            )

            # 区分「当前活跃风险（最后一轮）」与「今日历史峰值风险」
            active_risk = "green"
            if last_ctx >= danger_tokens:
                active_risk = "red"
            elif last_ctx >= warn_tokens:
                active_risk = "yellow"

            historical_peak_risk = "green"
            if peak_ctx >= danger_tokens:
                historical_peak_risk = "red"
            elif peak_ctx >= warn_tokens:
                historical_peak_risk = "yellow"

            reasons: List[str] = []
            if active_risk == "red":
                reasons.append(f"最近一轮上下文 {last_ctx // 1000}K >= {danger_tokens // 1000}K 红线")
            elif active_risk == "yellow":
                reasons.append(f"最近一轮上下文 {last_ctx // 1000}K >= {warn_tokens // 1000}K 黄线")
            elif historical_peak_risk != "green":
                reasons.append(f"历史峰值曾达 {peak_ctx // 1000}K，最近一轮已回落至 {last_ctx // 1000}K")
            if suspected_miss_events > 0:
                reasons.append(f"同会话切模型疑似缓存未命中 {suspected_miss_events} 次（涉及输入 {suspected_miss_tokens // 1000}K）")
            if img_mentions_large > 0:
                reasons.append(f">{danger_tokens // 1000}K 上下文内检测到 {img_mentions_large} 条图片路径线索")

            action_hint = "正常继续"
            if active_risk == "red":
                action_hint = "优先处理：换阶段/换模型请带短交接卡开新会话，同阶段可 /compact"
            elif active_risk == "yellow":
                action_hint = "建议在当前阶段做一次 /compact，读图改走短会话"

            totals["calls"] += calls
            totals["uncached_input_tokens"] += uncached_in
            totals["cache_read_tokens"] += cache_read
            totals["cache_field_missing_calls"] += cache_missing_calls
            totals["output_tokens"] += out_tok
            totals["suspected_cache_miss_events"] += suspected_miss_events
            totals["suspected_cache_miss_tokens"] += suspected_miss_tokens
            totals["image_path_mentions_in_large_ctx"] += img_mentions_large

            sessions.append({
                "account_id": inst_name,
                "conv_id": entry.name[:8],
                "updated_at": datetime.datetime.fromtimestamp(st.st_mtime, tz=local_tz).strftime("%Y-%m-%d %H:%M"),
                "calls": calls,
                "uncached_input_tokens": uncached_in,
                "cache_read_tokens": cache_read,
                "cache_field_missing_calls": cache_missing_calls,
                "output_tokens": out_tok,
                "cache_hit_pct": cache_hit_pct,
                "last_context_tokens": last_ctx,
                "peak_context_tokens": peak_ctx,
                "active_risk": active_risk,
                "historical_peak_risk": historical_peak_risk,
                "model_switches": model_switches,
                "suspected_cache_miss_events": suspected_miss_events,
                "suspected_cache_miss_tokens": suspected_miss_tokens,
                "image_path_mentions_total": img_mentions_total,
                "image_path_mentions_in_large_ctx": img_mentions_large,
                "reasons": reasons,
                "action_hint": action_hint,
            })

    risk_rank = {"red": 2, "yellow": 1, "green": 0}
    sessions.sort(
        key=lambda x: (
            -risk_rank.get(x["active_risk"], 0),
            -x["uncached_input_tokens"],
            -x["last_context_tokens"],
        )
    )
    grand_in = totals["uncached_input_tokens"] + totals["cache_read_tokens"]
    known_total_calls = totals["calls"] - totals["cache_field_missing_calls"]
    overall_hit: Optional[float] = (
        round((totals["cache_read_tokens"] / grand_in * 100.0), 1)
        if (known_total_calls > 0 and grand_in > 0)
        else None
    )
    active_red = sum(1 for s in sessions if s["active_risk"] == "red")
    active_yellow = sum(1 for s in sessions if s["active_risk"] == "yellow")
    hist_red = sum(1 for s in sessions if s["historical_peak_risk"] == "red")
    overall_light = "red" if active_red > 0 else ("yellow" if active_yellow > 0 else "green")

    return {
        "ok": True,
        "generated_at": _now_iso(),
        "policy": {
            "kind": "local_heuristic",
            "days": days,
            "warn_tokens": warn_tokens,
            "danger_tokens": danger_tokens,
            "event_time_filtered": True,
        },
        "overall_light": overall_light,
        "session_count": len(sessions),
        "active_red_count": active_red,
        "active_yellow_count": active_yellow,
        "historical_peak_red_count": hist_red,
        "totals": {
            **totals,
            "overall_cache_hit_pct": overall_hit,
        },
        "top_sessions": sessions[:15],
    }


def _is_trusted_tool_path(bin_path: str, home_dir: Path) -> bool:
    """严格按 resolve() 后的真实目标路径判定是否落在可信目录内；可信目录内指向外部的软链一律拒绝。"""
    try:
        real_p = Path(bin_path).resolve(strict=True)
    except OSError:
        return False
    trusted_roots = [
        Path("/opt/homebrew"),
        Path("/usr/local"),
        Path("/usr/bin"),
        home_dir / ".local",
        home_dir / ".gemini",
    ]
    for pref in trusted_roots:
        try:
            pref_real = pref.resolve()
        except OSError:
            pref_real = pref
        if str(real_p).startswith(str(pref_real) + os.sep) or real_p == pref_real:
            return True
    return False


def _run_short_cmd(cmd: List[str], timeout: int = 6) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or r.stderr or "").strip()
    except Exception:
        return ""


def _classify_local_bin_entry(path: Path) -> str:
    if path.is_symlink():
        return "symlink"
    if path.is_dir():
        return "dir"
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError:
        return "unreadable"
    if any(head.startswith(m) for m in _MACH_O_MAGICS):
        return "mach_o_binary"
    if head.startswith(b"#!"):
        return "text_script"
    if b"\x00" in head:
        return "binary"
    return "text_or_data"


def _scan_text_script_has_secret(path: Path) -> bool:
    try:
        txt = path.read_text(encoding="utf-8", errors="ignore")[:8192]
        for line in txt.splitlines():
            if "=" in line and _SENSITIVE_KEY_RE.search(line.split("=", 1)[0]):
                rhs = line.split("=", 1)[1].strip().strip("'\"")
                if rhs and not rhs.startswith("$") and len(rhs) >= 12:
                    return True
    except OSError:
        return True
    return False


def build_cli_inventory_and_manifest(
    home_dir: Path,
    workspace_dir: Optional[Path] = None,
    include_package_managers: bool = True,
    snapshot_id: Optional[str] = None,
) -> Dict[str, Any]:
    """一期核心 3：拆分全机盘点（cli-inventory）与批准安装草案（cli-manifest.draft）。

    严格约束：绝不执行 _STATIC_ONLY_CLIS（含 codex）的子进程。
    """
    arch = platform.machine() or "unknown"
    brew_prefix = "/opt/homebrew" if arch == "arm64" else "/usr/local"
    snap_id = snapshot_id or f"snap-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(4)}"

    static_only_items: List[Dict[str, Any]] = []
    for name in _STATIC_ONLY_CLIS:
        which_path = shutil.which(name)
        static_only_items.append({
            "name": name,
            "present_in_path": bool(which_path),
            "path": which_path or "",
            "version": "unknown",
            "probed": False,
            "excluded_from_manifest_draft": True,
            "reason": "static_existence_only_no_subprocess",
        })

    standalone_items: List[Dict[str, Any]] = []
    for name, ver_args, source in _TRACKED_STANDALONE_CLIS:
        which_path = shutil.which(name)
        if not which_path:
            continue
        trusted = _is_trusted_tool_path(which_path, home_dir)
        ver_line = "unknown"
        if trusted:
            ver_raw = _run_short_cmd([which_path] + ver_args, timeout=4)
            ver_line = ver_raw.splitlines()[0][:80] if ver_raw else "unknown"
        standalone_items.append({
            "name": name,
            "path": which_path,
            "trusted_path": trusted,
            "version": ver_line,
            "source": source,
            "arch": arch,
            "verify_cmd": f"{name} {' '.join(ver_args)}",
        })

    brew_items: List[Dict[str, Any]] = []
    npm_global: List[Dict[str, str]] = []
    uv_tools: List[Dict[str, str]] = []

    if include_package_managers:
        for formula, binary in _TRACKED_BREW_CLIS:
            which_path = shutil.which(binary)
            if not which_path:
                continue
            trusted = _is_trusted_tool_path(which_path, home_dir)
            ver_line = "unknown"
            if trusted:
                ver_raw = _run_short_cmd([which_path, "--version"], timeout=4)
                ver_line = ver_raw.splitlines()[0][:80] if ver_raw else "unknown"
            brew_items.append({
                "formula": formula,
                "binary": binary,
                "path": which_path,
                "trusted_path": trusted,
                "version": ver_line,
                "source_hint": "path_discovered_brew_candidate",
                "arch": arch,
                "verify_cmd": f"{binary} --version",
            })

        npm_bin = shutil.which("npm")
        if npm_bin and _is_trusted_tool_path(npm_bin, home_dir):
            raw = _run_short_cmd([npm_bin, "list", "-g", "--depth=0", "--json"], timeout=8)
            try:
                parsed = json.loads(raw)
                deps = parsed.get("dependencies") or {}
                for pkg, meta in sorted(deps.items()):
                    if pkg == "npm":
                        continue
                    ver = str(meta.get("version") or "") if isinstance(meta, dict) else ""
                    npm_global.append({"package": pkg, "version": ver})
            except Exception:
                pass

        uv_bin = shutil.which("uv")
        if uv_bin and _is_trusted_tool_path(uv_bin, home_dir):
            raw = _run_short_cmd([uv_bin, "tool", "list"], timeout=8)
            for line in raw.splitlines():
                if not line or line.startswith("-") or line.startswith(" "):
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    uv_tools.append({"package": parts[0], "version": parts[1].lstrip("v")})

    local_bin_dir = home_dir / ".local" / "bin"
    local_bin_summary: Dict[str, int] = defaultdict(int)
    local_bin_entries: List[Dict[str, Any]] = []
    if local_bin_dir.is_dir():
        for entry in sorted(local_bin_dir.iterdir(), key=lambda p: p.name):
            if entry.name.startswith("."):
                continue
            kind = _classify_local_bin_entry(entry)
            local_bin_summary[kind] += 1
            item: Dict[str, Any] = {"name": entry.name, "kind": kind}
            if kind == "symlink":
                try:
                    item["target"] = os.readlink(entry)
                except OSError:
                    item["target"] = ""
            elif kind == "text_script":
                item["suspected_hardcoded_secret"] = _scan_text_script_has_secret(entry)
            local_bin_entries.append(item)

    agy_bin_scripts: List[Dict[str, Any]] = []
    if workspace_dir and (workspace_dir / "bin").is_dir():
        for entry in sorted((workspace_dir / "bin").iterdir(), key=lambda p: p.name):
            if entry.is_file() and not entry.name.startswith("."):
                kind = _classify_local_bin_entry(entry)
                agy_bin_scripts.append({
                    "name": entry.name,
                    "kind": kind,
                    "suspected_hardcoded_secret": _scan_text_script_has_secret(entry) if kind == "text_script" else False,
                })

    inventory = {
        "schema_version": 2,
        "snapshot_id": snap_id,
        "generated_at": _now_iso(),
        "host_arch": arch,
        "brew_prefix": brew_prefix,
        "static_only_clis": static_only_items,
        "standalone_clis": standalone_items,
        "brew_clis": brew_items,
        "npm_global": npm_global,
        "uv_tools": uv_tools,
        "local_bin_dir": str(local_bin_dir),
        "local_bin_counts": dict(local_bin_summary),
        "local_bin_entries": local_bin_entries,
        "agy_switch_bin_scripts": agy_bin_scripts,
    }

    manifest_draft = {
        "schema_version": 2,
        "snapshot_id": snap_id,
        "status": "draft_pending_approval",
        "generated_at": _now_iso(),
        "source_host_arch": arch,
        "target_policy": {
            "intel_mac_strategy": "install_verified_native_version_or_mark_unsupported",
            "forbid_cross_arch_binary_copy": True,
            "verify_from_launchd_and_shell": True,
            "consumer_must_reject_draft": True,
        },
        "brew_common": [
            {
                "formula": x["formula"],
                "binary": x["binary"],
                "verified_version": x["version"],
                "verify_cmd": x["verify_cmd"],
            }
            for x in brew_items
        ],
        "npm_global": npm_global,
        "uv_tools": uv_tools,
        "standalone_clis": [
            {
                "name": x["name"],
                "verified_version": x["version"],
                "source": x["source"],
                "verify_cmd": x["verify_cmd"],
            }
            for x in standalone_items
        ],
        "text_scripts_whitelist": [
            {"name": s["name"], "source": "agy-switch/bin"}
            for s in agy_bin_scripts
            if s["kind"] == "text_script" and not s["suspected_hardcoded_secret"]
        ],
        "local_bin_excluded_by_default_count": len(local_bin_entries),
    }

    return {
        "ok": True,
        "snapshot_id": snap_id,
        "inventory": inventory,
        "manifest_draft": manifest_draft,
    }


def export_cli_manifests(
    home_dir: Path,
    output_dir: Path,
    workspace_dir: Optional[Path] = None,
    include_package_managers: bool = True,
) -> Dict[str, Any]:
    """原子导出 cli-inventory.json、cli-manifest.draft.json 与同批次完成标记 latest-snapshot.json（0700/0600）。"""
    res = build_cli_inventory_and_manifest(
        home_dir=home_dir,
        workspace_dir=workspace_dir,
        include_package_managers=include_package_managers,
    )
    snap_id = res["snapshot_id"]
    inv_path = output_dir / "cli-inventory.json"
    man_path = output_dir / "cli-manifest.draft.json"
    marker_path = output_dir / "latest-snapshot.json"

    inv_sha = _atomic_write_json_private(inv_path, res["inventory"])
    man_sha = _atomic_write_json_private(man_path, res["manifest_draft"])
    marker = {
        "schema_version": 2,
        "snapshot_id": snap_id,
        "status": "draft_pending_approval",
        "generated_at": _now_iso(),
        "files": {
            "cli-inventory.json": {"sha256": inv_sha},
            "cli-manifest.draft.json": {"sha256": man_sha},
        },
    }
    _atomic_write_json_private(marker_path, marker)

    return {
        "ok": True,
        "snapshot_id": snap_id,
        "inventory_path": str(inv_path),
        "manifest_draft_path": str(man_path),
        "marker_path": str(marker_path),
        "counts": {
            "brew_common": len(res["manifest_draft"]["brew_common"]),
            "npm_global": len(res["manifest_draft"]["npm_global"]),
            "uv_tools": len(res["manifest_draft"]["uv_tools"]),
            "standalone_clis": len(res["manifest_draft"]["standalone_clis"]),
            "text_scripts_whitelist": len(res["manifest_draft"]["text_scripts_whitelist"]),
            "local_bin_inventory_total": res["manifest_draft"]["local_bin_excluded_by_default_count"],
        },
    }


def run_phase1_audit(
    home_dir: Path,
    instances_root: Path,
    workspace_dir: Optional[Path] = None,
    days: int = 1,
    include_cli_inventory: bool = True,
) -> Dict[str, Any]:
    """聚合输出一期完整只读体检报告。"""
    accounts_audit = audit_accounts_and_cli(home_dir, instances_root, workspace_dir=workspace_dir)
    burn_audit = audit_session_burn(home_dir, instances_root, days=days)
    cli_summary: Optional[Dict[str, Any]] = None
    if include_cli_inventory:
        cli_res = build_cli_inventory_and_manifest(home_dir, workspace_dir=workspace_dir)
        man = cli_res["manifest_draft"]
        inv = cli_res["inventory"]
        cli_summary = {
            "snapshot_id": cli_res["snapshot_id"],
            "host_arch": inv["host_arch"],
            "brew_count": len(man["brew_common"]),
            "npm_global_count": len(man["npm_global"]),
            "uv_tools_count": len(man["uv_tools"]),
            "standalone_count": len(man["standalone_clis"]),
            "static_only_clis": [x["name"] for x in inv["static_only_clis"] if x["present_in_path"]],
            "local_bin_counts": inv["local_bin_counts"],
            "text_scripts_whitelist_count": len(man["text_scripts_whitelist"]),
        }
    return {
        "ok": True,
        "phase": "phase1_read_only_audit",
        "generated_at": _now_iso(),
        "accounts_and_cli": accounts_audit,
        "burn_guard": burn_audit,
        "cli_summary": cli_summary,
    }


def format_phase1_summary(report: Dict[str, Any]) -> str:
    """生成可直接发给用户或 Dot-2 验收的精简文本摘要。"""
    ac = report.get("accounts_and_cli") or {}
    ds = ac.get("drift_summary") or {}
    sd = ac.get("skills_roots_diff") or {}
    ext = ac.get("external_products") or {}
    bg = report.get("burn_guard") or {}
    bt = bg.get("totals") or {}
    cs = report.get("cli_summary") or {}

    hit_str = f"{bt['overall_cache_hit_pct']}%" if bt.get("overall_cache_hit_pct") is not None else "unknown"
    lines = [
        f"=== AGY Switch Phase 1 只读体检报告 ({report.get('generated_at', '')}) ===",
        f"1) 账号与资产漂移（共 {ac.get('account_count', 0)} 个隔离实例，主模板 MCP={len(ac.get('master_mcp_servers') or [])}）：",
        f"   - MCP 漂移账号: {ds.get('mcp_drift_count', 0)} 个（其中同名配置不一致={ds.get('mcp_config_mismatch_count', 0)}，0字节空配置拦截={ds.get('empty_config_count', 0)}，JSON损坏={ds.get('parse_error_count', 0)}）",
        f"   - Skills 软链分组: {ds.get('skills_target_group_count', 0)} 派（config/skills={sd.get('config_skills_count', 0)}, antigravity/skills={sd.get('antigravity_skills_count', 0)}, 仅config={len(sd.get('only_in_config_skills') or [])}, 仅antigravity={len(sd.get('only_in_antigravity_skills') or [])}）",
        f"   - 断链/循环链: {ds.get('broken_links_count', 0)} 个",
        f"   - 20K 定制池超安全线(>15K估算): {ds.get('pool_over_safe_count', 0)} 个 {ds.get('pool_over_safe_accounts') or []}",
        f"   - 外部产品静态盘点(未启CLI): codex_skills={ext.get('codex_skills', {}).get('skill_dir_count', 0)}, mirasim_skills={ext.get('mirasim_skills', {}).get('skill_dir_count', 0)}",
        f"2) 爆额红绿灯（当前活跃灯={bg.get('overall_light', 'green').upper()}，120K黄/150K红，按事件时间精确过滤，今日活跃会话={bg.get('session_count', 0)}）：",
        f"   - 今日总调用={bt.get('calls', 0)} | 新输入={bt.get('uncached_input_tokens', 0)/1e6:.2f}M | 缓存读={bt.get('cache_read_tokens', 0)/1e6:.2f}M (命中 {hit_str}, 缺缓存字段={bt.get('cache_field_missing_calls', 0)}) | 输出={bt.get('output_tokens', 0)/1e3:.1f}K",
        f"   - 当前活跃红灯={bg.get('active_red_count', 0)}, 当前黄灯={bg.get('active_yellow_count', 0)}（历史峰值曾红={bg.get('historical_peak_red_count', 0)}）",
        f"   - 切模型疑似缓存未命中={bt.get('suspected_cache_miss_events', 0)}次 (涉及输入 {bt.get('suspected_cache_miss_tokens', 0)/1e3:.1f}K) | 大上下文图片路径线索={bt.get('image_path_mentions_in_large_ctx', 0)}条",
    ]
    if cs:
        lines.append(
            f"3) 全机 CLI 盘点（arch={cs.get('host_arch', '')}, snap={cs.get('snapshot_id', '')}）："
            f"brew={cs.get('brew_count', 0)}, npm-g={cs.get('npm_global_count', 0)}, "
            f"uv={cs.get('uv_tools_count', 0)}, standalone={cs.get('standalone_count', 0)}, "
            f"static_only={cs.get('static_only_clis')}, local_bin={cs.get('local_bin_counts')}, "
            f"whitelist_scripts={cs.get('text_scripts_whitelist_count', 0)}"
        )
    return "\n".join(lines)
