#!/usr/bin/env python3
"""
AGY Switch — M5 (arm64) -> 黑苹果 (x86_64) CLI 一键增量同步脚本（零第三方依赖，可单文件带走）

安全红线：
1. 严格拒收草案（status != "approved"）、混批（snapshot_id 不一致）与 SHA-256 校验和不符的清单包。
2. 严禁跨架构二进制拷贝；全部通过目标机原生 brew / npm -g / uv tool 安装，并执行 `file -L` 架构核验。
3. 严格禁止安装或执行任何 `codex` 相关包或命令。
4. 默认只读 `--dry-run`；仅显式传入 `--apply` 时执行原生安装命令。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


FORBIDDEN_KEYWORDS = ("codex",)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_forbidden(name: str) -> bool:
    low = str(name or "").strip().lower()
    return any(k in low for k in FORBIDDEN_KEYWORDS)


def _read_json(path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    if not path.is_file():
        return (None, "missing")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return (None, "invalid_schema")
        return (data, "ok")
    except Exception:
        return (None, "invalid_json")


def validate_approved_bundle(
    manifest_dir: Path,
    manifest_filename: str = "cli-manifest.approved.json",
) -> Dict[str, Any]:
    """强门禁验签：校验 approved 状态、三方 snapshot_id 一致性与文件 SHA-256。"""
    marker_path = manifest_dir / "latest-snapshot.json"
    inv_path = manifest_dir / "cli-inventory.json"
    man_path = manifest_dir / manifest_filename

    marker, ms = _read_json(marker_path)
    if ms != "ok" or marker is None:
        return {"ok": False, "status": f"rejected(marker_{ms})", "reason": f"无法读取 {marker_path}"}
    inv, is_ = _read_json(inv_path)
    if is_ != "ok" or inv is None:
        return {"ok": False, "status": f"rejected(inventory_{is_})", "reason": f"无法读取 {inv_path}"}
    man, fs = _read_json(man_path)
    if fs != "ok" or man is None:
        return {"ok": False, "status": f"rejected(manifest_{fs})", "reason": f"无法读取 {man_path}"}

    if str(man.get("status") or "") != "approved" or str(marker.get("status") or "") != "approved":
        return {
            "ok": False,
            "status": "rejected(draft_not_approved)",
            "reason": "拒绝同步未批准草案，请先在 M5 上运行 --cli-approve-cli-manifest",
        }

    s_marker = str(marker.get("snapshot_id") or "")
    s_inv = str(inv.get("snapshot_id") or "")
    s_man = str(man.get("snapshot_id") or "")
    if not s_marker or not (s_marker == s_inv == s_man):
        return {
            "ok": False,
            "status": "rejected(mixed_batch_snapshot_mismatch)",
            "reason": f"三文件 snapshot_id 不一致: marker={s_marker}, inv={s_inv}, man={s_man}",
        }

    files_meta = marker.get("files") if isinstance(marker.get("files"), dict) else {}
    for fname, fpath in (("cli-inventory.json", inv_path), (manifest_filename, man_path)):
        expected = str(((files_meta.get(fname) or {}).get("sha256")) or "")
        actual = _sha256_file(fpath)
        if not expected or expected != actual:
            return {
                "ok": False,
                "status": "rejected(sha256_mismatch)",
                "reason": f"{fname} 校验和不匹配",
            }

    return {
        "ok": True,
        "status": "verified",
        "snapshot_id": s_marker,
        "manifest": man,
    }


def detect_host_env(arch_override: str = "") -> Dict[str, Any]:
    arch = (arch_override or platform.machine() or "").strip().lower()
    expected_brew_prefix = "/usr/local" if arch == "x86_64" else "/opt/homebrew"
    brew_bin = shutil.which("brew") or (
        f"{expected_brew_prefix}/bin/brew" if Path(f"{expected_brew_prefix}/bin/brew").is_file() else ""
    )
    npm_bin = shutil.which("npm") or ""
    uv_bin = shutil.which("uv") or ""
    return {
        "arch": arch,
        "expected_brew_prefix": expected_brew_prefix,
        "brew_bin": brew_bin,
        "npm_bin": npm_bin,
        "uv_bin": uv_bin,
    }


def _run_cmd(cmd: List[str], timeout: int = 30) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.returncode, r.stdout or "", r.stderr or "")
    except Exception as exc:
        return (-1, "", str(exc))


def probe_local_installed(env: Dict[str, Any]) -> Dict[str, Any]:
    """只读探测本机已安装的 brew / npm -g / uv tool 版本表。"""
    brew_installed: Dict[str, str] = {}
    if env.get("brew_bin"):
        rc, out, _ = _run_cmd([env["brew_bin"], "list", "--formula", "--versions"], timeout=25)
        if out.strip():
            for line in out.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and not line.startswith("Error:"):
                    brew_installed[parts[0]] = parts[-1]

    npm_installed: Dict[str, str] = {}
    if env.get("npm_bin"):
        rc, out, _ = _run_cmd([env["npm_bin"], "list", "-g", "--depth=0", "--json"], timeout=25)
        if out.strip():
            try:
                parsed = json.loads(out)
                deps = parsed.get("dependencies") if isinstance(parsed, dict) else {}
                if isinstance(deps, dict):
                    for pkg, info in deps.items():
                        if isinstance(info, dict):
                            npm_installed[pkg] = str(info.get("version") or "")
            except Exception:
                pass

    uv_installed: Dict[str, str] = {}
    if env.get("uv_bin"):
        rc, out, _ = _run_cmd([env["uv_bin"], "tool", "list"], timeout=20)
        if rc == 0:
            for line in out.splitlines():
                if line.startswith("-") or line.startswith(" ") or not line.strip():
                    continue
                m = re.match(r"^([A-Za-z0-9._-]+)\s+v?([^\s]+)", line.strip())
                if m:
                    uv_installed[m.group(1).lower()] = m.group(2)

    return {
        "brew": brew_installed,
        "npm": npm_installed,
        "uv": uv_installed,
    }


def check_binary_arch(binary_name: str, host_arch: str) -> str:
    """用 `file -L` 检查二进制架构是否匹配本机，防止跨架构误拷。"""
    if _is_forbidden(binary_name):
        return "blocked_forbidden"
    path = shutil.which(binary_name)
    if not path:
        return "missing"
    rc, out, _ = _run_cmd(["/usr/bin/file", "-L", path], timeout=10)
    if rc != 0:
        return "unknown"
    low = out.lower()
    if "script" in low or "text" in low:
        return "script_arch_independent"
    if host_arch == "x86_64":
        if "x86_64" in low:
            return "native_x86_64"
        if "arm64" in low:
            return "arch_mismatch_arm64_on_intel"
    elif host_arch == "arm64":
        if "arm64" in low:
            return "native_arm64"
        if "x86_64" in low:
            return "rosetta_x86_64_on_arm64"
    return "ok"


def build_sync_plan(
    manifest: Dict[str, Any],
    env: Dict[str, Any],
    installed: Dict[str, Any],
    only: Optional[str] = None,
    include_upgrade: bool = False,
) -> Dict[str, Any]:
    """根据批准清单与本机现状生成增量同步计划（纯计算，零副作用）。"""
    actions: List[Dict[str, Any]] = []
    aligned: List[Dict[str, Any]] = []
    skipped_forbidden: List[str] = []
    manual_standalone: List[Dict[str, Any]] = []

    categories = {only} if only else {"brew", "npm", "uv", "standalone"}

    # 1. Homebrew 通用 formula
    if "brew" in categories:
        for item in manifest.get("brew_common") or []:
            formula = str(item.get("formula") or "").strip()
            binary = str(item.get("binary") or formula).strip()
            if not formula:
                continue
            if _is_forbidden(formula) or _is_forbidden(binary):
                skipped_forbidden.append(formula)
                continue
            cur_ver = (installed.get("brew") or {}).get(formula, "")
            if not cur_ver and not env.get("_skip_binary_fallback"):
                # 若目标二进制已在 PATH 中且架构兼容（如系统自带 jq 或 cask/npm 提供的 gemini/orca），避免重复装 brew 冲突
                b_state = check_binary_arch(binary, env.get("arch") or "")
                if b_state in ("native_x86_64", "native_arm64", "script_arch_independent", "ok"):
                    cur_ver = f"present({b_state})"
            if not cur_ver:
                actions.append({
                    "category": "brew",
                    "name": formula,
                    "binary": binary,
                    "action": "install",
                    "target_version": str(item.get("verified_version") or ""),
                    "command": [env.get("brew_bin") or "brew", "install", formula],
                })
            else:
                aligned.append({"category": "brew", "name": formula, "current_version": cur_ver})

    # 2. npm 全局包
    if "npm" in categories:
        for item in manifest.get("npm_global") or []:
            pkg = str(item.get("package") or "").strip()
            ver = str(item.get("version") or "").strip()
            if not pkg:
                continue
            if _is_forbidden(pkg):
                skipped_forbidden.append(pkg)
                continue
            cur_ver = (installed.get("npm") or {}).get(pkg, "")
            spec = f"{pkg}@{ver}" if ver else pkg
            if not cur_ver:
                actions.append({
                    "category": "npm",
                    "name": pkg,
                    "action": "install",
                    "target_version": ver,
                    "command": [env.get("npm_bin") or "npm", "install", "-g", spec],
                })
            elif include_upgrade and ver and cur_ver != ver:
                actions.append({
                    "category": "npm",
                    "name": pkg,
                    "action": "upgrade",
                    "current_version": cur_ver,
                    "target_version": ver,
                    "command": [env.get("npm_bin") or "npm", "install", "-g", spec],
                })
            else:
                aligned.append({"category": "npm", "name": pkg, "current_version": cur_ver})

    # 3. uv tool
    if "uv" in categories:
        for item in manifest.get("uv_tools") or []:
            pkg = str(item.get("package") or "").strip()
            ver = str(item.get("version") or "").strip()
            if not pkg:
                continue
            if _is_forbidden(pkg):
                skipped_forbidden.append(pkg)
                continue
            cur_ver = (installed.get("uv") or {}).get(pkg.lower(), "")
            spec = f"{pkg}=={ver}" if ver else pkg
            if not cur_ver:
                actions.append({
                    "category": "uv",
                    "name": pkg,
                    "action": "install",
                    "target_version": ver,
                    "command": [env.get("uv_bin") or "uv", "tool", "install", spec],
                })
            elif include_upgrade and ver and cur_ver != ver:
                actions.append({
                    "category": "uv",
                    "name": pkg,
                    "action": "upgrade",
                    "current_version": cur_ver,
                    "target_version": ver,
                    "command": [env.get("uv_bin") or "uv", "tool", "install", "--force", spec],
                })
            else:
                aligned.append({"category": "uv", "name": pkg, "current_version": cur_ver})

    # 4. 独立官方 CLI（仅状态核验，不盲装）
    if "standalone" in categories:
        for item in manifest.get("standalone_clis") or []:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            if _is_forbidden(name):
                skipped_forbidden.append(name)
                continue
            arch_state = check_binary_arch(name, env.get("arch") or "")
            manual_standalone.append({
                "name": name,
                "target_version": str(item.get("verified_version") or ""),
                "source": str(item.get("source") or "official-installer"),
                "local_arch_state": arch_state,
            })

    return {
        "actions": actions,
        "aligned": aligned,
        "skipped_forbidden": skipped_forbidden,
        "manual_standalone": manual_standalone,
    }


def execute_sync_plan(plan: Dict[str, Any], dry_run: bool = True) -> Dict[str, Any]:
    """执行同步计划（dry_run=True 时严格零写入）。"""
    results: List[Dict[str, Any]] = []
    succeeded = 0
    failed = 0
    if dry_run:
        return {
            "dry_run": True,
            "executed_count": 0,
            "succeeded": 0,
            "failed": 0,
            "results": [],
        }

    for act in plan.get("actions") or []:
        cmd = list(act.get("command") or [])
        if not cmd or any(_is_forbidden(tok) for tok in cmd):
            failed += 1
            results.append({"name": act.get("name"), "ok": False, "error": "blocked_forbidden"})
            continue
        rc, out, err = _run_cmd(cmd, timeout=180)
        ok = rc == 0
        if ok:
            succeeded += 1
        else:
            failed += 1
        results.append({
            "category": act.get("category"),
            "name": act.get("name"),
            "action": act.get("action"),
            "ok": ok,
            "exit_code": rc,
            "error_tail": (err or out)[-240:] if not ok else "",
        })

    return {
        "dry_run": False,
        "executed_count": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AGY Switch 黑苹果 (x86_64) CLI 增量同步工具（默认 --dry-run）")
    parser.add_argument(
        "--manifest-dir",
        default=str(Path.home() / ".agy-switch" / "manifests"),
        help="已批准清单目录（含 latest-snapshot.json / cli-inventory.json / cli-manifest.approved.json）",
    )
    parser.add_argument("--only", choices=["brew", "npm", "uv", "standalone"], default=None, help="仅同步某一类工具链")
    parser.add_argument("--upgrade", action="store_true", help="不仅安装缺失项，同时将版本落后项升级到清单版本")
    parser.add_argument("--apply", action="store_true", help="显式确认执行本机原生安装（不加此参数严格只读预览）")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON 报告")
    args = parser.parse_args(argv)

    mdir = Path(args.manifest_dir).expanduser()
    check = validate_approved_bundle(mdir)
    if not check["ok"]:
        if args.json:
            print(json.dumps(check, ensure_ascii=False, indent=2))
        else:
            print(f"❌ 清单验签失败 [{check['status']}]: {check.get('reason', '')}", file=sys.stderr)
        return 2

    env = detect_host_env()
    installed = probe_local_installed(env)
    plan = build_sync_plan(
        check["manifest"],
        env,
        installed,
        only=args.only,
        include_upgrade=bool(args.upgrade),
    )
    exec_res = execute_sync_plan(plan, dry_run=not args.apply)

    report = {
        "ok": exec_res["failed"] == 0,
        "dry_run": not args.apply,
        "snapshot_id": check["snapshot_id"],
        "host_arch": env["arch"],
        "expected_brew_prefix": env["expected_brew_prefix"],
        "summary": {
            "aligned_count": len(plan["aligned"]),
            "pending_actions_count": len(plan["actions"]),
            "manual_standalone_count": len(plan["manual_standalone"]),
            "skipped_forbidden_count": len(plan["skipped_forbidden"]),
            "executed_succeeded": exec_res["succeeded"],
            "executed_failed": exec_res["failed"],
        },
        "actions": plan["actions"],
        "manual_standalone": plan["manual_standalone"],
        "execution": exec_res,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mode = "DRY-RUN 只读预览" if not args.apply else "APPLY 正式执行"
        print(f"=== AGY Switch CLI 跨机同步 ({mode}) ===")
        print(f"快照批次: {report['snapshot_id']} | 本机架构: {env['arch']} | Brew 前缀: {env['expected_brew_prefix']}")
        print(
            f"已对齐: {len(plan['aligned'])} 项 | 待操作: {len(plan['actions'])} 项 | "
            f"独立 CLI 核验: {len(plan['manual_standalone'])} 项 | 已拦截禁项: {len(plan['skipped_forbidden'])} 项"
        )
        if plan["actions"]:
            print("\n待同步清单:")
            for a in plan["actions"]:
                print(f"  - [{a['category']}] {a['action']} {a['name']} -> {a.get('target_version', '')}")
        if plan["manual_standalone"]:
            print("\n官方独立 CLI 本机架构核验:")
            for s in plan["manual_standalone"]:
                print(f"  - {s['name']:14s} target={s['target_version']:24s} local={s['local_arch_state']}")
        if args.apply:
            print(f"\n执行结果: 成功 {exec_res['succeeded']} 项 / 失败 {exec_res['failed']} 项")
        elif plan["actions"]:
            print("\n提示: 确认以上计划无误后，追加 `--apply` 执行本机原生安装。")

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
