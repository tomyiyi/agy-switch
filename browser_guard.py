#!/usr/bin/env python3
"""
AGY Switch 浏览器防风控哨兵与观察期保护模块 (Python 3.9 标准库零依赖)

硬红线约束:
  1. 严格只读浏览器 JSON 元数据 (Local State / Preferences)，绝不读取或复制 Cookie SQLite 数据库。
  2. 绝不触碰 OAuth refresh_token、Keychain 或任何云端接口。
  3. 提供 3 项本地防风控能力:
     - 第 17 项体检: 浏览器多号混登哨兵 (Ego / Chrome / Tabbit)
     - 账号 ↔ Ego 专属 Profile 1-to-1 绑定与独立窗口启动
     - 账号级 48h 高敏操作观察锁 (account_watch_locks)
"""

import base64
import json
import os
import plistlib
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

HOME = Path.home()

DEFAULT_BROWSER_ROOTS: Dict[str, Tuple[str, Path]] = {
    "ego": ("ego lite", HOME / "Library" / "Application Support" / "Citro Labs" / "ego lite"),
    "chrome": ("Google Chrome", HOME / "Library" / "Application Support" / "Google" / "Chrome"),
    "tabbit": ("Tabbit Browser", HOME / "Library" / "Application Support" / "Tabbit Browser"),
}

DEFAULT_EGO_APP_CANDIDATES: Tuple[Path, ...] = (
    Path("/Applications/ego lite.app"),
    HOME / "Applications" / "ego lite.app",
    Path("/Applications/Ego.app"),
    HOME / "Applications" / "Ego.app",
)

CHROME_PRIMARY_EMAIL = os.environ.get("AGY_CHROME_PRIMARY_EMAIL", "")

DEFAULT_BROWSER_BUNDLE_IDS: Dict[str, str] = {
    "chrome": "com.google.Chrome",
    "tabbit": "com.tab-browser.Tabbit",
    "ego": "com.citrolabs.ego.lite",
}

DEFAULT_BROWSER_APP_CANDIDATES: Dict[str, Tuple[Path, ...]] = {
    "chrome": (Path("/Applications/Google Chrome.app"), HOME / "Applications" / "Google Chrome.app"),
    "tabbit": (Path("/Applications/Tabbit Browser.app"), HOME / "Applications" / "Tabbit Browser.app"),
    "ego": DEFAULT_EGO_APP_CANDIDATES,
}

_EMAIL_BYTES_RE = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL_STR_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_MAX_WATCH_LOCK_HOURS = 720.0


def _read_json_file(path: Path) -> Dict[str, Any]:
    """只读解析 JSON 文件，失败时安全降级为空字典。"""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _append_unique_email(target: List[str], seen: set, raw_email: Any) -> None:
    if not isinstance(raw_email, str):
        return
    cleaned = raw_email.strip().lower()
    if not cleaned or not _EMAIL_STR_RE.match(cleaned):
        return
    if cleaned not in seen:
        seen.add(cleaned)
        target.append(cleaned)


def _extract_emails_from_gaia_b64(b64_text: Any) -> List[str]:
    """从 Preferences.gaia_cookie.last_list_accounts_binary_data (纯 JSON Base64) 提取去重邮箱。"""
    if not isinstance(b64_text, str) or not b64_text.strip():
        return []
    try:
        raw = base64.b64decode(b64_text, validate=False)
    except Exception:
        return []
    emails: List[str] = []
    seen: set = set()
    for match in _EMAIL_BYTES_RE.findall(raw):
        try:
            decoded = match.decode("utf-8", errors="ignore")
        except Exception:
            continue
        _append_unique_email(emails, seen, decoded)
    return emails


def _extract_profile_emails(profile_dir: Path, info_meta: Dict[str, Any]) -> List[str]:
    """
    综合 3 处纯 JSON 元数据提取该浏览器 Profile 内关联的账号邮箱:
      1) Preferences -> account_info (Chrome / Tabbit 同步账号列表)
      2) Preferences -> gaia_cookie.last_list_accounts_binary_data (ego lite / Chrome 网页会话账号列表)
      3) Local State -> info_cache[dir].user_name 及 Preferences -> signin / google.services 兜底
    """
    emails: List[str] = []
    seen: set = set()

    pref = _read_json_file(profile_dir / "Preferences")

    account_info = pref.get("account_info")
    if isinstance(account_info, list):
        for item in account_info:
            if isinstance(item, dict):
                _append_unique_email(emails, seen, item.get("email"))

    gaia_cookie = pref.get("gaia_cookie")
    if isinstance(gaia_cookie, dict):
        for email in _extract_emails_from_gaia_b64(gaia_cookie.get("last_list_accounts_binary_data")):
            _append_unique_email(emails, seen, email)

    _append_unique_email(emails, seen, info_meta.get("user_name"))

    signin = pref.get("signin")
    if isinstance(signin, dict):
        _append_unique_email(emails, seen, signin.get("last_used_email"))

    google_block = pref.get("google")
    if isinstance(google_block, dict):
        services = google_block.get("services")
        if isinstance(services, dict):
            _append_unique_email(emails, seen, services.get("username"))

    return emails


def _natural_profile_sort_key(item: Dict[str, Any]) -> Tuple[int, str, str]:
    dname = str(item.get("dir_name") or "")
    if dname == "Default":
        return (0, "", dname)
    m = re.match(r"^Profile\s+(\d+)$", dname)
    if m:
        return (1, f"{int(m.group(1)):06d}", dname)
    return (2, dname.lower(), dname)


def scan_browser_profiles(
    browser_key: str,
    browser_label: str,
    root_dir: Path,
) -> List[Dict[str, Any]]:
    """只读扫描单个 Chromium 系浏览器数据目录的全部 Profile 元数据。"""
    if not root_dir.is_dir():
        return []

    local_state = _read_json_file(root_dir / "Local State")
    profile_block = local_state.get("profile")
    if not isinstance(profile_block, dict):
        return []

    info_cache = profile_block.get("info_cache")
    if not isinstance(info_cache, dict):
        return []

    last_used = str(profile_block.get("last_used") or "")
    results: List[Dict[str, Any]] = []

    for dir_name, raw_meta in info_cache.items():
        if not isinstance(dir_name, str) or not dir_name.strip():
            continue
        if "/" in dir_name or "\\" in dir_name or dir_name in (".", ".."):
            continue
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        profile_path = root_dir / dir_name
        emails = _extract_profile_emails(profile_path, meta)
        display_name = str(meta.get("name") or dir_name).strip() or dir_name
        active_time = meta.get("active_time")
        results.append({
            "browser": browser_key,
            "browser_label": browser_label,
            "dir_name": dir_name,
            "display_name": display_name,
            "emails": emails,
            "email_count": len(emails),
            "is_mixed": len(emails) >= 2,
            "is_last_used": dir_name == last_used,
            "active_time": float(active_time) if isinstance(active_time, (int, float)) else None,
        })

    results.sort(key=_natural_profile_sort_key)
    return results


def _normalize_account_ids(accounts: Sequence[Any]) -> List[str]:
    ids: List[str] = []
    seen: set = set()
    for item in accounts or []:
        if isinstance(item, dict):
            raw_id = item.get("id")
        elif isinstance(item, str):
            raw_id = item
        else:
            raw_id = None
        if isinstance(raw_id, str):
            acc_id = raw_id.strip()
            if acc_id and acc_id not in seen:
                seen.add(acc_id)
                ids.append(acc_id)
    return ids


def audit_browser_multi_account_risk(
    state: Dict[str, Any],
    accounts: Sequence[Any],
    browser_roots: Optional[Dict[str, Tuple[str, Path]]] = None,
) -> Dict[str, Any]:
    """
    第 17 项体检: 浏览器多号混登哨兵。
    只读扫描 Ego / Chrome / Tabbit 的 Local State 与 Preferences，检测:
      1) 同一个浏览器 Profile 内登录 >= 2 个 Google 账号（混登高危信号）
      2) 活跃 Antigravity 账号是否已 1-to-1 绑定独立且干净的 Ego Profile（禁止共享或绑定混登 Profile）
    """
    roots = browser_roots if browser_roots is not None else DEFAULT_BROWSER_ROOTS
    scanned_browsers: List[str] = []
    mixed_profiles: List[Dict[str, Any]] = []
    ego_profiles_by_dir: Dict[str, Dict[str, Any]] = {}
    ego_installed = False

    for b_key, (b_label, b_root) in roots.items():
        root_path = Path(b_root)
        if not root_path.is_dir():
            continue
        profiles = scan_browser_profiles(b_key, b_label, root_path)
        scanned_browsers.append(b_label)
        if b_key == "ego":
            ego_installed = True
            for p in profiles:
                ego_profiles_by_dir[p["dir_name"]] = p
        for p in profiles:
            if p["is_mixed"]:
                mixed_profiles.append({
                    "browser": p["browser"],
                    "browser_label": p["browser_label"],
                    "dir_name": p["dir_name"],
                    "display_name": p["display_name"],
                    "emails": list(p["emails"]),
                    "email_count": p["email_count"],
                    "is_last_used": p["is_last_used"],
                })

    active_ids = _normalize_account_ids(accounts)
    raw_bindings = state.get("account_ego_profiles")
    bindings: Dict[str, str] = {}
    if isinstance(raw_bindings, dict):
        for k, v in raw_bindings.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                bindings[k.strip()] = v.strip()

    unbound_accounts: List[str] = []
    bound_mixed_profiles: List[Dict[str, Any]] = []
    bound_missing_profiles: List[Dict[str, str]] = []
    reverse_map: Dict[str, List[str]] = {}

    for acc_id in active_ids:
        pdir = bindings.get(acc_id, "")
        if not pdir:
            if ego_installed:
                unbound_accounts.append(acc_id)
            continue
        reverse_map.setdefault(pdir, []).append(acc_id)
        if ego_installed:
            prof = ego_profiles_by_dir.get(pdir)
            if prof is None:
                bound_missing_profiles.append({"account_id": acc_id, "dir_name": pdir})
            elif prof["is_mixed"]:
                bound_mixed_profiles.append({
                    "account_id": acc_id,
                    "dir_name": pdir,
                    "display_name": prof["display_name"],
                    "email_count": prof["email_count"],
                })

    duplicate_bindings: Dict[str, List[str]] = {
        pdir: accs for pdir, accs in reverse_map.items() if len(accs) > 1
    }

    severe_ego_mix = any(
        mp["browser"] == "ego" and mp["email_count"] >= 5 for mp in mixed_profiles
    )

    reasons: List[str] = []
    if mixed_profiles:
        top_desc = "、".join(
            f"{mp['browser_label']}:{mp['display_name']}({mp['dir_name']},{mp['email_count']}号)"
            for mp in mixed_profiles[:3]
        )
        suffix = f" 等 {len(mixed_profiles)} 个" if len(mixed_profiles) > 3 else ""
        reasons.append(f"检测到多号混登 Profile: {top_desc}{suffix}")
    if duplicate_bindings:
        dup_desc = "；".join(f"{pdir}({', '.join(accs)})" for pdir, accs in duplicate_bindings.items())
        reasons.append(f"多账号共用同一 Ego Profile: {dup_desc}")
    if bound_mixed_profiles:
        bm_desc = "、".join(f"{b['account_id']}→{b['display_name']}" for b in bound_mixed_profiles[:3])
        reasons.append(f"已绑定账号指向混登 Profile: {bm_desc}")
    if bound_missing_profiles:
        miss_desc = "、".join(f"{b['account_id']}→{b['dir_name']}" for b in bound_missing_profiles[:3])
        reasons.append(f"绑定的 Ego Profile 不存在: {miss_desc}")
    if unbound_accounts:
        reasons.append(f"{len(unbound_accounts)} 个账号尚未绑定专属 Ego Profile")

    if severe_ego_mix or duplicate_bindings or bound_mixed_profiles:
        status = "error"
    elif mixed_profiles or bound_missing_profiles or unbound_accounts:
        status = "warn"
    else:
        status = "ok"

    if status == "ok":
        if scanned_browsers:
            detail = (
                f"已只读扫描 {', '.join(scanned_browsers)}，未发现多号混登 Profile，"
                f"全部 {len(active_ids)} 个账号均已 1-to-1 绑定干净 Ego Profile"
                if ego_installed and active_ids
                else f"已只读扫描 {', '.join(scanned_browsers)}，未发现多号混登 Profile"
            )
        else:
            detail = "本机未检测到 Ego / Chrome / Tabbit 浏览器配置目录"
    else:
        detail = "；".join(reasons)

    return {
        "name": "浏览器多号混登哨兵",
        "status": status,
        "detail": detail,
        "mixed_profiles": mixed_profiles,
        "unbound_accounts": unbound_accounts,
        "duplicate_bindings": duplicate_bindings,
        "bound_mixed_profiles": bound_mixed_profiles,
        "bound_missing_profiles": bound_missing_profiles,
        "scanned_browsers": scanned_browsers,
    }


def list_ego_profiles(
    state: Optional[Dict[str, Any]] = None,
    ego_root: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """只读列出本机全部 Ego Profile，并附带当前已绑定的 Antigravity 账号 ID。"""
    root_dir = Path(ego_root) if ego_root is not None else DEFAULT_BROWSER_ROOTS["ego"][1]
    profiles = scan_browser_profiles("ego", "ego lite", root_dir)

    reverse_bind: Dict[str, str] = {}
    if isinstance(state, dict):
        raw_bindings = state.get("account_ego_profiles")
        if isinstance(raw_bindings, dict):
            for acc_id, pdir in raw_bindings.items():
                if isinstance(acc_id, str) and isinstance(pdir, str) and pdir.strip():
                    reverse_bind[pdir.strip()] = acc_id.strip()

    for p in profiles:
        p["bound_account_id"] = reverse_bind.get(p["dir_name"], "")
    return profiles


def bind_ego_profile(
    state: Dict[str, Any],
    acc_id: str,
    profile_dir: str,
    ego_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    为指定 Antigravity 账号绑定或解绑 1-to-1 专属 Ego Profile。
    校验:
      - profile_dir 为空或 clear/none 时执行解绑
      - 目标 Profile 必须存在于本机 Ego Local State
      - 拒绝绑定已混登 (>=2 个 Google 账号) 的 Profile
      - 拒绝多个 Antigravity 账号重复绑定同一个 Profile
    """
    acc_clean = (acc_id or "").strip()
    if not acc_clean:
        raise ValueError("账号 ID 不能为空")

    pdir_clean = (profile_dir or "").strip()
    bindings = state.setdefault("account_ego_profiles", {})
    if not isinstance(bindings, dict):
        bindings = {}
        state["account_ego_profiles"] = bindings

    if not pdir_clean or pdir_clean.lower() in ("clear", "none", "unbind"):
        bindings.pop(acc_clean, None)
        return {
            "ok": True,
            "account_id": acc_clean,
            "ego_profile_id": "",
            "display_name": "",
        }

    profiles = list_ego_profiles(state=state, ego_root=ego_root)
    target = next((p for p in profiles if p["dir_name"] == pdir_clean), None)
    if target is None:
        raise ValueError(f"未在本机 Ego 中找到 Profile 目录: {pdir_clean}")

    if target["is_mixed"]:
        emails_preview = ", ".join(target["emails"][:4])
        raise ValueError(
            f"拒绝绑定混登 Profile '{target['display_name']}' ({pdir_clean}): "
            f"检测到 {target['email_count']} 个账号 ({emails_preview})，请先改用单号隔离 Profile"
        )

    for other_acc, other_pdir in bindings.items():
        if other_acc != acc_clean and other_pdir == pdir_clean:
            raise ValueError(
                f"Ego Profile '{target['display_name']}' ({pdir_clean}) 已被账号 '{other_acc}' 绑定，"
                "禁止多账号共享同一浏览器 Profile"
            )

    bindings[acc_clean] = pdir_clean
    return {
        "ok": True,
        "account_id": acc_clean,
        "ego_profile_id": pdir_clean,
        "display_name": target["display_name"],
        "emails": list(target["emails"]),
    }


def create_and_bind_clean_ego_profile(
    state: Dict[str, Any],
    acc_id: str,
    display_name: str = "",
    ego_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    为指定 Antigravity 账号一键创建全新干净的 1-to-1 Ego Profile 目录并绑定：
      - 扫描现有 Profile N 目录与 Local State info_cache，自动分配最大编号 + 1（绝不覆盖）
      - 写入最小 Preferences 与 Local State info_cache 条目
      - 写入 state['account_ego_profiles'][acc_id] = dir_name
    """
    acc_clean = (acc_id or "").strip()
    if not acc_clean:
        raise ValueError("账号 ID 不能为空")

    root_dir = ego_root if ego_root is not None else DEFAULT_BROWSER_ROOTS["ego"][1]
    root_dir.mkdir(parents=True, exist_ok=True)

    used_nums = []
    for p in root_dir.iterdir():
        m = re.fullmatch(r"Profile (\d+)", p.name)
        if m:
            used_nums.append(int(m.group(1)))

    local_state_path = root_dir / "Local State"
    local_state: Dict[str, Any] = {}
    if local_state_path.is_file():
        try:
            loaded = json.loads(local_state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                local_state = loaded
        except Exception:
            local_state = {}

    profile_section = local_state.setdefault("profile", {})
    if not isinstance(profile_section, dict):
        profile_section = {}
        local_state["profile"] = profile_section
    info_cache = profile_section.setdefault("info_cache", {})
    if not isinstance(info_cache, dict):
        info_cache = {}
        profile_section["info_cache"] = info_cache

    for k in info_cache.keys():
        m = re.fullmatch(r"Profile (\d+)", str(k))
        if m:
            used_nums.append(int(m.group(1)))

    next_num = (max(used_nums) + 1) if used_nums else 1
    dir_name = f"Profile {next_num}"
    profile_dir = root_dir / dir_name
    profile_dir.mkdir(parents=True, exist_ok=False)

    label = (display_name or "").strip() or f"AGY · {acc_clean}"
    prefs_path = profile_dir / "Preferences"
    prefs_data = {"profile": {"name": label}}
    prefs_path.write_text(json.dumps(prefs_data, ensure_ascii=False, indent=2), encoding="utf-8")

    metrics = profile_section.setdefault("metrics", {})
    if not isinstance(metrics, dict):
        metrics = {}
        profile_section["metrics"] = metrics
    next_bucket = int(metrics.get("next_bucket_index", len(info_cache) + 1) or 1)

    info_cache[dir_name] = {
        "active_time": time.time(),
        "avatar_icon": "chrome://theme/IDR_PROFILE_AVATAR_26",
        "background_apps": False,
        "force_signin_profile_locked": False,
        "gaia_given_name": "",
        "gaia_id": "",
        "gaia_name": "",
        "hosted_domain": "",
        "is_consented_primary_account": False,
        "is_ephemeral": False,
        "is_managed": False,
        "is_using_default_avatar": True,
        "is_using_default_name": False,
        "managed_user_id": "",
        "metrics_bucket_index": next_bucket,
        "name": label,
        "shortcut_name": label,
        "signin.with_credential_provider": False,
        "user_name": "",
    }
    metrics["next_bucket_index"] = next_bucket + 1
    profile_section["profiles_created"] = max(int(profile_section.get("profiles_created", 0) or 0), next_num)
    if isinstance(profile_section.get("profiles_order"), list):
        order = [k for k in profile_section["profiles_order"] if k in info_cache]
        if dir_name not in order:
            order.append(dir_name)
        profile_section["profiles_order"] = order
    tmp_ls = root_dir / f".Local State.tmp.{os.getpid()}"
    tmp_ls.write_text(json.dumps(local_state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_ls, local_state_path)

    bindings = state.setdefault("account_ego_profiles", {})
    if not isinstance(bindings, dict):
        bindings = {}
        state["account_ego_profiles"] = bindings
    bindings[acc_clean] = dir_name

    return {
        "ok": True,
        "account_id": acc_clean,
        "ego_profile_id": dir_name,
        "display_name": label,
        "profile_path": str(profile_dir),
    }


def _resolve_ego_app_bundle(app_path: Optional[Path] = None) -> Path:
    candidates: List[Path] = []
    if app_path is not None:
        candidates.append(Path(app_path))
    else:
        candidates.extend(DEFAULT_EGO_APP_CANDIDATES)
    for cand in candidates:
        if cand.exists():
            return cand
    raise FileNotFoundError("未找到本机 Ego 浏览器应用包 (/Applications/ego lite.app)")


def _resolve_ego_launch_command(app_bundle: Path, profile_dir: str) -> List[str]:
    """
    优先直接调用 .app/Contents/MacOS/<CFBundleExecutable> --profile-directory=<dir>，
    确保 Ego 已在运行时也能精准拉起指定 Profile 窗口；找不到二进制时降级到 open -na。
    """
    executable_name = "ego lite"
    info_plist = app_bundle / "Contents" / "Info.plist"
    if info_plist.is_file():
        try:
            with open(info_plist, "rb") as f:
                pl = plistlib.load(f)
            if isinstance(pl, dict) and isinstance(pl.get("CFBundleExecutable"), str):
                executable_name = pl["CFBundleExecutable"].strip() or executable_name
        except Exception:
            pass

    bin_path = app_bundle / "Contents" / "MacOS" / executable_name
    if bin_path.is_file():
        return [str(bin_path), f"--profile-directory={profile_dir}"]
    return ["open", "-na", str(app_bundle), "--args", f"--profile-directory={profile_dir}"]


def open_ego_profile(
    state: Dict[str, Any],
    acc_id: str,
    ego_root: Optional[Path] = None,
    app_path: Optional[Path] = None,
    launcher: Optional[Callable[[List[str]], Any]] = None,
) -> Dict[str, Any]:
    """以指定账号已绑定的专属 Ego Profile 启动独立浏览器窗口。"""
    acc_clean = (acc_id or "").strip()
    if not acc_clean:
        raise ValueError("账号 ID 不能为空")

    bindings = state.get("account_ego_profiles")
    pdir = bindings.get(acc_clean, "").strip() if isinstance(bindings, dict) else ""
    if not pdir:
        raise ValueError(f"账号 '{acc_clean}' 尚未绑定专属 Ego Profile")

    profiles = list_ego_profiles(state=state, ego_root=ego_root)
    target = next((p for p in profiles if p["dir_name"] == pdir), None)
    if target is None:
        raise ValueError(f"账号 '{acc_clean}' 绑定的 Ego Profile 不存在: {pdir}")

    app_bundle = _resolve_ego_app_bundle(app_path=app_path)
    cmd = _resolve_ego_launch_command(app_bundle, pdir)

    if launcher is not None:
        launcher(cmd)
    else:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    return {
        "ok": True,
        "account_id": acc_clean,
        "ego_profile_id": pdir,
        "display_name": target["display_name"],
        "is_mixed": target["is_mixed"],
        "app_path": str(app_bundle),
        "command": cmd,
    }


def set_watch_lock(
    state: Dict[str, Any],
    acc_id: str,
    hours: float = 48.0,
    reason: str = "",
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """
    设置或解除账号级高敏操作观察锁（默认 48 小时）。
    hours <= 0 时立即解除观察锁。
    """
    acc_clean = (acc_id or "").strip()
    if not acc_clean:
        raise ValueError("账号 ID 不能为空")

    try:
        hours_val = float(hours)
    except (TypeError, ValueError):
        raise ValueError(f"无效的观察锁小时数: {hours}")

    locks = state.setdefault("account_watch_locks", {})
    if not isinstance(locks, dict):
        locks = {}
        state["account_watch_locks"] = locks

    if hours_val <= 0:
        locks.pop(acc_clean, None)
        return {
            "ok": True,
            "account_id": acc_clean,
            "active": False,
            "remaining_hours": 0.0,
            "reason": "",
        }

    clamped_hours = min(hours_val, _MAX_WATCH_LOCK_HOURS)
    now = float(now_ts) if now_ts is not None else time.time()
    until_ts = round(now + clamped_hours * 3600.0, 2)
    clean_reason = (reason or "").strip()[:200]
    entry = {
        "until_ts": until_ts,
        "hours": round(clamped_hours, 2),
        "reason": clean_reason,
        "created_ts": round(now, 2),
    }
    locks[acc_clean] = entry

    return {
        "ok": True,
        "account_id": acc_clean,
        "active": True,
        "until_ts": until_ts,
        "hours": entry["hours"],
        "remaining_hours": round(clamped_hours, 2),
        "reason": clean_reason,
        "created_ts": entry["created_ts"],
    }


def get_active_watch_locks(
    state: Dict[str, Any],
    now_ts: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """纯只读返回当前仍处于有效观察期内的账号锁及其剩余小时数。"""
    raw_locks = state.get("account_watch_locks")
    if not isinstance(raw_locks, dict):
        return {}

    now = float(now_ts) if now_ts is not None else time.time()
    active: Dict[str, Dict[str, Any]] = {}

    for acc_id, raw_entry in raw_locks.items():
        if not isinstance(acc_id, str) or not acc_id.strip():
            continue
        if not isinstance(raw_entry, dict):
            continue
        until_ts = raw_entry.get("until_ts")
        if not isinstance(until_ts, (int, float)):
            continue
        remaining_sec = float(until_ts) - now
        if remaining_sec <= 0:
            continue
        hours_val = raw_entry.get("hours")
        created_ts = raw_entry.get("created_ts")
        active[acc_id.strip()] = {
            "until_ts": float(until_ts),
            "hours": float(hours_val) if isinstance(hours_val, (int, float)) else round(remaining_sec / 3600.0, 2),
            "reason": str(raw_entry.get("reason") or ""),
            "created_ts": float(created_ts) if isinstance(created_ts, (int, float)) else 0.0,
            "remaining_seconds": round(remaining_sec, 1),
            "remaining_hours": round(remaining_sec / 3600.0, 2),
        }

    return active


def check_watch_lock(
    state: Dict[str, Any],
    acc_id: str,
    now_ts: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """查询单个账号是否处于观察期内，供切号前二次确认拦截使用。"""
    acc_clean = (acc_id or "").strip()
    if not acc_clean:
        return None
    return get_active_watch_locks(state, now_ts=now_ts).get(acc_clean)


def _read_defaults_key(bundle_id: str, key: str) -> str:
    try:
        proc = subprocess.run(
            ["/usr/bin/defaults", "read", bundle_id, key],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip().lower()
        return "unset"
    except Exception:
        return "error"


def _check_browser_policy(browser_key: str) -> Dict[str, Any]:
    bundle_id = DEFAULT_BROWSER_BUNDLE_IDS.get(browser_key, "")
    if not bundle_id:
        return {"doh_mode": "unset", "doh_ok": False, "quic_allowed": "unset", "quic_ok": False}
    doh = _read_defaults_key(bundle_id, "DnsOverHttpsMode")
    quic = _read_defaults_key(bundle_id, "QuicAllowed")
    return {
        "doh_mode": doh,
        "doh_ok": doh == "off",
        "quic_allowed": quic,
        "quic_ok": quic in ("0", "false", "no"),
    }


def _resolve_browser_app_bundle(browser_key: str, app_path: Optional[Path] = None) -> Optional[Path]:
    candidates: List[Path] = []
    if app_path is not None:
        candidates.append(Path(app_path))
    else:
        candidates.extend(DEFAULT_BROWSER_APP_CANDIDATES.get(browser_key, ()))
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def bind_tabbit_account(state: Dict[str, Any], email: str) -> Dict[str, Any]:
    """设置或清除 Tabbit Browser 专职绑定的日常主力 2 号邮箱。"""
    cleaned = (email or "").strip().lower()
    if not cleaned or cleaned in ("clear", "none", "unbind"):
        state["tabbit_account"] = ""
        return {"ok": True, "tabbit_account": ""}
    if not _EMAIL_STR_RE.match(cleaned):
        raise ValueError(f"无效的邮箱地址: {email}")
    if cleaned == CHROME_PRIMARY_EMAIL:
        raise ValueError(f"{CHROME_PRIMARY_EMAIL} 已专职分配给 Google Chrome（主力 1 号），请为 Tabbit 选择其他主力 2 号")
    state["tabbit_account"] = cleaned
    return {"ok": True, "tabbit_account": cleaned}


def open_browser_app(
    browser: str,
    profile_dir: str = "",
    app_path: Optional[Path] = None,
    launcher: Optional[Callable[[List[str]], Any]] = None,
) -> Dict[str, Any]:
    """直接拉起指定浏览器（chrome / tabbit / ego）并锁定 --profile-directory。"""
    b_key = (browser or "").strip().lower()
    if b_key not in DEFAULT_BROWSER_APP_CANDIDATES:
        raise ValueError(f"不支持的浏览器标识: {browser}（仅支持 chrome / tabbit / ego）")

    pdir = (profile_dir or "").strip()
    if pdir and ("/" in pdir or "\\" in pdir or pdir in (".", "..")):
        raise ValueError(f"非法的 Profile 目录名: {profile_dir}")

    app_bundle = _resolve_browser_app_bundle(b_key, app_path=app_path)
    if app_bundle is None:
        raise FileNotFoundError(f"未在本机找到 {b_key} 浏览器应用包")

    if pdir:
        cmd = _resolve_ego_launch_command(app_bundle, pdir)
    else:
        cmd = ["open", "-a", str(app_bundle)]

    if launcher is not None:
        launcher(cmd)
    else:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    return {
        "ok": True,
        "browser": b_key,
        "profile_dir": pdir,
        "app_path": str(app_bundle),
        "command": cmd,
    }


def get_browser_matrix(
    state: Dict[str, Any],
    browser_roots: Optional[Dict[str, Tuple[str, Path]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """一次性返回 Chrome / Tabbit / ego lite 3 浏览器分工矩阵、混登状态与 DoH/QUIC 策略。"""
    roots = browser_roots if browser_roots is not None else DEFAULT_BROWSER_ROOTS
    tabbit_acc = str(state.get("tabbit_account") or "").strip().lower()

    reverse_ego_bind: Dict[str, str] = {}
    raw_bindings = state.get("account_ego_profiles")
    if isinstance(raw_bindings, dict):
        for acc_id, pdir in raw_bindings.items():
            if isinstance(acc_id, str) and isinstance(pdir, str) and pdir.strip():
                reverse_ego_bind[pdir.strip()] = acc_id.strip()

    meta_defs = [
        ("chrome", "Google Chrome", "日常主力 1 号", "专职日常主力 1 号，永远单号独占", CHROME_PRIMARY_EMAIL, "Default"),
        ("tabbit", "Tabbit Browser", "日常主力 2 号", "专职日常主力 2 号，永远单号独占", tabbit_acc, "Default"),
        ("ego", "ego lite", "反重力 / AI 账号池", "承接其余反重力账号，严格 1 对 1 隔离", "1-to-1 独立 Profile 池", ""),
    ]

    browsers_out: List[Dict[str, Any]] = []
    for b_key, default_label, role_title, role_desc, assigned, default_pdir in meta_defs:
        label, root_path = roots.get(b_key, (default_label, Path("/nonexistent")))
        profiles = scan_browser_profiles(b_key, label, Path(root_path)) if Path(root_path).is_dir() else []
        for p in profiles:
            p["bound_account_id"] = reverse_ego_bind.get(p["dir_name"], "") if b_key == "ego" else ""

        mixed_cnt = sum(1 for p in profiles if p["is_mixed"])
        installed = _resolve_browser_app_bundle(b_key) is not None or Path(root_path).is_dir()
        policy = _check_browser_policy(b_key)

        if not installed:
            st, st_text = "warn", "未安装"
        elif mixed_cnt > 0:
            st, st_text = "error", f"混登预警 ({mixed_cnt})"
        elif b_key == "tabbit" and not tabbit_acc:
            st, st_text = "warn", "待指定主力 2 号"
        elif not policy["doh_ok"]:
            st, st_text = "warn", "DoH 未关闭"
        else:
            st, st_text = "ok", "单号独占" if b_key != "ego" else "1-to-1 隔离正常"

        browsers_out.append({
            "browser": b_key,
            "label": label,
            "role_title": role_title,
            "role_desc": role_desc,
            "installed": installed,
            "assigned_account": assigned,
            "default_profile_dir": default_pdir if profiles else "",
            "status": st,
            "status_text": st_text,
            "mixed_count": mixed_cnt,
            "profile_count": len(profiles),
            "policy": policy,
            "profiles": profiles,
        })

    return {
        "ok": True,
        "tabbit_account": tabbit_acc,
        "browsers": browsers_out,
        "watch_locks": get_active_watch_locks(state, now_ts=now_ts),
    }
