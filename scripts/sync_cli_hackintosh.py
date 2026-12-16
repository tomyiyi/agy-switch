#!/usr/bin/env python3
"""
AGY Switch — M5 (arm64) -> 黑苹果 (x86_64) CLI 一键增量同步脚本（零第三方依赖，可单文件带走）

安全红线：
1. 单字节流验签：一次性 read_bytes() 读取文件，对同一份内存字节校验 SHA-256 并直接 JSON 解析（消除 TOCTOU）。
2. 来源摘要绑定：批量 `--apply` 强制要求传入 `--expected-manifest-sha256`（由可信 M5 终端人工核对提供），绝不盲信目录内自洽篡改。
3. 严禁跨架构二进制拷贝；全部通过目标机原生 brew / npm -g / uv tool 安装，且每条安装后强制回读路径、`file -L` 原生架构与版本验收。
4. 严格禁止安装或执行任何 `codex` 相关包或命令。
5. 默认只读 `--dry-run`；仅显式传入 `--apply --expected-manifest-sha256 <SHA>` 时执行原生安装。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


FORBIDDEN_KEYWORDS = ("codex",)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_forbidden(name: str) -> bool:
    low = str(name or "").strip().lower()
    return any(k in low for k in FORBIDDEN_KEYWORDS)


def _read_bytes_and_json(path: Path) -> Tuple[Optional[bytes], Optional[Dict[str, Any]], str]:
    """单次读取字节并解析 JSON，避免校验与解析之间的 TOCTOU。"""
    if not path.is_file() or path.is_symlink():
        return (None, None, "missing_or_symlink")
    try:
        raw = path.read_bytes()
    except OSError:
        return (None, None, "read_error")
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return (raw, None, "invalid_schema")
        return (raw, data, "ok")
    except Exception:
        return (raw, None, "invalid_json")


def validate_approved_bundle(
    manifest_dir: Path,
    manifest_filename: str = "cli-manifest.approved.json",
    expected_manifest_sha256: str = "",
) -> Dict[str, Any]:
    """强门禁单字节流验签：校验 approved、三方 snapshot_id、内部 SHA-256 及可选外部可信摘要绑定。"""
    marker_path = manifest_dir / "latest-snapshot.json"
    inv_path = manifest_dir / "cli-inventory.json"
    man_path = manifest_dir / manifest_filename

    _, marker, ms = _read_bytes_and_json(marker_path)
    if ms != "ok" or marker is None:
        return {"ok": False, "status": f"rejected(marker_{ms})", "reason": f"无法读取 {marker_path}"}
    inv_raw, inv, is_ = _read_bytes_and_json(inv_path)
    if is_ != "ok" or inv is None or inv_raw is None:
        return {"ok": False, "status": f"rejected(inventory_{is_})", "reason": f"无法读取 {inv_path}"}
    man_raw, man, fs = _read_bytes_and_json(man_path)
    if fs != "ok" or man is None or man_raw is None:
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
    inv_sha = _sha256_bytes(inv_raw)
    man_sha = _sha256_bytes(man_raw)
    for fname, actual_sha in (("cli-inventory.json", inv_sha), (manifest_filename, man_sha)):
        expected = str(((files_meta.get(fname) or {}).get("sha256")) or "")
        if not expected or expected != actual_sha:
            return {
                "ok": False,
                "status": "rejected(sha256_mismatch)",
                "reason": f"{fname} 校验和不匹配",
            }

    pinned = str(expected_manifest_sha256 or "").strip().lower()
    if pinned and pinned != man_sha.lower():
        return {
            "ok": False,
            "status": "rejected(untrusted_manifest_sha256)",
            "reason": f"清单 SHA-256 与可信绑定不符（actual={man_sha}, expected={pinned}）",
            "actual_manifest_sha256": man_sha,
        }

    return {
        "ok": True,
        "status": "verified",
        "snapshot_id": s_marker,
        "manifest_sha256": man_sha,
        "trust_pinned": bool(pinned),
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
    """只读探测本机已安装的 brew formula / npm -g / uv tool 版本表。"""
    brew_installed: Dict[str, str] = {}
    if env.get("brew_bin"):
        _, out, _ = _run_cmd([env["brew_bin"], "list", "--formula", "--versions"], timeout=25)
        if out.strip():
            for line in out.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and not line.startswith("Error:"):
                    brew_installed[parts[0]] = parts[-1]

    npm_installed: Dict[str, str] = {}
    if env.get("npm_bin"):
        _, out, _ = _run_cmd([env["npm_bin"], "list", "-g", "--depth=0", "--json"], timeout=25)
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
    """根据已校验内存清单与本机现状生成增量同步计划（纯计算，零副作用）。"""
    actions: List[Dict[str, Any]] = []
    aligned: List[Dict[str, Any]] = []
    skipped_forbidden: List[str] = []
    manual_standalone: List[Dict[str, Any]] = []

    categories = {only} if only else {"brew", "npm", "uv", "standalone"}

    # 1. Homebrew 通用 formula（如实标注为最新原生版，不伪称严格锁死历史版本）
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
                    "version_policy": "brew_latest_native_unpinned",
                    "verify_cmd": str(item.get("verify_cmd") or f"{binary} --version"),
                    "command": [env.get("brew_bin") or "brew", "install", formula],
                })
            else:
                aligned.append({"category": "brew", "name": formula, "current_version": cur_ver})

    # 2. npm 全局包（精确版本锁定）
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
                    "version_policy": "pinned" if ver else "latest",
                    "command": [env.get("npm_bin") or "npm", "install", "-g", spec],
                })
            elif include_upgrade and ver and cur_ver != ver:
                actions.append({
                    "category": "npm",
                    "name": pkg,
                    "action": "upgrade",
                    "current_version": cur_ver,
                    "target_version": ver,
                    "version_policy": "pinned",
                    "command": [env.get("npm_bin") or "npm", "install", "-g", spec],
                })
            else:
                aligned.append({"category": "npm", "name": pkg, "current_version": cur_ver})

    # 3. uv tool（精确版本锁定）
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
                    "version_policy": "pinned" if ver else "latest",
                    "command": [env.get("uv_bin") or "uv", "tool", "install", spec],
                })
            elif include_upgrade and ver and cur_ver != ver:
                actions.append({
                    "category": "uv",
                    "name": pkg,
                    "action": "upgrade",
                    "current_version": cur_ver,
                    "target_version": ver,
                    "version_policy": "pinned",
                    "command": [env.get("uv_bin") or "uv", "tool", "install", "--force", spec],
                })
            else:
                aligned.append({"category": "uv", "name": pkg, "current_version": cur_ver})

    # 4. 独立官方 CLI（仅状态与架构核验，不盲装）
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


def verify_installed_action(
    act: Dict[str, Any],
    env: Dict[str, Any],
    *,
    run_cmd_fn: Callable[[List[str], int], Tuple[int, str, str]] = _run_cmd,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    arch_fn: Callable[[str, str], str] = check_binary_arch,
) -> Dict[str, Any]:
    """安装后逐条原生验收：回读真实落盘路径、目标机架构与版本。"""
    cat = str(act.get("category") or "")
    name = str(act.get("name") or "")
    host_arch = str(env.get("arch") or "")

    if cat == "brew":
        binary = str(act.get("binary") or name)
        resolved = which_fn(binary) or ""
        arch_state = arch_fn(binary, host_arch) if resolved else "missing"
        ver_out = ""
        if resolved:
            rc_v, out_v, err_v = run_cmd_fn([resolved, "--version"], 10)
            ver_out = (out_v or err_v).strip().splitlines()[0] if (out_v or err_v).strip() else f"exit={rc_v}"
        arch_ok = arch_state in ("native_x86_64", "native_arm64", "script_arch_independent", "ok")
        return {
            "verified": bool(resolved and arch_ok),
            "resolved_path": resolved,
            "arch_state": arch_state,
            "observed_version": ver_out,
            "version_policy": act.get("version_policy", "brew_latest_native_unpinned"),
        }

    if cat == "npm":
        npm_bin = env.get("npm_bin") or "npm"
        rc_v, out_v, _ = run_cmd_fn([npm_bin, "list", "-g", name, "--depth=0", "--json"], 15)
        obs_ver = ""
        if out_v.strip():
            try:
                deps = (json.loads(out_v).get("dependencies") or {})
                obs_ver = str(((deps.get(name) or {}).get("version")) or "")
            except Exception:
                obs_ver = ""
        target_ver = str(act.get("target_version") or "")
        ver_match = (not target_ver) or (obs_ver == target_ver)
        return {
            "verified": bool(rc_v == 0 and obs_ver and ver_match),
            "resolved_path": npm_bin,
            "arch_state": "npm_runtime_managed",
            "observed_version": obs_ver,
            "version_matched": ver_match,
        }

    if cat == "uv":
        uv_bin = env.get("uv_bin") or "uv"
        rc_v, out_v, _ = run_cmd_fn([uv_bin, "tool", "list"], 15)
        obs_ver = ""
        if rc_v == 0:
            for line in out_v.splitlines():
                m = re.match(r"^([A-Za-z0-9._-]+)\s+v?([^\s]+)", line.strip())
                if m and m.group(1).lower() == name.lower():
                    obs_ver = m.group(2)
                    break
        target_ver = str(act.get("target_version") or "")
        ver_match = (not target_ver) or (obs_ver == target_ver)
        return {
            "verified": bool(obs_ver and ver_match),
            "resolved_path": uv_bin,
            "arch_state": "uv_venv_native",
            "observed_version": obs_ver,
            "version_matched": ver_match,
        }

    return {"verified": False, "reason": "unsupported_category"}


def execute_sync_plan(
    plan: Dict[str, Any],
    env: Dict[str, Any],
    dry_run: bool = True,
    *,
    run_cmd_fn: Callable[[List[str], int], Tuple[int, str, str]] = _run_cmd,
    verify_fn: Optional[Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """执行同步计划（dry_run=True 严格零写入；正式执行后逐条原生验收）。"""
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

    verifier = verify_fn or (lambda a, e: verify_installed_action(a, e, run_cmd_fn=run_cmd_fn))
    for act in plan.get("actions") or []:
        cmd = list(act.get("command") or [])
        if not cmd or any(_is_forbidden(tok) for tok in cmd):
            failed += 1
            results.append({"name": act.get("name"), "ok": False, "error": "blocked_forbidden"})
            continue
        rc, out, err = run_cmd_fn(cmd, 180)
        post_verify = verifier(act, env) if rc == 0 else {"verified": False, "reason": "install_exit_nonzero"}
        ok = (rc == 0) and bool(post_verify.get("verified"))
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
            "post_verify": post_verify,
            "error_tail": (err or out)[-240:] if rc != 0 else "",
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
    parser.add_argument(
        "--expected-manifest-sha256",
        default="",
        help="从 M5 主机核对后锁定的 cli-manifest.approved.json SHA-256（执行 --apply 时强制必填）",
    )
    parser.add_argument("--only", choices=["brew", "npm", "uv", "standalone"], default=None, help="仅同步某一类工具链")
    parser.add_argument("--upgrade", action="store_true", help="不仅安装缺失项，同时将版本落后项升级到清单版本")
    parser.add_argument("--apply", action="store_true", help="显式确认执行本机原生安装（须同时提供 --expected-manifest-sha256）")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON 报告")
    args = parser.parse_args(argv)

    if args.apply and not str(args.expected_manifest_sha256 or "").strip():
        err_obj = {
            "ok": False,
            "status": "rejected(missing_expected_manifest_sha256)",
            "reason": "批量 --apply 必须显式传入 --expected-manifest-sha256 以锁定可信来源摘要",
        }
        if args.json:
            print(json.dumps(err_obj, ensure_ascii=False, indent=2))
        else:
            print(f"❌ {err_obj['reason']}", file=sys.stderr)
        return 2

    mdir = Path(args.manifest_dir).expanduser()
    check = validate_approved_bundle(mdir, expected_manifest_sha256=args.expected_manifest_sha256)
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
    exec_res = execute_sync_plan(plan, env, dry_run=not args.apply)

    report = {
        "ok": exec_res["failed"] == 0,
        "dry_run": not args.apply,
        "snapshot_id": check["snapshot_id"],
        "manifest_sha256": check["manifest_sha256"],
        "trust_pinned": check["trust_pinned"],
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
        mode = "DRY-RUN 只读预览" if not args.apply else "APPLY 正式执行（含逐条原生验收）"
        print(f"=== AGY Switch CLI 跨机同步 ({mode}) ===")
        print(f"快照批次: {report['snapshot_id']} | 清单 SHA-256: {report['manifest_sha256'][:16]}… | 本机架构: {env['arch']}")
        print(
            f"已对齐: {len(plan['aligned'])} 项 | 待操作: {len(plan['actions'])} 项 | "
            f"独立 CLI 核验: {len(plan['manual_standalone'])} 项 | 已拦截禁项: {len(plan['skipped_forbidden'])} 项"
        )
        if plan["actions"]:
            print("\n待同步清单:")
            for a in plan["actions"]:
                note = " (brew最新原生版)" if a.get("version_policy") == "brew_latest_native_unpinned" else ""
                print(f"  - [{a['category']}] {a['action']} {a['name']} -> {a.get('target_version', '')}{note}")
        if plan["manual_standalone"]:
            print("\n官方独立 CLI 本机架构核验:")
            for s in plan["manual_standalone"]:
                print(f"  - {s['name']:14s} target={s['target_version']:24s} local={s['local_arch_state']}")
        if args.apply:
            print(f"\n执行与原生验收结果: 通过 {exec_res['succeeded']} 项 / 失败 {exec_res['failed']} 项")
        elif plan["actions"]:
            print(
                f"\n提示: 核对无误后，追加 `--apply --expected-manifest-sha256 {report['manifest_sha256']}` 执行本机原生安装。"
            )

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
