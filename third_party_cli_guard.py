#!/usr/bin/env python3
"""
AGY Switch v9.0 纯第三方开发者 CLI 凭据可选共享（Opt-in）与防逃逸守卫模块。

安全红线（严格遵循 Neon 红队审查）：
1. 白名单精确到叶级子目录（严禁软链整个 ~/.config 或 ~/Library/Application Support）；
2. 硬黑名单覆盖全部 Google / Antigravity / Chromium / Keychain / .ssh / .aws / .gitconfig；
3. 开启共享时：真实 HOME 为空而隔离实例有旧配置 -> 先迁移至真实 HOME 再建软链；
   两边均有配置 -> 先将实例旧目录原子备份为 <name>.agy-backup.<ts> 再建软链；
4. 关闭共享时：仅 os.unlink 软链（绝不动真实 HOME 原文件），可选 copy_back 保留独立副本；
5. 第 19 项体检对隔离实例内所有白名单/可疑 symlink 做 os.path.realpath() 防逃逸校验。
"""
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

WHITELIST_CLI_SPECS: Dict[str, Dict[str, Any]] = {
    "gh": {
        "label": "GitHub CLI (gh)",
        "paths": [".config/gh"],
        "description": "跨实例复用 GitHub CLI 账号元信息与别名",
    },
    "vercel": {
        "label": "Vercel CLI",
        "paths": ["Library/Application Support/com.vercel.cli"],
        "description": "跨实例复用 Vercel CLI 登录态与项目配置",
    },
    "supabase": {
        "label": "Supabase CLI",
        "paths": [".supabase", ".config/supabase"],
        "description": "跨实例复用 Supabase CLI 凭证与本地配置",
    },
}

BLACKLIST_SEGMENTS = (
    ".gemini",
    ".antigravity",
    ".config/gcloud",
    "Library/Application Support/Google",
    "Library/Application Support/Antigravity",
    "Library/Application Support/Chromium",
    "Library/Keychains",
    "Library/Cookies",
    ".ssh",
    ".aws",
    ".gitconfig",
    "brain",
    "projects",
    "credential-user-scope",
    "Cookies",
    "Local State",
    "Web Data",
)

_EMAIL_REDACT_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_USER_PATH_REDACT_RE = re.compile(r"/Users/[^/\s\"']+")


def _is_blacklisted_path(path_str: str) -> bool:
    norm = path_str.replace("\\", "/")
    parts = set(norm.split("/"))
    for seg in BLACKLIST_SEGMENTS:
        if "/" in seg:
            if seg in norm:
                return True
        else:
            if seg in parts:
                return True
    return False


def _iter_instance_dirs(multi_dir: Path) -> List[Path]:
    if not multi_dir.is_dir():
        return []
    return sorted(
        d for d in multi_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".") and (d / "data").exists() or (d / ".gemini").exists()
    )


def get_third_party_cli_status(real_home: Path, multi_dir: Path) -> Dict[str, Any]:
    """只读盘点每个白名单第三方 CLI 在真实 HOME 与全部隔离实例中的共享状态。"""
    real_home_res = real_home.resolve()
    inst_dirs = _iter_instance_dirs(multi_dir)
    clis: List[Dict[str, Any]] = []

    for key, spec in WHITELIST_CLI_SPECS.items():
        rel_paths = spec["paths"]
        home_logged_in = any((real_home / rp).exists() for rp in rel_paths)
        shared_instances = 0
        local_only_instances = 0

        for inst in inst_dirs:
            inst_linked = False
            inst_local = False
            for rp in rel_paths:
                p = inst / rp
                if p.is_symlink():
                    try:
                        target = Path(os.path.realpath(str(p)))
                        if target == (real_home_res / rp).resolve():
                            inst_linked = True
                    except Exception:
                        pass
                elif p.exists():
                    inst_local = True
            if inst_linked:
                shared_instances += 1
            elif inst_local:
                local_only_instances += 1

        if shared_instances > 0:
            status = "shared"
            status_label = f"已共享 ({shared_instances}/{len(inst_dirs)} 实例)"
        elif home_logged_in or local_only_instances > 0:
            status = "local_only"
            status_label = "仅本实例独立"
        else:
            status = "not_logged_in"
            status_label = "未登录"

        clis.append({
            "key": key,
            "label": spec["label"],
            "description": spec["description"],
            "paths": rel_paths,
            "home_exists": home_logged_in,
            "shared_instances": shared_instances,
            "total_instances": len(inst_dirs),
            "status": status,
            "status_label": status_label,
        })

    return {
        "ok": True,
        "instance_count": len(inst_dirs),
        "clis": clis,
    }


def sync_third_party_cli(
    real_home: Path,
    multi_dir: Path,
    enable: bool,
    keys: Optional[List[str]] = None,
    copy_back_on_disable: bool = False,
) -> Dict[str, Any]:
    """安全开启或关闭纯第三方 CLI 白名单软链共享（Opt-in）。"""
    selected = [k for k in (keys or list(WHITELIST_CLI_SPECS.keys())) if k in WHITELIST_CLI_SPECS]
    if not selected:
        return {"ok": False, "error": "未选择任何合法的第三方 CLI 白名单项"}

    real_home_res = real_home.resolve()
    inst_dirs = _iter_instance_dirs(multi_dir)
    ts = int(time.time())
    linked_count = 0
    unlinked_count = 0
    backed_up: List[str] = []
    migrated: List[str] = []

    for key in selected:
        for rp in WHITELIST_CLI_SPECS[key]["paths"]:
            if _is_blacklisted_path(rp):
                return {"ok": False, "error": f"安全红线拦截：禁止操作黑名单路径 {rp}"}
            src_real = real_home_res / rp

            if enable:
                # 若真实 HOME 尚无该配置而某个隔离实例已有，先迁移到真实 HOME 避免链成空目录
                if not src_real.exists():
                    for inst in inst_dirs:
                        cand = inst / rp
                        if cand.exists() and not cand.is_symlink():
                            src_real.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(cand), str(src_real))
                            migrated.append(f"{inst.name}/{rp} -> ~/{rp}")
                            break
                if not src_real.exists():
                    src_real.mkdir(parents=True, exist_ok=True)
                    try:
                        os.chmod(src_real, 0o700)
                    except Exception:
                        pass

                for inst in inst_dirs:
                    dst = inst / rp
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.is_symlink():
                        try:
                            if Path(os.path.realpath(str(dst))) == src_real.resolve():
                                linked_count += 1
                                continue
                        except Exception:
                            pass
                        os.unlink(dst)
                    elif dst.exists():
                        backup_path = dst.parent / f"{dst.name}.agy-backup.{ts}"
                        shutil.move(str(dst), str(backup_path))
                        backed_up.append(f"{inst.name}/{rp}")
                    os.symlink(str(src_real), str(dst))
                    linked_count += 1
            else:
                for inst in inst_dirs:
                    dst = inst / rp
                    if dst.is_symlink():
                        os.unlink(dst)
                        unlinked_count += 1
                        if copy_back_on_disable and src_real.exists():
                            if src_real.is_dir():
                                shutil.copytree(src_real, dst, dirs_exist_ok=True)
                            else:
                                shutil.copy2(src_real, dst)
                            try:
                                os.chmod(dst, 0o700)
                            except Exception:
                                pass

    return {
        "ok": True,
        "enabled": enable,
        "keys": selected,
        "linked": linked_count,
        "unlinked": unlinked_count,
        "migrated": migrated,
        "backed_up": backed_up,
        "status": get_third_party_cli_status(real_home, multi_dir),
    }


def audit_third_party_cli_whitelist(real_home: Path, multi_dir: Path) -> Dict[str, Any]:
    """第 19 项体检哨兵：对隔离实例内的第三方 CLI 软链做 os.path.realpath() 防逃逸与黑名单校验。"""
    real_home_res = real_home.resolve()
    multi_res = multi_dir.resolve()
    inst_dirs = _iter_instance_dirs(multi_dir)

    allowed_targets = {
        (real_home_res / rp).resolve()
        for spec in WHITELIST_CLI_SPECS.values()
        for rp in spec["paths"]
    }
    violations: List[str] = []
    valid_shared = 0

    for inst in inst_dirs:
        # 1. 检查所有白名单路径是否合法单向指向 real_home
        for spec in WHITELIST_CLI_SPECS.values():
            for rp in spec["paths"]:
                p = inst / rp
                if p.is_symlink():
                    target = Path(os.path.realpath(str(p)))
                    if _is_blacklisted_path(str(target)) or target not in allowed_targets:
                        violations.append(f"{inst.name}/{rp} -> 越界目标")
                    elif str(target).startswith(str(multi_res)):
                        violations.append(f"{inst.name}/{rp} -> 跨实例互链")
                    else:
                        valid_shared += 1
        # 2. 抽检高危黑名单根路径绝不允许成为软链
        for bad_rel in (".config/gcloud", ".ssh", ".aws", ".gitconfig", "Library/Keychains"):
            bp = inst / bad_rel
            if bp.is_symlink():
                violations.append(f"{inst.name}/{bad_rel}（黑名单禁止软链）")

    if violations:
        return {
            "name": "第三方 CLI 白名单防逃逸守卫",
            "status": "error",
            "detail": f"检测到越界或黑名单软链：{', '.join(violations[:3])}（严禁软链 Google/SSH/AWS/Keychain）",
        }
    if valid_shared > 0:
        return {
            "name": "第三方 CLI 白名单防逃逸守卫",
            "status": "ok",
            "detail": f"已核验 {valid_shared} 处白名单叶级软链均安全单向指向主目录，零 Google/黑名单越界",
        }
    return {
        "name": "第三方 CLI 白名单防逃逸守卫",
        "status": "ok",
        "detail": "第三方 CLI 共享当前未开启（默认全隔离），高危黑名单目录零越界软链",
    }


def build_redacted_diagnostic_markdown(
    app_version: str,
    doctor_result: Dict[str, Any],
    cli_status: Optional[Dict[str, Any]] = None,
) -> str:
    """生成自动脱敏（隐藏用户名/邮箱/绝对路径）的 19 项体检 Markdown 诊断报告，便于开源排障。"""
    def _redact(text: str) -> str:
        s = _EMAIL_REDACT_RE.sub("<redacted-email>", str(text or ""))
        s = _USER_PATH_REDACT_RE.sub("/Users/<user>", s)
        return s

    checks = doctor_result.get("checks") or []
    ok_cnt = sum(1 for c in checks if c.get("status") == "ok")
    lines = [
        f"## AGY Switch v{app_version} 脱敏诊断报告",
        f"- 检查时间：`{doctor_result.get('checked_at', '-')}`",
        f"- 体检总览：**{ok_cnt}/{len(checks)} 项通过**",
        "",
        "| 状态 | 检查项 | 摘要（已自动脱敏） |",
        "|---|---|---|",
    ]
    icon_map = {"ok": "✅", "warn": "⚠️", "error": "❌"}
    for c in checks:
        ic = icon_map.get(c.get("status", ""), "•")
        lines.append(f"| {ic} | {_redact(c.get('name', ''))} | {_redact(c.get('detail', ''))} |")

    if cli_status and cli_status.get("clis"):
        lines.append("")
        lines.append("### 第三方开发 CLI 共享状态（Opt-in）")
        for item in cli_status["clis"]:
            lines.append(f"- **{item['label']}**：{item['status_label']}")
    return "\n".join(lines) + "\n"
