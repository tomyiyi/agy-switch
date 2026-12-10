#!/usr/bin/env python3
"""
AGY Switch 纯本地轮换/分流可观测性、3TB 增量冷备与全舰队统一快照模块
(Python 3.9 标准库零依赖，100% 纯本地只读/本地原子冷备，零公网与零风控)
"""

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import browser_guard

HOME = Path.home()
DEFAULT_BRIDGE_LOG_PATH = HOME / ".agy-switch" / "bridge_history.jsonl"
DEFAULT_LANES_REGISTRY_PATH = HOME / "Desktop" / "workspace" / "gemini-lanes" / "lanes.json"


def _parse_iso_ts(raw_ts: Any) -> Optional[float]:
    """兼容 epoch 数值与 ISO-8601 字符串（含 Z 尾缀）的 Python 3.9 安全时间戳解析。"""
    if isinstance(raw_ts, (int, float)):
        val = float(raw_ts)
        return val if val > 0 else None
    if not isinstance(raw_ts, str):
        return None
    text = raw_ts.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def summarize_local_rotation_and_bridge(
    state: Dict[str, Any],
    bridge_log_path: Optional[Path] = None,
    days: int = 30,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """
    能力 1（纯本地轮换与分流统计）:
      - 读取 state["switch_history"] 统计近 days 天切号总次数、日均切号、跨家庭组接力率
      - 读取 bridge_history.jsonl 统计 Gemini App 分流派单次数、各专题 lane 分布、平均完成耗时
    days <= 0 表示统计全部历史。
    """
    now = float(now_ts) if now_ts is not None else time.time()
    cutoff = (now - float(days) * 86400.0) if days > 0 else 0.0

    # 1. Antigravity 切号轮换统计
    raw_hist = state.get("switch_history")
    hist_items: List[Dict[str, Any]] = [
        x for x in raw_hist if isinstance(x, dict)
    ] if isinstance(raw_hist, list) else []

    filtered_switches: List[Dict[str, Any]] = []
    earliest_sw_ts: Optional[float] = None
    for item in hist_items:
        ts_val = _parse_iso_ts(item.get("ts"))
        if ts_val is None:
            continue
        if cutoff > 0 and ts_val < cutoff:
            continue
        filtered_switches.append(item)
        if earliest_sw_ts is None or ts_val < earliest_sw_ts:
            earliest_sw_ts = ts_val

    total_switches = len(filtered_switches)
    cross_group_count = sum(1 for x in filtered_switches if bool(x.get("cross_group")))
    if days > 0:
        span_days = float(days)
    elif earliest_sw_ts is not None:
        span_days = max(1.0, (now - earliest_sw_ts) / 86400.0)
    else:
        span_days = 1.0

    daily_avg_switches = round(total_switches / span_days, 2) if total_switches > 0 else 0.0
    cross_group_rate = round(cross_group_count / total_switches, 4) if total_switches > 0 else 0.0

    # 2. Gemini App 分流桥接统计
    log_path = Path(bridge_log_path) if bridge_log_path is not None else DEFAULT_BRIDGE_LOG_PATH
    bridge_total = 0
    bridge_done = 0
    bridge_async = 0
    bridge_timeout = 0
    bridge_other = 0
    lane_counts: Dict[str, int] = {}
    done_elapsed: List[float] = []

    if log_path.is_file():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            lines = []
        for line in lines:
            text = line.strip()
            if not text:
                continue
            try:
                rec = json.loads(text)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            ev_ts = _parse_iso_ts(rec.get("ts"))
            if cutoff > 0 and ev_ts is not None and ev_ts < cutoff:
                continue

            bridge_total += 1
            ev_name = str(rec.get("event") or "").strip()
            if ev_name == "delegate_done":
                bridge_done += 1
                el = rec.get("elapsed_sec")
                if isinstance(el, (int, float)) and float(el) >= 0:
                    done_elapsed.append(float(el))
            elif ev_name == "delegate_async":
                bridge_async += 1
            elif ev_name == "delegate_timeout":
                bridge_timeout += 1
            else:
                bridge_other += 1

            lane_raw = rec.get("lane")
            lane_key = str(lane_raw).strip() if isinstance(lane_raw, str) and lane_raw.strip() else "unassigned"
            lane_counts[lane_key] = lane_counts.get(lane_key, 0) + 1

    avg_elapsed_sec = round(sum(done_elapsed) / len(done_elapsed), 2) if done_elapsed else 0.0
    sorted_lanes = dict(sorted(lane_counts.items(), key=lambda kv: (-kv[1], kv[0])))

    return {
        "days": days,
        "rotation": {
            "total_switches": total_switches,
            "daily_avg_switches": daily_avg_switches,
            "cross_group_switches": cross_group_count,
            "cross_group_rate": cross_group_rate,
        },
        "bridge": {
            "total_dispatches": bridge_total,
            "delegate_done": bridge_done,
            "delegate_async": bridge_async,
            "delegate_timeout": bridge_timeout,
            "other_events": bridge_other,
            "avg_done_elapsed_sec": avg_elapsed_sec,
            "by_lane": sorted_lanes,
        },
    }


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_mirror_file(src: Path, dst: Path) -> str:
    """
    增量原子镜像单个文件:
      - 目标已存在且内容哈希完全一致 -> "unchanged"
      - 目标已存在且目标 mtime 比源文件更新 (>1s 容差) -> "skipped_newer"（绝不覆盖更新的文件）
      - 否则原子写入并同步 mtime -> "copied"
    """
    src_stat = src.stat()
    if dst.is_file():
        dst_stat = dst.stat()
        if dst_stat.st_size == src_stat.st_size and _file_sha256(src) == _file_sha256(dst):
            return "unchanged"
        if dst_stat.st_mtime > src_stat.st_mtime + 1.0:
            return "skipped_newer"

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.parent / f".{dst.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_bytes(src.read_bytes())
        os.utime(tmp_path, (src_stat.st_atime, src_stat.st_mtime))
        os.replace(tmp_path, dst)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass
    return "copied"


def sync_projects_and_lanes_to_3tb(
    workspace_root: Path,
    tb3_root: Optional[Path],
) -> Dict[str, Any]:
    """
    能力 2（3TB 增量冷备扩展）:
      仅在 3TB 挂载存在时，将:
        - <workspace_root>/.handoff_projects/*.md
        - <workspace_root>/gemini-lanes/*/outbox/*.md
      增量原子镜像至 <tb3_root>/06-Codex对话/AGY_Handoff/{projects,lanes/<slug>}/。
      跳过未变化文件，绝不覆盖更新的文件，绝不删除或触碰 3TB 既有旧归档。
    """
    if tb3_root is None:
        return {
            "ok": False,
            "mounted": False,
            "copied_count": 0,
            "skipped_unchanged": 0,
            "skipped_newer": 0,
            "copied": [],
            "errors": [],
        }

    tb3_path = Path(tb3_root)
    if not tb3_path.is_dir():
        return {
            "ok": False,
            "mounted": False,
            "copied_count": 0,
            "skipped_unchanged": 0,
            "skipped_newer": 0,
            "copied": [],
            "errors": [],
        }

    ws_path = Path(workspace_root)
    backup_base = tb3_path / "06-Codex对话" / "AGY_Handoff"
    copied: List[str] = []
    errors: List[str] = []
    skipped_unchanged = 0
    skipped_newer = 0

    pairs: List[Tuple[Path, Path]] = []

    proj_dir = ws_path / ".handoff_projects"
    if proj_dir.is_dir():
        for src in sorted(proj_dir.glob("*.md")):
            if src.is_file() and not src.is_symlink():
                pairs.append((src, backup_base / "projects" / src.name))

    lanes_dir = ws_path / "gemini-lanes"
    if lanes_dir.is_dir():
        for lane_sub in sorted(lanes_dir.iterdir()):
            if not lane_sub.is_dir() or lane_sub.is_symlink():
                continue
            outbox_dir = lane_sub / "outbox"
            if not outbox_dir.is_dir():
                continue
            for src in sorted(outbox_dir.glob("*.md")):
                if src.is_file() and not src.is_symlink():
                    pairs.append((src, backup_base / "lanes" / lane_sub.name / src.name))

    for src, dst in pairs:
        try:
            outcome = _atomic_mirror_file(src, dst)
            if outcome == "copied":
                copied.append(str(dst))
            elif outcome == "unchanged":
                skipped_unchanged += 1
            elif outcome == "skipped_newer":
                skipped_newer += 1
        except Exception as e:
            errors.append(f"{src.name}: {e}")

    return {
        "ok": len(errors) == 0,
        "mounted": True,
        "backup_root": str(backup_base),
        "copied_count": len(copied),
        "skipped_unchanged": skipped_unchanged,
        "skipped_newer": skipped_newer,
        "copied": copied,
        "errors": errors,
    }


def _inspect_lanes_registry(lanes_registry_path: Optional[Path]) -> List[Dict[str, Any]]:
    reg_path = Path(lanes_registry_path) if lanes_registry_path is not None else DEFAULT_LANES_REGISTRY_PATH
    if not reg_path.is_file():
        return []
    try:
        raw = json.loads(reg_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    lanes_map = raw.get("lanes") if isinstance(raw, dict) else None
    if not isinstance(lanes_map, dict):
        return []

    rows: List[Dict[str, Any]] = []
    for slug, meta in lanes_map.items():
        if not isinstance(meta, dict):
            continue
        outbox_str = str(meta.get("outbox_dir") or "").strip()
        outbox_path = Path(outbox_str) if outbox_str else None
        md_files: List[Path] = []
        if outbox_path is not None and outbox_path.is_dir():
            md_files = sorted(
                (p for p in outbox_path.glob("*.md") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        latest_file = md_files[0].name if md_files else ""
        latest_mtime = (
            datetime.fromtimestamp(md_files[0].stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            if md_files
            else ""
        )
        conv_id = str(meta.get("conversation_id") or "").strip()
        rows.append({
            "slug": str(meta.get("slug") or slug),
            "name": str(meta.get("name") or slug),
            "conversation_id": conv_id,
            "conversation_title": str(meta.get("conversation_title") or ""),
            "active": bool(conv_id),
            "outbox_md_count": len(md_files),
            "latest_outbox_file": latest_file,
            "latest_outbox_mtime": latest_mtime,
        })

    rows.sort(key=lambda r: r["name"])
    return rows


def build_fleet_snapshot(
    state: Dict[str, Any],
    accounts: Sequence[Dict[str, Any]],
    running_id: str,
    gemini_native_info: Optional[Dict[str, Any]] = None,
    lanes_registry_path: Optional[Path] = None,
    bridge_log_path: Optional[Path] = None,
    browser_roots: Optional[Dict[str, Tuple[str, Path]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """
    能力 3（全舰队统一只读快照）:
      输出紧凑统一 JSON 契约供 CLI (`--cli-fleet-snapshot`) 与 MCP (`agy_fleet_snapshot`) 消费。
    """
    now = float(now_ts) if now_ts is not None else time.time()
    acct_list = [a for a in (accounts or []) if isinstance(a, dict)]

    running_acc = next((a for a in acct_list if a.get("id") == running_id), None)
    logged_in_cnt = sum(1 for a in acct_list if a.get("logged_in"))
    cooldown_cnt = sum(
        1 for a in acct_list
        if a.get("health") == "cooldown" or int(a.get("cooldown_remaining_min") or 0) > 0
    )
    flagged_cnt = sum(1 for a in acct_list if a.get("flagged") or a.get("email_mismatch"))
    ready_cnt = sum(
        1 for a in acct_list
        if a.get("logged_in")
        and not a.get("flagged")
        and not a.get("email_mismatch")
        and a.get("health") != "cooldown"
        and int(a.get("cooldown_remaining_min") or 0) <= 0
    )
    g4_cnt = sum(1 for a in acct_list if a.get("has_gemini4"))

    running_summary: Optional[Dict[str, Any]] = None
    if running_acc is not None:
        running_summary = {
            "id": str(running_acc.get("id") or ""),
            "label": str(running_acc.get("label") or ""),
            "email": str(running_acc.get("email") or ""),
            "family_group": str(running_acc.get("family_group") or ""),
            "health": str(running_acc.get("health") or ""),
            "turns_5h": int(running_acc.get("turns_5h") or 0),
            "turns_7d": int(running_acc.get("turns_7d") or 0),
        }

    # Gemini 原生槽位与冷却
    gn = gemini_native_info if isinstance(gemini_native_info, dict) else {}
    native_slots = gn.get("native_slots") if isinstance(gn.get("native_slots"), list) else []
    active_slot = str(gn.get("active_slot") or "")
    raw_g_cd = state.get("gemini_cooldowns")
    active_g_cooldowns: Dict[str, float] = {}
    if isinstance(raw_g_cd, dict):
        for slot_key, until_val in raw_g_cd.items():
            if isinstance(slot_key, str) and isinstance(until_val, (int, float)) and float(until_val) > now:
                active_g_cooldowns[slot_key] = round((float(until_val) - now) / 3600.0, 2)

    # 6 条专题 Lane 实时状态
    lanes = _inspect_lanes_registry(lanes_registry_path)

    # 48h 高敏观察锁
    active_locks = browser_guard.get_active_watch_locks(state, now_ts=now)
    locked_summary = {
        acc_id: {
            "remaining_hours": info["remaining_hours"],
            "reason": info["reason"],
        }
        for acc_id, info in active_locks.items()
    }

    # 浏览器多号混登预警计数
    browser_audit = browser_guard.audit_browser_multi_account_risk(
        state,
        acct_list,
        browser_roots=browser_roots,
    )

    # 7 天本地轮换与分流快览
    telemetry_7d = summarize_local_rotation_and_bridge(
        state,
        bridge_log_path=bridge_log_path,
        days=7,
        now_ts=now,
    )

    return {
        "schema_version": "1.0",
        "generated_at": datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "antigravity": {
            "running_id": running_id or "",
            "running_account": running_summary,
            "pool": {
                "total": len(acct_list),
                "logged_in": logged_in_cnt,
                "ready": ready_cnt,
                "cooldown": cooldown_cnt,
                "flagged": flagged_cnt,
                "g4_count": g4_cnt,
            },
        },
        "gemini": {
            "active_slot": active_slot,
            "slot_count": len(native_slots),
            "native_slots": native_slots,
            "active_cooldowns": active_g_cooldowns,
            "cooldown_count": len(active_g_cooldowns),
        },
        "lanes": {
            "total": len(lanes),
            "active_count": sum(1 for r in lanes if r["active"]),
            "items": lanes,
        },
        "watch_locks": {
            "active_count": len(locked_summary),
            "accounts": locked_summary,
        },
        "browser_risk": {
            "status": browser_audit["status"],
            "mixed_profile_count": len(browser_audit["mixed_profiles"]),
            "unbound_account_count": len(browser_audit["unbound_accounts"]),
            "duplicate_binding_count": len(browser_audit["duplicate_bindings"]),
            "detail": browser_audit["detail"],
        },
        "telemetry_7d": telemetry_7d,
    }
