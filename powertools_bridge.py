"""Agy Powertools 协同检测、一键安装与零风控优化桥接模块（纯 Python 标准库）。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

POWERTOOLS_REPO = "WhiteBr1ck/agy-powertools"
POWERTOOLS_GITHUB_URL = f"https://github.com/{POWERTOOLS_REPO}"
POWERTOOLS_RELEASES_API = f"https://api.github.com/repos/{POWERTOOLS_REPO}/releases/latest"

# 与 AGY Switch 外层物理隔离 / Clash 容灾 / 启动器冲突的 4 项开关
CONFLICT_KEYS = (
    "multiAccount",
    "autoSwitchAccount",
    "proxyEnabled",
    "macAutoRelaunch",
)

# 零风控、高收益且不占额外网络请求的推荐默认开关
RECOMMENDED_DEFAULTS = {
    "includeSafetyMonitor": True,
    "sidebarRunningGroup": True,
    "composerGitBar": True,
}

CACHE_FILENAMES = (
    "db-events-cache.json",
    "usage-history-cache.json",
)

DEFAULT_SETTINGS = {
    "enabled": True,
    "multiAccount": False,
    "autoSwitchAccount": False,
    "proxyEnabled": False,
    "macAutoRelaunch": False,
    "animationFps": 30,
    "includeSafetyMonitor": True,
    "sidebarRunningGroup": True,
    "composerGitBar": True,
}


def _iter_instance_roots(home_dir: Path, instances_root: Path) -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = [("main", home_dir)]
    if instances_root.is_dir():
        for d in sorted(instances_root.iterdir(), key=lambda p: p.name):
            if d.is_dir() and not d.name.startswith("."):
                roots.append((d.name, d))
    return roots


def _read_json_dict(path: Path) -> Optional[dict]:
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _atomic_write_json(path: Path, data: dict, backup: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.is_file():
        bak_path = path.with_name(path.name + ".bak")
        try:
            shutil.copy2(path, bak_path)
        except Exception:
            pass
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def inspect_powertools_status(home_dir: Path, instances_root: Path) -> dict:
    """只读巡检 Agy Powertools 安装状态、多实例覆盖、冲突开关与缓存体积。"""
    plugin_json = home_dir / ".gemini" / "config" / "plugins" / "agy-powertools" / "plugin.json"
    p_meta = _read_json_dict(plugin_json)
    installed = p_meta is not None
    version = str(p_meta.get("version") or "").strip() if p_meta else ""

    roots = _iter_instance_roots(home_dir, instances_root)
    total_instances = len(roots)
    enabled_instances = 0
    enabled_in_config = False

    seen_settings_real: set[str] = set()
    seen_cache_real: set[str] = set()
    conflicts: list[dict] = []
    optimizable_items: list[str] = []
    seen_opt_labels: set[str] = set()
    cache_bytes = 0

    for acc_id, root in roots:
        cfg = _read_json_dict(root / ".gemini" / "config" / "config.json")
        if cfg:
            plugins_cfg = cfg.get("plugins")
            if isinstance(plugins_cfg, dict):
                pt_cfg = plugins_cfg.get("agy-powertools")
                if isinstance(pt_cfg, dict) and pt_cfg.get("enabled") is True:
                    enabled_instances += 1
                    if acc_id == "main":
                        enabled_in_config = True

        settings_path = root / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools" / "settings.json"
        if settings_path.is_file():
            real_s = os.path.realpath(settings_path)
            if real_s not in seen_settings_real:
                seen_settings_real.add(real_s)
                s_data = _read_json_dict(settings_path)
                if s_data:
                    bad_keys = [k for k in CONFLICT_KEYS if s_data.get(k) is True]
                    if bad_keys:
                        conflicts.append({"account_id": acc_id, "keys": bad_keys})
                    if s_data.get("animationFps", 0) == 0 and "动画帧率未限频(0=跟随高刷)" not in seen_opt_labels:
                        seen_opt_labels.add("动画帧率未限频(0=跟随高刷)")
                        optimizable_items.append("动画帧率未限频(0=跟随高刷)")
                    for rk, rv in RECOMMENDED_DEFAULTS.items():
                        if s_data.get(rk) is not rv:
                            label = f"可开启 {rk}"
                            if label not in seen_opt_labels:
                                seen_opt_labels.add(label)
                                optimizable_items.append(label)

        data_dir = root / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools"
        for cname in CACHE_FILENAMES:
            cpath = data_dir / cname
            if cpath.is_file():
                real_c = os.path.realpath(cpath)
                if real_c not in seen_cache_real:
                    seen_cache_real.add(real_c)
                    try:
                        cache_bytes += cpath.stat().st_size
                    except OSError:
                        pass

    conflict_count = sum(len(c["keys"]) for c in conflicts)
    needs_optimize = installed and (conflict_count > 0 or len(optimizable_items) > 0)
    cache_mb = round(cache_bytes / (1024 * 1024), 1)

    if not installed:
        summary = "未安装 Agy Powertools（可一键安装增强 Antigravity 窗口体验）"
    elif conflict_count > 0:
        summary = f"已安装 v{version or '未知'}，发现 {conflict_count} 项冲突开关建议一键优化"
    elif optimizable_items:
        summary = f"已安装 v{version or '未知'}，无冲突，另有 {len(optimizable_items)} 项性能/体验可优化"
    else:
        summary = f"已安装 v{version or '未知'} · 协同配置已最优"

    return {
        "installed": installed,
        "version": version,
        "enabled_in_config": enabled_in_config,
        "total_instances": total_instances,
        "enabled_instances": enabled_instances,
        "conflict_count": conflict_count,
        "conflicts": conflicts,
        "needs_optimize": needs_optimize,
        "optimizable_items": optimizable_items,
        "cache_bytes": cache_bytes,
        "cache_mb": cache_mb,
        "repo_url": POWERTOOLS_GITHUB_URL,
        "summary": summary,
    }


def optimize_powertools(
    home_dir: Path,
    instances_root: Path,
    clean_cache: bool = False,
    running_account_id: str = "",
) -> dict:
    """一键协同优化：关闭冲突开关、限制高刷动画帧率、开启零风控推荐项，并按需清理非运行缓存。"""
    roots = _iter_instance_roots(home_dir, instances_root)
    plugin_installed = (home_dir / ".gemini" / "config" / "plugins" / "agy-powertools" / "plugin.json").is_file()

    seen_settings_real: set[str] = set()
    updated_files = 0
    fixed_conflicts = 0
    optimized_keys: list[str] = []
    seen_opt_keys: set[str] = set()

    for acc_id, root in roots:
        settings_path = root / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools" / "settings.json"
        if not settings_path.is_file():
            if acc_id == "main" and plugin_installed:
                _atomic_write_json(settings_path, dict(DEFAULT_SETTINGS), backup=False)
                updated_files += 1
            continue

        real_s = os.path.realpath(settings_path)
        if real_s in seen_settings_real:
            continue
        seen_settings_real.add(real_s)

        s_data = _read_json_dict(settings_path)
        if s_data is None:
            continue

        changed = False
        for ck in CONFLICT_KEYS:
            if s_data.get(ck) is True:
                s_data[ck] = False
                fixed_conflicts += 1
                changed = True
                if ck not in seen_opt_keys:
                    seen_opt_keys.add(ck)
                    optimized_keys.append(ck)

        if s_data.get("animationFps", 0) == 0:
            s_data["animationFps"] = 30
            changed = True
            if "animationFps" not in seen_opt_keys:
                seen_opt_keys.add("animationFps")
                optimized_keys.append("animationFps")

        for rk, rv in RECOMMENDED_DEFAULTS.items():
            if s_data.get(rk) is not rv:
                s_data[rk] = rv
                changed = True
                if rk not in seen_opt_keys:
                    seen_opt_keys.add(rk)
                    optimized_keys.append(rk)

        if changed:
            _atomic_write_json(settings_path, s_data, backup=True)
            updated_files += 1

    freed_bytes = 0
    if clean_cache:
        running_cache_reals: set[str] = set()
        if running_account_id:
            for acc_id, root in roots:
                if acc_id == running_account_id:
                    dd = root / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools"
                    for cname in CACHE_FILENAMES:
                        cp = dd / cname
                        if cp.exists():
                            running_cache_reals.add(os.path.realpath(cp))

        cleaned_reals: set[str] = set()
        for acc_id, root in roots:
            if running_account_id and acc_id == running_account_id:
                continue
            dd = root / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools"
            for cname in CACHE_FILENAMES:
                cp = dd / cname
                if not cp.is_file():
                    continue
                real_c = os.path.realpath(cp)
                if real_c in running_cache_reals or real_c in cleaned_reals:
                    continue
                try:
                    sz = cp.stat().st_size
                    cp.unlink()
                    cleaned_reals.add(real_c)
                    freed_bytes += sz
                except OSError:
                    pass

    freed_mb = round(freed_bytes / (1024 * 1024), 1)
    status = inspect_powertools_status(home_dir, instances_root)
    msg_parts = []
    if fixed_conflicts > 0:
        msg_parts.append(f"已关闭 {fixed_conflicts} 项冲突开关")
    if updated_files > 0:
        msg_parts.append(f"已优化 {updated_files} 份配置")
    if clean_cache and freed_bytes > 0:
        msg_parts.append(f"释放缓存 {freed_mb} MB")
    if not msg_parts:
        msg_parts.append("当前协同配置已处于最优状态")

    return {
        "ok": True,
        "updated_files": updated_files,
        "fixed_conflicts": fixed_conflicts,
        "optimized_keys": optimized_keys,
        "freed_bytes": freed_bytes,
        "freed_mb": freed_mb,
        "message": "，".join(msg_parts),
        "status": status,
    }


def _find_compatible_node(home_dir: Path) -> Optional[str]:
    candidates = [
        "/opt/homebrew/bin/node",
        "/usr/local/bin/node",
        shutil.which("node") or "",
        str(home_dir / "Library" / "Application Support" / "Antigravity" / "bin" / "agy-node"),
    ]
    seen: set[str] = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        p = Path(cand)
        if not (p.is_file() and os.access(p, os.X_OK)):
            continue
        try:
            proc = subprocess.run(
                [str(p), "-p", "process.versions.node"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode != 0:
                continue
            ver_parts = [int(x) for x in proc.stdout.strip().split(".")[:2]]
            if len(ver_parts) == 2 and (ver_parts[0] > 22 or (ver_parts[0] == 22 and ver_parts[1] >= 13)):
                return str(p)
        except Exception:
            continue
    return None


def _is_local_proxy_alive(host: str = "127.0.0.1", port: int = 7897) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def _http_get_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "agy-switch/8.9.9",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        if _is_local_proxy_alive("127.0.0.1", 7897):
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({
                    "http": "http://127.0.0.1:7897",
                    "https": "http://127.0.0.1:7897",
                })
            )
            with opener.open(req, timeout=timeout) as resp:
                return resp.read()
        raise


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_real = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target_path = (dest_real / member.filename).resolve()
            if target_path != dest_real and dest_real not in target_path.parents:
                raise ValueError(f"检测到不安全的压缩包路径: {member.filename}")
        zf.extractall(dest_real)


def _locate_powertools_pkg_dir(extract_root: Path) -> Optional[Path]:
    for pj in extract_root.rglob("plugin.json"):
        meta = _read_json_dict(pj)
        if meta and meta.get("name") == "agy-powertools" and (pj.parent / "scripts" / "install.mjs").is_file():
            return pj.parent
    return None


def install_powertools(
    home_dir: Path,
    instances_root: Path,
    sync_assets_fn: Optional[Callable[[], dict]] = None,
) -> dict:
    """从官方 GitHub Releases 下载并安装 Agy Powertools，随后全池同步并自动协同优化。"""
    node_bin = _find_compatible_node(home_dir)
    if not node_bin:
        return {
            "ok": False,
            "error": "未找到 Node.js >= 22.13 或 Antigravity 自带 agy-node，请先安装 Node.js 或启动一次 Antigravity",
        }

    try:
        rel_raw = _http_get_bytes(POWERTOOLS_RELEASES_API, timeout=20)
        rel = json.loads(rel_raw.decode("utf-8"))
        download_url = ""
        for asset in rel.get("assets") or []:
            if isinstance(asset, dict):
                name = str(asset.get("name") or "")
                url = str(asset.get("browser_download_url") or "")
                if name.endswith(".zip") and url:
                    download_url = url
                    break
        if not download_url:
            download_url = str(rel.get("zipball_url") or "")
        if not download_url:
            return {"ok": False, "error": "未在 GitHub Release 中找到可用的 ZIP 下载地址"}

        with tempfile.TemporaryDirectory(prefix="agy-powertools-") as tmp:
            tmp_dir = Path(tmp)
            zip_path = tmp_dir / "agy-powertools.zip"
            zip_path.write_bytes(_http_get_bytes(download_url, timeout=45))

            extract_dir = tmp_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            _safe_extract_zip(zip_path, extract_dir)

            pkg_dir = _locate_powertools_pkg_dir(extract_dir)
            if not pkg_dir:
                return {"ok": False, "error": "下载包中未找到有效的 agy-powertools 插件结构"}

            proc = subprocess.run(
                [node_bin, "scripts/install.mjs", "--home", str(home_dir), "--json"],
                cwd=str(pkg_dir),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                err_msg = (proc.stderr or proc.stdout or "").strip() or f"exit={proc.returncode}"
                return {"ok": False, "error": f"安装脚本执行失败: {err_msg}"}

            installed_version = ""
            try:
                res_json = json.loads((proc.stdout or "{}").strip().splitlines()[-1])
                installed_version = str(res_json.get("version") or "")
            except Exception:
                pass

        synced = False
        if sync_assets_fn is not None:
            sync_assets_fn()
            synced = True

        opt_res = optimize_powertools(home_dir, instances_root, clean_cache=False)
        status = opt_res["status"]
        ver = installed_version or status.get("version") or ""
        return {
            "ok": True,
            "version": ver,
            "synced": synced,
            "optimized": opt_res,
            "message": f"已安装 Agy Powertools {ver} 并完成全池协同优化（重启 Antigravity 后生效）".strip(),
            "status": status,
        }
    except Exception as exc:
        return {"ok": False, "error": f"安装 Agy Powertools 失败: {exc}"}


def audit_powertools_doctor_check(home_dir: Path, instances_root: Path) -> dict:
    """为 --cli-doctor 提供只读协同状态体检项。"""
    st = inspect_powertools_status(home_dir, instances_root)
    if not st["installed"]:
        return {
            "name": "Agy Powertools 协同状态",
            "status": "ok",
            "detail": "尚未安装（可选：在「关于」页一键安装，与 AGY Switch 外层隔离互补）",
        }

    if st["conflict_count"] > 0:
        conflict_desc = "；".join(
            f"{c['account_id']}: {', '.join(c['keys'])}" for c in st["conflicts"][:3]
        )
        return {
            "name": "Agy Powertools 协同状态",
            "status": "warn",
            "detail": f"检测到 {st['conflict_count']} 项与 AGY Switch 冲突的开关（{conflict_desc}），建议在「关于」页或运行 --cli-powertools-optimize 一键关闭",
        }

    ver = st["version"] or "未知"
    return {
        "name": "Agy Powertools 协同状态",
        "status": "ok",
        "detail": f"v{ver} 协同正常（覆盖 {st['enabled_instances']}/{st['total_instances']} 实例，缓存 {st['cache_mb']} MB，零冲突）",
    }
