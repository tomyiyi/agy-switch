#!/usr/bin/env python3
"""
AGY Switch v5.7 — Antigravity 原生多账号池管理与跨家庭组智能接力引擎
零第三方依赖，仅使用 Python 3 标准库，严格遵守本地只读安全边界（绝不触碰私有 OAuth Token API）。
"""

import argparse
import concurrent.futures
import contextlib
import fcntl
import glob
import hashlib
import http.client
import json
import os
import plistlib
import struct
import re
import signal
import shutil
import socket
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, Iterable

import browser_guard
import clash_ledger
import fleet_telemetry
import powertools_bridge
import audit_engine
import phase2_planner
import mcp_profiles
import third_party_cli_guard
import burn_microscope
import handoff_generator
import savings_ledger

APP_VERSION = "9.1.0"
DIRTY_EXIT_IPS = {
    "38.114.92.97",    # CNIX 16 个普通美区节点共用风控脏 IP
    "142.252.100.67",  # CNIX 2.4TB 21 个美区节点共用 EGIHosting 机房 IP（高延迟丢包）
    "142.252.100.108", # CNIX 768G Gemini 节点共用 EGIHosting 机房 IP
}
DEDICATED_VPS_IPS = {
    ip.strip()
    for ip in os.environ.get("AGY_DEDICATED_VPS_IPS", "").split(",")
    if ip.strip()
}
ZH_UI_CDP_PORT = 9229

_raw_home = str(Path.home())
HOME = (
    Path(_raw_home.split("/.antigravity_multi_instances/")[0])
    if "/.antigravity_multi_instances/" in _raw_home
    else Path(_raw_home)
)
MULTI_DIR = HOME / ".antigravity_multi_instances"
APP_DIR = HOME / "Desktop" / "Antigravity多开管理"
GEMINI_MULTI_DIR = HOME / ".gemini_app_multi_instances"
GEMINI_APP_DIR = HOME / "Desktop" / "Gemini多开管理"
GEMINI_APP_CANDIDATES = (
    "/Applications/Gemini.app",
    "/Applications/Google Gemini.app",
    "/Applications/Gemini Desktop.app",
)
STATE_DIR = HOME / ".agy-switch"
STATE_FILE = STATE_DIR / "state.json"
LOCK_FILE = STATE_DIR / "state.lock"
NET_CACHE_FILE = STATE_DIR / "network_cache.json"
ANALYTICS_CACHE_FILE = STATE_DIR / "analytics_cache.json"
ANALYTICS_CACHE_VERSION = 2
NET_CACHE_TTL = 60.0
# 等效 API 公开参考价（USD / 1M tokens，仅作订阅制用量参考估算）
PRICE_FRESH_INPUT_PER_M = 1.25
PRICE_CACHE_READ_PER_M = 0.125
PRICE_OUTPUT_PER_M = 10.0
USD_TO_CNY = 7.25
DEFAULT_MAX_CONTEXT_TOKENS = 1_000_000
DEFAULT_WORKSPACE = str(HOME / "Desktop" / "workspace")
RELAY_PROMPT = "请先阅读 HANDOFF.md（如有需要再看 HANDOFF_AUTO.md），接力继续刚才未完成的工作。"
WARN_5H_LIMIT = 200
WARN_7D_LIMIT = 1000

VALID_ACC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,47}$")
FAMILY_RE = re.compile(r"^\[家庭组\s*([A-Fa-f])\s*(?:[-·]\s*(主|子|管理员|成员))?\]\s*(.*)$")
FLAG_KEYWORDS = ("⚠️", "二次验证", "风控", "禁用", "封号")


def validate_isolated_acc_id(acc_id: str) -> str:
    """严格白名单校验隔离账号标识，彻底拦截 '.' / '..' / 路径穿越"""
    cleaned = (acc_id or "").strip()
    if not cleaned or cleaned == "main" or not VALID_ACC_ID_RE.match(cleaned):
        raise ValueError("账号标识仅支持 2-48 位字母、数字、点、横线或下划线（首字符须为字母或数字），且不能为 main")
    candidate = (MULTI_DIR / cleaned).resolve()
    if candidate.parent != MULTI_DIR.resolve():
        raise ValueError("非法的账号目录路径")
    return cleaned


_CLI_T0 = time.time()
_CLI_TRACE_FILE = STATE_DIR / "cli_trace.log"


def _trace_stage(name: str, force: bool = False) -> None:
    """CLI 分阶段耗时打点：只在总耗时 >4s 时落盘，平时零开销、零 I/O。

    App 由 Finder 启动时环境与终端不同，--cli-status 会莫名变慢（超时后 UI 显示
    『账号池 0』）。这份 trace 是排查「只在 App 里慢」的唯一可靠依据。
    """
    try:
        dt = time.time() - _CLI_T0
        if not force and dt < 4.0:
            return
        with open(_CLI_TRACE_FILE, "a", encoding="utf-8") as f:
            f.write("%s pid=%d %6.2fs %s\n" % (
                datetime.now().strftime("%H:%M:%S"), os.getpid(), dt, name))
    except Exception:
        pass



@contextlib.contextmanager
def state_lock(shared: bool = False, timeout: float = 2.0):
    """跨进程文件锁（读操作用 LOCK_SH，写临界区用 LOCK_EX，严禁包裹耗时外部调用）。

    关键约束：**绝不允许无限期阻塞**。
    历史上出现过「某个 CLI / MCP 进程持有 LOCK_EX 后挂住」，导致后续所有
    `--cli-status` 卡在 flock 上 30s 超时，UI 于是显示「账号池 0」——看起来像订阅废了。
    现在：
      - 读锁最多等 timeout 秒，等不到就**降级为无锁读**（state.json 是原子替换写，
        读到的永远是完整快照，最多旧一点），保证状态刷新永不因锁死而失败；
      - 写锁最多等 timeout 秒，等不到抛 TimeoutError，由调用方明确失败而不是静默挂起。
    """
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    with open(LOCK_FILE, "a+", encoding="utf-8") as lf:
        deadline = time.time() + max(0.1, timeout)
        acquired = False
        while True:
            try:
                fcntl.flock(lf.fileno(), mode | fcntl.LOCK_NB)
                acquired = True
                break
            except (BlockingIOError, OSError):
                if time.time() >= deadline:
                    break
                time.sleep(0.05)
        if not acquired and not shared:
            raise TimeoutError("state.lock 被其他进程长期占用，写操作已放弃（避免挂死）")
        # 未拿到读锁时也继续执行：宁可读到稍旧的完整快照，也不能让状态刷新失败
        try:
            yield
        finally:
            if acquired:
                try:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass


def load_state() -> dict:
    """加载并严格做类型与防 null 归一化，兼容旧版或手工编辑的 state.json"""
    base = {
        "cooldowns": {},
        "notes": {},
        "gemini_notes": {},
        "gemini_native_emails": {},
        "gemini_native_cooldowns": {},

        "calibrations": {},
        "workspace": DEFAULT_WORKSPACE,
        "workspaces": [DEFAULT_WORKSPACE],
        "warn_5h_limit": WARN_5H_LIMIT,
        "warn_7d_limit": WARN_7D_LIMIT,
        "last_switch": "",
        "last_gemini_switch": "",
        "switch_history": [],
        "auto_paste": False,
        "zh_ui_enabled": False,
        "group_nodes": {},
        "account_nodes": {},
        "account_expected_countries": {},
        "account_exit_ips": {},
        "model_tiers": {},
        "account_ego_profiles": {},
        "account_watch_locks": {},
        "account_assignments": {},
        "calibrated_limits": {},
        "calibrated_wbu_budgets": {},
        "tabbit_account": "",
        "last_gemini_active_slot": "",
        "workspace_groups": {},
        "sync_agy_cli": True,
    }
    if STATE_FILE.exists():
        try:
            loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if isinstance(loaded.get("cooldowns"), dict):
                    base["cooldowns"] = loaded["cooldowns"]
                if isinstance(loaded.get("notes"), dict):
                    base["notes"] = loaded["notes"]
                if isinstance(loaded.get("gemini_notes"), dict):
                    base["gemini_notes"] = loaded["gemini_notes"]
                if isinstance(loaded.get("gemini_native_emails"), dict):
                    base["gemini_native_emails"] = loaded["gemini_native_emails"]
                if isinstance(loaded.get("gemini_native_cooldowns"), dict):
                    base["gemini_native_cooldowns"] = loaded["gemini_native_cooldowns"]
                if isinstance(loaded.get("calibrations"), dict):
                    base["calibrations"] = loaded["calibrations"]
                if isinstance(loaded.get("group_nodes"), dict):
                    base["group_nodes"] = loaded["group_nodes"]
                if isinstance(loaded.get("account_nodes"), dict):
                    base["account_nodes"] = loaded["account_nodes"]
                if isinstance(loaded.get("account_expected_countries"), dict):
                    base["account_expected_countries"] = loaded["account_expected_countries"]
                if isinstance(loaded.get("account_exit_ips"), dict):
                    base["account_exit_ips"] = {
                        k: v for k, v in loaded["account_exit_ips"].items()
                        if isinstance(k, str) and isinstance(v, dict)
                    }
                if isinstance(loaded.get("model_tiers"), dict):
                    base["model_tiers"] = {
                        k: str(v) for k, v in loaded["model_tiers"].items()
                        if isinstance(k, str) and v is not None
                    }
                if isinstance(loaded.get("account_ego_profiles"), dict):
                    base["account_ego_profiles"] = {
                        k: v for k, v in loaded["account_ego_profiles"].items()
                        if isinstance(k, str) and isinstance(v, str) and v.strip()
                    }
                if isinstance(loaded.get("account_watch_locks"), dict):
                    base["account_watch_locks"] = {
                        k: v for k, v in loaded["account_watch_locks"].items()
                        if isinstance(k, str) and isinstance(v, dict)
                    }
                if isinstance(loaded.get("account_assignments"), dict):
                    base["account_assignments"] = {
                        k: str(v).strip() for k, v in loaded["account_assignments"].items()
                        if isinstance(k, str) and v is not None and str(v).strip()
                    }
                if isinstance(loaded.get("calibrated_limits"), dict):
                    base["calibrated_limits"] = {
                        k: float(v) for k, v in loaded["calibrated_limits"].items()
                        if isinstance(k, str) and isinstance(v, (int, float)) and float(v) > 0
                    }
                if isinstance(loaded.get("calibrated_wbu_budgets"), dict):
                    base["calibrated_wbu_budgets"] = {
                        k: float(v) for k, v in loaded["calibrated_wbu_budgets"].items()
                        if isinstance(k, str) and isinstance(v, (int, float)) and float(v) > 0
                    }
                if isinstance(loaded.get("tabbit_account"), str):
                    base["tabbit_account"] = loaded["tabbit_account"].strip().lower()
                if isinstance(loaded.get("last_gemini_active_slot"), str):
                    base["last_gemini_active_slot"] = loaded["last_gemini_active_slot"]
                if isinstance(loaded.get("workspace_groups"), dict):
                    base["workspace_groups"] = loaded["workspace_groups"]
                if "sync_agy_cli" in loaded:
                    base["sync_agy_cli"] = bool(loaded.get("sync_agy_cli", True))
                if "zh_ui_enabled" in loaded:
                    base["zh_ui_enabled"] = bool(loaded.get("zh_ui_enabled", False))
                if isinstance(loaded.get("workspace"), str) and loaded["workspace"].strip():
                    base["workspace"] = loaded["workspace"].strip()
                if isinstance(loaded.get("workspaces"), list):
                    ws_clean = [w for w in loaded["workspaces"] if isinstance(w, str) and w.strip()]
                    if ws_clean:
                        base["workspaces"] = ws_clean
                if loaded.get("warn_5h_limit") is not None:
                    base["warn_5h_limit"] = int(loaded["warn_5h_limit"])
                if loaded.get("warn_7d_limit") is not None:
                    base["warn_7d_limit"] = int(loaded["warn_7d_limit"])
                if isinstance(loaded.get("last_switch"), str):
                    base["last_switch"] = loaded["last_switch"]
                if isinstance(loaded.get("last_gemini_switch"), str):
                    base["last_gemini_switch"] = loaded["last_gemini_switch"]
                if isinstance(loaded.get("switch_history"), list):
                    base["switch_history"] = [x for x in loaded["switch_history"] if isinstance(x, dict)]
                if isinstance(loaded.get("auto_paste"), bool):
                    base["auto_paste"] = loaded["auto_paste"]
        except Exception:
            pass
    return base


def _is_valid_json_dict_file(path: Path) -> bool:
    """校验备份 JSON 文件非空且为合法 dict，防止坏备份挤掉健康还原点（源自 cockpit-tools）。"""
    try:
        if not path.is_file() or path.stat().st_size < 2:
            return False
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(parsed, dict)
    except Exception:
        return False


def auto_backup_state(retention_days: int = 15, min_healthy_keep: int = 1) -> Optional[Path]:
    """每日首次保存状态时自动备份至 STATE_DIR/backups/state_YYYY-MM-DD.json，并带完整性自检清理超期旧备份。"""
    try:
        if not _is_valid_json_dict_file(STATE_FILE):
            return None
        bdir = STATE_DIR / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        today_file = bdir / f"state_{datetime.now().strftime('%Y-%m-%d')}.json"
        if not _is_valid_json_dict_file(today_file):
            tmp = bdir / f".state_{os.getpid()}.tmp"
            tmp.write_text(STATE_FILE.read_text(encoding="utf-8"), encoding="utf-8")
            os.replace(tmp, today_file)
        cutoff = time.time() - max(1, retention_days) * 86400
        all_backups = sorted(
            (p for p in bdir.glob("state_*.json") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        healthy_kept = 0
        for old in all_backups:
            is_healthy = _is_valid_json_dict_file(old)
            if is_healthy:
                healthy_kept += 1
            if old == today_file:
                continue
            try:
                # 绝不让坏备份挤掉最后 min_healthy_keep 份健康还原点
                if is_healthy and healthy_kept <= max(1, min_healthy_keep):
                    continue
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except Exception:
                pass
        return today_file
    except Exception:
        return None


def save_state(state: dict) -> None:
    """使用临时文件 + fsync + os.replace 原子落盘，避免写入中断或断电损坏 JSON"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / f"state.json.{os.getpid()}.tmp"
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    with tmp.open("w", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)
    auto_backup_state()


def notify_macos(message: str, title: str = "AGY Switch") -> None:
    """安全转义 AppleScript 字符串并发送 macOS 系统通知"""
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except Exception:
        pass


def parse_family_meta(note: str) -> dict:
    """从备注字符串提取结构化家庭组、角色、干净说明与风险标记"""
    raw = (note or "").strip()
    flagged = any(k in raw for k in FLAG_KEYWORDS)
    m = FAMILY_RE.match(raw)
    if m:
        grp = m.group(1).upper()
        role_raw = m.group(2) or ""
        is_mgr = role_raw in ("主", "管理员")
        clean = (m.group(3) or "").strip()
        return {
            "family_group": grp,
            "is_manager": is_mgr,
            "clean_note": clean,
            "explicit_solo": "独享" in raw,
            "flagged": flagged,
        }
    return {
        "family_group": "",
        "is_manager": False,
        "clean_note": raw,
        "explicit_solo": "独享" in raw,
        "flagged": flagged,
    }


def natural_sort_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


# detect_running_instance 的结果缓存：`ps -eo pid,command` 在进程数多/负载高时要十几秒，
# 而 --cli-status 每次刷新都会调它一次。缓存 10s 足够新鲜，又能把刷新从「超时」拉回「秒级」。
_RUNNING_CACHE = {"ts": 0.0, "val": ("", 0)}
_RUNNING_CACHE_TTL = 10.0


def _classify_antigravity_cmdline(line: str, self_pid: int = 0) -> Optional[tuple]:
    """
    内核可执行路径铁律进程分类器（源自 Antigravity-Manager/process.rs）：
    1. 排除自身 PID 与 Electron 渲染/插件子进程（--type=）；
    2. 仅依据首段可执行路径（exe token）判断是否为真实 Antigravity 应用/隔离启动器，
       绝不因命令行参数中出现 Antigravity-xxx 而误判终端/编辑器/脚本进程。
    """
    stripped = (line or "").strip()
    if not stripped or "--type=" in stripped:
        return None
    parts = stripped.split(None, 1)
    if len(parts) < 2 or not parts[0].isdigit():
        return None
    pid = int(parts[0])
    if self_pid and pid == self_pid:
        return None
    cmdline = parts[1].strip()
    # 识别真实可执行路径：macOS .app 可执行路径可能含空格，定位 .app/Contents/MacOS/ 前缀
    m_main_exe = re.match(r"^(?:/[^\0\n]*?/Applications/Antigravity\.app|/Applications/Antigravity\.app)/Contents/MacOS/[^\s]+", cmdline)
    m_iso_exe = re.match(r"^(?:/[^\0\n]*?/Antigravity-([^/\s]+)\.app)/Contents/MacOS/[^\s]+", cmdline)
    if not m_main_exe and not m_iso_exe:
        return None
    m_dir = re.search(r"\.antigravity_multi_instances/([^/\s\"']+)", cmdline)
    if m_dir:
        return (m_dir.group(1), pid, False)
    if m_iso_exe:
        return (m_iso_exe.group(1), pid, False)
    return ("main", pid, True)


def detect_running_instance(force: bool = False):
    """检测当前正在运行的 Antigravity 属于哪个实例，返回 (instance_id, pid)"""
    now = time.time()
    cached = _RUNNING_CACHE.get("val") or ("", 0)
    if not force and (now - float(_RUNNING_CACHE.get("ts") or 0)) < _RUNNING_CACHE_TTL:
        return cached
    try:
        # 只取命令行里有 Antigravity 的进程，避免全表 ps 在重负载下卡十几秒；
        # 同时给硬超时，绝不允许外部命令拖死整个状态刷新。
        out = subprocess.check_output(
            ["pgrep", "-fl", "Antigravity"], text=True, stderr=subprocess.DEVNULL, timeout=4.0
        )
    except subprocess.CalledProcessError as exc:
        # pgrep exit code 1 表示当前确实无任何 Antigravity 进程在运行，绝不能回退旧缓存造成“假活”导致切号失败！
        if exc.returncode == 1:
            _RUNNING_CACHE["ts"] = now
            _RUNNING_CACHE["val"] = ("", 0)
            return ("", 0)
        _RUNNING_CACHE["ts"] = now
        _RUNNING_CACHE["val"] = cached
        return cached
    except subprocess.TimeoutExpired:
        _RUNNING_CACHE["ts"] = now
        _RUNNING_CACHE["val"] = cached
        return cached
    except Exception:
        _RUNNING_CACHE["ts"] = now
        _RUNNING_CACHE["val"] = cached
        return cached
    self_pid = os.getpid()
    found_main = None
    result = None
    for line in out.splitlines():
        classified = _classify_antigravity_cmdline(line, self_pid=self_pid)
        if not classified:
            continue
        acc_id, pid, is_main_app = classified
        if not is_main_app:
            result = (acc_id, pid)
            break
        if found_main is None:
            if pid > 0:
                try:
                    env_out = subprocess.check_output(
                        ["ps", "eww", "-p", str(pid)], text=True, stderr=subprocess.DEVNULL
                    )
                    m_env = re.search(r"HOME=[^\s]*\.antigravity_multi_instances/([^/\s\"']+)", env_out)
                    if m_env:
                        result = (m_env.group(1), pid)
                        break
                except Exception:
                    pass
            found_main = ("main", pid)
    if result is None:
        result = found_main if found_main else ("", 0)
    _RUNNING_CACHE["ts"] = time.time()
    _RUNNING_CACHE["val"] = result
    return result


def _parse_iso_ts(ts_str: str) -> float:
    if not ts_str:
        return 0.0
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _compute_active_minutes(timestamps: list, gap_sec: float = 900.0, single_turn_min: int = 2) -> int:
    """将连续间隔 <= gap_sec 的用户对话时间戳聚合成真实活跃分钟数，避免挂机空开虚增用时。"""
    if not timestamps:
        return 0
    ordered = sorted(float(t) for t in timestamps if t > 0)
    if not ordered:
        return 0
    total_sec = 0.0
    seg_start = ordered[0]
    seg_end = ordered[0]
    for ts in ordered[1:]:
        if ts - seg_end <= gap_sec:
            seg_end = ts
        else:
            total_sec += max(single_turn_min * 60.0, seg_end - seg_start + 60.0)
            seg_start = ts
            seg_end = ts
    total_sec += max(single_turn_min * 60.0, seg_end - seg_start + 60.0)
    return max(1, int(round(total_sec / 60.0)))


def classify_weekly_load(turns_7d: int) -> str:
    """基于近 7 天纯本地对话轮数划分周负荷三档（轻/中/重），避免误选 5h 满血但周额偏紧的账号。"""
    if turns_7d >= 240:
        return "heavy"
    if turns_7d >= 120:
        return "medium"
    return "light"


def _classify_model_pool(model_name: str) -> str:
    """将本地 transcript 中的模型名归入独立配额池：gemini / claude / flash。"""
    m = (model_name or "").strip().lower()
    if any(k in m for k in ("claude", "sonnet", "opus", "haiku")):
        return "claude"
    if any(k in m for k in ("flash", "lite")):
        return "flash"
    return "gemini"


def _planner_step_weight(model_pool: str, input_tok: int, cache_read_tok: int, output_tok: int) -> float:
    """按模型池与真实 Token/未命中缓存消耗折算等效轮次权重（纯本地计算）。"""
    uncached_in = max(0, int(input_tok or 0) - int(cache_read_tok or 0))
    out_tok = max(0, int(output_tok or 0))
    eff_tokens = uncached_in + out_tok * 3
    if model_pool == "flash":
        return round(min(0.8, 0.2 + eff_tokens / 120000.0), 3)
    weight = 0.35 + (eff_tokens / 40000.0) * 0.45
    return round(max(0.25, min(2.5, weight)), 3)


# 纳秒级本地日志指纹缓存（源自 QuotaView LocalLogFileStamp: dev+ino+size+mtime_ns+ctime_ns）
_TRANSCRIPT_PARSE_CACHE: Dict[str, tuple] = {}
_TRANSCRIPT_PARSE_CACHE_MAX = 512


def _parse_transcript_cached(path_str: str, fallback_mtime: float) -> tuple:
    """按五元组文件指纹缓存单个 transcript.jsonl 的轻量解析结果，文件未变零磁盘读取。"""
    try:
        st = os.lstat(path_str)
        # 防软链穿透（不跟随 symlink）
        if not stat.S_ISREG(st.st_mode):
            return ([], [])
        stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        return ([], [])
    cached = _TRANSCRIPT_PARSE_CACHE.get(path_str)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    user_ts_list: List[float] = []
    planner_list: List[tuple] = []
    try:
        with open(path_str, "r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                is_user = '"USER_INPUT"' in line
                is_planner = '"PLANNER_RESPONSE"' in line
                if not is_user and not is_planner:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                ev_type = obj.get("type")
                ts = _parse_iso_ts(obj.get("created_at", "")) or fallback_mtime
                if ev_type == "USER_INPUT":
                    user_ts_list.append(ts)
                elif ev_type == "PLANNER_RESPONSE":
                    pool = _classify_model_pool(str(obj.get("model") or ""))
                    in_tok = int(obj.get("input_tokens") or 0)
                    cr_tok = int(obj.get("cache_read_tokens") or 0)
                    out_tok = int(obj.get("output_tokens") or 0)
                    w = _planner_step_weight(pool, in_tok, cr_tok, out_tok)
                    planner_list.append((ts, pool, w, in_tok + out_tok))
    except Exception:
        pass

    if len(_TRANSCRIPT_PARSE_CACHE) >= _TRANSCRIPT_PARSE_CACHE_MAX:
        _TRANSCRIPT_PARSE_CACHE.clear()
    parsed = (user_ts_list, planner_list)
    _TRANSCRIPT_PARSE_CACHE[path_str] = (stamp, parsed)
    return parsed


def scan_account_metrics(gemini_dir: Path):
    """统计该账号近 5 小时窗口、今日与近 7 天窗口的真实本地对话轮数、Token 加权等效轮次、模型分池与重置时间点"""
    pattern = str(gemini_dir / "antigravity" / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
    files = [f for f in glob.glob(pattern) if os.path.isfile(f) and os.path.getsize(f) > 0]
    now = time.time()
    cutoff_5h = now - 5 * 3600
    cutoff_7d = now - 7 * 86400
    today_start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    turns_5h = 0
    turns_today = 0
    turns_7d = 0
    weighted_5h = 0.0
    weighted_7d = 0.0
    planner_steps_5h = 0
    planner_steps_7d = 0
    pool_turns_5h = {"gemini": 0, "claude": 0, "flash": 0}
    pool_turns_7d = {"gemini": 0, "claude": 0, "flash": 0}
    tokens_5h = 0
    bytes_7d = 0
    earliest_5h_ts = 0.0
    latest_mtime = 0.0
    ts_5h = []
    ts_today = []
    sessions = []

    for f in files:
        mtime = os.path.getmtime(f)
        if mtime > latest_mtime:
            latest_mtime = mtime
        conv_id = Path(f).parts[-4] if len(Path(f).parts) >= 4 else "unknown"
        sessions.append({"path": f, "real_path": os.path.realpath(f), "conv_id": conv_id, "mtime": mtime})

        if mtime >= cutoff_7d:
            bytes_7d += os.path.getsize(f)
            user_ts_list, planner_list = _parse_transcript_cached(f, mtime)
            for ts in user_ts_list:
                if ts >= cutoff_7d:
                    turns_7d += 1
                if ts >= today_start:
                    turns_today += 1
                    ts_today.append(ts)
                if ts >= cutoff_5h:
                    turns_5h += 1
                    ts_5h.append(ts)
                    if earliest_5h_ts == 0.0 or ts < earliest_5h_ts:
                        earliest_5h_ts = ts
            for ts, pool, w, tot_tok in planner_list:
                if ts >= cutoff_7d:
                    planner_steps_7d += 1
                    weighted_7d += w
                    pool_turns_7d[pool] = pool_turns_7d.get(pool, 0) + 1
                if ts >= cutoff_5h:
                    planner_steps_5h += 1
                    weighted_5h += w
                    pool_turns_5h[pool] = pool_turns_5h.get(pool, 0) + 1
                    tokens_5h += tot_tok

    eff_weighted_5h = round(weighted_5h, 1) if planner_steps_5h > 0 else float(turns_5h)
    eff_weighted_7d = round(weighted_7d, 1) if planner_steps_7d > 0 else float(turns_7d)

    reset_5h_min = int((earliest_5h_ts + 5 * 3600 - now) / 60) + 1 if earliest_5h_ts > 0 else 0
    window_5h_start = datetime.fromtimestamp(earliest_5h_ts).strftime("%H:%M") if earliest_5h_ts > 0 else ""
    reset_5h_at = datetime.fromtimestamp(earliest_5h_ts + 5 * 3600).strftime("%H:%M") if earliest_5h_ts > 0 else ""
    active_min_5h = _compute_active_minutes(ts_5h)
    active_min_today = _compute_active_minutes(ts_today)
    idle_hours = round(max(0.0, (now - latest_mtime) / 3600.0), 1) if latest_mtime > 0 else 0.0

    return {
        "turns_5h": turns_5h,
        "turns_today": turns_today,
        "turns_7d": turns_7d,
        "weighted_turns_5h": eff_weighted_5h,
        "weighted_turns_7d": eff_weighted_7d,
        "pool_turns_5h": pool_turns_5h,
        "pool_turns_7d": pool_turns_7d,
        "tokens_5h": tokens_5h,
        "kb_7d": round(bytes_7d / 1024, 1),
        "reset_5h_min": max(0, reset_5h_min),
        "window_5h_start": window_5h_start,
        "reset_5h_at": reset_5h_at,
        "active_min_5h": active_min_5h,
        "active_min_today": active_min_today,
        "idle_hours": idle_hours,
        "weekly_load_tier": classify_weekly_load(turns_7d),
        "latest_mtime": latest_mtime,
        "latest_active": datetime.fromtimestamp(latest_mtime).strftime("%m-%d %H:%M") if latest_mtime else "从未",
        "sessions": sessions,
    }


def _estimate_cost_usd(input_tokens: int, cache_read_tokens: int, output_tokens: int) -> float:
    """基于公开标准 API 列表价保守估算等效参考费用（订阅制并非按量计费）。"""
    fresh_in = max(0, input_tokens - cache_read_tokens)
    cost = (
        (fresh_in / 1_000_000.0) * PRICE_FRESH_INPUT_PER_M
        + (max(0, cache_read_tokens) / 1_000_000.0) * PRICE_CACHE_READ_PER_M
        + (max(0, output_tokens) / 1_000_000.0) * PRICE_OUTPUT_PER_M
    )
    return round(cost, 4)


def _parse_transcript_usage(file_path: str) -> dict:
    """只读解析单个 transcript.jsonl，提取真实 Token、缓存命中率、压缩次数、报错与短间隔异常掉缓存。"""
    st = os.stat(file_path)
    mtime = st.st_mtime
    size = st.st_size
    parts = Path(file_path).parts
    conv_id = parts[-4] if len(parts) >= 4 else "unknown"

    turns = 0
    requests = 0
    input_tokens = 0
    cache_read_tokens = 0
    output_tokens = 0
    compactions = 0
    errors = 0
    cache_drops = 0
    latest_context_tokens = 0
    latest_cache_hit_rate = 0.0
    first_ts = 0.0
    last_ts = 0.0
    daily: Dict[str, Dict[str, int]] = {}

    prev_req_ts = 0.0
    prev_req_in = 0
    prev_req_hit = 0.0
    compacted_since_prev = False

    def _bucket(ts_val: float) -> Dict[str, int]:
        day_key = datetime.fromtimestamp(ts_val if ts_val > 0 else mtime).strftime("%Y-%m-%d")
        b = daily.get(day_key)
        if b is None:
            b = {"req": 0, "turns": 0, "in": 0, "cache": 0, "out": 0, "drops": 0, "compactions": 0, "errors": 0}
            daily[day_key] = b
        return b

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                if not line.strip():
                    continue
                # 快速跳过无需统计的 GENERIC/SYSTEM 行以提升解析速度
                if (
                    '"PLANNER_RESPONSE"' not in line
                    and '"USER_INPUT"' not in line
                    and '"CHECKPOINT"' not in line
                    and '"ERROR_MESSAGE"' not in line
                ):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                t = obj.get("type", "")
                ts = _parse_iso_ts(obj.get("created_at", "")) or mtime
                if ts > 0:
                    if first_ts == 0.0 or ts < first_ts:
                        first_ts = ts
                    if ts > last_ts:
                        last_ts = ts

                if t == "USER_INPUT":
                    turns += 1
                    _bucket(ts)["turns"] += 1
                elif t == "CHECKPOINT":
                    compactions += 1
                    compacted_since_prev = True
                    _bucket(ts)["compactions"] += 1
                elif t == "ERROR_MESSAGE":
                    errors += 1
                    _bucket(ts)["errors"] += 1
                elif t == "PLANNER_RESPONSE":
                    requests += 1
                    fresh_in_tok = max(0, int(obj.get("input_tokens") or 0))
                    cache_tok = max(0, int(obj.get("cache_read_tokens") or 0))
                    out_tok = max(0, int(obj.get("output_tokens") or 0))
                    total_in_tok = fresh_in_tok + cache_tok
                    input_tokens += total_in_tok
                    cache_read_tokens += cache_tok
                    output_tokens += out_tok

                    b = _bucket(ts)
                    b["req"] += 1
                    b["in"] += total_in_tok
                    b["cache"] += cache_tok
                    b["out"] += out_tok

                    if total_in_tok > 0:
                        hit = cache_tok / total_in_tok
                        latest_context_tokens = total_in_tok
                        latest_cache_hit_rate = hit
                        # 5 分钟内连续高上下文请求且未经历压缩，缓存命中率从 >=70% 骤降至 <30% 视为异常掉缓存
                        if (
                            not compacted_since_prev
                            and prev_req_ts > 0
                            and 0 < (ts - prev_req_ts) <= 300
                            and prev_req_in >= 20_000
                            and total_in_tok >= 20_000
                            and prev_req_hit >= 0.70
                            and hit < 0.30
                        ):
                            cache_drops += 1
                            b["drops"] += 1
                        prev_req_ts = ts
                        prev_req_in = total_in_tok
                        prev_req_hit = hit
                        compacted_since_prev = False
    except Exception:
        pass

    return {
        "mtime": mtime,
        "size": size,
        "conv_id": conv_id,
        "turns": turns,
        "requests": requests,
        "input_tokens": input_tokens,
        "cache_read_tokens": cache_read_tokens,
        "output_tokens": output_tokens,
        "compactions": compactions,
        "errors": errors,
        "cache_drops": cache_drops,
        "latest_context_tokens": latest_context_tokens,
        "latest_cache_hit_rate": round(latest_cache_hit_rate, 4),
        "first_ts": first_ts or mtime,
        "last_ts": last_ts or mtime,
        "daily": daily,
    }


def _load_conversation_titles(gemini_dir: Path) -> Dict[str, Dict[str, str]]:
    """只读读取 conversation_summaries.db 中的会话标题与工作区名（永不写库）。"""
    db_path = gemini_dir / "antigravity" / "conversation_summaries.db"
    if not db_path.is_file():
        return {}
    out: Dict[str, Dict[str, str]] = {}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)
        rows = conn.execute(
            "SELECT conversation_id, title, workspace_uris FROM conversation_summaries"
        ).fetchall()
        for cid, title, ws_uris in rows:
            if not cid:
                continue
            ws_name = ""
            if ws_uris:
                try:
                    raw = str(ws_uris)
                    if raw.startswith("["):
                        arr = json.loads(raw)
                        if arr:
                            raw = str(arr[0])
                    raw = urllib.parse.unquote(raw.replace("file://", "")).rstrip("/")
                    ws_name = os.path.basename(raw) if raw else ""
                except Exception:
                    ws_name = ""
            out[str(cid)] = {"title": (title or "").strip(), "workspace": ws_name}
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return out


def _iter_account_gemini_dirs() -> List[tuple]:
    """列出所有账号 ID 及其 .gemini 目录（main 排最后以便软链去重时优先归属具体隔离账号）。"""
    items: List[tuple] = []
    if MULTI_DIR.is_dir():
        for entry in sorted(MULTI_DIR.iterdir(), key=lambda p: natural_sort_key(p.name)):
            if entry.is_dir() and not entry.name.startswith("."):
                gdir = entry / ".gemini"
                if gdir.is_dir():
                    items.append((entry.name, gdir))
    main_g = HOME / ".gemini"
    if main_g.is_dir():
        items.append(("main", main_g))
    return items


def collect_usage_analytics(
    days: int = 30,
    account_filter: str = "",
    running_id: str = "",
) -> dict:
    """
    全池本地只读用量与上下文健康度分析（带增量 mtime+size 缓存，零风控）。
    - days: 统计窗口天数（7 / 30 / 90 / 365，0 或 <=0 表示全部历史）
    - account_filter: 仅汇总指定账号（空串=全池去重汇总）
    """
    t0 = time.time()
    days = int(days) if days is not None else 30
    account_filter = (account_filter or "").strip()
    now_dt = datetime.now()
    cutoff_day = (now_dt - timedelta(days=days - 1)).strftime("%Y-%m-%d") if days > 0 else ""

    # 读取增量缓存
    cache_files: Dict[str, dict] = {}
    cache_dirty = False
    if ANALYTICS_CACHE_FILE.is_file():
        try:
            raw_cache = json.loads(ANALYTICS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw_cache, dict) and raw_cache.get("version") == ANALYTICS_CACHE_VERSION:
                if isinstance(raw_cache.get("files"), dict):
                    cache_files = raw_cache["files"]
        except Exception:
            cache_files = {}

    account_dirs = _iter_account_gemini_dirs()
    title_map: Dict[str, Dict[str, str]] = {}
    for _, gdir in account_dirs:
        for cid, meta in _load_conversation_titles(gdir).items():
            if cid not in title_map or (not title_map[cid]["title"] and meta["title"]):
                title_map[cid] = meta

    # 扫描所有 transcript.jsonl 并按 realpath 去重
    seen_realpaths: Dict[str, str] = {}
    shared_deduped_count = 0
    parsed_entries: List[tuple] = []  # (account_id, realpath, entry)
    live_realpaths = set()

    for acc_id, gdir in account_dirs:
        pattern = str(gdir / "antigravity" / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl")
        for fpath in glob.glob(pattern):
            if not os.path.isfile(fpath):
                continue
            try:
                st = os.stat(fpath)
                if st.st_size <= 0:
                    continue
                rpath = os.path.realpath(fpath)
            except OSError:
                continue

            live_realpaths.add(rpath)
            if rpath in seen_realpaths:
                shared_deduped_count += 1
                # 若用户显式筛选了当前账号，仍允许看到该账号挂载的共享会话
                if not account_filter or account_filter != acc_id:
                    continue
            else:
                seen_realpaths[rpath] = acc_id

            cached = cache_files.get(rpath)
            if cached and cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size:
                entry = cached
            else:
                entry = _parse_transcript_usage(rpath)
                cache_files[rpath] = entry
                cache_dirty = True

            parsed_entries.append((acc_id, rpath, entry))

    # 清理已删除文件的旧缓存条目
    stale_keys = [k for k in cache_files if k not in live_realpaths]
    if stale_keys:
        for k in stale_keys:
            cache_files.pop(k, None)
        cache_dirty = True

    if cache_dirty:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(
                ANALYTICS_CACHE_FILE,
                json.dumps({"version": ANALYTICS_CACHE_VERSION, "files": cache_files}, ensure_ascii=False),
            )
        except Exception:
            pass

    # 汇总指标
    total_req = 0
    total_turns = 0
    total_in = 0
    total_cache = 0
    total_out = 0
    total_compactions = 0
    total_errors = 0
    total_drops = 0

    by_account: Dict[str, dict] = {}
    daily_agg: Dict[str, dict] = {}
    session_rows: List[dict] = []
    active_ctx_candidate: Optional[tuple] = None  # (last_ts, acc_id, entry)

    for acc_id, _rpath, entry in parsed_entries:
        # 记录当前运行账号的最新活跃会话用于 P1 上下文健康度监控
        if running_id and acc_id == running_id and entry.get("latest_context_tokens", 0) > 0:
            if active_ctx_candidate is None or entry["last_ts"] > active_ctx_candidate[0]:
                active_ctx_candidate = (entry["last_ts"], acc_id, entry)

        if account_filter and acc_id != account_filter:
            continue

        # 按窗口过滤 daily
        s_req = s_turns = s_in = s_cache = s_out = s_comp = s_err = s_drop = 0
        for day_key, d in (entry.get("daily") or {}).items():
            if cutoff_day and day_key < cutoff_day:
                continue
            s_req += d.get("req", 0)
            s_turns += d.get("turns", 0)
            s_in += d.get("in", 0)
            s_cache += d.get("cache", 0)
            s_out += d.get("out", 0)
            s_comp += d.get("compactions", 0)
            s_err += d.get("errors", 0)
            s_drop += d.get("drops", 0)

            da = daily_agg.get(day_key)
            if da is None:
                da = {"req": 0, "turns": 0, "in": 0, "cache": 0, "out": 0}
                daily_agg[day_key] = da
            da["req"] += d.get("req", 0)
            da["turns"] += d.get("turns", 0)
            da["in"] += d.get("in", 0)
            da["cache"] += d.get("cache", 0)
            da["out"] += d.get("out", 0)

        if s_req == 0 and s_turns == 0:
            continue

        total_req += s_req
        total_turns += s_turns
        total_in += s_in
        total_cache += s_cache
        total_out += s_out
        total_compactions += s_comp
        total_errors += s_err
        total_drops += s_drop

        acc_stat = by_account.get(acc_id)
        if acc_stat is None:
            acc_stat = {
                "account_id": acc_id,
                "requests": 0,
                "turns": 0,
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "output_tokens": 0,
                "compactions": 0,
                "errors": 0,
                "cache_drops": 0,
                "sessions": 0,
                "last_ts": 0.0,
            }
            by_account[acc_id] = acc_stat
        acc_stat["requests"] += s_req
        acc_stat["turns"] += s_turns
        acc_stat["input_tokens"] += s_in
        acc_stat["cache_read_tokens"] += s_cache
        acc_stat["output_tokens"] += s_out
        acc_stat["compactions"] += s_comp
        acc_stat["errors"] += s_err
        acc_stat["cache_drops"] += s_drop
        acc_stat["sessions"] += 1
        if entry["last_ts"] > acc_stat["last_ts"]:
            acc_stat["last_ts"] = entry["last_ts"]

        cid = entry["conv_id"]
        meta = title_map.get(cid, {})
        session_rows.append({
            "conv_id": cid,
            "account_id": acc_id,
            "title": meta.get("title") or f"会话 {cid[:8]}",
            "workspace": meta.get("workspace") or "",
            "requests": s_req,
            "turns": s_turns,
            "input_tokens": s_in,
            "cache_read_tokens": s_cache,
            "output_tokens": s_out,
            "total_tokens": s_in + s_out,
            "cache_hit_rate": round(s_cache / s_in, 4) if s_in > 0 else 0.0,
            "context_tokens": entry.get("latest_context_tokens", 0),
            "compactions": s_comp,
            "cache_drops": s_drop,
            "errors": s_err,
            "cost_usd": _estimate_cost_usd(s_in, s_cache, s_out),
            "last_ts": entry["last_ts"],
            "updated_at": datetime.fromtimestamp(entry["last_ts"]).strftime("%m-%d %H:%M") if entry["last_ts"] else "",
        })

    # 整理账号排行
    account_list = []
    for stat in by_account.values():
        s_in = stat["input_tokens"]
        s_cache = stat["cache_read_tokens"]
        s_out = stat["output_tokens"]
        cost_usd = _estimate_cost_usd(s_in, s_cache, s_out)
        account_list.append({
            "account_id": stat["account_id"],
            "requests": stat["requests"],
            "turns": stat["turns"],
            "sessions": stat["sessions"],
            "input_tokens": s_in,
            "fresh_input_tokens": max(0, s_in - s_cache),
            "cache_read_tokens": s_cache,
            "output_tokens": s_out,
            "total_tokens": s_in + s_out,
            "cache_hit_rate": round(s_cache / s_in, 4) if s_in > 0 else 0.0,
            "compactions": stat["compactions"],
            "errors": stat["errors"],
            "cache_drops": stat["cache_drops"],
            "cost_usd": cost_usd,
            "cost_cny": round(cost_usd * USD_TO_CNY, 2),
            "last_active": datetime.fromtimestamp(stat["last_ts"]).strftime("%m-%d %H:%M") if stat["last_ts"] else "从未",
        })
    account_list.sort(key=lambda x: (-x["total_tokens"], -x["requests"], natural_sort_key(x["account_id"])))

    # 生成 16 周（112 天）热力图（对齐到周日/周一网格，展示紧凑直观）
    heatmap_days = 112
    start_day_dt = now_dt - timedelta(days=heatmap_days - 1)
    raw_daily_tokens = []
    for i in range(heatmap_days):
        dk = (start_day_dt + timedelta(days=i)).strftime("%Y-%m-%d")
        da = daily_agg.get(dk)
        tot = (da["in"] + da["out"]) if da else 0
        if tot > 0:
            raw_daily_tokens.append(tot)
    max_day_tokens = max(raw_daily_tokens) if raw_daily_tokens else 0

    heatmap = []
    for i in range(heatmap_days):
        dt_i = start_day_dt + timedelta(days=i)
        dk = dt_i.strftime("%Y-%m-%d")
        da = daily_agg.get(dk)
        req_i = da["req"] if da else 0
        in_i = da["in"] if da else 0
        cache_i = da["cache"] if da else 0
        out_i = da["out"] if da else 0
        tot_i = in_i + out_i
        if tot_i <= 0 or max_day_tokens <= 0:
            lvl = 0
        else:
            ratio = tot_i / max_day_tokens
            if ratio >= 0.75:
                lvl = 4
            elif ratio >= 0.45:
                lvl = 3
            elif ratio >= 0.18:
                lvl = 2
            else:
                lvl = 1
        heatmap.append({
            "date": dk,
            "weekday": dt_i.weekday(),  # 0=Mon .. 6=Sun
            "requests": req_i,
            "total_tokens": tot_i,
            "cost_usd": _estimate_cost_usd(in_i, cache_i, out_i) if tot_i > 0 else 0.0,
            "level": lvl,
        })

    # 最近 20 条活跃会话
    session_rows.sort(key=lambda x: -x["last_ts"])
    recent_sessions = []
    for row in session_rows[:20]:
        r = dict(row)
        r.pop("last_ts", None)
        recent_sessions.append(r)

    # P1: 当前活跃会话上下文健康度
    active_context = None
    if active_ctx_candidate is not None:
        _, a_id, entry = active_ctx_candidate
        cid = entry["conv_id"]
        meta = title_map.get(cid, {})
        ctx_tok = entry.get("latest_context_tokens", 0)
        pct = round(min(100.0, (ctx_tok / DEFAULT_MAX_CONTEXT_TOKENS) * 100.0), 1)
        alert = "high" if pct >= 70.0 or entry.get("cache_drops", 0) > 0 else ("warn" if pct >= 45.0 else "ok")
        active_context = {
            "account_id": a_id,
            "conv_id": cid,
            "title": meta.get("title") or f"会话 {cid[:8]}",
            "workspace": meta.get("workspace") or "",
            "context_tokens": ctx_tok,
            "max_context_tokens": DEFAULT_MAX_CONTEXT_TOKENS,
            "usage_pct": pct,
            "cache_hit_rate": entry.get("latest_cache_hit_rate", 0.0),
            "compactions": entry.get("compactions", 0),
            "cache_drops": entry.get("cache_drops", 0),
            "updated_at": datetime.fromtimestamp(entry["last_ts"]).strftime("%m-%d %H:%M") if entry["last_ts"] else "",
            "alert_level": alert,
            **_measure_context_breakdown(a_id, cid, ctx_tok, float(entry.get("last_ts") or 0.0)),
        }

    total_cost_usd = _estimate_cost_usd(total_in, total_cache, total_out)
    return {
        "days": days,
        "account_filter": account_filter,
        "generated_at": now_dt.strftime("%H:%M:%S"),
        "elapsed_ms": int((time.time() - t0) * 1000),
        "shared_deduped_count": shared_deduped_count,
        "usd_to_cny": USD_TO_CNY,
        "summary": {
            "requests": total_req,
            "turns": total_turns,
            "sessions": len(session_rows),
            "input_tokens": total_in,
            "fresh_input_tokens": max(0, total_in - total_cache),
            "cache_read_tokens": total_cache,
            "output_tokens": total_out,
            "total_tokens": total_in + total_out,
            "cache_hit_rate": round(total_cache / total_in, 4) if total_in > 0 else 0.0,
            "compactions": total_compactions,
            "errors": total_errors,
            "cache_drops": total_drops,
            "cost_usd": total_cost_usd,
            "cost_cny": round(total_cost_usd * USD_TO_CNY, 2),
        },
        "by_account": account_list,
        "heatmap": heatmap,
        "recent_sessions": recent_sessions,
        "active_context": active_context,
        "local_telemetry": fleet_telemetry.summarize_local_rotation_and_bridge(
            _read_state_snapshot(),
            days=days,
        ),
    }


def _account_gemini_dir(acc_id: str) -> Path:
    if acc_id == "main":
        return HOME / ".gemini"
    return MULTI_DIR / acc_id / ".gemini"


def compute_quota_pace(remain_pct: int, reset_min: int, window_min: int = 300) -> Tuple[str, str]:
    """纯本地配速预测（移植 Prism 线性配速算法）：判断当前窗口是否会提前耗尽。"""
    rem = max(0, min(100, int(remain_pct)))
    used = 100 - rem
    if used <= 0:
        return "idle", "满血空闲"
    if rem <= 15:
        return "exhaust", "即将耗尽"
    left = max(0, min(window_min, int(reset_min)))
    if left <= 0:
        return ("ok", "配速宽裕") if rem > 35 else ("tight", "配速偏紧")
    elapsed = max(15, window_min - left)
    burn_per_min = used / float(elapsed)
    projected_end = rem - burn_per_min * left
    if projected_end <= 5.0:
        return "exhaust", "预计提前耗尽"
    if projected_end <= 25.0 or rem <= 35:
        return "tight", "配速偏紧"
    return "ok", "配速宽裕"


_MODEL_TIER_META = {
    "g4_neon": ("G4 Neon", True),
    "g4_carbon": ("G4 Carbon", True),
    "g4": ("Gemini 4", True),
    "g38": ("G3.8", False),
    "unknown": ("未探测", False),
}

_MODEL_FOOTPRINT_RE = re.compile(
    r"(gemini[-_ ]?(?:4(?:\.\d)?(?:[-_ ]?(?:neon|carbon|pro|flash|argon|hydrogen))?|3(?:\.\d)?(?:[-_ ]?(?:pro|flash|ultra))?)|claude[-_ ]?(?:opus|sonnet|haiku)[-_0-9.]*)",
    re.IGNORECASE,
)


def _detect_account_model_tier(acc_id: str, manual_tier: str = "", note: str = "") -> dict:
    """纯本地静态探测账号模型等级（优先手动锁定/备注标签，其次读取本账号本地配置与最近日志）。"""
    mt = (manual_tier or "").strip().lower()
    if mt in _MODEL_TIER_META and mt != "unknown":
        badge, has_g4 = _MODEL_TIER_META[mt]
        return {
            "model_tier": mt,
            "model_badge": badge,
            "has_gemini4": has_g4,
            "model_tier_source": "manual",
            "detected_models": [badge],
        }

    note_l = (note or "").lower()
    if "g4 neon" in note_l or "gemini 4 neon" in note_l:
        return {"model_tier": "g4_neon", "model_badge": "G4 Neon", "has_gemini4": True, "model_tier_source": "note", "detected_models": ["Gemini 4 Neon"]}
    if "g4 carbon" in note_l or "gemini 4 carbon" in note_l:
        return {"model_tier": "g4_carbon", "model_badge": "G4 Carbon", "has_gemini4": True, "model_tier_source": "note", "detected_models": ["Gemini 4 Carbon"]}
    if "[g4]" in note_l or "gemini 4" in note_l or "gemini4" in note_l:
        return {"model_tier": "g4", "model_badge": "Gemini 4", "has_gemini4": True, "model_tier_source": "note", "detected_models": ["Gemini 4"]}
    if ("ai pro" in note_l or "pro 5tb" in note_l) and "free" not in note_l:
        return {"model_tier": "g4", "model_badge": "AI Pro · G4", "has_gemini4": True, "model_tier_source": "note", "detected_models": ["AI Pro"]}
    if "free" in note_l or "免费" in note_l:
        return {"model_tier": "g38", "model_badge": "FREE 免费", "has_gemini4": False, "model_tier_source": "note", "detected_models": ["FREE"]}
    if "[g3.8]" in note_l or "gemini 3.8" in note_l or "g3.8" in note_l:
        return {"model_tier": "g38", "model_badge": "G3.8", "has_gemini4": False, "model_tier_source": "note", "detected_models": ["Gemini 3.8"]}

    gdir = _account_gemini_dir(acc_id)
    found: set = set()
    for cfg in (gdir / "config.json", gdir / "antigravity" / "settings.json"):
        if cfg.is_file():
            try:
                txt = cfg.read_text(encoding="utf-8", errors="ignore")[:24000]
                for m in _MODEL_FOOTPRINT_RE.findall(txt):
                    found.add(re.sub(r"[-_]+", " ", m).strip().lower())
            except Exception:
                pass

    brain = gdir / "antigravity" / "brain"
    if brain.is_dir() and not brain.is_symlink():
        try:
            logs = sorted(
                brain.glob("*/.system_generated/logs/transcript.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:4]
            for lp in logs:
                try:
                    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(32768)
                    for m in _MODEL_FOOTPRINT_RE.findall(head):
                        found.add(re.sub(r"[-_]+", " ", m).strip().lower())
                except Exception:
                    pass
        except Exception:
            pass

    if any("gemini 4" in x and "neon" in x for x in found):
        tier = "g4_neon"
    elif any("gemini 4" in x and "carbon" in x for x in found):
        tier = "g4_carbon"
    elif any("gemini 4" in x for x in found):
        tier = "g4"
    elif any("gemini 3" in x for x in found):
        tier = "g38"
    else:
        tier = "unknown"

    badge, has_g4 = _MODEL_TIER_META[tier]
    pretty = sorted({x.title() for x in found})[:6]
    return {
        "model_tier": tier,
        "model_badge": badge,
        "has_gemini4": has_g4,
        "model_tier_source": "auto" if tier != "unknown" else "none",
        "detected_models": pretty,
    }


def _measure_context_breakdown(acc_id: str, conv_id: str, context_tokens: int, last_ts: float) -> dict:
    """纯本地测算当前活跃会话的四段上下文成分（规则 / Skills / 对话 / 工具）与 5 分钟缓存倒计时。"""
    gdir = _account_gemini_dir(acc_id)
    rules_bytes = 0
    ws_agents = Path(DEFAULT_WORKSPACE) / "AGENTS.md"
    for rp in (gdir / "GEMINI.md", ws_agents):
        try:
            if rp.is_file():
                rules_bytes += rp.stat().st_size
        except Exception:
            pass

    enabled_plugins: set = set()
    cfg_path = gdir / "config.json"
    if cfg_path.is_file():
        try:
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
            for pname, pval in (cfg_data.get("plugins") or {}).items():
                if isinstance(pval, dict) and pval.get("enabled"):
                    enabled_plugins.add(pname)
        except Exception:
            pass

    plugins_dir = gdir / "config" / "plugins"
    if plugins_dir.is_dir():
        for pname in enabled_plugins:
            rdir = plugins_dir / pname / "rules"
            if rdir.is_dir():
                for md in rdir.glob("*.md"):
                    try:
                        rules_bytes += md.stat().st_size
                    except Exception:
                        pass

    rules_tokens = max(0, int(round(rules_bytes / 3.0)))

    skills_chars = 0
    skills_count = 0
    for sroot in (gdir / "config" / "skills", Path(DEFAULT_WORKSPACE) / ".agents" / "skills"):
        if not sroot.is_dir():
            continue
        try:
            for item in sroot.iterdir():
                sm = item / "SKILL.md"
                if not sm.is_file():
                    continue
                skills_count += 1
                try:
                    head = sm.read_text(encoding="utf-8", errors="ignore")[:3000]
                    m = re.search(r"description:\s*(.+?)(?:\n[a-zA-Z_-]+:|\n---)", head, re.S)
                    desc = m.group(1).strip() if m else ""
                    skills_chars += len(desc) + len(item.name) + 80
                except Exception:
                    pass
        except Exception:
            pass
    skills_tokens = max(0, int(round(skills_chars / 3.0)))

    chat_chars = 0
    tool_chars = 0
    if conv_id:
        tpath = gdir / "antigravity" / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        if tpath.is_file():
            try:
                if tpath.stat().st_size <= 8 * 1024 * 1024:
                    with open(tpath, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            try:
                                obj = json.loads(line)
                            except Exception:
                                continue
                            stype = str(obj.get("type") or "")
                            content = obj.get("content") or ""
                            thinking = obj.get("thinking") or ""
                            tcalls = obj.get("tool_calls") or []
                            if stype in ("USER_INPUT", "PLANNER_RESPONSE"):
                                chat_chars += len(str(content)) + len(str(thinking))
                                if tcalls:
                                    tool_chars += len(json.dumps(tcalls, ensure_ascii=False))
                            else:
                                tool_chars += len(str(content))
            except Exception:
                pass

    base_fixed = rules_tokens + skills_tokens
    dyn_budget = max(0, int(context_tokens) - base_fixed)
    if dyn_budget == 0 and (chat_chars + tool_chars) > 0:
        chat_tokens = int(round(chat_chars / 3.0))
        tool_tokens = int(round(tool_chars / 3.0))
    elif (chat_chars + tool_chars) > 0:
        ratio = chat_chars / float(chat_chars + tool_chars)
        chat_tokens = int(round(dyn_budget * ratio))
        tool_tokens = max(0, dyn_budget - chat_tokens)
    else:
        chat_tokens = dyn_budget
        tool_tokens = 0

    vial_total = max(int(context_tokens), rules_tokens + skills_tokens + chat_tokens + tool_tokens)
    vial_max = 512_000
    vial_pct = round(min(100.0, (vial_total / float(vial_max)) * 100.0), 1)
    cache_ttl_sec = max(0, int(300 - (time.time() - last_ts))) if last_ts > 0 else 0

    return {
        "rules_tokens": rules_tokens,
        "skills_tokens": skills_tokens,
        "skills_count": skills_count,
        "chat_tokens": chat_tokens,
        "tool_tokens": tool_tokens,
        "vial_total_tokens": vial_total,
        "vial_max_tokens": vial_max,
        "vial_pct": vial_pct,
        "cache_ttl_sec": cache_ttl_sec,
    }


def _extract_snippet(text: str, terms: List[str], window: int = 90) -> str:
    """从命中的正文中截取包含首个关键词的前后上下文摘要。"""
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return ""
    low = clean.lower()
    pos = -1
    for term in terms:
        idx = low.find(term.lower())
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
    if pos < 0:
        return clean[: window * 2] + ("..." if len(clean) > window * 2 else "")
    start = max(0, pos - window)
    end = min(len(clean), pos + window + 40)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return prefix + clean[start:end].strip() + suffix


def _parse_workspace_name(ws_uris: str) -> str:
    if not ws_uris:
        return ""
    try:
        raw = str(ws_uris).strip()
        if raw.startswith("["):
            arr = json.loads(raw)
            if arr:
                raw = str(arr[0])
        raw = urllib.parse.unquote(raw.replace("file://", "")).rstrip("/")
        return os.path.basename(raw) if raw else ""
    except Exception:
        return ""


def search_all_conversations(
    query: str,
    account_filter: str = "",
    limit: int = 30,
) -> dict:
    """
    跨账号全池历史对话全文检索（100% 本地只读，复用原生 SQLite conversations_fts，毫秒级响应）。
    - 支持空格分隔多词 AND 匹配（中英文均兼容）
    - 自动跨账号按 conversation_id 去重，优先归属本地存在 transcript.jsonl 的隔离账号
    """
    t0 = time.time()
    raw_query = (query or "").strip()
    account_filter = (account_filter or "").strip()
    limit = max(1, min(100, int(limit or 30)))
    terms = [tok for tok in raw_query.split() if tok]
    if not terms:
        return {
            "query": raw_query,
            "account_filter": account_filter,
            "elapsed_ms": 0,
            "scanned_accounts": 0,
            "total_hits": 0,
            "results": [],
        }

    account_dirs = _iter_account_gemini_dirs()
    scanned_accounts = 0
    # conv_id -> best hit record
    hits_by_cid: Dict[str, dict] = {}

    for acc_id, gdir in account_dirs:
        if account_filter and acc_id != account_filter:
            continue
        db_path = gdir / "antigravity" / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        scanned_accounts += 1
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.8)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            has_fts = "conversations_fts" in tables
            has_sum = "conversation_summaries" in tables
            if not has_fts and not has_sum:
                continue

            if has_fts:
                where_parts = []
                params: List[str] = []
                for term in terms:
                    pat = f"%{term}%"
                    if has_sum:
                        where_parts.append(
                            "(f.title LIKE ? OR f.user_body LIKE ? OR f.agent_body LIKE ? OR COALESCE(s.title, '') LIKE ?)"
                        )
                        params.extend([pat, pat, pat, pat])
                    else:
                        where_parts.append("(f.title LIKE ? OR f.user_body LIKE ? OR f.agent_body LIKE ?)")
                        params.extend([pat, pat, pat])
                where_sql = " AND ".join(where_parts)
                if has_sum:
                    sql = f"""
                        SELECT f.conversation_id, COALESCE(NULLIF(s.title, ''), f.title, ''),
                               COALESCE(s.workspace_uris, f.workspace, ''),
                               COALESCE(s.last_modified_time, ''),
                               f.user_body, f.agent_body
                        FROM conversations_fts f
                        LEFT JOIN conversation_summaries s ON f.conversation_id = s.conversation_id
                        WHERE {where_sql}
                        LIMIT 150
                    """
                else:
                    sql = f"""
                        SELECT f.conversation_id, COALESCE(f.title, ''), COALESCE(f.workspace, ''), '',
                               f.user_body, f.agent_body
                        FROM conversations_fts f
                        WHERE {where_sql}
                        LIMIT 150
                    """
                rows = conn.execute(sql, params).fetchall()
            else:
                where_parts = []
                params = []
                for term in terms:
                    pat = f"%{term}%"
                    where_parts.append("(title LIKE ? OR preview LIKE ?)")
                    params.extend([pat, pat])
                sql = f"""
                    SELECT conversation_id, COALESCE(title, ''), COALESCE(workspace_uris, ''),
                           COALESCE(last_modified_time, ''), COALESCE(preview, ''), ''
                    FROM conversation_summaries
                    WHERE {' AND '.join(where_parts)}
                    LIMIT 100
                """
                rows = conn.execute(sql, params).fetchall()

            for cid, title, ws_raw, mod_str, user_body, agent_body in rows:
                cid = str(cid or "").strip()
                if not cid:
                    continue
                t_path = gdir / "antigravity" / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
                has_local_transcript = t_path.is_file() and not t_path.is_symlink()
                transcript_str = str(t_path) if t_path.is_file() else ""

                # 计算时间戳
                ts = _parse_iso_ts(str(mod_str).replace(" ", "T")) if mod_str else 0.0
                if ts <= 0 and transcript_str:
                    try:
                        ts = os.path.getmtime(transcript_str)
                    except OSError:
                        ts = 0.0

                # 选择最相关的命中字段做摘要
                low_terms = [x.lower() for x in terms]
                u_text = str(user_body or "")
                a_text = str(agent_body or "")
                t_text = str(title or "").strip()
                if any(lt in u_text.lower() for lt in low_terms):
                    role = "用户"
                    snippet = _extract_snippet(u_text, terms)
                elif any(lt in a_text.lower() for lt in low_terms):
                    role = "AI"
                    snippet = _extract_snippet(a_text, terms)
                else:
                    role = "标题"
                    snippet = _extract_snippet(t_text or u_text or a_text, terms)

                prev = hits_by_cid.get(cid)
                if prev is not None:
                    prev["match_chunks"] += 1
                    # 优先把归属权交给真正拥有本地非软链 transcript 的隔离账号
                    if has_local_transcript and not prev["_has_local"]:
                        prev["account_id"] = acc_id
                        prev["transcript_path"] = transcript_str
                        prev["_has_local"] = True
                    if ts > prev["_ts"]:
                        prev["_ts"] = ts
                    if not prev["title"] and t_text:
                        prev["title"] = t_text
                    if not prev["snippet"] and snippet:
                        prev["snippet"] = snippet
                        prev["match_role"] = role
                    continue

                hits_by_cid[cid] = {
                    "conv_id": cid,
                    "account_id": acc_id,
                    "title": t_text or f"会话 {cid[:8]}",
                    "workspace": _parse_workspace_name(ws_raw),
                    "match_role": role,
                    "snippet": snippet,
                    "match_chunks": 1,
                    "transcript_path": transcript_str,
                    "updated_at": datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts > 0 else "未知",
                    "_ts": ts,
                    "_has_local": has_local_transcript,
                }
        except Exception:
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    ordered = sorted(hits_by_cid.values(), key=lambda x: (-x["_ts"], -x["match_chunks"], x["conv_id"]))
    results = []
    for item in ordered[:limit]:
        clean_item = dict(item)
        clean_item.pop("_ts", None)
        clean_item.pop("_has_local", None)
        results.append(clean_item)

    return {
        "query": raw_query,
        "account_filter": account_filter,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "scanned_accounts": scanned_accounts,
        "total_hits": len(hits_by_cid),
        "results": results,
    }


def _infer_active_group(accounts: list, active_acc: Optional[dict]) -> str:
    """推导当前运行账号的家庭组：优先使用手动标注；若未标注（如 main），按真实邮箱/前缀自动关联已有同组账号防碰撞。"""
    if not active_acc:
        return ""
    if active_acc.get("family_group"):
        return active_acc["family_group"]
    active_email = (active_acc.get("email") or "").strip().lower()
    if not active_email:
        return ""
    active_prefix = active_email.split("@")[0]
    for a in accounts:
        if a["id"] == active_acc["id"] or not a.get("family_group"):
            continue
        other_email = (a.get("email") or "").strip().lower()
        if other_email and other_email == active_email:
            return a["family_group"]
        if len(active_prefix) >= 5 and active_prefix in a["id"].lower():
            return a["family_group"]
    return ""


def _load_cockpit_quota_cache(known_emails: Optional[Iterable[str]] = None) -> Dict[str, dict]:
    """纯本地只读同步 Cockpit Tools 已刷新的配额展示缓存（零网络请求、零密钥读取）。"""
    cache_dir = HOME / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
    result: Dict[str, dict] = {}
    if cache_dir.is_dir():
        for fp in cache_dir.glob("*.json"):
            try:
                obj = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
                email = str(obj.get("email") or "").strip().lower()
                if not email:
                    continue
                ts_ms = float(obj.get("updatedAt") or 0)
                updated_at = datetime.fromtimestamp(ts_ms / 1000.0).strftime("%m-%d %H:%M") if ts_ms > 0 else ""
                models = (obj.get("payload") or {}).get("models") or {}
                g4_neon = None
                g4_carbon = None
                g4_flash = None
                claude_pct = None
                g4_reset_at = ""
                g4_reset_in_min = 0
                if isinstance(models, dict):
                    for mid, m in models.items():
                        if not isinstance(m, dict):
                            continue
                        ml = str(mid).lower()
                        if "disabled" in ml:
                            continue
                        qi = m.get("quotaInfo") or {}
                        rem = qi.get("remainingFraction")
                        if rem is None:
                            continue
                        pct = max(0, min(100, int(round(float(rem) * 100))))
                        rt = str(qi.get("resetTime") or "").strip()
                        if ("neon" in ml or "carbon" in ml) and rt and not g4_reset_at:
                            try:
                                dt_utc = datetime.strptime(rt[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                                dt_loc = dt_utc.astimezone()
                                diff_sec = (dt_utc - datetime.now(timezone.utc)).total_seconds()
                                if diff_sec > 0:
                                    g4_reset_at = dt_loc.strftime("%H:%M")
                                    g4_reset_in_min = max(1, int(round(diff_sec / 60.0)))
                            except Exception:
                                pass
                        if "neon" in ml:
                            g4_neon = pct
                        elif "carbon" in ml:
                            g4_carbon = pct
                        elif "hydrogen" in ml:
                            g4_flash = pct
                        elif "claude" in ml:
                            claude_pct = pct
                prev = result.get(email)
                if prev is None or ts_ms >= prev.get("_ts", 0):
                    age_min = max(0, int((time.time() - ts_ms / 1000.0) / 60)) if ts_ms > 0 else -1
                    result[email] = {
                        "_ts": ts_ms,
                        "updated_ts": int(ts_ms / 1000) if ts_ms > 0 else 0,
                        "updated_age_min": age_min,
                        "updated_at": updated_at,
                        "g4_neon_pct": g4_neon,
                        "g4_carbon_pct": g4_carbon,
                        "g4_flash_pct": g4_flash,
                        "claude_pct": claude_pct,
                        "g4_reset_at": g4_reset_at,
                        "g4_reset_in_min": g4_reset_in_min,
                    }
            except Exception:
                continue

    db_path = HOME / ".cockpit_tools" / "platform-quota-history-v1.sqlite"
    if db_path.is_file():
        candidate_emails = set(result.keys()) | {
            e.strip().lower() for e in (known_emails or []) if isinstance(e, str) and e.strip()
        }
        if candidate_emails:
            aid_to_email = {
                f"antigravity_{hashlib.md5(e.encode('utf-8')).hexdigest()}": e
                for e in candidate_emails
            }
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
                try:
                    cur = conn.cursor()
                    latest_rows = cur.execute(
                        "SELECT account_id, MAX(observed_at) FROM quota_observations "
                        "WHERE platform = 'antigravity' GROUP BY account_id"
                    ).fetchall()
                    for aid, obs_ts in latest_rows:
                        email = aid_to_email.get(aid)
                        if not email or not obs_ts:
                            continue
                        ts_ms = float(obs_ts if float(obs_ts) > 1e12 else float(obs_ts) * 1000.0)
                        prev = result.get(email)
                        if prev is not None and ts_ms < prev.get("_ts", 0):
                            continue
                        rows = cur.execute(
                            "SELECT metric, remaining, reset_at FROM quota_observations "
                            "WHERE platform = 'antigravity' AND account_id = ? AND observed_at = ?",
                            (aid, obs_ts),
                        ).fetchall()
                        g4_neon = None
                        g4_carbon = None
                        g4_flash = None
                        claude_pct = None
                        g4_reset_at = ""
                        g4_reset_in_min = 0
                        for metric, remaining, reset_at in rows:
                            ml = str(metric or "").lower()
                            if "disabled" in ml or remaining is None:
                                continue
                            pct = max(0, min(100, int(round(float(remaining)))))
                            if ("neon" in ml or "carbon" in ml) and reset_at and not g4_reset_at:
                                try:
                                    rt_sec = float(reset_at) / 1000.0 if float(reset_at) > 1e12 else float(reset_at)
                                    diff_sec = rt_sec - time.time()
                                    if diff_sec > 0:
                                        g4_reset_at = datetime.fromtimestamp(rt_sec).strftime("%H:%M")
                                        g4_reset_in_min = max(1, int(round(diff_sec / 60.0)))
                                except Exception:
                                    pass
                            if "neon" in ml:
                                g4_neon = pct
                            elif "carbon" in ml:
                                g4_carbon = pct
                            elif "hydrogen" in ml:
                                g4_flash = pct
                            elif "claude" in ml:
                                claude_pct = pct
                        updated_at = datetime.fromtimestamp(ts_ms / 1000.0).strftime("%m-%d %H:%M") if ts_ms > 0 else ""
                        age_min = max(0, int((time.time() - ts_ms / 1000.0) / 60)) if ts_ms > 0 else -1
                        result[email] = {
                            "_ts": ts_ms,
                            "updated_ts": int(ts_ms / 1000) if ts_ms > 0 else 0,
                            "updated_age_min": age_min,
                            "updated_at": updated_at,
                            "g4_neon_pct": g4_neon,
                            "g4_carbon_pct": g4_carbon,
                            "g4_flash_pct": g4_flash,
                            "claude_pct": claude_pct,
                            "g4_reset_at": g4_reset_at,
                            "g4_reset_in_min": g4_reset_in_min,
                        }
                finally:
                    conn.close()
            except Exception:
                pass

    for v in result.values():
        v.pop("_ts", None)
    return result


def pick_best_candidates(accounts: list, running_id: str, preferred_group: str = "", strategy_cfg=None) -> list:
    """
    跨家庭组智能选号排序引擎：
    优先级：1. 排除同家庭组（含同邮箱自动关联）  2. Gemini 4 优先于仅 Flash  3. 项目首选家庭组  4. 独享组优先  5. 真实余量/近 5h 轮数
    自动跳过未登录、冷却中、启动器缺失、当前运行中、同邮箱重复实例及带风控/二次验证/串号标记的账号。

    strategy_cfg 非空时（relay_strategy.StrategyConfig），改用可配置策略引擎排序
    （滞回 / 切换冷却 / consume-first / most-quota / rotate / 配额池分组），
    否则保持上述历史语义完全不变。
    """
    if strategy_cfg is not None:
        try:
            from relay_strategy import rank_candidates

            ranked = rank_candidates(
                accounts, running_id, strategy_cfg,
                preferred_group=preferred_group, include_blocked=False,
            )
            by_id = {a["id"]: a for a in accounts}
            out = []
            for item in ranked:
                acc = by_id.get(item.account_id)
                if acc is None:
                    continue
                acc = dict(acc)
                acc["relay_score"] = round(item.score, 1)
                acc["relay_reasons"] = list(item.reasons)
                acc["recommend_reason"] = (" · ".join(item.reasons[:2]) or "空闲可用")
                out.append(acc)
            return out
        except Exception:
            pass  # 策略引擎异常时静默回退到历史排序，绝不阻断接力

    active_acc = next((a for a in accounts if a["id"] == running_id), None)
    active_grp = _infer_active_group(accounts, active_acc)
    active_email = (active_acc.get("email") or "").strip().lower() if active_acc else ""
    pref = (preferred_group or "").strip().upper()

    eligible = [
        a for a in accounts
        if a["logged_in"]
        and a["health"] != "cooldown"
        and a["app_exists"]
        and not a["running"]
        and not a["flagged"]
        and not a.get("watch_locked", False)
        and not a.get("excluded_from_relay", False)
        and not a.get("email_mismatch", False)
        and not a.get("duplicate_of")
        and not (active_email and (a.get("email") or "").strip().lower() == active_email)
    ]

    now_ts = time.time()

    def sort_key(a: dict):
        same_grp = 1 if (active_grp and a["family_group"] == active_grp) else 0
        not_pref = 0 if (pref and pref != active_grp and a["family_group"] == pref) else 1
        not_solo = 0 if a["solo_group"] else 1
        cq = a.get("cockpit_quota") if isinstance(a.get("cockpit_quota"), dict) else None
        # 超过 4 小时的旧 Cockpit 缓存不再干扰纯本地轮转排序
        if cq and cq.get("updated_ts") and (now_ts - float(cq.get("updated_ts") or 0)) > 4 * 3600:
            cq = None
        g4_pct = cq.get("g4_neon_pct") if cq else None
        if g4_pct is None and cq:
            g4_pct = cq.get("g4_carbon_pct")
        if g4_pct is not None and g4_pct <= 15:
            tier_rank = 3
        elif not a.get("has_gemini4", True) or a.get("model_tier") == "g38":
            tier_rank = 2
        elif a.get("model_tier") == "unknown":
            tier_rank = 1
        else:
            tier_rank = 0
        # 5h 满血优先于 5h 内已用；周负荷轻载优先于重载；再按 7d 轮数与最久未用时间均匀轮转
        in_5h_window = 1 if (int(a.get("turns_5h") or 0) > 0 or a.get("recency_tier") == "recent_5h") else 0
        weekly_heavy = 1 if int(a.get("turns_7d") or 0) >= 240 else 0
        g4_rank = -(g4_pct if g4_pct is not None else 50)
        return (
            same_grp,
            tier_rank,
            not_pref,
            not_solo,
            in_5h_window,
            weekly_heavy,
            g4_rank,
            a["turns_5h"],
            a["turns_7d"],
            a["latest_mtime"],
        )

    eligible.sort(key=sort_key)
    for idx, a in enumerate(eligible):
        same_grp = bool(active_grp and a["family_group"] == active_grp)
        if same_grp:
            a["recommend_reason"] = f"同组兜底 ({a['family_group']}组)"
        elif pref and pref != active_grp and a["family_group"] == pref:
            a["recommend_reason"] = f"项目首选 · {a['family_group']}组"
        elif a["solo_group"]:
            a["recommend_reason"] = f"跨组首选 · {a['family_group'] or '独立'}组独享"
        elif a["family_group"]:
            a["recommend_reason"] = f"跨组满血 · {a['family_group']}组" if idx == 0 else f"跨组可用 · {a['family_group']}组"
        else:
            a["recommend_reason"] = "空闲可用"
    return eligible


def compute_family_group_pools(accounts: list) -> list:
    """按独立家庭组聚合去重，计算每个真实 G4/Flash 额度池的余量、复位时间与代表账号。"""
    grouped: Dict[str, list] = {}
    for a in accounts:
        raw_grp = (a.get("family_group") or "").strip().upper()
        grp_key = raw_grp if raw_grp else f"__solo__:{a['id']}"
        grouped.setdefault(grp_key, []).append(a)

    pools = []
    for grp_key, grp_accs in grouped.items():
        is_solo_bucket = grp_key.startswith("__solo__:")
        grp = grp_accs[0]["id"] if is_solo_bucket else grp_key
        members = [a["id"] for a in grp_accs]
        has_running = any(a.get("running") for a in grp_accs)
        needs_relogin_count = sum(1 for a in grp_accs if a.get("email_mismatch"))
        has_gemini4 = any(a.get("has_gemini4") for a in grp_accs)

        cq_cands = []
        for a in grp_accs:
            cq = a.get("cockpit_quota") if isinstance(a.get("cockpit_quota"), dict) else None
            if cq:
                cq_cands.append((0 if not a.get("email_mismatch") else 1, -int(cq.get("updated_ts") or 0), cq))
        cq_cands.sort(key=lambda x: (x[0], x[1]))
        best_cq = cq_cands[0][2] if cq_cands else None

        g4_pct = None
        flash_pct = None
        reset_at = ""
        reset_in_min = 0
        if best_cq:
            g4_pct = best_cq.get("g4_neon_pct") if best_cq.get("g4_neon_pct") is not None else best_cq.get("g4_carbon_pct")
            flash_pct = best_cq.get("g4_flash_pct")
            reset_at = str(best_cq.get("g4_reset_at") or "")
            reset_in_min = int(best_cq.get("g4_reset_in_min") or 0)

        primary = next((a for a in grp_accs if a.get("running")), None)
        if not primary:
            primary = next(
                (a for a in grp_accs if a.get("logged_in") and not a.get("email_mismatch") and a.get("health") != "cooldown"),
                grp_accs[0],
            )

        pools.append({
            "group": grp,
            "has_gemini4": has_gemini4,
            "g4_pct": g4_pct,
            "flash_pct": flash_pct,
            "reset_at": reset_at,
            "reset_in_min": reset_in_min,
            "member_count": len(grp_accs),
            "members": members,
            "primary_account_id": primary["id"],
            "has_running": has_running,
            "is_shared_pool": (not is_solo_bucket) and (len(grp_accs) > 1),
            "needs_relogin_count": needs_relogin_count,
        })

    pools.sort(key=lambda p: (not p["has_gemini4"], -(p["g4_pct"] if p["g4_pct"] is not None else -1), p["group"]))
    return pools



def get_instance_real_email(acc_id: str) -> str:
    """从 app_storage.json 安全提取该实例实际登录绑定的 Google 邮箱账号"""
    if acc_id == "main":
        p = HOME / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
    else:
        p = MULTI_DIR / acc_id / "data" / "app_storage.json"
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d.get("agy.onboarding.lastLoginUsername", "").strip()
        except Exception:
            pass
    return ""


def compute_account_session_spans(state: dict, running_id: str, now_ts: Optional[float] = None) -> dict:
    """从 switch_history 推导每个账号最近一次切入时间、切出时间及持续分钟数。"""
    now = float(now_ts if now_ts is not None else time.time())
    today_str = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    hist = sorted((state.get("switch_history") or []), key=lambda x: int(x.get("ts") or 0))
    starts: Dict[str, int] = {}
    ends: Dict[str, int] = {}
    for h in hist:
        ts = int(h.get("ts") or 0)
        if ts <= 0:
            continue
        to_id = str(h.get("to_id") or "").strip()
        from_id = str(h.get("from_id") or "").strip()
        if to_id and to_id != "无":
            starts[to_id] = ts
        if from_id and from_id != "无":
            ends[from_id] = ts

    def _fmt(ts: int) -> str:
        if ts <= 0:
            return ""
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%H:%M") if dt.strftime("%Y-%m-%d") == today_str else dt.strftime("%m-%d %H:%M")

    result: Dict[str, dict] = {}
    for acc_id in set(starts.keys()) | set(ends.keys()):
        st_ts = starts.get(acc_id, 0)
        en_ts = ends.get(acc_id, 0)
        last_sw = max(st_ts, en_ts)
        if acc_id == running_id and st_ts > 0:
            dur = max(1, int((now - st_ts) // 60))
            result[acc_id] = {"last_switch_in": _fmt(st_ts), "last_switch_out": "进行中", "last_session_min": dur, "last_switch_ts": last_sw}
        elif st_ts > 0 and en_ts >= st_ts:
            dur = max(1, int((en_ts - st_ts) // 60))
            result[acc_id] = {"last_switch_in": _fmt(st_ts), "last_switch_out": _fmt(en_ts), "last_session_min": dur, "last_switch_ts": last_sw}
        else:
            result[acc_id] = {"last_switch_in": _fmt(st_ts), "last_switch_out": _fmt(en_ts), "last_session_min": 0, "last_switch_ts": last_sw}
    return result


def classify_account_recency(
    logged_in: bool,
    running: bool,
    health: str,
    cooldown_remaining_min: int,
    turns_5h: int,
    latest_mtime: float,
    last_switch_ts: float,
    now_ts: Optional[float] = None,
) -> dict:
    """计算账号最近使用新鲜度分层与展示标签，便于账号池一目了然区分近期已用号与满血号。"""
    now = now_ts if now_ts is not None else time.time()
    last_used_ts = int(max(float(latest_mtime or 0), float(last_switch_ts or 0)))
    age_sec = max(0, int(now - last_used_ts)) if last_used_ts > 0 else 0

    if not logged_in:
        return {"recency_tier": "unlogged", "recency_label": "待登录", "last_used_ts": 0}
    if running:
        return {"recency_tier": "running", "recency_label": "使用中", "last_used_ts": last_used_ts}
    if health == "cooldown" or cooldown_remaining_min > 0:
        return {"recency_tier": "cooldown", "recency_label": f"冷却中 · {cooldown_remaining_min}m", "last_used_ts": last_used_ts}
    if turns_5h > 0 or (last_used_ts > 0 and age_sec < 5 * 3600):
        if last_used_ts > 0 and age_sec < 3600:
            lbl = f"刚用过 · {max(1, age_sec // 60)}m前"
        elif last_used_ts > 0:
            lbl = f"5h内用过 · {datetime.fromtimestamp(last_used_ts).strftime('%H:%M')}"
        else:
            lbl = f"5h内用过 · {turns_5h}轮"
        return {"recency_tier": "recent_5h", "recency_label": lbl, "last_used_ts": last_used_ts}
    if last_used_ts > 0 and age_sec < 24 * 3600:
        dt_used = datetime.fromtimestamp(last_used_ts)
        prefix = "今日用过" if dt_used.strftime("%Y-%m-%d") == datetime.fromtimestamp(now).strftime("%Y-%m-%d") else "昨日用过"
        return {"recency_tier": "today_24h", "recency_label": f"{prefix} · {dt_used.strftime('%H:%M')}", "last_used_ts": last_used_ts}
    if last_used_ts > 0:
        days = max(1, age_sec // 86400)
        return {"recency_tier": "idle_ready", "recency_label": f"满血 · {days}天前", "last_used_ts": last_used_ts}
    return {"recency_tier": "idle_ready", "recency_label": "全新满血", "last_used_ts": 0}


def list_accounts(state: dict):
    running_id, running_pid = detect_running_instance()
    session_spans = compute_account_session_spans(state, running_id)
    now = time.time()
    cooldowns = state.get("cooldowns") or {}
    notes = state.get("notes") or {}
    calibrations = state.get("calibrations") or {}
    limit_5h = int(state.get("warn_5h_limit", WARN_5H_LIMIT))
    limit_7d = int(state.get("warn_7d_limit", WARN_7D_LIMIT))

    accounts = []
    seen_real_sessions = set()
    all_sessions = []

    main_metrics = scan_account_metrics(HOME / ".gemini")
    main_email = get_instance_real_email("main")
    main_prefix = main_email.split("@", 1)[0].strip() if main_email and "@" in main_email else ""
    main_label = f"0-{main_prefix}" if main_prefix else "0-主账号"
    candidates = [("main", main_label, "/Applications/Antigravity.app", main_metrics, main_email)]

    if MULTI_DIR.exists():
        dirs = [d for d in MULTI_DIR.iterdir() if d.is_dir()]
        dirs.sort(key=lambda d: natural_sort_key(d.name))
        for d in dirs:
            acc_id = d.name
            app_path = str(APP_DIR / f"Antigravity-{acc_id}.app")
            metrics = scan_account_metrics(d / ".gemini")
            real_email = get_instance_real_email(acc_id)
            candidates.append((acc_id, acc_id, app_path, metrics, real_email))

    # 收集去重后的最近会话（优先挂在当前运行账号名下，避免软链 brain 重复展示同一会话）
    ordered_for_sessions = sorted(candidates, key=lambda c: 0 if c[0] == running_id else 1)
    for acc_id, label, _, metrics, _ in ordered_for_sessions:
        for s in metrics["sessions"]:
            rp = s.get("real_path", s["path"])
            if rp in seen_real_sessions:
                continue
            seen_real_sessions.add(rp)
            s_copy = dict(s)
            s_copy["account_id"] = acc_id
            s_copy["account_label"] = label
            all_sessions.append(s_copy)

    group_counts = {}
    parsed_notes = {}
    for acc_id, _, _, _, _ in candidates:
        meta = parse_family_meta(notes.get(acc_id, ""))
        parsed_notes[acc_id] = meta
        grp = meta["family_group"]
        if grp:
            group_counts[grp] = group_counts.get(grp, 0) + 1

    cockpit_map = _load_cockpit_quota_cache(known_emails=[c[4] for c in candidates if c[4]])
    manual_tiers = state.get("model_tiers") or {}
    account_assignments = state.get("account_assignments") or {}
    active_watch_locks = browser_guard.get_active_watch_locks(state) if browser_guard else {}

    for acc_id, label, app_path, metrics, real_email in candidates:
        cd_until = float(cooldowns.get(acc_id, 0) or 0)
        in_cooldown = cd_until > now
        remaining_min = int((cd_until - now) / 60) + 1 if in_cooldown else 0
        cq = cockpit_map.get(real_email.strip().lower()) if real_email else None
        if in_cooldown and cq and running_id != acc_id:
            cq_g4 = cq.get("g4_neon_pct") if cq.get("g4_neon_pct") is not None else cq.get("g4_carbon_pct")
            cq_ts = float(cq.get("updated_ts") or 0)
            cd_start = cd_until - 5 * 3600
            if cq_g4 is not None and cq_g4 >= 90 and cq_ts > cd_start + 60:
                in_cooldown = False
                remaining_min = 0
                cooldowns.pop(acc_id, None)

        if acc_id == "main":
            tok = HOME / ".gemini" / "jetski-standalone-oauth-token"
            logged_in = (
                (tok.exists() and tok.stat().st_size > 0)
                or bool(real_email)
                or (HOME / ".gemini" / "antigravity").exists()
            )
        else:
            tok = MULTI_DIR / acc_id / ".gemini" / "jetski-standalone-oauth-token"
            logged_in = (
                (tok.exists() and tok.stat().st_size > 0)
                or bool(real_email)
                or (running_id == acc_id)
            )

        cal = calibrations.get(acc_id)
        cal_limits = state.get("calibrated_limits") or {}
        eff_limit_5h = max(40.0, float(cal_limits.get(acc_id) or limit_5h))
        w_5h = float(metrics.get("weighted_turns_5h", metrics["turns_5h"]))
        w_7d = float(metrics.get("weighted_turns_7d", metrics["turns_7d"]))
        is_calibrated = False
        if isinstance(cal, dict):
            cal_ts = float(cal.get("ts", 0) or 0)
            age_sec = (now - cal_ts) if cal_ts > 0 else 0
            # 5h 窗口超过 5 小时或本轮对话已完全归零时，自动恢复 5h 为 100%；7d 超过 7 天自动失效
            if age_sec < 7 * 86400:
                is_calibrated = True
                cal_reset_ts = float(cal.get("window_reset_ts") or 0)
                if age_sec >= 5 * 3600 or (cal_reset_ts > 0 and now >= cal_reset_ts) or (metrics["turns_5h"] == 0 and int(cal.get("base_5h", 0)) > 0):
                    remain_5h_pct = 100
                elif cal.get("base_w5") is not None:
                    delta_w5 = max(0.0, w_5h - float(cal.get("base_w5", w_5h)))
                    remain_5h_pct = max(0, min(100, int(round(float(cal.get("pct_5h", 100)) - delta_w5 / max(1.0, eff_limit_5h) * 100.0))))
                else:
                    delta_5h = max(0, metrics["turns_5h"] - int(cal.get("base_5h", metrics["turns_5h"])))
                    remain_5h_pct = max(0, min(100, int(round(float(cal.get("pct_5h", 100)) - delta_5h * 0.5))))
                if cal.get("base_w7") is not None:
                    delta_w7 = max(0.0, w_7d - float(cal.get("base_w7", w_7d)))
                    remain_7d_pct = max(0, min(100, int(round(float(cal.get("pct_7d", 100)) - delta_w7 / max(1.0, float(limit_7d)) * 100.0))))
                else:
                    delta_7d = max(0, metrics["turns_7d"] - int(cal.get("base_7d", metrics["turns_7d"])))
                    remain_7d_pct = max(0, min(100, int(round(float(cal.get("pct_7d", 100)) - delta_7d * 0.2))))
            else:
                remain_5h_pct = max(0, 100 - int(round(w_5h / max(1.0, eff_limit_5h) * 100)))
                remain_7d_pct = max(0, 100 - int(round(w_7d / max(1.0, float(limit_7d)) * 100)))
        else:
            remain_5h_pct = max(0, 100 - int(round(w_5h / max(1.0, eff_limit_5h) * 100)))
            remain_7d_pct = max(0, 100 - int(round(w_7d / max(1.0, float(limit_7d)) * 100)))

        meta = parsed_notes[acc_id]
        grp = meta["family_group"]
        is_solo = bool(meta["explicit_solo"] or (grp and group_counts.get(grp, 0) == 1))

        email_mismatch = False
        mismatch_hint = ""
        if acc_id != "main" and logged_in and real_email:
            id_hint = acc_id.split("-", 1)[-1].lower()
            if len(id_hint) >= 4 and id_hint not in real_email.lower():
                email_mismatch = True
                mismatch_hint = f"误绑 {real_email.split('@')[0]}，需退出重登 {id_hint}"
        elif acc_id == "main" and logged_in and real_email:
            other_hints = [c[0].split("-", 1)[-1].lower() for c in candidates if c[0] != "main" and len(c[0].split("-", 1)[-1]) >= 4]
            local_part = real_email.split("@")[0].lower()
            if any(h in local_part for h in other_hints):
                email_mismatch = True
                mismatch_hint = f"误绑 {real_email.split('@')[0]}，需退出重登主号"

        if not logged_in:
            health = "unverified"
        elif in_cooldown:
            health = "cooldown"
        elif meta["flagged"] or email_mismatch or remain_5h_pct <= 20 or remain_7d_pct <= 20:
            health = "warning"
        else:
            health = "ready"

        pace_5h, pace_5h_label = compute_quota_pace(remain_5h_pct, metrics["reset_5h_min"], 300) if logged_in else ("idle", "未登录")
        model_info = _detect_account_model_tier(acc_id, manual_tier=str(manual_tiers.get(acc_id, "")), note=notes.get(acc_id, ""))
        if cq and model_info["model_tier_source"] != "manual":
            cq_fresh = int(cq.get("updated_age_min") or 999999) <= 240
            if cq.get("g4_neon_pct") is not None:
                model_info["model_tier"] = "g4_neon"
                model_info["model_badge"] = f"G4 Neon {cq['g4_neon_pct']}%"
                model_info["has_gemini4"] = True
                model_info["model_tier_source"] = "cockpit"
            elif cq.get("g4_carbon_pct") is not None:
                model_info["model_tier"] = "g4_carbon"
                model_info["model_badge"] = f"G4 Carbon {cq['g4_carbon_pct']}%"
                model_info["has_gemini4"] = True
                model_info["model_tier_source"] = "cockpit"
            elif cq.get("g4_flash_pct") is not None and (cq_fresh or not model_info.get("has_gemini4")):
                model_info["model_tier"] = "g38"
                model_info["model_badge"] = f"仅 Flash {cq['g4_flash_pct']}%"
                model_info["has_gemini4"] = False
                model_info["model_tier_source"] = "cockpit"

        # 轻量只读 WBU 负载估算接入（仅 5h 有活跃轮次时触发，零额外空扫，真正打通 relay_strategy.py 与撞顶校准）
        wbu_5h_val = 0.0
        wbu_used_pct_5h = None
        wbu_remain_5h_pct = None
        if metrics["turns_5h"] > 0:
            try:
                _inst_p = MULTI_DIR / acc_id
                _cal_wbu = (state.get("calibrated_wbu_budgets") or {}).get(acc_id)
                _budget = float(_cal_wbu) if _cal_wbu else (
                    burn_microscope.DEFAULT_5H_WBU_BUDGET if model_info["has_gemini4"] else 2_000_000.0
                )
                _bm = burn_microscope.analyze_instance_burn(_inst_p, account_id=acc_id, window_budget_wbu=_budget)
                if _bm.get("data_status") == "ok":
                    wbu_5h_val = float(_bm.get("total_wbu_5h") or 0.0)
                    wbu_used_pct_5h = int(round(float(_bm.get("used_pct_5h") or 0.0)))
                    wbu_remain_5h_pct = int(round(float(_bm.get("remain_pct_5h") or 100.0)))
            except Exception:
                pass

        exhausted_sig = False
        tos_risk_sig = ""
        if running_id == acc_id:
            qsig = scan_quota_exhausted_signal(acc_id, window_minutes=20)
            if qsig.get("tos_suspended"):
                tos_risk_sig = str(qsig.get("snippet") or "TOS_VIOLATION / 账号停用")
                health = "warning"
            if qsig.get("exhausted"):
                exhausted_sig = True
                remain_5h_pct = min(remain_5h_pct, 5)
                if health == "ready":
                    health = "warning"
                # 若本地真实撞顶且本次窗口有足够样本，自动平滑更新 calibrated_limits 与 calibrated_wbu_budgets（4h 去重，纯本地零联网）
                if w_5h >= 15.0 or wbu_5h_val >= 200_000.0:
                    last_auto_cal = float((cal or {}).get("auto_exhausted_ts") or 0) if isinstance(cal, dict) else 0.0
                    if now - last_auto_cal >= 4 * 3600:
                        try:
                            with state_lock(shared=False):
                                fresh = load_state()
                                apply_exhausted_calibration(
                                    fresh,
                                    acc_id=acc_id,
                                    weighted_5h=w_5h,
                                    turns_5h=metrics["turns_5h"],
                                    turns_7d=metrics["turns_7d"],
                                    reset_5h_min=metrics["reset_5h_min"],
                                    now_ts=now,
                                    wbu_5h=wbu_5h_val,
                                )
                                fresh.setdefault("calibrations", {}).setdefault(acc_id, {})["auto_exhausted_ts"] = now
                                save_state(fresh)
                        except Exception:
                            pass

        accounts.append({
            "id": acc_id,
            "label": label,
            "email": real_email,
            "note": notes.get(acc_id, ""),
            "quota_exhausted_signal": exhausted_sig,
            "tos_risk_signal": tos_risk_sig,
            "family_group": grp,
            "is_manager": meta["is_manager"],
            "solo_group": is_solo,
            "explicit_solo": meta["explicit_solo"],
            "flagged": bool(meta["flagged"] or tos_risk_sig),
            "email_mismatch": email_mismatch,
            "mismatch_hint": mismatch_hint,
            "clean_note": meta["clean_note"],
            "recommend_reason": "",
            "logged_in": logged_in,
            "calibrated": is_calibrated,
            "remain_5h_pct": remain_5h_pct,
            "remain_7d_pct": remain_7d_pct,
            "wbu_5h": round(wbu_5h_val, 1),
            "wbu_used_pct_5h": wbu_used_pct_5h,
            "wbu_remain_5h_pct": wbu_remain_5h_pct,
            "pace_5h": pace_5h,
            "pace_5h_label": pace_5h_label,
            "model_tier": model_info["model_tier"],
            "model_badge": model_info["model_badge"],
            "has_gemini4": model_info["has_gemini4"],
            "model_tier_source": model_info["model_tier_source"],
            "detected_models": model_info["detected_models"],
            "cockpit_quota": cq,
            "app_path": app_path,
            "app_exists": os.path.exists(app_path),
            "running": running_id == acc_id,
            "pid": running_pid if running_id == acc_id else 0,
            "health": health,
            "turns_5h": metrics["turns_5h"],
            "turns_today": metrics["turns_today"],
            "weighted_turns_5h": metrics.get("weighted_turns_5h", float(metrics["turns_5h"])),
            "pool_turns_5h": metrics.get("pool_turns_5h", {"gemini": 0, "claude": 0, "flash": 0}),
            "limit_5h": int(round(eff_limit_5h)),
            "reset_5h_min": metrics["reset_5h_min"],
            "window_5h_start": metrics["window_5h_start"],
            "reset_5h_at": metrics["reset_5h_at"],
            "active_min_5h": metrics["active_min_5h"],
            "active_min_today": metrics["active_min_today"],
            "idle_hours": metrics["idle_hours"],
            "weekly_load_tier": metrics["weekly_load_tier"],
            "turns_7d": metrics["turns_7d"],
            "limit_7d": limit_7d,
            "kb_7d": metrics["kb_7d"],
            "latest_active": metrics["latest_active"],
            "latest_mtime": metrics["latest_mtime"],
            "last_switch_in": session_spans.get(acc_id, {}).get("last_switch_in", ""),
            "last_switch_out": session_spans.get(acc_id, {}).get("last_switch_out", ""),
            "last_session_min": session_spans.get(acc_id, {}).get("last_session_min", 0),
            **classify_account_recency(
                logged_in=logged_in,
                running=(running_id == acc_id),
                health=health,
                cooldown_remaining_min=remaining_min,
                turns_5h=metrics["turns_5h"],
                latest_mtime=metrics["latest_mtime"],
                last_switch_ts=session_spans.get(acc_id, {}).get("last_switch_ts", 0),
            ),
            "cooldown_remaining_min": remaining_min,
            "watch_locked": bool(acc_id in active_watch_locks),
            "assigned_to": str(account_assignments.get(acc_id) or "").strip(),
            "excluded_from_relay": bool(str(account_assignments.get(acc_id) or "").strip()),
            "duplicate_of": "",
        })

    # 标记同邮箱撞车实例（便于 UI 提示避免重复登录浪费配置）
    email_owners: Dict[str, str] = {}
    for a in sorted(accounts, key=lambda x: (not x["running"], not x["logged_in"], x["id"] != "main", x["id"])):
        em = str(a.get("email") or "").strip().lower()
        if em and em not in email_owners:
            email_owners[em] = a["id"]
    prefix_owners = {em.split("@", 1)[0]: oid for em, oid in email_owners.items() if "@" in em}
    for a in accounts:
        em = str(a.get("email") or "").strip().lower()
        if em and em in email_owners and email_owners[em] != a["id"]:
            a["duplicate_of"] = email_owners[em]
        elif not a.get("logged_in"):
            short_id = a["id"].split("-", 1)[-1].lower()
            if short_id in prefix_owners and prefix_owners[short_id] != a["id"]:
                a["duplicate_of"] = prefix_owners[short_id]

    pref_grp = str((state.get("workspace_groups") or {}).get(state.get("workspace", ""), ""))
    ranked = pick_best_candidates(accounts, running_id, preferred_group=pref_grp)
    recommended_ids = [a["id"] for a in ranked[:6]]

    all_sessions.sort(key=lambda x: x["mtime"], reverse=True)
    recent_sessions = [
        {
            "account_id": s["account_id"],
            "account_label": s["account_label"],
            "conv_id": s["conv_id"],
            "path": s["path"],
            "time": datetime.fromtimestamp(s["mtime"]).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for s in all_sessions[:8]
    ]
    return accounts, recent_sessions, running_id, recommended_ids



def _atomic_write_text(target: Path, content: str) -> None:
    """临时文件 + os.replace 原子写入，防止 SMB/磁盘断流写坏目标文件。"""
    tmp = target.parent / f".{target.name}.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)


def detect_3tb_brain_dir(timeout_sec: float = 0.8) -> Optional[Path]:
    """探测本地挂载的黑苹果 3TB 知识库中心仓 (SSOT)，默认关闭以避免触发 macOS 网络宗卷权限弹窗。"""
    if os.environ.get("AGY_ENABLE_3TB", "").strip().lower() not in ("1", "true", "yes"):
        return None
    vol_root = Path("/Volumes")
    try:
        mounted_names = set(os.listdir(vol_root)) if vol_root.exists() else set()
    except Exception:
        return None
    candidates = [vol_root / name for name in ("100.124.49.41", "3TB_DATA", "E") if name in mounted_names]
    if not candidates:
        return None

    result_box: List[Optional[Path]] = [None]

    def _probe() -> None:
        for cand in candidates:
            target = cand / "02-知识库" / "tom-brain-2026"
            try:
                if target.exists():
                    result_box[0] = target
                    return
            except Exception:
                continue

    # 使用 daemon 线程替代 ThreadPoolExecutor，防止 stale SMB 阻塞 Python 进程 atexit 退出长达 10s+
    th = threading.Thread(target=_probe, daemon=True)
    th.start()
    th.join(timeout=timeout_sec)
    return result_box[0]


_ZH_I18N_EXACT = {
    "Settings": "设置",
    "General": "通用",
    "Models": "模型",
    "Orchestrator Settings": "编排器设置",
    "Orchestrator Model": "规划模型",
    "Executor Model": "执行模型",
    "Appearance": "外观",
    "Plugins": "插件",
    "Skills": "技能",
    "Rules": "规则",
    "MCP Servers": "MCP 服务",
    "New Conversation": "新建对话",
    "Conversations": "对话列表",
    "Search": "搜索",
    "Give Feedback": "反馈建议",
    "Sign Out": "退出登录",
    "Sign In": "登录",
    "Check for Updates...": "检查更新...",
    "Workspace": "工作区",
    "Inbox": "收件箱",
    "Account": "账号",
    "Usage": "用量",
    "Quota": "配额",
    "Privacy": "隐私",
    "Security": "安全",
    "Shortcuts": "快捷键",
    "Notifications": "通知",
    "Voice": "语音",
    "Browser": "浏览器",
    "Terminal": "终端",
    "Artifacts": "产物",
    "Files": "文件",
    "Ask anything, @ to mention, / for actions": "输入任意内容，@ 引用文件，/ 触发指令",
    "Planning": "规划",
    "Fast": "快速",
    "Turbo": "极速",
    "Auto-approve": "自动审批",
    "Save": "保存",
    "Cancel": "取消",
    "Apply": "应用",
    "Reset": "重置",
    "Enable": "启用",
    "Disable": "停用",
    "Installed": "已安装",
    "Marketplace": "应用市场",
    "History": "历史记录",
    "Context": "上下文",
    "Copy": "复制",
    "Delete": "删除",
    "Rename": "重命名",
    "Close": "关闭",
    "Open": "打开",
    "Refresh": "刷新",
    "Loading...": "加载中...",
    "No results": "无结果",
    "Clear": "清空",
    "Done": "完成",
    "Continue": "继续",
    "Retry": "重试",
    "Stop": "停止",
    "Send": "发送",
    "Edit": "编辑",
    "View": "查看",
    "Help": "帮助",
    "About": "关于",
    "Theme": "主题",
    "Light": "浅色",
    "Dark": "深色",
    "System": "跟随系统",
    "Language": "语言",
    "Default": "默认",
    "Custom": "自定义",
    "Enabled": "已启用",
    "Disabled": "已停用",
    "Connected": "已连接",
    "Disconnected": "未连接",
    "Status": "状态",
    "Details": "详情",
    "Feedback": "反馈",
    "Documentation": "文档",
    "Changelog": "更新日志",
    "Manage": "管理",
    "Add": "添加",
    "Remove": "移除",
    "Update": "更新",
    "Install": "安装",
    "Uninstall": "卸载",
    "Configure": "配置",
    "Permissions": "权限",
    "Tools": "工具",
    "Agents": "智能体",
    "Workflows": "工作流",
    "Memory": "记忆",
    "Knowledge": "知识库",
    "Export": "导出",
    "Import": "导入",
    "Thinking": "思考过程",
    "Thought for": "已思考",
    "Review": "审阅",
    "Approve": "批准",
    "Reject": "拒绝",
    "Accept": "接受",
    "Discard": "丢弃",
    "Proceed": "继续执行",
    "Plan": "计划",
    "Execute": "执行",
    "Walkthrough": "说明",
    "Task List": "任务列表",
    "Diff": "差异",
    "Changes": "变更",
    "Agent": "智能体",
    "Subagents": "子代理",
    "Background Tasks": "后台任务",
    "Open in Editor": "在编辑器打开",
    "Copy Path": "复制路径",
    "New Window": "新建窗口",
    "Recent": "最近",
    "Pinned": "置顶",
    "Archived": "已归档",
    "Archive": "归档",
    "Unarchive": "取消归档",
    "Star": "标星",
    "Search conversations...": "搜索对话...",
    "No conversations yet": "暂无对话",
    "Model Selection": "模型选择",
    "Reasoning Effort": "推理深度",
    "Use AI Credits": "启用 AI 积分",
    "Show more": "展开更多",
    "Show less": "收起",
    "Collapse": "折叠",
    "Expand": "展开",
    "Download": "下载",
    "Upload": "上传",
    "Attach": "附加",
    "Mention": "引用",
    "Commands": "指令",
    "Preview": "预览",
    "Logs": "日志",
    "Output": "输出",
    "Errors": "错误",
    "Warnings": "警告",
    "All": "全部",
    "Active": "活跃",
    "Completed": "已完成",
    "Failed": "失败",
    "Running": "运行中",
    "Pending": "等待中",
    "Sign in with Google": "使用 Google 登录",
}


def _build_zh_i18n_js(enable: bool = True, instance_label: str = "", is_mismatch: bool = False) -> str:
    """生成无损 CDP DOM 简体中文实时翻译脚本（跳过代码/编辑器/输入框，支持一键还原与实例角标）。"""
    if not enable:
        return """(() => {
  try {
    const b = document.getElementById('__agySwitchBadge'); if (b) b.remove();
    if (window.__agyZhObs) { window.__agyZhObs.disconnect(); window.__agyZhObs = null; }
    if (window.__agyZhOrigText) {
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) {
        const o = window.__agyZhOrigText.get(n);
        if (o !== undefined && n.nodeValue !== o) n.nodeValue = o;
      }
    }
    document.querySelectorAll('[data-agy-zh-ph]').forEach(el => {
      el.setAttribute('placeholder', el.getAttribute('data-agy-zh-ph'));
      el.removeAttribute('data-agy-zh-ph');
    });
    document.querySelectorAll('[data-agy-zh-aria]').forEach(el => {
      el.setAttribute('aria-label', el.getAttribute('data-agy-zh-aria'));
      el.removeAttribute('data-agy-zh-aria');
    });
    window.__agyZhEnabled = false;
  } catch (e) {}
})()"""

    dict_json = json.dumps(_ZH_I18N_EXACT, ensure_ascii=False)
    return f"""(() => {{
  try {{
    const EXACT = {dict_json};
    if (!window.__agyZhOrigText) window.__agyZhOrigText = new WeakMap();
    window.__agyZhEnabled = true;
    const SKIP_SEL = 'pre,code,textarea,input,.monaco-editor,[contenteditable="true"],[data-message-author-role]';
    const tr = (s) => {{
      if (!s) return null;
      const t = s.trim();
      if (!t) return null;
      if (EXACT[t]) return s.replace(t, EXACT[t]);
      let m = t.match(/^(\\d+)\\s*m(?:in|ins|inute|inutes)?\\s+ago$/i);
      if (m) return s.replace(t, m[1] + ' 分钟前');
      m = t.match(/^(\\d+)\\s*h(?:r|rs|our|ours)?\\s+ago$/i);
      if (m) return s.replace(t, m[1] + ' 小时前');
      m = t.match(/^(\\d+)\\s*d(?:ay|ays)?\\s+ago$/i);
      if (m) return s.replace(t, m[1] + ' 天前');
      m = t.match(/^Thought for (\\d+)s$/i);
      if (m) return s.replace(t, '已思考 ' + m[1] + ' 秒');
      m = t.match(/^(\\d+)\\s+files?\\s+changed$/i);
      if (m) return s.replace(t, m[1] + ' 个文件变更');
      return null;
    }};
    const applyNode = (n) => {{
      if (!n || !n.parentElement) return;
      if (n.parentElement.closest(SKIP_SEL)) return;
      const cur = n.nodeValue;
      if (!cur) return;
      const next = tr(cur);
      if (next && next !== cur) {{
        if (!window.__agyZhOrigText.has(n)) window.__agyZhOrigText.set(n, cur);
        n.nodeValue = next;
      }}
    }};
    const applyAttrs = (root) => {{
      if (!root || !root.querySelectorAll) return;
      root.querySelectorAll('[placeholder],[aria-label]').forEach(el => {{
        if (el.closest('.monaco-editor,[contenteditable="true"]')) return;
        const ph = el.getAttribute('placeholder');
        if (ph && EXACT[ph.trim()]) {{
          if (!el.hasAttribute('data-agy-zh-ph')) el.setAttribute('data-agy-zh-ph', ph);
          el.setAttribute('placeholder', EXACT[ph.trim()]);
        }}
        const ar = el.getAttribute('aria-label');
        if (ar && EXACT[ar.trim()]) {{
          if (!el.hasAttribute('data-agy-zh-aria')) el.setAttribute('data-agy-zh-aria', ar);
          el.setAttribute('aria-label', EXACT[ar.trim()]);
        }}
      }});
    }};
    const walk = (root) => {{
      if (!root) return;
      const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) applyNode(n);
      applyAttrs(root);
    }};
    walk(document.body);
    try {{
      const lbl = {json.dumps(instance_label)};
      const bad = {json.dumps(bool(is_mismatch))};
      let b = document.getElementById('__agySwitchBadge');
      if (lbl) {{
        if (!b) {{
          b = document.createElement('div');
          b.id = '__agySwitchBadge';
          b.style.cssText = 'position:fixed;top:6px;right:148px;z-index:999999;pointer-events:none;font:600 11px/1.2 -apple-system,sans-serif;padding:4px 9px;border-radius:999px;backdrop-filter:blur(8px);box-shadow:0 2px 8px rgba(0,0,0,.22);';
          document.body.appendChild(b);
        }}
        b.textContent = lbl;
        b.style.background = bad ? 'rgba(234,88,12,.92)' : 'rgba(15,23,42,.72)';
        b.style.color = '#fff';
        b.style.border = bad ? '1px solid rgba(254,215,170,.7)' : '1px solid rgba(148,163,184,.3)';
      }} else if (b) {{
        b.remove();
      }}
    }} catch (e) {{}}
    if (window.__agyZhObs) window.__agyZhObs.disconnect();
    window.__agyZhObs = new MutationObserver((muts) => {{
      if (!window.__agyZhEnabled) return;
      for (const m of muts) {{
        if (m.type === 'characterData') applyNode(m.target);
        else if (m.type === 'childList') {{
          m.addedNodes.forEach(nd => {{
            if (nd.nodeType === 3) applyNode(nd);
            else if (nd.nodeType === 1) walk(nd);
          }});
        }}
      }}
    }});
    window.__agyZhObs.observe(document.body, {{ childList: true, subtree: true, characterData: true }});
  }} catch (e) {{}}
}})()"""


def _cdp_eval_on_pages(js: str, port: int = ZH_UI_CDP_PORT, timeout: float = 2.0) -> dict:
    """纯 Python stdlib 通过本地回环 CDP 端口向 Antigravity 页面注入 JS（零第三方依赖）。"""
    import base64
    import hashlib
    import struct

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=timeout) as resp:
            targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return {
            "ok": False,
            "injected": 0,
            "port": port,
            "reason": "Antigravity 当前窗口未开启本地调试端口，切号重开一次即可生效",
        }

    pages = [t for t in (targets if isinstance(targets, list) else []) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    injected = 0
    for pg in pages:
        ws_url = str(pg["webSocketDebuggerUrl"])
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        p = parsed.port or port
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"
        sock = None
        try:
            sock = socket.create_connection((host, p), timeout=timeout)
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host}:{p}\r\n"
                f"Origin: http://127.0.0.1:{p}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(req.encode("ascii"))
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
            if b"101" not in buf.split(b"\r\n", 1)[0]:
                continue
            payload = json.dumps({
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {"expression": js, "silent": True},
            }).encode("utf-8")
            mask = os.urandom(4)
            plen = len(payload)
            if plen < 126:
                header = struct.pack("!BB", 0x81, 0x80 | plen)
            elif plen < 65536:
                header = struct.pack("!BBH", 0x81, 0x80 | 126, plen)
            else:
                header = struct.pack("!BBQ", 0x81, 0x80 | 127, plen)
            masked = bytes(payload[i] ^ mask[i % 4] for i in range(plen))
            sock.sendall(header + mask + masked)
            try:
                sock.settimeout(min(timeout, 0.8))
                sock.recv(1024)
            except Exception:
                pass
            injected += 1
        except Exception:
            continue
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    return {"ok": injected > 0, "injected": injected, "port": port}


def archive_old_sessions_to_3tb(days: int = 30) -> dict:
    """将 30 天前的非软链旧会话 brain 目录安全归档到 3TB，保持 M5 本地轻量秒开。"""
    tb3_brain = detect_3tb_brain_dir(timeout_sec=1.5)
    if not tb3_brain:
        return {"ok": False, "error": "3TB 存储未在线，已中止归档以保护本地数据"}
    vol_root = tb3_brain.parent.parent
    archive_root = vol_root / "05-历史归档" / "agy-sessions-archive"
    cutoff = time.time() - max(1, int(days)) * 86400

    targets: List[Tuple[str, Path]] = [("main", HOME / ".gemini" / "antigravity" / "brain")]
    if MULTI_DIR.is_dir():
        for d in sorted(MULTI_DIR.iterdir(), key=lambda p: natural_sort_key(p.name)):
            if d.is_dir():
                targets.append((d.name, d / ".gemini" / "antigravity" / "brain"))

    moved_count = 0
    freed_bytes = 0
    for acc_id, brain_dir in targets:
        if not brain_dir.is_dir() or brain_dir.is_symlink():
            continue
        acc_dest = archive_root / acc_id
        for item in brain_dir.iterdir():
            if not item.is_dir() or item.is_symlink():
                continue
            try:
                mt = item.stat().st_mtime
                if mt >= cutoff:
                    continue
                dest_dir = acc_dest / item.name
                if dest_dir.exists():
                    continue
                sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                acc_dest.mkdir(parents=True, exist_ok=True)
                shutil.move(str(item), str(dest_dir))
                moved_count += 1
                freed_bytes += sz
            except Exception:
                continue

    return {
        "ok": True,
        "moved_count": moved_count,
        "freed_mb": round(freed_bytes / (1024 * 1024), 1),
        "dest": str(archive_root),
    }


def _dir_size_bytes(path: Path) -> int:
    """安全统计目录体积（不跟随外部软链，容错权限异常）。"""
    total = 0
    try:
        if path.is_symlink() or not path.exists():
            return 0
        if path.is_file():
            return path.stat().st_size
        for root, dirs, files in os.walk(path, followlinks=False):
            for f in files:
                fp = Path(root) / f
                try:
                    if not fp.is_symlink():
                        total += fp.stat().st_size
                except Exception:
                    pass
    except Exception:
        pass
    return total


def audit_cache_volumes() -> dict:
    """全池扫描 Brain、Browser Profile 与 Electron 缓存体积，返回可安全清理空间与大户排行。"""
    targets = [("main", HOME / ".gemini", HOME / "Library" / "Application Support" / "Antigravity")]
    if MULTI_DIR.exists():
        for d in sorted(MULTI_DIR.iterdir(), key=lambda x: natural_sort_key(x.name)):
            if d.is_dir():
                targets.append((d.name, d / ".gemini", d / "data"))

    now = time.time()
    brain_bytes = 0
    browser_bytes = 0
    electron_bytes = 0
    cleanable_bytes = 0
    items = []

    electron_subdirs = [
        ("Cache/Cache_Data", True),
        ("Code Cache", True),
        ("GPUCache", True),
        ("DawnGraphiteCache", True),
        ("DawnWebGPUCache", True),
        ("Crashpad/completed", True),
        ("logs", False),
    ]

    for acc_id, gdir, data_dir in targets:
        brain_root = gdir / "antigravity" / "brain"
        if brain_root.is_dir() and not brain_root.is_symlink():
            for conv in brain_root.iterdir():
                if not conv.is_dir() or conv.is_symlink():
                    continue
                bsz = _dir_size_bytes(conv)
                brain_bytes += bsz
                if bsz >= 1024 * 1024:
                    try:
                        age = max(0, int((now - conv.stat().st_mtime) / 86400))
                    except Exception:
                        age = 0
                    items.append({
                        "account_id": acc_id,
                        "category": "brain",
                        "name": f"对话 {conv.name[:8]}",
                        "path": str(conv),
                        "mb": round(bsz / (1024 * 1024), 1),
                        "age_days": age,
                        "cleanable": False,
                    })
                sbx = conv / "browser_sandbox"
                if sbx.is_dir() and not sbx.is_symlink():
                    ssz = _dir_size_bytes(sbx)
                    browser_bytes += ssz
                    up = sbx / "uploads"
                    if up.is_dir():
                        cleanable_bytes += _dir_size_bytes(up)

        for bname in ("antigravity-browser-profile", "browser_recordings"):
            bp = gdir / bname
            if bp.is_dir() and not bp.is_symlink():
                sz = _dir_size_bytes(bp)
                browser_bytes += sz
                if sz >= 1024 * 1024:
                    items.append({
                        "account_id": acc_id,
                        "category": "browser",
                        "name": bname,
                        "path": str(bp),
                        "mb": round(sz / (1024 * 1024), 1),
                        "age_days": 0,
                        "cleanable": False,
                    })

        if data_dir.is_dir():
            for sub, is_cleanable in electron_subdirs:
                sp = data_dir / sub
                if sp.is_dir() and not sp.is_symlink():
                    sz = _dir_size_bytes(sp)
                    electron_bytes += sz
                    if is_cleanable:
                        cleanable_bytes += sz
                    if sz >= 1024 * 1024:
                        items.append({
                            "account_id": acc_id,
                            "category": "electron_cache",
                            "name": sub,
                            "path": str(sp),
                            "mb": round(sz / (1024 * 1024), 1),
                            "age_days": 0,
                            "cleanable": is_cleanable,
                        })

    items.sort(key=lambda x: x["mb"], reverse=True)
    total_bytes = brain_bytes + browser_bytes + electron_bytes
    return {
        "ok": True,
        "scanned_at": datetime.now().strftime("%H:%M:%S"),
        "total_mb": round(total_bytes / (1024 * 1024), 1),
        "brain_mb": round(brain_bytes / (1024 * 1024), 1),
        "browser_mb": round(browser_bytes / (1024 * 1024), 1),
        "electron_cache_mb": round(electron_bytes / (1024 * 1024), 1),
        "cleanable_mb": round(cleanable_bytes / (1024 * 1024), 1),
        "top_items": items[:12],
    }


def clean_safe_caches() -> dict:
    """安全清理非运行中账号的可再生 Electron 缓存与临时上传目录（绝不触碰登录态、规则或对话记忆）。"""
    running_id, _ = detect_running_instance()
    targets = [("main", HOME / ".gemini", HOME / "Library" / "Application Support" / "Antigravity")]
    if MULTI_DIR.exists():
        for d in sorted(MULTI_DIR.iterdir(), key=lambda x: natural_sort_key(x.name)):
            if d.is_dir():
                targets.append((d.name, d / ".gemini", d / "data"))

    clean_subdirs = [
        "Cache/Cache_Data",
        "Code Cache",
        "GPUCache",
        "DawnGraphiteCache",
        "DawnWebGPUCache",
        "Crashpad/completed",
    ]
    freed = 0
    cleaned_dirs = 0
    for acc_id, gdir, data_dir in targets:
        if running_id and acc_id == running_id:
            continue
        if data_dir.is_dir():
            for sub in clean_subdirs:
                sp = data_dir / sub
                if sp.is_dir() and not sp.is_symlink():
                    sz = _dir_size_bytes(sp)
                    try:
                        shutil.rmtree(sp)
                        sp.mkdir(parents=True, exist_ok=True)
                        freed += sz
                        cleaned_dirs += 1
                    except Exception:
                        pass
        brain_root = gdir / "antigravity" / "brain"
        if brain_root.is_dir() and not brain_root.is_symlink():
            for up in brain_root.glob("*/browser_sandbox/uploads"):
                if up.is_dir() and not up.is_symlink():
                    sz = _dir_size_bytes(up)
                    try:
                        shutil.rmtree(up)
                        freed += sz
                        cleaned_dirs += 1
                    except Exception:
                        pass
    return {
        "ok": True,
        "freed_mb": round(freed / (1024 * 1024), 1),
        "cleaned_dirs": cleaned_dirs,
        "skipped_running": running_id,
    }


def detect_active_agent_turn(acc_id: str, window_sec: float = 15.0) -> dict:
    """检测指定账号是否有正在活跃输出中的 Agent 对话（用于切号防误杀）。"""
    base_dir = (HOME / ".gemini") if acc_id == "main" else (MULTI_DIR / acc_id / ".gemini")
    brain_dir = base_dir / "antigravity" / "brain"
    if not brain_dir.is_dir():
        return {"active": False, "age_sec": -1, "conv_id": ""}
    newest_mtime = 0.0
    newest_cid = ""
    for tr in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
        try:
            mt = tr.stat().st_mtime
            if mt > newest_mtime:
                newest_mtime = mt
                newest_cid = tr.parent.parent.parent.name
        except Exception:
            continue
    if newest_mtime <= 0:
        return {"active": False, "age_sec": -1, "conv_id": ""}
    age = time.time() - newest_mtime
    if age <= window_sec:
        return {"active": True, "age_sec": round(age, 1), "conv_id": newest_cid}
    return {"active": False, "age_sec": round(age, 1), "conv_id": newest_cid}


def sync_agy_cli_scope(acc_id: str) -> dict:
    """同步当前激活账号到 ~/.agy-switch/agy_cli_env.sh，供终端 agy CLI 自动隔离凭证作用域。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    env_file = STATE_DIR / "agy_cli_env.sh"
    if not acc_id or acc_id == "main":
        content = "# AGY Switch managed scope\nunset ANTIGRAVITY_CREDENTIAL_SCOPE\n"
    else:
        content = (
            "# AGY Switch managed scope\n"
            "export AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1\n"
            f'export ANTIGRAVITY_CREDENTIAL_SCOPE="{acc_id}"\n'
        )
    _atomic_write_text(env_file, content)
    return {"ok": True, "scope": acc_id or "main", "path": str(env_file)}


def check_upstream_releases() -> dict:
    """零限流并发探测反重力生态上游仓库最新 Release Tag。"""
    repos = [
        ("RMvdesi/obsidian-prism", "Obsidian Prism"),
        ("jlcodes99/cockpit-tools", "Cockpit Tools"),
        ("INK-Q/agy-fast", "agy-fast"),
        ("Domush/antigravity-plugin-context-mode", "context-mode"),
        ("n2ns/antigravity-panel", "Antigravity Panel"),
        ("lbjlaq/Antigravity-Manager", "Antigravity Manager"),
    ]

    def _probe_one(repo_info: Tuple[str, str]) -> dict:
        slug, name = repo_info
        url = f"https://github.com/{slug}/releases/latest"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AGY-Switch/6.4"})
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                final_url = resp.geturl()
            tag = final_url.rstrip("/").split("/")[-1]
            if tag in ("releases", "latest", ""):
                tag = "暂无 Release"
            return {"repo": slug, "name": name, "latest_tag": tag, "url": final_url}
        except Exception:
            return {"repo": slug, "name": name, "latest_tag": "不可达", "url": url}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_probe_one, repos))

    return {
        "checked_at": datetime.now().strftime("%H:%M:%S"),
        "repos": results,
    }


def sync_handoff_to_3tb(content: str, filename: str = "HANDOFF_AUTO.md") -> Optional[str]:
    """安全原子镜像交接单至 3TB 母本，实现跨机器无缝上下文共享"""
    brain = detect_3tb_brain_dir()
    if not brain:
        return None
    try:
        dest_dir = brain / "06-Codex对话" / "AGY_Handoff"
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / filename
        _atomic_write_text(target, content)
        latest = dest_dir / "HANDOFF_LATEST.md"
        _atomic_write_text(latest, content)
        try:
            fleet_telemetry.sync_projects_and_lanes_to_3tb(Path(DEFAULT_WORKSPACE), brain)
        except Exception:
            pass
        return str(target)
    except Exception:
        return None


def _project_handoff_slug(workspace: str, project: str = "") -> str:
    """将项目名或工作区目录转为安全的文件名 slug，用于按项目分文件存储交接单防覆盖。"""
    raw = (project or "").strip()
    if not raw:
        ws_path = Path(workspace or DEFAULT_WORKSPACE)
        raw = ws_path.name or "workspace"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._").lower()
    return slug[:48] or "workspace"


def _backup_handoff_file(out_path: Path, hist_dir: Path, prefix: str = "HANDOFF") -> str:
    """覆写交接单前自动归档旧文件到 .handoff_history/（按前缀保留最近 10 份），防跨项目误覆盖。"""
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        return ""
    hist_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(out_path.stat().st_mtime).strftime("%Y%m%d_%H%M%S")
    backup = hist_dir / f"{prefix}_{stamp}.md"
    if backup.exists():
        backup = hist_dir / f"{prefix}_{stamp}_{int(time.time() * 1000) % 1000:03d}.md"
    backup_str = ""
    try:
        backup.write_bytes(out_path.read_bytes())
        backup_str = str(backup)
    except Exception:
        pass
    old_files = sorted(hist_dir.glob(f"{prefix}_*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in old_files[10:]:
        try:
            stale.unlink()
        except Exception:
            pass
    return backup_str


def generate_handoff(workspace: str, transcript_path: str = "", max_turns: int = 12, extra_note: str = "", project: str = "") -> dict:
    """生成 HANDOFF_AUTO.md（附带 git status 摘要与用户特别交代），按项目同步独立文件防覆盖，归档旧交接单并复制接力词到剪贴板"""
    ws = Path(workspace)
    if not ws.exists():
        raise ValueError(f"工作区目录不存在: {workspace}")

    if not transcript_path:
        state = load_state()
        _, sessions, _, _ = list_accounts(state)
        if not sessions:
            raise ValueError("未找到任何可用的 transcript.jsonl 日志")
        transcript_path = sessions[0]["path"]

    turns = []
    with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = obj.get("type", "")
            content = (obj.get("content") or "").strip()
            if t not in ("USER_INPUT", "PLANNER_RESPONSE") or not content:
                continue
            role = "用户" if t == "USER_INPUT" else "AI"
            if len(content) > 1200:
                content = content[:1200] + "\n...(内容过长已截断)"
            turns.append((role, obj.get("created_at", ""), content))
    turns = turns[-max_turns:]

    git_summary = ""
    try:
        gs = subprocess.check_output(
            ["git", "-C", str(ws), "status", "--short"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).strip()
        if gs:
            git_summary = f"\n## 当前工作区 Git 变更\n```text\n{gs}\n```\n"
    except Exception:
        pass

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    project_slug = _project_handoff_slug(workspace, project=project)
    project_handoff_dir = ws / ".handoff_projects"
    project_handoff_path = project_handoff_dir / f"{project_slug}_auto.md"
    note_block = f"\n## 给下一个号的特别交代\n{extra_note.strip()}\n" if extra_note.strip() else ""
    lines = [
        "# Antigravity 跨账号自动交接单 (HANDOFF_AUTO)",
        "",
        f"- **生成时间**: {now_str}",
        f"- **工作区**: `{workspace}`",
        f"- **项目隔离档**: `{project_handoff_path}`（slug: `{project_slug}`）",
        f"- **原始日志**: `{transcript_path}`",
        note_block,
        git_summary,
        "## 最近对话上下文（按时间顺序）",
        "",
    ]
    for role, ts, content in turns:
        ts_clean = ts.replace("T", " ")[:19] if ts else ""
        lines.append(f"### [{role}] {ts_clean}")
        lines.append("")
        lines.append(content)
        lines.append("")

    content_text = "\n".join(lines)
    out_path = ws / "HANDOFF_AUTO.md"
    backup_file = _backup_handoff_file(out_path, ws / ".handoff_history", prefix="HANDOFF")
    out_path.write_text(content_text, encoding="utf-8")

    written_project_file = ""
    try:
        project_handoff_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(project_handoff_path, content_text)
        written_project_file = str(project_handoff_path)
    except Exception:
        pass

    try:
        subprocess.run(["/usr/bin/pbcopy"], input=RELAY_PROMPT, text=True, check=False, timeout=2)
    except Exception:
        pass

    # 3TB 中心仓远程同步 (SSOT)
    tb_synced_path = sync_handoff_to_3tb(content_text, filename=f"HANDOFF_{project_slug}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md")

    return {
        "handoff_path": str(out_path),
        "project_slug": project_slug,
        "project_handoff_file": written_project_file,
        "backup_file": backup_file,
        "turns": len(turns),
        "clipboard": RELAY_PROMPT,
        "tb3_path": tb_synced_path,
    }


def account_ag_dir(acc_id: str) -> Path:
    if not acc_id or acc_id == "main":
        return HOME / ".gemini" / "antigravity"
    return MULTI_DIR / acc_id / ".gemini" / "antigravity"


def _sqlite_safe_copy(src: Path, dst: Path):
    """使用 SQLite 在线备份 API 安全复制数据库，避免 WAL 损坏。"""
    if not src.exists() or src.resolve() == dst.resolve():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm"):
        stale = Path(str(dst) + suffix)
        if stale.exists():
            try:
                stale.unlink()
            except Exception:
                pass
    tmp = Path(str(dst) + ".sync.tmp")
    try:
        src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(str(tmp))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        os.replace(tmp, dst)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def _merge_dir_into(src: Path, dst: Path):
    """递归合并 src 中独有的文件/子目录到 dst，绝不删除冲突未迁移文件"""
    dst.mkdir(parents=True, exist_ok=True)
    for item in list(src.iterdir()):
        target = dst / item.name
        if not target.exists():
            try:
                shutil.move(str(item), str(target))
            except Exception:
                pass
        elif item.is_dir() and target.is_dir() and not target.is_symlink():
            _merge_dir_into(item, target)
            try:
                item.rmdir()
            except OSError:
                pass


def sync_conversations(source_id: str, target_id: str):
    """
    跨账号安全同步本地会话列表与历史索引（仅在旧进程已确认退出后执行）：
    - 仅共享 conversations 与 annotations 目录（保持每个隔离账号 brain 日志统计独立，不污染轮数！）
    - 安全备份同步 conversation_summaries.db 与 agyhub_summaries_proto.pb
    """
    canonical = HOME / ".gemini" / "antigravity"
    source_ag = account_ag_dir(source_id)
    target_ag = account_ag_dir(target_id)
    if not canonical.exists():
        return
    target_ag.mkdir(parents=True, exist_ok=True)

    for dname in ("conversations", "annotations"):
        canon_d = canonical / dname
        canon_d.mkdir(parents=True, exist_ok=True)
        for ag_dir in (source_ag, target_ag):
            if ag_dir.resolve() == canonical.resolve():
                continue
            d = ag_dir / dname
            if d.is_symlink():
                try:
                    if d.resolve() == canon_d.resolve():
                        continue
                except Exception:
                    pass
                d.unlink()
            elif d.exists() and d.is_dir():
                _merge_dir_into(d, canon_d)
                # 仅在目录已完全排空时才移除并建软链；若有冲突文件则移入备份目录保留，绝不丢数据
                remaining = list(d.iterdir())
                if remaining:
                    bak = ag_dir / f"{dname}.conflict_bak_{int(time.time())}"
                    d.rename(bak)
                else:
                    d.rmdir()
            try:
                d.symlink_to(canon_d)
            except Exception:
                pass

    canon_db = canonical / "conversation_summaries.db"
    src_db = source_ag / "conversation_summaries.db"
    tgt_db = target_ag / "conversation_summaries.db"

    def _db_score(p: Path) -> tuple:
        if not p.exists():
            return (0, 0.0)
        try:
            st = p.stat()
            return (1 if st.st_size > 131072 else 0, st.st_mtime)
        except Exception:
            return (0, 0.0)

    if src_db.exists() and src_db.resolve() != canon_db.resolve():
        if _db_score(src_db) > _db_score(canon_db):
            _sqlite_safe_copy(src_db, canon_db)

    if canon_db.exists() and tgt_db.resolve() != canon_db.resolve():
        _sqlite_safe_copy(canon_db, tgt_db)

    canon_pb = canonical / "agyhub_summaries_proto.pb"
    src_pb = source_ag / "agyhub_summaries_proto.pb"
    tgt_pb = target_ag / "agyhub_summaries_proto.pb"
    if src_pb.exists() and src_pb.resolve() != canon_pb.resolve():
        try:
            if not canon_pb.exists() or (
                src_pb.stat().st_size > 4096 and src_pb.stat().st_mtime > canon_pb.stat().st_mtime
            ):
                shutil.copy2(src_pb, canon_pb)
        except Exception:
            pass
    if canon_pb.exists() and tgt_pb.resolve() != canon_pb.resolve():
        try:
            shutil.copy2(canon_pb, tgt_pb)
        except Exception:
            pass


def _account_projects_dir(acc_id: str) -> Path:
    base = HOME if acc_id == "main" else (MULTI_DIR / acc_id)
    return base / ".gemini" / "config" / "projects"


def _account_app_storage_path(acc_id: str) -> Path:
    if acc_id == "main":
        return HOME / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
    return MULTI_DIR / acc_id / "data" / "app_storage.json"


def sync_project_view_prefs(source_id: str, target_id: str) -> bool:
    """跨账号同步 app_storage.json 中的左侧栏项目分组偏好（projectsGroupBy / projectsOrder），绝不触碰登录态。"""
    src_path = _account_app_storage_path(source_id or "main")
    dst_path = _account_app_storage_path(target_id)
    if not src_path.is_file() or not dst_path.is_file():
        return False
    try:
        if src_path.resolve() == dst_path.resolve():
            return False
    except OSError:
        pass
    try:
        src_obj = json.loads(src_path.read_text(encoding="utf-8"))
        dst_obj = json.loads(dst_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(src_obj, dict) or not isinstance(dst_obj, dict):
        return False

    changed = False
    if src_obj.get("projectsGroupBy") == "project" and dst_obj.get("projectsGroupBy") != "project":
        dst_obj["projectsGroupBy"] = "project"
        changed = True

    src_order_raw = src_obj.get("projectsOrder")
    if isinstance(src_order_raw, str):
        try:
            src_order = json.loads(src_order_raw)
            dst_order = json.loads(dst_obj.get("projectsOrder") or "[]")
            if isinstance(src_order, list) and isinstance(dst_order, list):
                merged = []
                seen = set()
                for item in src_order + dst_order:
                    if isinstance(item, str) and item not in seen:
                        seen.add(item)
                        merged.append(item)
                merged_raw = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
                if dst_obj.get("projectsOrder") != merged_raw:
                    dst_obj["projectsOrder"] = merged_raw
                    changed = True
        except Exception:
            pass

    if not changed:
        return False
    tmp = dst_path.parent / f".{dst_path.name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(dst_obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, dst_path)
    return True


def sync_projects(source_id: str, target_id: str) -> int:
    """跨账号同步 .gemini/config/projects/ 下的非 sidecar 工作区配置，保留各账号独立 sidecar。"""
    src_dir = _account_projects_dir(source_id or "main")
    dst_dir = _account_projects_dir(target_id)
    if not src_dir.is_dir():
        return 0
    try:
        if src_dir.resolve() == dst_dir.resolve():
            return 0
    except OSError:
        pass
    dst_dir.mkdir(parents=True, exist_ok=True)
    updated = 0
    for f in src_dir.glob("*.json"):
        if not f.is_file():
            continue
        try:
            raw = f.read_text(encoding="utf-8")
            obj = json.loads(raw)
        except Exception:
            continue
        if not isinstance(obj, dict) or obj.get("sidecar"):
            continue
        dst_file = dst_dir / f.name
        try:
            if dst_file.is_file() and dst_file.read_text(encoding="utf-8") == raw:
                continue
        except Exception:
            pass
        tmp = dst_dir / f".{f.name}.{os.getpid()}.tmp"
        tmp.write_text(raw, encoding="utf-8")
        os.replace(tmp, dst_file)
        updated += 1
    sync_project_view_prefs(source_id or "main", target_id)
    return updated


def sync_all_projects(source_id: str = "main") -> dict:
    """将指定源账号的非 sidecar 工作区配置同步到全部账号。"""
    targets = ["main"]
    if MULTI_DIR.exists():
        for d in sorted(MULTI_DIR.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                targets.append(d.name)
    total = 0
    for tid in targets:
        if tid == source_id:
            continue
        total += sync_projects(source_id, tid)
    return {"ok": True, "source": source_id, "synced_files": total}


def unify_shared_assets() -> dict:
    """
    一键无损合流并全池共享 Skills / Plugins / Rules：
    1. 将旧 ~/.gemini/antigravity/skills 及各隔离账号独有的 skills 无损合入唯一真相源 ~/.gemini/config/skills；
    2. 将各隔离账号独有的官方 plugins 与 rules 无损合入 ~/.gemini/config/{plugins,rules}；
    3. 统一将 ~/.gemini/antigravity/skills 与全部隔离实例的 skills / plugins / rules 软链指向主目录；
    4. 增量合并 config.json 中的 plugins 注册表（保留各账号独立 userSettings 与 0600 权限，绝不触碰任何 OAuth 凭据）。
    """
    canon_cfg = HOME / ".gemini" / "config"
    canon_skills = canon_cfg / "skills"
    canon_plugins = canon_cfg / "plugins"
    canon_rules = canon_cfg / "rules"
    for d in (canon_skills, canon_plugins, canon_rules):
        d.mkdir(parents=True, exist_ok=True)

    bak_root = STATE_DIR / "asset_merge_backups" / datetime.now().strftime("%Y%m%d_%H%M%S")

    def _link_to_canon(target_path: Path, canon_dir: Path, tag: str):
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if target_path.is_symlink():
            try:
                if target_path.resolve() == canon_dir.resolve():
                    return
            except Exception:
                pass
            target_path.unlink()
        elif target_path.exists() and target_path.is_dir():
            if target_path.resolve() == canon_dir.resolve():
                return
            for item in list(target_path.iterdir()):
                dst_item = canon_dir / item.name
                if not dst_item.exists():
                    try:
                        shutil.move(str(item), str(dst_item))
                    except Exception:
                        pass
            remaining = list(target_path.iterdir())
            if remaining:
                bak_dir = bak_root / tag
                bak_dir.parent.mkdir(parents=True, exist_ok=True)
                target_path.rename(bak_dir)
            else:
                target_path.rmdir()
        elif target_path.exists():
            bak_dir = bak_root / tag
            bak_dir.parent.mkdir(parents=True, exist_ok=True)
            target_path.rename(bak_dir)
        target_path.symlink_to(canon_dir)

    # 1. 合流旧版 ~/.gemini/antigravity/skills
    legacy_skills = HOME / ".gemini" / "antigravity" / "skills"
    if legacy_skills.exists() or legacy_skills.is_symlink():
        _link_to_canon(legacy_skills, canon_skills, "legacy_antigravity_skills")

    # 2. 遍历全部隔离实例，合流并软链 GEMINI.md / skills / plugins / rules + 公共 npm 缓存
    inst_dirs = [d for d in MULTI_DIR.iterdir() if d.is_dir()] if MULTI_DIR.exists() else []
    canon_gemini_md = HOME / ".gemini" / "GEMINI.md"
    npm_cache = HOME / ".npm"
    for inst in inst_dirs:
        if canon_gemini_md.exists():
            _link_to_canon(inst / ".gemini" / "GEMINI.md", canon_gemini_md, f"{inst.name}_gemini_md")
        _link_to_canon(inst / ".gemini" / "config" / "skills", canon_skills, f"{inst.name}_skills")
        _link_to_canon(inst / ".gemini" / "antigravity" / "skills", canon_skills, f"{inst.name}_ag_skills")
        _link_to_canon(inst / ".gemini" / "config" / "plugins", canon_plugins, f"{inst.name}_plugins")
        _link_to_canon(inst / ".gemini" / "config" / "rules", canon_rules, f"{inst.name}_rules")
        inst_npm = inst / ".npm"
        if npm_cache.exists() and not inst_npm.exists() and not inst_npm.is_symlink():
            try:
                inst_npm.symlink_to(npm_cache)
            except Exception:
                pass

    # 3. 增量合流各账号 config.json 中的 plugins 启用注册表
    cfg_paths = [canon_cfg / "config.json"] + [d / ".gemini" / "config" / "config.json" for d in inst_dirs]
    merged_plugins = {}
    for cp in cfg_paths:
        if cp.is_file():
            try:
                obj = json.loads(cp.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and isinstance(obj.get("plugins"), dict):
                    for pk, pv in obj["plugins"].items():
                        if isinstance(pv, dict):
                            cur = merged_plugins.setdefault(pk, {})
                            cur.update(pv)
            except Exception:
                pass

    if merged_plugins:
        for cp in cfg_paths:
            cp.parent.mkdir(parents=True, exist_ok=True)
            doc = {}
            if cp.is_file():
                try:
                    loaded = json.loads(cp.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        doc = loaded
                except Exception:
                    doc = {}
            cur_p = doc.get("plugins") if isinstance(doc.get("plugins"), dict) else {}
            changed = False
            for pk, pv in merged_plugins.items():
                if pk not in cur_p:
                    cur_p[pk] = dict(pv)
                    changed = True
            if changed or not cp.exists():
                doc["plugins"] = cur_p
                tmp = cp.parent / f".config.json.{os.getpid()}.tmp"
                tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, cp)

    skill_cnt = len([p for p in canon_skills.iterdir() if p.is_dir() and not p.name.startswith(".")])
    plugin_cnt = len([p for p in canon_plugins.iterdir() if p.is_dir() and not p.name.startswith(".")])
    model_sync = sync_orchestrator_model_settings()
    try:
        sync_all_projects("main")
    except Exception:
        pass
    return {
        "ok": True,
        "instances_synced": len(inst_dirs),
        "skills_count": skill_cnt,
        "plugins_count": plugin_cnt,
        "model_sync": model_sync,
    }


def sync_orchestrator_model_settings() -> dict:
    """统一同步全池账号的 .gemini/config/config.json -> userSettings（规划模型=Gemini 4 Neon Medium, 执行模型=Gemini 4 Hydrogen Low, contextUsageIndicatorEnabled=true, screenReaderMode=true）。"""
    flash_only_ids = {
        x.strip() for x in os.environ.get("AGY_FLASH_ONLY_IDS", "").split(",") if x.strip()
    }
    roots = [("main", HOME)]
    if MULTI_DIR.exists():
        for d in sorted(MULTI_DIR.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                roots.append((d.name, d))

    synced = []
    for acc_id, root in roots:
        is_flash_only = acc_id in flash_only_ids
        cfg_path = root / ".gemini" / "config" / "config.json"
        try:
            cfg = {}
            if cfg_path.is_file():
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg = loaded
            changed = False

            plugins = cfg.get("plugins")
            if not isinstance(plugins, dict):
                plugins = {}
                cfg["plugins"] = plugins
                changed = True
            if plugins.get("agy-switch-cockpit") != {"enabled": True}:
                plugins["agy-switch-cockpit"] = {"enabled": True}
                changed = True
            if plugins.get("oh-my-antigravity") != {"enabled": False}:
                plugins["oh-my-antigravity"] = {"enabled": False}
                changed = True

            us = cfg.get("userSettings")
            if not isinstance(us, dict):
                us = {}
                cfg["userSettings"] = us
                changed = True
            if us.get("orchestratorModel") != "MODEL_PLACEHOLDER_M533":
                us["orchestratorModel"] = "MODEL_PLACEHOLDER_M533"
                changed = True
            if not is_flash_only:
                if us.get("orchestratorExecutorModel") != "MODEL_PLACEHOLDER_M527":
                    us["orchestratorExecutorModel"] = "MODEL_PLACEHOLDER_M527"
                    changed = True
            if us.get("useAiCredits") is not False:
                us["useAiCredits"] = False
                changed = True
            if us.get("contextUsageIndicatorEnabled") is not True:
                us["contextUsageIndicatorEnabled"] = True
                changed = True
            if us.get("screenReaderMode") is not True:
                us["screenReaderMode"] = True
                changed = True

            if changed or not cfg_path.exists():
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = cfg_path.parent / f".config.json.{os.getpid()}.tmp"
                tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, cfg_path)
        except Exception:
            pass

        pbtxt_path = root / ".gemini" / "antigravity" / "antigravity_state.pbtxt"
        if pbtxt_path.is_file():
            try:
                raw = pbtxt_path.read_text(encoding="utf-8")
                target_model = "MODEL_PLACEHOLDER_M533" if is_flash_only else "MODEL_PLACEHOLDER_M537"
                new_line = f"last_selected_agent_model: {target_model}"
                if "last_selected_agent_model:" in raw:
                    updated = re.sub(r"last_selected_agent_model:\s*\S+", new_line, raw)
                else:
                    updated = raw.rstrip("\n") + f"\n{new_line}\n"
                if updated != raw:
                    pbtxt_path.write_text(updated, encoding="utf-8")
            except Exception:
                pass

        synced.append({"id": acc_id, "flash_only": is_flash_only})

    return {"ok": True, "synced_count": len(synced), "accounts": synced}



def read_cached_network_status(max_age_sec: float = NET_CACHE_TTL) -> Optional[dict]:
    """零阻塞读取最近一次网络哨兵缓存（--cli-status 专用，绝不在主刷新路径做公网 I/O）。"""
    if not NET_CACHE_FILE.exists():
        return None
    try:
        data = json.loads(NET_CACHE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        ts = float(data.get("checked_ts", 0) or 0)
        if max_age_sec > 0 and (time.time() - ts) > max_age_sec:
            return None
        return data
    except Exception:
        return None


def _save_network_cache(payload: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(NET_CACHE_FILE, json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass


def _classify_ip_type(org: str, hosting=None, proxy=None) -> Tuple[str, str]:
    """区分住宅纯净 IP 与机房/IDC/公共代理 IP，降低账号风控概率。"""
    if proxy is True:
        return ("proxy", "公共代理")
    if hosting is True:
        return ("hosting", "机房/IDC")
    if hosting is False and proxy is False:
        return ("residential", "住宅/纯净")
    low = (org or "").lower()
    idc_kw = (
        "amazon", "aws", "google cloud", "digitalocean", "linode", "akamai",
        "vultr", "hetzner", "ovh", "choopa", "cloudflare", "oracle", "microsoft",
        "azure", "alibaba", "tencent", "datacamp", "m247", "zenlayer", "cogent",
        "psychz", "leaseweb", "contabo", "racknerd", "bandwagon", "dmit", "xtom",
        "egihosting", "colocrossing", "hostpapa",
        "server", "hosting", "cloud", "datacenter",
    )
    if any(k in low for k in idc_kw):
        return ("hosting", "机房/IDC")
    if low.strip():
        return ("residential", "住宅/纯净")
    return ("unknown", "未知")


def resolve_macos_system_proxy_info(raw_output: Optional[str] = None) -> dict:
    """只读解析 macOS 系统代理与 PAC 配置（scutil --proxy），零网络请求。"""
    text = raw_output
    if text is None:
        try:
            text = subprocess.check_output(["/usr/sbin/scutil", "--proxy"], text=True, stderr=subprocess.DEVNULL, timeout=2.0)
        except Exception:
            return {"mode": "unknown", "endpoint": "", "pac_url": "", "exceptions_count": 0}

    def _val(key: str) -> str:
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*(.+)$", text, re.MULTILINE)
        return m.group(1).strip() if m else ""

    exc_count = len(re.findall(r"^\s*\d+\s*:\s*.+$", text, re.MULTILINE))
    if _val("ProxyAutoConfigEnable") == "1":
        pac_url = _val("ProxyAutoConfigURLString")
        return {"mode": "pac", "endpoint": pac_url, "pac_url": pac_url, "exceptions_count": exc_count}
    if _val("HTTPEnable") == "1":
        host, port = _val("HTTPProxy"), _val("HTTPPort")
        ep = f"http://{host}:{port}" if host and port else host
        return {"mode": "http", "endpoint": ep, "pac_url": "", "exceptions_count": exc_count}
    if _val("SOCKSEnable") == "1":
        host, port = _val("SOCKSProxy"), _val("SOCKSPort")
        ep = f"socks5://{host}:{port}" if host and port else host
        return {"mode": "socks", "endpoint": ep, "pac_url": "", "exceptions_count": exc_count}
    return {"mode": "direct", "endpoint": "", "pac_url": "", "exceptions_count": exc_count}


def probe_network_quality(save_cache: bool = True) -> dict:
    """
    并发探测当前代理与出口网络质量（3 路并发，单路超时 2s，总耗时通常 < 0.8s）：
    1. 测 antigravity.google 官方鉴权端点；
    2. 测 accounts.google.com 登录通行证；
    3. 测出口 IP、国家/地区与住宅/机房 IP 属性（避开 HK/CN/RU/IR 等受限区）。
    """
    result = {
        "ok": False,
        "exit_ip": "",
        "country": "",
        "region": "",
        "org": "",
        "isp": "",
        "ip_type": "unknown",
        "ip_type_label": "未知",
        "latency_ms": 0,
        "antigravity_ok": False,
        "auth_ok": False,
        "google_challenge": False,
        "challenge_reason": "",
        "clean_for_antigravity": False,
        "system_proxy": resolve_macos_system_proxy_info(),
        "error_message": "",
        "checked_ts": time.time(),
    }

    def _is_sorry_url(url: str) -> bool:
        low = str(url or "").lower()
        return "sorry.google.com" in low or "/sorry/" in low

    def _check_ag():
        t0 = time.time()
        req = urllib.request.Request("https://antigravity.google/favicon.svg", headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                if _is_sorry_url(getattr(resp, "geturl", lambda: "")()):
                    return False, int((time.time() - t0) * 1000), "sorry.google.com"
                return resp.status == 200, int((time.time() - t0) * 1000), ""
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) or _is_sorry_url(getattr(e, "geturl", lambda: "")()):
                return False, int((time.time() - t0) * 1000), f"HTTP {e.code}"
            raise

    def _check_auth():
        req = urllib.request.Request("https://accounts.google.com/generate_204", headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                if _is_sorry_url(getattr(resp, "geturl", lambda: "")()):
                    return False, "sorry.google.com"
                return resp.status == 204, ""
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) or _is_sorry_url(getattr(e, "geturl", lambda: "")()):
                return False, f"HTTP {e.code}"
            raise

    def _check_ip():
        try:
            req = urllib.request.Request(
                "http://ip-api.com/json/?fields=status,country,countryCode,regionName,city,isp,org,as,hosting,proxy,query",
                headers={"User-Agent": "curl/7.68.0"},
            )
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode())
                if isinstance(data, dict) and data.get("status") == "success":
                    return {
                        "ip": data.get("query", ""),
                        "country": data.get("countryCode", ""),
                        "city": data.get("city", ""),
                        "region": data.get("regionName", ""),
                        "org": data.get("org") or data.get("as") or "",
                        "isp": data.get("isp") or "",
                        "hosting": data.get("hosting"),
                        "proxy": data.get("proxy"),
                    }
        except Exception:
            pass
        req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "curl/7.68.0"})
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return json.loads(resp.read().decode())

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f_ag = ex.submit(_check_ag)
        f_auth = ex.submit(_check_auth)
        f_ip = ex.submit(_check_ip)

        try:
            ag_ok, lat, ag_ch = f_ag.result(timeout=9.0)
            result["antigravity_ok"] = ag_ok
            result["latency_ms"] = lat
            if ag_ch:
                result["google_challenge"] = True
                result["challenge_reason"] = ag_ch
        except Exception as e:
            result["error_message"] = f"反重力鉴权连接失败: {e}"

        try:
            auth_ok, auth_ch = f_auth.result(timeout=9.0)
            result["auth_ok"] = bool(auth_ok)
            if auth_ch and not result["google_challenge"]:
                result["google_challenge"] = True
                result["challenge_reason"] = auth_ch
        except Exception as e:
            if not result["error_message"]:
                result["error_message"] = f"Google 登录通道不可达: {e}"

        try:
            ip_data = f_ip.result(timeout=9.0)
            if isinstance(ip_data, dict):
                result["exit_ip"] = str(ip_data.get("ip", "") or "")
                result["country"] = str(ip_data.get("country", "") or "").upper()
                result["region"] = f"{ip_data.get('city', '')}, {ip_data.get('region', '')}".strip(", ")
                result["org"] = str(ip_data.get("org", "") or "")
                result["isp"] = str(ip_data.get("isp", "") or "")
                ip_t, ip_lbl = _classify_ip_type(result["org"] or result["isp"], ip_data.get("hosting"), ip_data.get("proxy"))
                result["ip_type"] = ip_t
                result["ip_type_label"] = ip_lbl
        except Exception:
            pass

    blocked_regions = {"HK", "CN", "RU", "IR"}
    is_blocked = result["country"] in blocked_regions
    is_dirty_ip = bool(result["exit_ip"] and result["exit_ip"] in DIRTY_EXIT_IPS)
    is_dedicated_vps = bool(result["exit_ip"] and result["exit_ip"] in DEDICATED_VPS_IPS)
    if result["google_challenge"]:
        result["error_message"] = f"出口 IP 触发 Google 限流/人机验证 ({result['challenge_reason']})，已拦截启动，请切换其他干净节点"
    elif is_dirty_ip:
        result["ip_type"] = "dirty"
        result["ip_type_label"] = "风控脏IP"
        result["error_message"] = f"命中已知风控脏 IP ({result['exit_ip']})，已拦截启动，请切换其他干净美区节点"
    elif is_dedicated_vps:
        result["ip_type"] = "vps_dedicated"
        result["ip_type_label"] = "独享VPS(过渡)"
    elif is_blocked and not result["error_message"]:
        result["error_message"] = f"当前出口地区 ({result['country']}) 不支持 Antigravity，请切换美/日/台/新节点"
    result["ok"] = bool(result["antigravity_ok"] or result["auth_ok"])
    result["clean_for_antigravity"] = bool(result["antigravity_ok"] and result["auth_ok"] and not is_blocked and not is_dirty_ip and not result["google_challenge"])
    if save_cache:
        _save_network_cache(result)
    return result


class _UnixHTTPConnection(http.client.HTTPConnection):
    """通过 Unix Domain Socket 连接本地 Clash Verge Mihomo 控制接口（零外部依赖）。"""

    def __init__(self, socket_path: str, timeout: float = 2.0):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


def detect_clash_socket() -> str:
    env_sock = os.environ.get("AGY_CLASH_SOCKET", "").strip()
    if env_sock:
        return env_sock if os.path.exists(env_sock) else ""
    uid = os.getuid()
    direct = f"/var/run/clash-verge-service/users/{uid}/verge-mihomo.sock"
    if os.path.exists(direct):
        return direct
    for p in sorted(glob.glob("/var/run/clash-verge-service/users/*/verge-mihomo.sock")):
        if os.path.exists(p):
            return p
    return ""


def _clash_request(sock_path: str, method: str, path: str, body: Optional[dict] = None, timeout: float = 2.0):
    conn = _UnixHTTPConnection(sock_path, timeout=timeout)
    try:
        headers = {"Host": "localhost"}
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return resp.status, data
    finally:
        conn.close()


def _pick_primary_clash_group(proxies: dict) -> Optional[str]:
    """优先匹配 Antigravity / AI / Gemini / 节点选择 代理组（自动跳过 Direct/Block/ChatGPT/流媒体等功能组）。"""
    skip_tokens = (
        "direct", "block", "reject", "直连", "拦截", "广告", "漏网",
        "chatgpt", "openai", "netflix", "disney", "tiktok", "spotify", "telegram", "youtube",
    )
    keywords = ("antigravity", "gemini", "ai", "节点", "选择", "手动", "自动", "select", "proxy")
    selectors = [
        (name, info)
        for name, info in proxies.items()
        if isinstance(info, dict) and info.get("type") in ("Selector", "URLTest") and name != "GLOBAL"
    ]
    eligible = []
    for name, info in selectors:
        low = name.lower()
        if any(tok in low for tok in skip_tokens):
            continue
        valid_cands = [n for n in (info.get("all") or []) if not _is_blocked_node_name(str(n))]
        if valid_cands:
            eligible.append((name, len(valid_cands)))
    for kw in keywords:
        for name, _ in eligible:
            if kw in name.lower():
                return name
    if eligible:
        eligible.sort(key=lambda x: x[1], reverse=True)
        return eligible[0][0]
    return selectors[0][0] if selectors else None


def _is_blocked_node_name(name: str) -> bool:
    low = name.lower()
    return any(
        tok in low
        for tok in (
            "香港", "hk", "hong kong", "china", "cn", "中国", "russia", "ru", "俄罗斯",
            "iran", "伊朗", "direct", "reject", "block", "剩余", "流量", "重置",
            "套餐", "到期", "官网", "倍率", "家宽", "超时", "重新订阅", "自动故障",
        )
    )


def get_clash_status() -> dict:
    empty = {"available": False, "active_group": "", "active_node": "", "delay_ms": 0, "candidates": [], "groups": []}
    sock_path = detect_clash_socket()
    if not sock_path:
        return empty
    try:
        status_code, data = _clash_request(sock_path, "GET", "/proxies", timeout=1.2)
        if status_code != 200 or not isinstance(data, dict):
            return empty
        proxies = data.get("proxies", {})
        group_name = _pick_primary_clash_group(proxies)
        if not group_name or group_name not in proxies:
            return empty

        def _build_group(gname: str) -> dict:
            gi = proxies[gname]
            now_node = str(gi.get("now") or "")
            now_hist = (proxies.get(now_node) or {}).get("history") or []
            now_delay = int(now_hist[-1].get("delay", 0)) if now_hist else 0
            cands = []
            for n in gi.get("all", []):
                if _is_blocked_node_name(n):
                    continue
                ninfo = proxies.get(n) or {}
                hist = ninfo.get("history") or []
                if hist:
                    delay = int(hist[-1].get("delay", 0))
                    # 明确测速失败 (delay == 0) 且非当前选中节点：跳过死节点
                    if delay == 0 and n != now_node:
                        continue
                else:
                    # 尚未测速：保留展示，用 -1 区分未测速与死节点
                    delay = -1
                cands.append({
                    "name": n,
                    "delay_ms": delay,
                    "type": str(ninfo.get("type") or ""),
                    "selected": (n == now_node),
                })
            cands.sort(key=lambda c: (not c["selected"], c["delay_ms"] if c["delay_ms"] > 0 else 99999, c["name"]))
            return {
                "name": gname,
                "active_node": now_node,
                "delay_ms": now_delay,
                "candidates": cands[:24],
            }

        primary = _build_group(group_name)
        groups_out = [primary]
        for gname, gi in proxies.items():
            if gname == group_name or gname == "GLOBAL":
                continue
            if isinstance(gi, dict) and gi.get("type") == "Selector":
                low = gname.lower()
                if any(k in low for k in ("gemini", "ai", "手动", "proxy", "节点", "选择")):
                    groups_out.append(_build_group(gname))

        return {
            "available": True,
            "active_group": group_name,
            "active_node": primary["active_node"],
            "delay_ms": primary["delay_ms"],
            "candidates": primary["candidates"],
            "groups": groups_out[:4],
        }
    except Exception:
        return empty


def switch_clash_node(node: str, group: str = "") -> dict:
    sock_path = detect_clash_socket()
    if not sock_path:
        return {"error": "未检测到本地 Clash Verge 控制通道 (verge-mihomo.sock)"}
    try:
        code, data = _clash_request(sock_path, "GET", "/proxies", timeout=1.5)
        if code != 200:
            return {"error": f"读取 Clash 代理组失败 (HTTP {code})"}
        proxies = data.get("proxies", {})
        target_group = group or _pick_primary_clash_group(proxies) or ""
        if not target_group or target_group not in proxies:
            return {"error": "未找到可用的 Clash 代理组"}
        enc_group = urllib.parse.quote(target_group, safe="")
        put_code, _ = _clash_request(sock_path, "PUT", f"/proxies/{enc_group}", body={"name": node}, timeout=1.5)
        if put_code not in (200, 204):
            return {"error": f"切换节点失败 (HTTP {put_code})"}
        net = probe_network_quality(save_cache=True)
        return {"ok": True, "group": target_group, "node": node, "network": net, "clash": get_clash_status()}
    except Exception as e:
        return {"error": f"切换 Clash 节点异常: {e}"}


def auto_select_clash_node(group: str = "") -> dict:
    """并发用 antigravity.google/favicon.svg 对当前代理组候选节点测活，自动切换至最低延迟健康节点。"""
    sock_path = detect_clash_socket()
    if not sock_path:
        return {"error": "未检测到本地 Clash Verge 控制通道 (verge-mihomo.sock)"}
    try:
        code, data = _clash_request(sock_path, "GET", "/proxies", timeout=1.5)
        if code != 200:
            return {"error": f"读取 Clash 代理组失败 (HTTP {code})"}
        proxies = data.get("proxies", {})
        target_group = group or _pick_primary_clash_group(proxies) or ""
        if not target_group or target_group not in proxies:
            return {"error": "未找到可用的 Clash 代理组"}

        all_nodes = [n for n in proxies[target_group].get("all", []) if not _is_blocked_node_name(n)]
        if not all_nodes:
            return {"error": f"代理组 {target_group} 中没有可测速的合规节点"}

        def _probe_one(node_name: str):
            enc_n = urllib.parse.quote(node_name, safe="")
            q_url = urllib.parse.quote("https://antigravity.google/favicon.svg", safe="")
            try:
                sc, res = _clash_request(sock_path, "GET", f"/proxies/{enc_n}/delay?timeout=2500&url={q_url}", timeout=3.2)
                if sc == 200 and isinstance(res, dict) and int(res.get("delay", 0)) > 0:
                    return (node_name, int(res["delay"]))
            except Exception:
                pass
            return None

        healthy = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for item in ex.map(_probe_one, all_nodes[:24]):
                if item:
                    healthy.append(item)

        if not healthy:
            return {"error": f"代理组 {target_group} 中所有候选节点均无法连通 Antigravity"}
        healthy.sort(key=lambda x: x[1])
        best_node, best_delay = healthy[0]
        res = switch_clash_node(best_node, group=target_group)
        if res.get("ok"):
            res["best_delay_ms"] = best_delay
        return res
    except Exception as e:
        return {"error": f"自动优选 Clash 节点失败: {e}"}


def _is_antigravity_dock_item(item: dict) -> tuple:
    """判断 Dock 条目是否属于 Antigravity：(is_agy, is_wrapper)。"""
    td = item.get("tile-data", {}) if isinstance(item, dict) else {}
    url = str(td.get("file-data", {}).get("_CFURLString", "") or "")
    bid = str(td.get("bundle-identifier", "") or "")
    label = str(td.get("file-label", "") or "")
    is_wrapper = (
        bid.startswith("com.google.antigravity.instance.")
        or bid.startswith("com.antigravity.multi.")
        or "Antigravity-" in url
        or "Antigravity-" in label
    )
    if is_wrapper:
        return True, True
    is_main = (
        bid == "com.google.antigravity"
        or url.rstrip("/") == "file:///Applications/Antigravity.app"
    )
    return is_main, False


def sync_dock_antigravity_icon() -> dict:
    """
    清理 macOS Dock 中的重复 Antigravity 图标：
    - 若 main 槽位已在 account_assignments 中禁用，则移除 Dock 中全部 Antigravity 图标（防误触原生槽位）
    - 否则 persistent-apps 中最多保留 1 个 Antigravity 图标（原地替换为 /Applications/Antigravity.app）
    - recent-apps 中移除所有 Antigravity-*.app 包装器条目（以及已有固定图标或 main 禁用时的主应用条目）
    """
    try:
        snap = _read_state_snapshot()
        main_disabled = bool(str((snap.get("account_assignments") or {}).get("main") or "").strip())
        raw = subprocess.check_output(["/usr/bin/defaults", "export", "com.apple.dock", "-"], timeout=5)
        data = plistlib.loads(raw)
        changed = False
        removed_count = 0

        new_persistent = []
        seen_agy = False
        for item in data.get("persistent-apps", []):
            is_agy, is_wrapper = _is_antigravity_dock_item(item)
            if not is_agy:
                new_persistent.append(item)
                continue
            if main_disabled or seen_agy:
                removed_count += 1
                changed = True
                continue
            seen_agy = True
            if is_wrapper:
                td = item.setdefault("tile-data", {})
                td.pop("book", None)
                td["bundle-identifier"] = "com.google.antigravity"
                td["file-label"] = "Antigravity"
                td["file-data"] = {
                    "_CFURLString": "file:///Applications/Antigravity.app/",
                    "_CFURLStringType": 15,
                }
                changed = True
            new_persistent.append(item)

        if changed:
            data["persistent-apps"] = new_persistent

        new_recent = []
        for item in data.get("recent-apps", []):
            is_agy, is_wrapper = _is_antigravity_dock_item(item)
            if is_wrapper or (is_agy and (main_disabled or seen_agy)):
                removed_count += 1
                changed = True
                continue
            new_recent.append(item)

        if changed:
            data["recent-apps"] = new_recent
            subprocess.run(
                ["/usr/bin/defaults", "import", "com.apple.dock", "-"],
                input=plistlib.dumps(data, fmt=plistlib.FMT_BINARY),
                check=True,
                timeout=5,
            )
            subprocess.run(
                ["/usr/bin/killall", "Dock"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        return {
            "ok": True,
            "changed": changed,
            "removed_duplicates": removed_count,
            "main_disabled": main_disabled,
        }
    except Exception as e:
        return {"ok": False, "changed": False, "error": str(e)}


def stash_uncollected_login_if_needed(source_id: str, target_id: str = "") -> Optional[Path]:
    """
    未收录登录防丢暂存（源自 cc-switch agy_account/stash.rs）：
    切号前若发现当前源实例（特别是主槽）存在已登录邮箱但未在 state.json 建档，
    则将关键身份元信息原子暂存到 STATE_DIR/uncollected_stash.json，防止误切覆盖丢失。
    """
    try:
        sid = (source_id or "main").strip()
        if not sid or sid == target_id:
            return None
        home_base = HOME if sid == "main" else (MULTI_DIR / sid)
        app_storage = home_base / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
        if not app_storage.is_file():
            return None
        raw = json.loads(app_storage.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        email = str(raw.get("agy.onboarding.lastLoginUsername") or "").strip().lower()
        if not email or "@" not in email:
            return None
        # 检查是否已被 state.json 或多开目录建档
        known_ids = {"main"}
        if MULTI_DIR.is_dir():
            known_ids.update(p.name for p in MULTI_DIR.iterdir() if p.is_dir())
        if sid in known_ids and sid != "main":
            return None
        state_snap = _read_state_snapshot() if "_read_state_snapshot" in globals() else {}
        known_emails = set()
        for v in (state_snap.get("notes") or {}).values():
            m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", str(v or ""))
            if m:
                known_emails.add(m.group(0).lower())
        if email in known_emails:
            return None
        stash_file = STATE_DIR / "uncollected_stash.json"
        existing: list = []
        if stash_file.is_file():
            try:
                loaded = json.loads(stash_file.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    existing = loaded
                else:
                    raise ValueError("stash is not list")
            except Exception:
                # 损坏时保留 .corrupt 备份，绝不静默覆盖
                corrupt_bak = STATE_DIR / f"uncollected_stash.corrupt.{int(time.time())}.json"
                try:
                    stash_file.rename(corrupt_bak)
                except OSError:
                    pass
                existing = []
        if any(isinstance(x, dict) and x.get("email") == email and x.get("source_id") == sid for x in existing):
            return stash_file
        existing.append({
            "source_id": sid,
            "email": email,
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "app_storage_path": str(app_storage),
        })
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_DIR / f".uncollected_stash.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(existing[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, stash_file)
        return stash_file
    except Exception:
        return None


def perform_switch(
    target_app: str,
    target_label: str,
    source_id: str = "",
    target_id: str = "",
    auto_paste: bool = False,
    is_login: bool = False,
    workspace: str = "",
    zh_ui: bool = False,
) -> None:
    """
    安全切号编排（在 state_lock 之外运行，不阻塞状态查询）：
    0. 若当前源实例存在未收录登录态，先原子暂存防丢；
    1. 发送优雅退出 -> 轮询最多 6 秒；
    2. 若仍未退出，向该主进程发送 SIGTERM 再等 2 秒；
    3. 若依然未退出，抛出异常中止拉起新号，彻底杜绝双实例并发串号；
    4. 非登录场景自动透传原工作目录 workspace，确保切号后直接回到原项目目录。
    """
    stash_uncollected_login_if_needed(source_id or "main", target_id=target_id)
    rid, pid = detect_running_instance(force=True)
    if rid:
        # 严格按精确 PID 发送 SIGTERM 优雅退出，绝不调用 `tell application "Antigravity" to quit`
        # （避免 macOS AppleEvents 误唤醒原生 /Applications/Antigravity.app 即 main/0702！）
        if pid > 0:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

        for _ in range(28):
            rid, pid = detect_running_instance(force=True)
            if not rid:
                break
            time.sleep(0.25)

        if rid and pid > 0:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            for _ in range(12):
                rid, _ = detect_running_instance(force=True)
                if not rid:
                    break
                time.sleep(0.25)

        if rid:
            raise RuntimeError(f"旧实例 ({rid}) 未完全退出，已中止启动新号以防 Keychain 串号，请先保存并关闭当前窗口后重试")

    if source_id and source_id != "main":
        try:
            src_brain = MULTI_DIR / source_id / ".gemini" / "antigravity" / "brain"
            if src_brain.is_symlink():
                src_brain.unlink()
                src_brain.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    if target_id:
        try:
            unify_shared_assets()
            sync_conversations(source_id or "main", target_id)
            sync_projects(source_id or "main", target_id)
        except Exception:
            pass

    try:
        sync_dock_antigravity_icon()
    except Exception:
        pass

    time.sleep(0.25)
    launch_args = []
    if workspace and not is_login and os.path.isdir(workspace):
        launch_args.append(workspace)
    if target_app == "/Applications/Antigravity.app":
        launch_args.extend(["--remote-debugging-port=9229", "--remote-allow-origins=http://127.0.0.1:9229"])

    launcher_path = Path(target_app) / "Contents" / "MacOS" / "launcher"
    if target_app != "/Applications/Antigravity.app" and launcher_path.is_file() and os.access(str(launcher_path), os.X_OK):
        subprocess.Popen(
            [str(launcher_path), *launch_args],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        open_cmd = ["/usr/bin/open", "-n", target_app]
        if launch_args:
            open_cmd.extend(["--args", *launch_args])
        subprocess.Popen(open_cmd)
    if is_login:
        notify_macos(f"已拉起 {target_label} 登录窗口，请完成 Google 授权登录")
    else:
        ws_tip = f"（已回到 {Path(workspace).name}）" if (workspace and os.path.isdir(workspace)) else ""
        notify_macos(f"已切换到 {target_label}{ws_tip}，接力词已复制，Cmd+V 即可继续")

    # 自动开新对话并粘贴接力词：用独立子进程轮询窗口就绪后再激活粘贴，彻底解决冷启动慢导致漏交接
    if auto_paste and not is_login:
        try:
            subprocess.Popen(
                ["/usr/bin/python3", __file__, "--cli-auto-paste-delayed"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    if zh_ui:
        try:
            subprocess.Popen(
                ["/usr/bin/python3", __file__, "--cli-zh-ui-delayed"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def add_account(acc_id: str, note: str, state: dict) -> dict:
    """新建隔离账号实例 + 公共环境软链 + 桌面 .app 启动器"""
    acc_id = validate_isolated_acc_id(acc_id)

    inst_dir = MULTI_DIR / acc_id
    app_bundle = APP_DIR / f"Antigravity-{acc_id}.app"
    if inst_dir.exists() or app_bundle.exists():
        raise ValueError(f"账号 {acc_id} 已存在")

    (inst_dir / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
    (inst_dir / "data").mkdir(parents=True, exist_ok=True)
    for rel in [".zshrc", ".zprofile", ".gitconfig", ".ssh", ".local", ".visionpower", ".config", ".npm"]:
        src = HOME / rel
        dst = inst_dir / rel
        if src.exists() and not dst.exists() and not dst.is_symlink():
            os.symlink(str(src), str(dst))
    for cfg_sub in ("skills", "plugins", "rules"):
        c_src = HOME / ".gemini" / "config" / cfg_sub
        c_src.mkdir(parents=True, exist_ok=True)
        c_dst = inst_dir / ".gemini" / "config" / cfg_sub
        if not c_dst.exists() and not c_dst.is_symlink():
            os.symlink(str(c_src), str(c_dst))

    macos_dir = app_bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    info_plist = app_bundle / "Contents" / "Info.plist"
    info_plist.write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>launcher</string>
  <key>CFBundleIdentifier</key>
  <string>com.antigravity.multi.{acc_id}</string>
  <key>CFBundleName</key>
  <string>Antigravity-{acc_id}</string>
</dict>
</plist>
""",
        encoding="utf-8",
    )
    launcher = macos_dir / "launcher"
    launcher.write_text(
        f"""#!/bin/bash
export HOME="{inst_dir}"
export USERPROFILE="{inst_dir}"
export SSH_TTY=1
export AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1
export ANTIGRAVITY_CREDENTIAL_SCOPE="{acc_id}"
export GOMEMLIMIT=4GiB
# 反甲：启动前把全局权限层同步进本实例（幂等、失败不阻塞启动）
if [ -x "{HOME}/.local/bin/agy-sync-armor" ]; then "{HOME}/.local/bin/agy-sync-armor" >/dev/null 2>&1 || true; fi
exec "/Applications/Antigravity.app/Contents/MacOS/Antigravity" --user-data-dir="{inst_dir}/data" --remote-debugging-port={ZH_UI_CDP_PORT} --remote-allow-origins=http://127.0.0.1:{ZH_UI_CDP_PORT} "$@"
""",
        encoding="utf-8",
    )
    os.chmod(launcher, 0o755)

    if note.strip():
        state.setdefault("notes", {})[acc_id] = note.strip()
        save_state(state)
    try:
        sync_orchestrator_model_settings()
    except Exception:
        pass
    return {"ok": True, "id": acc_id, "app_path": str(app_bundle)}


def _snapshot_before_delete(acc_id: str, state: dict, stamp: str) -> str:
    """删除前先把账号元数据与资产清单写成私有恢复副本。

    动机：agy-cli-manager v0.2.0 曾在切号时误删 ~/.gemini / ~/.local / ~/.cache /
    ~/.config 下的文件，用户没有任何回退依据。本仓库虽然只移入废纸篓，但当用户
    清空废纸篓后就永久丢失「这个账号原本叫什么、属于哪个家庭组、绑定哪个节点」。
    因此删除动作必须先落一份不可变快照，且与废纸篓分离存放。
    """
    backup_dir = STATE_DIR / "delete_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "account_id": acc_id,
        "deleted_at": datetime.now().isoformat(timespec="seconds"),
        "note": state.get("notes", {}).get(acc_id),
        "calibration": state.get("calibrations", {}).get(acc_id),
        "cooldown": state.get("cooldowns", {}).get(acc_id),
        "family_group": state.get("family_groups", {}).get(acc_id),
        "role": state.get("roles", {}).get(acc_id),
        "bound_node": state.get("account_nodes", {}).get(acc_id),
        "expected_country": state.get("account_expected_countries", {}).get(acc_id),
        "assets": {
            "instance_dir": str(MULTI_DIR / acc_id),
            "app_bundle": str(APP_DIR / f"Antigravity-{acc_id}.app"),
            "instance_exists": (MULTI_DIR / acc_id).exists(),
            "app_exists": (APP_DIR / f"Antigravity-{acc_id}.app").exists(),
        },
        "restore_hint": (
            f"从 ~/.Trash/agy_inst_{acc_id}_* 与 ~/.Trash/Antigravity-{acc_id}_*.app 移回原路径，"
            f"再把本文件中的 note/family_group/bound_node 写回 state 即可复原。"
        ),
    }
    path = backup_dir / f"{acc_id}_{stamp}.json"
    try:
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)
    except Exception as exc:  # 快照失败不阻断删除，但要在返回值里说清楚
        return f"SNAPSHOT_FAILED: {exc}"


def delete_account(acc_id: str, state: dict) -> dict:
    """安全删除隔离账号：白名单路径校验后移入 ~/.Trash 防误删，并保留私有元数据快照"""
    acc_id = validate_isolated_acc_id(acc_id)
    trash = HOME / ".Trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    snapshot_path = _snapshot_before_delete(acc_id, state, stamp)
    inst_dir = MULTI_DIR / acc_id
    app_bundle = APP_DIR / f"Antigravity-{acc_id}.app"
    if inst_dir.exists():
        inst_dir.rename(trash / f"agy_inst_{acc_id}_{stamp}")
    if app_bundle.exists():
        app_bundle.rename(trash / f"Antigravity-{acc_id}_{stamp}.app")
    state.setdefault("cooldowns", {}).pop(acc_id, None)
    state.setdefault("notes", {}).pop(acc_id, None)
    state.setdefault("calibrations", {}).pop(acc_id, None)
    save_state(state)
    return {"ok": True, "deleted": acc_id, "snapshot": snapshot_path}


# ==================== Gemini App 独立多账号隔离与双端联动模块 ====================

def detect_gemini_app(search_paths: Optional[List[str]] = None) -> dict:
    """自动探测本机 Gemini 桌面 App 路径与底层架构（Electron / Chromium / Native），不修改官方签名"""
    env_path = os.environ.get("AGY_GEMINI_APP_PATH", "").strip()
    candidates: List[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    if search_paths is not None:
        candidates.extend(Path(p) for p in search_paths)
    else:
        candidates.extend(Path(p) for p in GEMINI_APP_CANDIDATES)
        user_apps = HOME / "Applications"
        for name in ("Gemini.app", "Google Gemini.app", "Gemini Desktop.app"):
            candidates.append(user_apps / name)

    found: Optional[Path] = None
    for cand in candidates:
        if cand.is_dir() and (cand / "Contents" / "Info.plist").is_file():
            found = cand
            break

    if not found:
        return {
            "installed": False,
            "app_path": "",
            "executable": "",
            "bundle_id": "",
            "name": "",
            "version": "",
            "runtime": "missing",
            "supports_user_data_dir": False,
        }

    info: Dict[str, Any] = {}
    try:
        with open(found / "Contents" / "Info.plist", "rb") as fp:
            loaded = plistlib.load(fp)
            if isinstance(loaded, dict):
                info = loaded
    except Exception:
        pass

    exec_name = str(info.get("CFBundleExecutable") or found.stem)
    exec_path = str(found / "Contents" / "MacOS" / exec_name)
    fw_dir = found / "Contents" / "Frameworks"
    runtime = "native"
    if (fw_dir / "Electron Framework.framework").exists():
        runtime = "electron"
    elif (fw_dir / "Chromium Embedded Framework.framework").exists():
        runtime = "chromium"

    return {
        "installed": True,
        "app_path": str(found),
        "executable": exec_path,
        "bundle_id": str(info.get("CFBundleIdentifier") or ""),
        "name": str(info.get("CFBundleName") or found.stem),
        "version": str(info.get("CFBundleShortVersionString") or ""),
        "runtime": runtime,
        "supports_user_data_dir": runtime in ("electron", "chromium"),
    }


def detect_running_gemini_instance(app_info: Optional[dict] = None):
    """检测当前运行的 Gemini App 实例，返回 (instance_id, pid)"""
    info = app_info or detect_gemini_app()
    exec_path = info.get("executable", "")
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid,command"], text=True, stderr=subprocess.DEVNULL
        )
    except Exception:
        return "", 0

    found_main = None
    for line in out.splitlines():
        if "--type=" in line:
            continue
        parts = line.strip().split(None, 1)
        pid = int(parts[0]) if parts and parts[0].isdigit() else 0
        m_dir = re.search(r"\.gemini_app_multi_instances/([^/\s\"']+)", line)
        if m_dir:
            return m_dir.group(1), pid
        m_app = re.search(r"Gemini-([^/\s]+)\.app", line)
        if m_app:
            return m_app.group(1), pid
        if exec_path and exec_path in line and found_main is None:
            found_main = ("main", pid)
    return found_main if found_main else ("", 0)


def _get_gemini_slot_birth_time(slot: str) -> int:
    """只读返回本机 Gemini 原生槽位目录的创建时间（st_birthtime，秒级整型），绝不触碰 auth 目录。"""
    if not re.match(r"^user\d+$", slot or ""):
        return 0
    slot_dir = HOME / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data" / slot
    try:
        if slot_dir.is_dir():
            st = slot_dir.stat()
            bt = int(getattr(st, "st_birthtime", 0) or 0)
            return bt if bt > 0 else 0
    except OSError:
        pass
    return 0


def inspect_gemini_native_state() -> dict:
    """只读感知本机原生 com.google.GeminiMacOS 的多用户槽位（user1/user2...）与最近任务目录，绝不触碰 auth 凭据。"""
    app_sup = HOME / "Library" / "Application Support" / "com.google.GeminiMacOS"
    data_dir = app_sup / "Data"
    native_slots: List[str] = []
    if data_dir.is_dir():
        for entry in sorted(data_dir.iterdir(), key=lambda p: natural_sort_key(p.name)):
            if entry.is_dir() and re.match(r"^user\d+$", entry.name):
                native_slots.append(entry.name)

    active_slot = ""
    registered_slots: List[str] = []
    ac_file = app_sup / "account_config"
    if ac_file.is_file():
        try:
            raw = ac_file.read_bytes()
            # 按 protobuf length-delimited 字段读取（例如 b'"\x05user52\t\n\x05user1...'）
            if len(raw) >= 2 and raw[0] == 0x22:
                slen = raw[1]
                if 0 < slen <= len(raw) - 2:
                    cand = raw[2 : 2 + slen].decode("ascii", errors="ignore")
                    if re.match(r"^user\d+$", cand):
                        active_slot = cand
            # 解析在册槽位列表（过滤已退出/残留的历史 user* 目录）
            for m in re.finditer(rb"\x0a([\x04-\x10])(user\d+)", raw):
                slen = m.group(1)[0]
                slot_name = m.group(2).decode("ascii", errors="ignore")
                if len(slot_name) == slen and slot_name not in registered_slots:
                    registered_slots.append(slot_name)
            if registered_slots:
                if active_slot and active_slot not in registered_slots:
                    registered_slots.append(active_slot)
                native_slots = sorted(registered_slots, key=natural_sort_key)
            if not active_slot and native_slots:
                for slot in reversed(native_slots):
                    if slot.encode("ascii") in raw:
                        active_slot = slot
                        break
        except Exception:
            pass

    # 扫描 ~/.gemini/tasks/c_* 最近任务目录
    recent_tasks: List[dict] = []
    tasks_dir = HOME / ".gemini" / "tasks"
    if tasks_dir.is_dir():
        t_dirs = [d for d in tasks_dir.iterdir() if d.is_dir() and d.name.startswith("c_")]
        t_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for d in t_dirs[:6]:
            ws_dir = d / "workspace"
            files = []
            if ws_dir.is_dir():
                try:
                    files = [x.name for x in sorted(ws_dir.iterdir()) if not x.name.startswith(".")][:5]
                except Exception:
                    files = []
            recent_tasks.append({
                "id": d.name,
                "path": str(ws_dir if ws_dir.is_dir() else d),
                "updated_at": datetime.fromtimestamp(d.stat().st_mtime).strftime("%m-%d %H:%M"),
                "files": files,
            })

    slot_birth_times = {slot: _get_gemini_slot_birth_time(slot) for slot in native_slots}
    return {
        "native_slots": native_slots,
        "active_slot": active_slot,
        "slot_birth_times": slot_birth_times,
        "recent_tasks": recent_tasks,
    }


def build_gemini_native_account_map(
    state: dict,
    native_slots: List[str],
    active_slot: str,
    slot_birth_times: Optional[Dict[str, int]] = None,
) -> tuple:
    """结合 state.gemini_native_emails、目录创建时间防漂移校验与 AGY 唯一账号池，生成原生槽位详情与未接入列表。"""
    slot_email_map = state.get("gemini_native_emails") if isinstance(state.get("gemini_native_emails"), dict) else {}
    slot_epoch_map = state.get("gemini_native_slot_epochs") if isinstance(state.get("gemini_native_slot_epochs"), dict) else {}
    slot_cd_map = state.get("gemini_native_cooldowns") if isinstance(state.get("gemini_native_cooldowns"), dict) else {}
    birth_map = slot_birth_times if isinstance(slot_birth_times, dict) else {}
    now_ts = time.time()
    agy_accounts, _, _, _ = list_accounts(state)

    email_to_agy: Dict[str, dict] = {}
    for acc in agy_accounts:
        em = str(acc.get("email") or "").strip().lower()
        if not em:
            continue
        if em not in email_to_agy or (email_to_agy[em].get("duplicate_of") and not acc.get("duplicate_of")):
            email_to_agy[em] = acc

    def _infer_tier(note: str) -> str:
        up = (note or "").upper()
        if "FREE" in up or "免费" in (note or ""):
            return "FREE"
        if "ULTRA" in up:
            return "ULTRA"
        if "PRO" in up:
            return "PRO"
        return ""

    native_slot_details: List[dict] = []
    linked_emails = set()
    for slot in native_slots:
        em = str(slot_email_map.get(slot) or "").strip().lower()
        slot_reset = False
        stale_email = ""
        if em:
            try:
                saved_epoch = int(slot_epoch_map.get(slot) or 0)
                cur_epoch = int(birth_map.get(slot) or 0)
            except (TypeError, ValueError):
                saved_epoch, cur_epoch = 0, 0
            if saved_epoch > 0 and cur_epoch > 0 and abs(cur_epoch - saved_epoch) > 5:
                slot_reset = True
                stale_email = em
                em = ""
        agy_match = email_to_agy.get(em) if em else None
        note = str(agy_match.get("note") or "") if agy_match else ""
        tier = _infer_tier(note)
        if em:
            linked_emails.add(em)
        cd_until_ts = 0.0
        try:
            cd_until_ts = float(slot_cd_map.get(slot) or 0)
        except (TypeError, ValueError):
            cd_until_ts = 0.0
        is_cooling = cd_until_ts > now_ts
        cd_rem_min = int((cd_until_ts - now_ts + 59) // 60) if is_cooling else 0
        cd_until_str = datetime.fromtimestamp(cd_until_ts).strftime("%H:%M") if is_cooling else ""
        native_slot_details.append({
            "slot": slot,
            "email": em,
            "tier": tier,
            "active": slot == active_slot,
            "agy_id": str(agy_match.get("id") or "") if agy_match else "",
            "note": note,
            "cooling": is_cooling,
            "cooldown_remaining_min": cd_rem_min,
            "cooldown_until": cd_until_str,
            "slot_reset": slot_reset,
            "stale_email": stale_email,
        })

    unlinked_agy_accounts: List[dict] = []
    for em, acc in email_to_agy.items():
        if em in linked_emails:
            continue
        note = str(acc.get("note") or "")
        tier = _infer_tier(note)
        unlinked_agy_accounts.append({
            "id": str(acc.get("id") or ""),
            "label": str(acc.get("label") or acc.get("id") or ""),
            "email": em,
            "tier": tier,
            "note": note,
        })
    unlinked_agy_accounts.sort(key=lambda x: (x["tier"] == "FREE", natural_sort_key(x["label"])))
    return native_slot_details, unlinked_agy_accounts


def bind_gemini_native_email(slot: str, email: str, state: dict) -> dict:
    """将 Gemini App 原生槽位（user1/user2/...）绑定或解绑到指定邮箱，纯本地写入 state.json。"""
    slot = (slot or "").strip()
    if not re.match(r"^user\d+$", slot):
        raise ValueError(f"非法原生槽位标识: {slot}（须为 user1/user2 等格式）")
    em = (email or "").strip().lower()
    mapping = state.setdefault("gemini_native_emails", {})
    if not isinstance(mapping, dict):
        mapping = {}
        state["gemini_native_emails"] = mapping
    epoch_map = state.setdefault("gemini_native_slot_epochs", {})
    if not isinstance(epoch_map, dict):
        epoch_map = {}
        state["gemini_native_slot_epochs"] = epoch_map
    if not em:
        mapping.pop(slot, None)
        epoch_map.pop(slot, None)
    else:
        if "@" not in em or len(em) > 120:
            raise ValueError(f"邮箱格式无效: {em}")
        mapping[slot] = em
        bt = _get_gemini_slot_birth_time(slot)
        if bt > 0:
            epoch_map[slot] = bt
        else:
            epoch_map.pop(slot, None)
    save_state(state)
    return {"ok": True, "slot": slot, "email": em}


def set_gemini_native_cooldown(slot: str, hours: float, state: dict) -> dict:
    """为 Gemini App 原生槽位设置或清除纯本地手动冷却倒计时（零网络请求、零风控）。"""
    slot = (slot or "").strip()
    if not re.match(r"^user\d+$", slot):
        raise ValueError(f"非法原生槽位标识: {slot}（须为 user1/user2 等格式）")
    cd_map = state.setdefault("gemini_native_cooldowns", {})
    if not isinstance(cd_map, dict):
        cd_map = {}
        state["gemini_native_cooldowns"] = cd_map
    hrs = float(hours or 0)
    if hrs <= 0:
        cd_map.pop(slot, None)
        save_state(state)
        return {"ok": True, "slot": slot, "cooling": False, "cooldown_until": ""}
    until_ts = time.time() + min(hrs, 168.0) * 3600.0
    cd_map[slot] = until_ts
    save_state(state)
    return {
        "ok": True,
        "slot": slot,
        "cooling": True,
        "hours": min(hrs, 168.0),
        "cooldown_until": datetime.fromtimestamp(until_ts).strftime("%H:%M"),
    }


def _bookmark_fingerprint(data: bytes) -> str:
    """
    为 macOS security-scoped bookmark 二进制数据生成稳定的目录去重指纹。
    优先解析 macOS 'book' 二进制中的连续 0x00000101 UTF-8 路径段记录（100% 精确还原路径），
    非标准格式回退到路径正则与原始字节 SHA-256。
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        return ""
    raw = bytes(data)
    if raw.startswith(b"book") and len(raw) >= 64:
        parts: List[str] = []
        pos = 48
        n = len(raw)
        while pos + 8 <= n:
            slen, rtype = struct.unpack_from("<II", raw, pos)
            if rtype == 0x00000101 and 1 <= slen <= 255 and pos + 8 + slen <= n:
                val = raw[pos + 8:pos + 8 + slen].decode("utf-8", errors="ignore")
                if val.startswith("file:///") or val == "Macintosh HD" or val.startswith("com.apple."):
                    break
                if parts or val in ("Users", "Volumes", "Applications", "opt", "Library", "System", "tmp", "var", "etc"):
                    parts.append(val)
                    pos += 8 + ((slen + 3) & ~3)
                    continue
            elif parts:
                break
            pos += 4
        if parts:
            return "path:/" + "/".join(parts)

    text = raw.decode("utf-8", errors="ignore")
    matches = re.findall(r"(?:/(?:Users|Volumes|Applications|opt)/[A-Za-z0-9._\-\u4e00-\u9fff/ ]+)", text)
    cleaned = [m.strip().rstrip("/") for m in matches if len(m.strip().rstrip("/")) >= 6]
    if cleaned:
        return f"path:{max(cleaned, key=len)}"
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _sync_sqlite_or_file(src: Path, dst: Path) -> bool:
    """
    将主库（SQLite WAL 或普通文件）安全增量同步到目标路径：
    - 若目标内容已与源一致则跳过；
    - SQLite 文件优先通过只读 backup API 导出完整快照（自动合并 -wal 事务）；
    - 目标已存在时先留 .bak 备份，再以临时文件 + os.replace 原子替换，并清理旧 -wal/-shm。
    """
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.sync.tmp.{os.getpid()}"
    try:
        copied_via_sqlite = False
        try:
            header = src.read_bytes()[:16]
            if header.startswith(b"SQLite format 3\x00"):
                src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
                try:
                    dst_conn = sqlite3.connect(str(tmp))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                    copied_via_sqlite = True
                finally:
                    src_conn.close()
        except Exception:
            copied_via_sqlite = False
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

        if not copied_via_sqlite:
            shutil.copy2(str(src), str(tmp))

        src_hash = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if dst.is_file():
            dst_hash = hashlib.sha256(dst.read_bytes()).hexdigest()
            if dst_hash == src_hash:
                tmp.unlink(missing_ok=True)
                return False
            bak = dst.parent / f"{dst.name}.bak"
            try:
                shutil.copy2(str(dst), str(bak))
            except OSError:
                pass

        os.replace(str(tmp), str(dst))
        # 清理旧 WAL/SHM 残片，防止目标槽位启动时用旧 WAL 覆盖刚同步的新主库
        for suffix in ("-wal", "-shm"):
            side = dst.parent / f"{dst.name}{suffix}"
            if side.exists():
                try:
                    side.unlink()
                except OSError:
                    pass
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _sync_gemini_folder_bookmarks_in_plist(
    plist_path: Path,
    extra_slots: Optional[List[str]] = None,
    reference_bookmarks: Optional[Dict[str, bytes]] = None,
) -> dict:
    """
    只读合并并补齐 com.google.GeminiMacOS.plist 中各原生槽位（user1/user2/...）的
    connected_folders_bookmarks（绝不触碰任何 auth / token / account 键）。
    写回前自动留 .bak-bookmarks 备份并原子替换。
    """
    result = {"updated": False, "synced_slots": [], "bookmarks_total": 0, "merged_bookmarks": {}}
    if not plist_path.is_file() and not reference_bookmarks:
        return result

    try:
        pl = plistlib.loads(plist_path.read_bytes()) if plist_path.is_file() else {}
        if not isinstance(pl, dict):
            return result
    except Exception:
        return result

    # 1. 收集所有槽位名（已有书签键 + Data/user* 目录）
    slot_set = set()
    for k in pl.keys():
        m = re.match(r"^(user\d+)_connected_folders_bookmarks$", str(k))
        if m:
            slot_set.add(m.group(1))
    for s in (extra_slots or []):
        if re.match(r"^user\d+$", str(s)):
            slot_set.add(str(s))

    if not slot_set:
        return result

    # 2. 按目录指纹构建去重后的基准书签集合（优先采用外部传入的 reference_bookmarks，再按书签数量从多到少合并）
    merged: Dict[str, bytes] = {}
    seen_fps = set()

    def _absorb(bmap: dict) -> None:
        if not isinstance(bmap, dict):
            return
        for uid, raw in bmap.items():
            if not isinstance(uid, str) or not isinstance(raw, (bytes, bytearray)):
                continue
            raw_b = bytes(raw)
            fp = _bookmark_fingerprint(raw_b)
            if fp and fp in seen_fps:
                continue
            if fp:
                seen_fps.add(fp)
            merged[uid] = raw_b

    if isinstance(reference_bookmarks, dict):
        _absorb(reference_bookmarks)

    slots_by_richness = sorted(
        slot_set,
        key=lambda s: len(pl.get(f"{s}_connected_folders_bookmarks") or {})
        if isinstance(pl.get(f"{s}_connected_folders_bookmarks"), dict)
        else 0,
        reverse=True,
    )
    for slot in slots_by_richness:
        _absorb(pl.get(f"{slot}_connected_folders_bookmarks"))

    result["bookmarks_total"] = len(merged)
    result["merged_bookmarks"] = dict(merged)
    if not merged:
        return result

    # 3. 为每个槽位仅补齐缺失的目录书签（保留原槽位已有书签及其 UUID）
    changed_slots = []
    for slot in sorted(slot_set, key=natural_sort_key):
        key = f"{slot}_connected_folders_bookmarks"
        cur = pl.get(key)
        cur_dict = dict(cur) if isinstance(cur, dict) else {}
        cur_fps = {
            _bookmark_fingerprint(bytes(v))
            for v in cur_dict.values()
            if isinstance(v, (bytes, bytearray))
        }
        added = False
        for uid, raw_b in merged.items():
            fp = _bookmark_fingerprint(raw_b)
            if fp and fp in cur_fps:
                continue
            target_uid = uid if uid not in cur_dict else f"{uid}-{slot}"
            cur_dict[target_uid] = raw_b
            if fp:
                cur_fps.add(fp)
            added = True
        if added:
            pl[key] = cur_dict
            changed_slots.append(slot)

    if not changed_slots:
        return result

    # 4. 备份原 plist 后原子写回
    try:
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        if plist_path.is_file():
            bak = plist_path.parent / f"{plist_path.name}.bak-bookmarks"
            if not bak.exists():
                shutil.copy2(str(plist_path), str(bak))
        tmp = plist_path.parent / f".{plist_path.name}.sync.tmp.{os.getpid()}"
        tmp.write_bytes(plistlib.dumps(pl, fmt=plistlib.FMT_BINARY))
        os.replace(str(tmp), str(plist_path))
        result["updated"] = True
        result["synced_slots"] = changed_slots
    except OSError:
        pass
    return result


def sync_gemini_shared_assets(acc_id: str = "") -> dict:
    """
    将主目录的 Desktop 工作区入口、~/.gemini/skills、~/.gemini/GEMINI.md、最新 MCP 列表
    以及原生文件夹书签（connected_folders_bookmarks）安全桥接到全部 Gemini 槽位，
    彻底解决切号后丢失工作区、MCP 与 9 个目录书签的问题（严守红线：绝不触碰 user*/auth 登录凭据）。
    """
    targets: List[Path] = []
    if acc_id:
        acc_id = validate_isolated_acc_id(acc_id)
        d = GEMINI_MULTI_DIR / acc_id
        if d.is_dir():
            targets.append(d)
    elif GEMINI_MULTI_DIR.is_dir():
        targets = [d for d in sorted(GEMINI_MULTI_DIR.iterdir(), key=lambda p: natural_sort_key(p.name)) if d.is_dir()]

    linked_items = 0
    mcp_synced = 0
    skills_linked = 0
    synced_accounts = []
    main_gm_data = HOME / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
    main_mcp_store = main_gm_data / "custom-local-mcp-servers.store"
    main_plist = HOME / "Library" / "Preferences" / "com.google.GeminiMacOS.plist"

    # 0.5 将 ~/.gemini/gemini_app_skills 精选技能库增量软链进 ~/.gemini/skills（已存在绝不覆盖）
    curated_skills_dir = HOME / ".gemini" / "gemini_app_skills"
    main_skills_dir = HOME / ".gemini" / "skills"
    if curated_skills_dir.is_dir():
        main_skills_dir.mkdir(parents=True, exist_ok=True)
        for item in sorted(curated_skills_dir.iterdir(), key=lambda p: p.name):
            if item.name.startswith("."):
                continue
            dst_skill = main_skills_dir / item.name
            if not dst_skill.exists() and not dst_skill.is_symlink():
                try:
                    os.symlink(str(item), str(dst_skill))
                    skills_linked += 1
                    linked_items += 1
                except OSError:
                    pass

    # 0. 先同步主库 com.google.GeminiMacOS.plist 内全部原生槽位（user1/user2/user5...）的文件夹书签
    native_slots: List[str] = []
    if main_gm_data.is_dir():
        for child in sorted(main_gm_data.iterdir(), key=lambda p: natural_sort_key(p.name)):
            if child.is_dir() and re.match(r"^user\d+$", child.name):
                native_slots.append(child.name)
    bm_res = _sync_gemini_folder_bookmarks_in_plist(main_plist, extra_slots=native_slots)
    merged_bookmarks = bm_res.get("merged_bookmarks") or {}
    if bm_res.get("updated"):
        linked_items += len(bm_res.get("synced_slots") or [])

    for inst_dir in targets:
        # 1. 共享真实 Desktop，保证在任意隔离沙箱内都能直接访问同一份 Desktop/workspace
        real_desktop = HOME / "Desktop"
        inst_desktop = inst_dir / "Desktop"
        if real_desktop.is_dir() and not inst_desktop.exists() and not inst_desktop.is_symlink():
            try:
                os.symlink(str(real_desktop), str(inst_desktop))
                linked_items += 1
            except OSError:
                pass

        # 1.5 共享系统 Keychains，彻底消除 Gemini.app 启动时“找不到钥匙串”弹窗
        real_kc = HOME / "Library" / "Keychains"
        if real_kc.exists():
            (inst_dir / "Library").mkdir(parents=True, exist_ok=True)
            inst_kc = inst_dir / "Library" / "Keychains"
            if not inst_kc.exists() and not inst_kc.is_symlink():
                try:
                    os.symlink(str(real_kc), str(inst_kc))
                    linked_items += 1
                except OSError:
                    pass

        # 2. 共享 ~/.gemini/skills、~/.gemini/gemini_app_skills 与 ~/.gemini/GEMINI.md
        inst_gemini = inst_dir / ".gemini"
        inst_gemini.mkdir(parents=True, exist_ok=True)
        for rel in ("skills", "gemini_app_skills", "GEMINI.md"):
            src = HOME / ".gemini" / rel
            dst = inst_gemini / rel
            if src.exists() and not dst.exists() and not dst.is_symlink():
                try:
                    os.symlink(str(src), str(dst))
                    linked_items += 1
                except OSError:
                    pass

        # 3. 持续增量同步主库自定义 MCP 列表（主库更新时原子替换，绝不碰 user*/auth 登录态）
        if main_mcp_store.is_file():
            dst_data = inst_dir / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
            dst_mcp = dst_data / "custom-local-mcp-servers.store"
            if _sync_sqlite_or_file(main_mcp_store, dst_mcp):
                linked_items += 1
                mcp_synced += 1

        # 4. 同步基准文件夹书签到隔离槽位 plist（如存在或有基准书签）
        if merged_bookmarks:
            inst_plist = inst_dir / "Library" / "Preferences" / "com.google.GeminiMacOS.plist"
            inst_slots: List[str] = list(native_slots) or ["user1"]
            inst_gm_data = inst_dir / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
            if inst_gm_data.is_dir():
                for child in sorted(inst_gm_data.iterdir(), key=lambda p: natural_sort_key(p.name)):
                    if child.is_dir() and re.match(r"^user\d+$", child.name) and child.name not in inst_slots:
                        inst_slots.append(child.name)
            inst_bm = _sync_gemini_folder_bookmarks_in_plist(
                inst_plist,
                extra_slots=inst_slots,
                reference_bookmarks=merged_bookmarks,
            )
            if inst_bm.get("updated"):
                linked_items += len(inst_bm.get("synced_slots") or [])

        synced_accounts.append(inst_dir.name)

    return {
        "ok": True,
        "synced_accounts": synced_accounts,
        "linked_items": linked_items,
        "skills_linked": skills_linked,
        "mcp_synced": mcp_synced,
        "bookmarks_synced_slots": bm_res.get("synced_slots") or [],
        "bookmarks_total": bm_res.get("bookmarks_total", 0),
    }


def generate_gemini_handoff(workspace: str, note: str = "", project: str = "") -> dict:
    """
    为 Gemini App 切号（含原生 user1/user2 切换或隔离实例切换）生成工作区交接单 HANDOFF_GEMINI.md，
    按项目同步独立文件到 .handoff_projects/<slug>_gemini.md 并在覆写前自动归档旧交接单，
    并生成自带工作区绝对路径与进度摘要的续接提示词复制到剪贴板，让新账号一键接上之前的工作。
    """
    ws = (workspace or DEFAULT_WORKSPACE).strip()
    ws_path = Path(ws)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    native_info = inspect_gemini_native_state()
    project_slug = _project_handoff_slug(ws, project=project)
    project_handoff_dir = ws_path / ".handoff_projects"
    project_handoff_file = project_handoff_dir / f"{project_slug}_gemini.md"

    # 采集 git status 与最近修改文件
    git_lines: List[str] = []
    if ws_path.is_dir():
        try:
            out = subprocess.check_output(
                ["git", "-C", ws, "status", "--short"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            git_lines = [ln for ln in out.splitlines() if ln.strip()][:25]
        except Exception:
            git_lines = []

    # 读取现有项目独立交接单 / HANDOFF.md / HANDOFF_AUTO.md 作为跨端上下文衔接
    existing_summary = ""
    candidate_files: List[Path] = [
        project_handoff_dir / f"{project_slug}_auto.md",
        ws_path / "HANDOFF.md",
        ws_path / "HANDOFF_AUTO.md",
    ]
    for hp in candidate_files:
        if hp.is_file():
            try:
                txt = hp.read_text(encoding="utf-8", errors="replace").strip()
                if txt:
                    existing_summary = f"（已关联 {hp.name}，共 {len(txt)} 字）\n" + txt[:1200]
                    break
            except Exception:
                pass

    md_lines = [
        "# Gemini App 跨账号工作交接单",
        "",
        f"- **生成时间**：{now_str}",
        f"- **共享工作区（请新账号直接操作此目录，勿在空白新目录重做）**：`{ws}`",
        f"- **项目隔离档**：`{project_handoff_file}`（slug: `{project_slug}`）",
        f"- **原生槽位状态**：{', '.join(native_info['native_slots']) or '单账号'}（当前：{native_info['active_slot'] or '未知'}）",
    ]
    if note.strip():
        md_lines.extend(["", "## 本次交接特别交代", note.strip()])
    if git_lines:
        md_lines.extend(["", "## 工作区近期改动（git status）", "```text", *git_lines, "```"])
    if existing_summary:
        md_lines.extend(["", "## 已有工作区交接上下文", existing_summary])

    content = "\n".join(md_lines) + "\n"
    handoff_file = ws_path / "HANDOFF_GEMINI.md"
    written_path = ""
    written_project_path = ""
    backup_file = ""
    if ws_path.is_dir():
        try:
            backup_file = _backup_handoff_file(handoff_file, ws_path / ".handoff_history", prefix="HANDOFF_GEMINI")
            _atomic_write_text(handoff_file, content)
            written_path = str(handoff_file)
        except Exception:
            pass
        try:
            project_handoff_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(project_handoff_file, content)
            written_project_path = str(project_handoff_file)
        except Exception:
            pass

    note_part = f"\n当前进度/交代：{note.strip()}" if note.strip() else ""
    relay_prompt = (
        f"请先进入并操作我的原工作区目录 `{ws}`（不要在新的空白目录重新开始）。\n"
        f"请优先阅读 `{ws}/HANDOFF_GEMINI.md`（项目隔离档：`{project_handoff_file}`；若存在 `HANDOFF.md` 或 `HANDOFF_AUTO.md` 也请一并查阅），"
        f"直接接手继续刚才未完成的工作。{note_part}"
    )
    try:
        subprocess.run(["/usr/bin/pbcopy"], input=relay_prompt, text=True, check=False, timeout=2)
    except Exception:
        pass

    return {
        "ok": True,
        "workspace": ws,
        "project_slug": project_slug,
        "handoff_file": written_path,
        "project_handoff_file": written_project_path,
        "backup_file": backup_file,
        "updated_at": now_str,
        "clipboard": relay_prompt,
        "preview": content,
    }


def check_and_handle_gemini_slot_change(workspace: str, active_slot: str) -> dict:
    """检测 Gemini App 原生槽位变化（如 user5 -> user2），自动刷新交接单、复制续接词并弹通知。"""
    slot = (active_slot or "").strip()
    if not slot:
        return {"changed": False}
    prev = ""
    with state_lock(shared=False):
        st = load_state()
        prev = str(st.get("last_gemini_active_slot") or "").strip()
        if prev == slot:
            return {"changed": False, "slot": slot}
        st["last_gemini_active_slot"] = slot
        save_state(st)
    if prev:
        generate_gemini_handoff(workspace, note=f"自动感应到 Gemini App 原生切号：{prev} → {slot}")
        notify_macos(f"已感应切号 {prev} → {slot}，交接单与续接词已复制到剪贴板", title="Gemini App 自动接力")
        return {"changed": True, "from": prev, "to": slot}
    return {"changed": False, "slot": slot}


def list_gemini_accounts(state: dict):
    """列出 Gemini App 主账号与全部隔离实例池状态"""
    app_info = detect_gemini_app()
    running_id, running_pid = detect_running_gemini_instance(app_info)
    native_info = inspect_gemini_native_state()
    g_notes = state.get("gemini_notes") or {}
    ws = state.get("workspace", DEFAULT_WORKSPACE)
    accounts = []

    if app_info["installed"]:
        slot_suffix = f" · 当前 {native_info['active_slot']}" if native_info["active_slot"] else ""
        accounts.append({
            "id": "main",
            "label": f"主账号 ({app_info['name']}{slot_suffix})",
            "note": g_notes.get("main", ""),
            "app_path": app_info["app_path"],
            "app_exists": True,
            "logged_in": True,
            "running": running_id == "main",
            "pid": running_pid if running_id == "main" else 0,
            "runtime": app_info["runtime"],
            "workspace": ws,
        })

    if GEMINI_MULTI_DIR.exists():
        dirs = [d for d in GEMINI_MULTI_DIR.iterdir() if d.is_dir()]
        dirs.sort(key=lambda d: natural_sort_key(d.name))
        for d in dirs:
            acc_id = d.name
            app_path = str(GEMINI_APP_DIR / f"Gemini-{acc_id}.app")
            data_dir = d / "data"
            logged_in = data_dir.exists() and any(
                (data_dir / marker).exists()
                for marker in ("Cookies", "Network", "Local Storage", "Preferences", "Default")
            )
            if not logged_in:
                lib_dir = d / "Library" / "Application Support"
                logged_in = lib_dir.exists() and any(lib_dir.iterdir())
            accounts.append({
                "id": acc_id,
                "label": acc_id,
                "note": g_notes.get(acc_id, ""),
                "app_path": app_path,
                "app_exists": os.path.exists(app_path),
                "logged_in": logged_in,
                "running": running_id == acc_id,
                "pid": running_pid if running_id == acc_id else 0,
                "runtime": app_info["runtime"],
                "workspace": ws,
            })

    return app_info, accounts, running_id


def add_gemini_account(acc_id: str, note: str, state: dict, app_info: Optional[dict] = None) -> dict:
    """为 Gemini App 新建独立隔离账号实例与桌面 .app 启动器（零修改官方应用包）"""
    acc_id = validate_isolated_acc_id(acc_id)
    info = app_info or detect_gemini_app()
    if not info.get("installed"):
        raise ValueError("未在本机找到 Gemini.app，可通过环境变量 AGY_GEMINI_APP_PATH 指定路径")

    inst_dir = GEMINI_MULTI_DIR / acc_id
    app_bundle = GEMINI_APP_DIR / f"Gemini-{acc_id}.app"
    if inst_dir.exists() or app_bundle.exists():
        raise ValueError(f"Gemini 隔离账号 {acc_id} 已存在")

    (inst_dir / "data").mkdir(parents=True, exist_ok=True)
    (inst_dir / "Library" / "Application Support").mkdir(parents=True, exist_ok=True)
    for rel in [".zshrc", ".zprofile", ".gitconfig", ".ssh", ".local"]:
        src = HOME / rel
        dst = inst_dir / rel
        if src.exists() and not dst.exists() and not dst.is_symlink():
            os.symlink(str(src), str(dst))

    macos_dir = app_bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    (app_bundle / "Contents" / "Info.plist").write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>launcher</string>
  <key>CFBundleIdentifier</key>
  <string>com.gemini.multi.{acc_id}</string>
  <key>CFBundleName</key>
  <string>Gemini-{acc_id}</string>
</dict>
</plist>
""",
        encoding="utf-8",
    )
    launcher = macos_dir / "launcher"
    exec_bin = info["executable"]
    if info.get("supports_user_data_dir"):
        exec_line = f'exec "{exec_bin}" --user-data-dir="{inst_dir}/data" "$@"'
    else:
        exec_line = f'exec "{exec_bin}" "$@"'
    launcher.write_text(
        f"""#!/bin/bash
export HOME="{inst_dir}"
export USERPROFILE="{inst_dir}"
{exec_line}
""",
        encoding="utf-8",
    )
    os.chmod(launcher, 0o755)
    sync_gemini_shared_assets(acc_id)

    if note.strip():
        state.setdefault("gemini_notes", {})[acc_id] = note.strip()
        save_state(state)
    return {
        "ok": True,
        "id": acc_id,
        "app_path": str(app_bundle),
        "runtime": info["runtime"],
        "supports_user_data_dir": info["supports_user_data_dir"],
    }


def switch_gemini_account(
    target_id: str,
    state: dict,
    workspace: str = "",
    auto_paste: bool = False,
    app_info: Optional[dict] = None,
) -> dict:
    """切换 Gemini App 隔离账号，自动复制工作区接力词并尽量透传原工作目录"""
    info = app_info or detect_gemini_app()
    if not info.get("installed"):
        raise ValueError("未在本机找到 Gemini.app，无法切换")

    target_id = (target_id or "main").strip()
    if target_id != "main":
        target_id = validate_isolated_acc_id(target_id)
        target_app = str(GEMINI_APP_DIR / f"Gemini-{target_id}.app")
        if not os.path.exists(target_app):
            raise ValueError(f"Gemini 启动器不存在: {target_app}（请先运行 --cli-gemini-add {target_id} 创建）")
    else:
        target_app = info["app_path"]

    rid, pid = detect_running_gemini_instance(info)
    if rid and rid != target_id:
        app_name = info.get("name") or "Gemini"
        try:
            subprocess.run(
                ["/usr/bin/osascript", "-e", f'tell application "{app_name}" to quit'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except Exception:
            pass
        for _ in range(16):
            rid, pid = detect_running_gemini_instance(info)
            if not rid:
                break
            time.sleep(0.25)
        if rid and pid > 0:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            for _ in range(8):
                rid, _ = detect_running_gemini_instance(info)
                if not rid:
                    break
                time.sleep(0.25)
        if rid:
            raise RuntimeError(f"旧 Gemini 实例 ({rid}) 未完全退出，已中止切换以防状态冲突")

    ws = workspace or state.get("workspace", DEFAULT_WORKSPACE)
    handoff_res = generate_gemini_handoff(ws)
    relay_text = handoff_res.get("clipboard") or RELAY_PROMPT

    open_cmd = ["/usr/bin/open", "-n", target_app]
    if info.get("supports_user_data_dir") and ws and os.path.isdir(ws):
        open_cmd.extend(["--args", ws])
    subprocess.Popen(open_cmd)
    notify_macos(f"已切换 Gemini App 至 {target_id}，交接单已更新并复制续接词（工作区：{ws}）")
    return {
        "ok": True,
        "target_id": target_id,
        "app_path": target_app,
        "workspace": ws,
        "runtime": info["runtime"],
        "handoff_file": handoff_res.get("handoff_file", ""),
        "clipboard": relay_text,
    }


def audit_antigravity_risk_posture(state: dict) -> dict:
    """只读审计当前反重力合规与风控态势：官方签名、反代进程/残留目录、Cockpit 轮询活跃度与切号频率。"""
    official_signed = False
    try:
        proc = subprocess.run(
            ["codesign", "-dv", "/Applications/Antigravity.app"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=2.0,
        )
        sig_txt = (proc.stderr or "") + (proc.stdout or "")
        official_signed = "TeamIdentifier=EQHXZ8M8AV" in sig_txt
    except Exception:
        pass

    active_proxy_procs = []
    cockpit_running = False
    try:
        out = subprocess.check_output(["ps", "-eo", "pid,command"], text=True, stderr=subprocess.DEVNULL, timeout=2.0)
        for line in out.splitlines():
            low = line.lower()
            if "grep" in low:
                continue
            if any(k in low for k in ("antigravity-tools", "antigravity-manager", "cliproxy")):
                active_proxy_procs.append(line.strip()[:120])
            if "cockpit-tools" in low:
                cockpit_running = True
    except Exception:
        pass

    dormant_candidates = [
        HOME / ".antigravity_tools",
        HOME / "Library" / "Application Support" / "com.lbjlaq.antigravity-tools",
        HOME / "Library" / "Application Support" / "antigravity-gemini-proxies",
    ]
    dormant_proxy_dirs = [str(p) for p in dormant_candidates if p.exists()]

    now = time.time()
    cockpit_recently_active = False
    for cp in (
        HOME / "Library" / "Application Support" / "cockpit-tools",
        HOME / ".cockpit_tools" / "antigravity_wakeup_state.sqlite",
    ):
        try:
            if cp.exists() and (now - cp.stat().st_mtime) <= 600:
                cockpit_recently_active = True
                break
        except Exception:
            pass

    cockpit_auto_refresh_on = False
    cockpit_risky_flags = []
    try:
        ct_cfg = HOME / ".cockpit_tools" / "config.json"
        if ct_cfg.is_file():
            cfg_data = json.loads(ct_cfg.read_text(encoding="utf-8"))
            if isinstance(cfg_data, dict):
                cockpit_auto_refresh_on = any(
                    k.endswith("auto_refresh_minutes") and int(v) > 0
                    for k, v in cfg_data.items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                )
                for rk in (
                    "antigravity_dual_switch_no_restart_enabled",
                    "antigravity_startup_wakeup_enabled",
                    "antigravity_desktop_quota_capsule_enabled",
                    "auto_switch_enabled",
                    "auto_import_from_local_enabled",
                ):
                    if cfg_data.get(rk) is True:
                        cockpit_risky_flags.append(rk)
    except Exception:
        pass

    hist = state.get("switch_history") or []
    s10m = sum(1 for h in hist if (now - float(h.get("ts") or 0)) <= 600)
    s1h = sum(1 for h in hist if (now - float(h.get("ts") or 0)) <= 3600)
    s24h = sum(1 for h in hist if (now - float(h.get("ts") or 0)) <= 86400)

    if not official_signed or active_proxy_procs:
        level = "risk"
    elif dormant_proxy_dirs or cockpit_recently_active or cockpit_running or cockpit_auto_refresh_on or cockpit_risky_flags or s1h >= 4:
        level = "warn"
    else:
        level = "ok"

    return {
        "official_signed": official_signed,
        "active_proxy_procs": active_proxy_procs,
        "dormant_proxy_dirs": dormant_proxy_dirs,
        "cockpit_recently_active": cockpit_recently_active,
        "cockpit_running": cockpit_running,
        "cockpit_auto_refresh_on": cockpit_auto_refresh_on,
        "cockpit_risky_flags": cockpit_risky_flags,
        "switches_10m": s10m,
        "switches_1h": s1h,
        "switches_24h": s24h,
        "level": level,
    }


def check_browser_doh_guard() -> dict:
    """检查 Chrome / Tabbit / ego lite 是否已关闭内置安全 DNS (DoH)，防止绕过 Clash 代理。"""
    targets = [
        ("Chrome", "com.google.Chrome"),
        ("Tabbit", "com.tab-browser.Tabbit"),
        ("ego lite", "com.citrolabs.ego.lite"),
    ]
    leaking = []
    checked = {}
    for label, bundle_id in targets:
        try:
            proc = subprocess.run(
                ["/usr/bin/defaults", "read", bundle_id, "DnsOverHttpsMode"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            val = (proc.stdout or "").strip().lower()
            ok = proc.returncode == 0 and val == "off"
            checked[label] = val if proc.returncode == 0 else "unset"
            if not ok:
                leaking.append(label)
        except Exception:
            checked[label] = "error"
            leaking.append(label)
    return {"ok": len(leaking) == 0, "leaking": leaking, "checked": checked}


def check_dock_single_antigravity() -> dict:
    """检查 Dock 中是否仅保留 1 个 Antigravity 主应用图标且无 Antigravity-* 包装器残留。"""
    try:
        raw = subprocess.check_output(["/usr/bin/defaults", "export", "com.apple.dock", "-"], timeout=5)
        data = plistlib.loads(raw)
        persistent_agy_count = 0
        wrapper_count = 0
        for item in data.get("persistent-apps", []):
            is_agy, is_wrapper = _is_antigravity_dock_item(item)
            if is_agy:
                persistent_agy_count += 1
            if is_wrapper:
                wrapper_count += 1
        for item in data.get("recent-apps", []):
            _, is_wrapper = _is_antigravity_dock_item(item)
            if is_wrapper:
                wrapper_count += 1
        return {
            "ok": wrapper_count == 0 and persistent_agy_count <= 1,
            "persistent_count": persistent_agy_count,
            "wrapper_count": wrapper_count,
        }
    except Exception as e:
        return {"ok": False, "persistent_count": 0, "wrapper_count": 0, "error": str(e)}


RISK_LOG_PATTERNS = [
    ("invalid_grant", re.compile(r"invalid_grant", re.I)),
    ("account_suspended", re.compile(r"account[\s_-]+suspended", re.I)),
    ("account_disabled", re.compile(r"account[\s_-]+disabled", re.I)),
    ("sorry.google.com", re.compile(r"sorry\.google\.com", re.I)),
    ("captcha_required", re.compile(r"captcha[\s_-]+required", re.I)),
    ("verify_identity", re.compile(r"verify your identity", re.I)),
    ("PERMISSION_DENIED", re.compile(r"PERMISSION_DENIED")),
    ("UNAUTHENTICATED", re.compile(r"UNAUTHENTICATED")),
]

QUOTA_EXHAUSTED_LOG_PATTERN = re.compile(
    r"(?:RESOURCE_EXHAUSTED|quota[\s_-]+exceeded|usage[\s_-]+limit[\s_-]+reached|rate[\s_-]+limit[\s_-]+exceeded)",
    re.I,
)

TOS_SUSPEND_LOG_PATTERN = re.compile(
    r"(?:TOS_VIOLATION|account[\s_-]+suspended|account[\s_-]+disabled)",
    re.I,
)


def scan_quota_exhausted_signal(
    instance_id: str,
    window_minutes: int = 30,
    tail_bytes: int = 32768,
    base_dirs: Optional[list[Path]] = None,
) -> dict:
    """纯本地只读扫描实例近期日志末尾，感知真实 429/RESOURCE_EXHAUSTED 撞限额信号（0 网络请求）。"""
    if base_dirs is not None:
        dirs = list(base_dirs)
    elif instance_id == "main":
        dirs = [HOME / "Library" / "Logs" / "Antigravity", HOME / ".gemini" / "antigravity" / "daemon"]
    else:
        inst_root = MULTI_DIR / instance_id
        dirs = [inst_root / "Library" / "Logs" / "Antigravity", inst_root / ".gemini" / "antigravity" / "daemon"]

    cutoff = time.time() - max(1, window_minutes) * 60
    candidates = []
    for d in dirs:
        if not d.exists() or not d.is_dir():
            continue
        try:
            for p in d.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".log", ".txt"):
                    try:
                        st = p.stat()
                        if st.st_mtime >= cutoff:
                            candidates.append((st.st_mtime, p))
                    except OSError:
                        continue
        except OSError:
            continue
    candidates.sort(key=lambda x: x[0], reverse=True)
    for mtime, p in candidates[:4]:
        try:
            with p.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - tail_bytes), os.SEEK_SET)
                text = fh.read().decode("utf-8", errors="ignore")
        except OSError:
            continue
        m = QUOTA_EXHAUSTED_LOG_PATTERN.search(text)
        tm = TOS_SUSPEND_LOG_PATTERN.search(text)
        if m or tm:
            hit = tm or m
            start = max(0, hit.start() - 30)
            end = min(len(text), hit.end() + 70)
            snippet = " ".join(text[start:end].splitlines()).strip()
            return {
                "exhausted": bool(m),
                "tos_suspended": bool(tm),
                "file": p.name,
                "snippet": snippet[:140],
                "mtime": int(mtime),
            }
    return {"exhausted": False, "tos_suspended": False, "file": "", "snippet": "", "mtime": 0}


def apply_exhausted_calibration(
    state: dict,
    acc_id: str,
    weighted_5h: float,
    turns_5h: int,
    turns_7d: int = 0,
    reset_5h_min: int = 0,
    now_ts: Optional[float] = None,
    wbu_5h: float = 0.0,
    default_wbu_budget: float = burn_microscope.DEFAULT_5H_WBU_BUDGET,
) -> dict:
    """将撞限额账号标记为 0% 冷却，并用真实撞顶消耗量平滑自适应校准 limit_5h 与 WBU 5h 预算。"""
    now = time.time() if now_ts is None else float(now_ts)
    cals = state.setdefault("calibrations", {})
    prev_cal = cals.get(acc_id) if isinstance(cals.get(acc_id), dict) else {}
    prev_7d = int(prev_cal.get("pct_7d", 85))
    cals[acc_id] = {
        "pct_5h": 0,
        "pct_7d": max(0, min(100, prev_7d)),
        "base_5h": int(turns_5h),
        "base_7d": int(turns_7d),
        "ts": now,
        "source": "exhausted_mark",
    }
    cd_sec = max(30 * 60, min(5 * 3600, int(reset_5h_min) * 60)) if reset_5h_min > 0 else 5 * 3600
    state.setdefault("cooldowns", {})[acc_id] = now + cd_sec

    limits = state.setdefault("calibrated_limits", {})
    old_limit = float(limits.get(acc_id) or state.get("quota_limit_5h") or 200)
    new_limit = old_limit
    if float(weighted_5h) >= 15.0:
        new_limit = max(40.0, min(400.0, round(old_limit * 0.6 + float(weighted_5h) * 0.4, 1)))
        limits[acc_id] = new_limit

    wbu_budgets = state.setdefault("calibrated_wbu_budgets", {})
    old_wbu_budget = float(wbu_budgets.get(acc_id) or default_wbu_budget)
    new_wbu_budget = old_wbu_budget
    if float(wbu_5h) >= 200_000.0:
        new_wbu_budget = max(
            800_000.0,
            min(20_000_000.0, round(old_wbu_budget * 0.6 + float(wbu_5h) * 0.4, 1)),
        )
        wbu_budgets[acc_id] = new_wbu_budget

    return {
        "ok": True,
        "acc_id": acc_id,
        "cooldown_min": int(round(cd_sec / 60)),
        "old_limit_5h": int(round(old_limit)),
        "calibrated_limit_5h": int(round(new_limit)),
        "weighted_5h": round(float(weighted_5h), 1),
        "old_wbu_budget": round(old_wbu_budget, 1),
        "calibrated_wbu_budget": round(new_wbu_budget, 1),
        "wbu_5h": round(float(wbu_5h), 1),
    }


VPS_SHARED_IP_ACCOUNT_CAP = 2


def scan_instance_risk_signals(
    instance_id: str,
    window_minutes: int = 180,
    max_files: int = 6,
    tail_bytes: int = 32768,
    base_dirs: Optional[list[Path]] = None,
) -> dict:
    """纯本地只读扫描当前实例近期日志末尾，捕获 Google 风控/鉴权异常信号（0 网络请求）。"""
    if base_dirs is not None:
        dirs = list(base_dirs)
    elif instance_id == "main":
        dirs = [
            HOME / "Library" / "Logs" / "Antigravity",
            HOME / ".gemini" / "antigravity" / "daemon",
            HOME / ".gemini" / "antigravity" / "crashes",
        ]
    else:
        inst_root = MULTI_DIR / instance_id
        dirs = [
            inst_root / "Library" / "Logs" / "Antigravity",
            inst_root / ".gemini" / "antigravity" / "daemon",
            inst_root / ".gemini" / "antigravity" / "crashes",
        ]

    cutoff = time.time() - max(1, window_minutes) * 60
    candidates = []
    all_logs = []
    for d in dirs:
        if not d.exists() or not d.is_dir():
            continue
        try:
            for p in d.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in (".log", ".txt"):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                all_logs.append((st.st_mtime, p))
                if st.st_mtime >= cutoff:
                    candidates.append((st.st_mtime, p))
        except OSError:
            continue

    if not candidates and all_logs:
        all_logs.sort(key=lambda x: x[0], reverse=True)
        candidates = all_logs[:2]

    candidates.sort(key=lambda x: x[0], reverse=True)
    signals = []
    scanned = 0
    for mtime, p in candidates[:max_files]:
        scanned += 1
        try:
            with p.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - tail_bytes), os.SEEK_SET)
                text = fh.read().decode("utf-8", errors="ignore")
        except OSError:
            continue
        for sig_name, pat in RISK_LOG_PATTERNS:
            m = pat.search(text)
            if m:
                start = max(0, m.start() - 40)
                end = min(len(text), m.end() + 80)
                snippet = " ".join(text[start:end].splitlines()).strip()
                signals.append({
                    "signal": sig_name,
                    "file": p.name,
                    "snippet": snippet[:160],
                    "mtime": int(mtime),
                })
                break

    return {
        "scanned_files": scanned,
        "has_risk": bool(signals),
        "signals": signals,
    }


def check_vps_shared_ip_cap(
    state: dict,
    exit_ip: str,
    target_id: str,
    window_hours: int = 24,
    cap: int = VPS_SHARED_IP_ACCOUNT_CAP,
) -> dict:
    """独享 VPS 过渡期护盾：24h 内同一 VPS IP 已用过 >= cap 个账号时，拦截切第 3 个新号。"""
    ip = str(exit_ip or "").strip()
    if not ip or ip not in DEDICATED_VPS_IPS:
        return {"blocked": False, "exit_ip": ip, "used_accounts": [], "cap": cap}
    records = state.get("account_exit_ips") or {}
    cutoff = int(time.time()) - window_hours * 3600
    used = []
    for acc_id, info in records.items():
        if not isinstance(info, dict):
            continue
        if str(info.get("ip") or "").strip() == ip and int(info.get("updated_ts") or 0) >= cutoff:
            used.append(str(acc_id))
    used_sorted = sorted(set(used))
    blocked = bool(target_id and target_id not in used_sorted and len(used_sorted) >= cap)
    return {"blocked": blocked, "exit_ip": ip, "used_accounts": used_sorted, "cap": cap}


def check_account_country_guard(state: dict, actual_country: str, target_id: str) -> dict:
    """账号级预期出口国家门禁：若账号绑定了 expected_country 且实际出口不匹配，则拦截启动。"""
    countries = state.get("account_expected_countries") or {}
    expected = str(countries.get(target_id) or "").strip().upper()
    actual = str(actual_country or "").strip().upper()
    if len(expected) != 2 or not expected.isalpha() or not actual:
        return {"blocked": False, "expected_country": expected, "actual_country": actual, "target_id": target_id}
    return {
        "blocked": actual != expected,
        "expected_country": expected,
        "actual_country": actual,
        "target_id": target_id,
    }


def check_rapid_switch_guard(
    state: dict,
    target_id: str,
    min_interval_sec: int = 600,
    now_ts: Optional[float] = None,
) -> dict:
    """10 分钟内高频切号防风控门禁：纯本地只读 switch_history，短时间连续切多号时拦截提醒。"""
    now = time.time() if now_ts is None else float(now_ts)
    history = state.get("switch_history") or []
    recent = [
        h for h in history
        if isinstance(h, dict) and (now - float(h.get("ts") or 0)) <= min_interval_sec
    ]
    if not recent:
        return {"blocked": False, "code": "", "reason": "", "count_10m": 0, "elapsed_sec": None}
    newest = max(recent, key=lambda h: float(h.get("ts") or 0))
    elapsed = max(0, int(now - float(newest.get("ts") or 0)))
    last_to = str(newest.get("to_id") or "")
    # 若 10 分钟内刚切过其他账号（或 10 分钟内累计切号 ≥ 2 次），触发防风控提醒
    if (last_to and target_id and last_to != target_id) or len(recent) >= 2:
        mins, secs = divmod(elapsed, 60)
        remain = max(1, (min_interval_sec - elapsed + 59) // 60)
        return {
            "blocked": True,
            "code": "SWITCH_VELOCITY_BLOCKED",
            "count_10m": len(recent),
            "elapsed_sec": elapsed,
            "last_to_id": last_to,
            "reason": (
                f"距上次切号（{last_to or '未知'}）仅过去 {mins} 分 {secs} 秒（不足 10 分钟，10 分钟内已切 {len(recent)} 次），"
                f"高频切号易触发 Google 异常登录风控；建议再冷约 {remain} 分钟，或点「仍要强制启动」跳过"
            ),
        }
    return {"blocked": False, "code": "", "reason": "", "count_10m": len(recent), "elapsed_sec": elapsed}


_EGRESS_AI_AUTH_SUFFIXES = (
    "antigravity.google",
    "gemini.google.com",
    "accounts.google.com",
    "aistudio.google.com",
    "notebooklm.google.com",
    "aicode.googleapis.com",
    "jetski-webchannel.googleapis.com",
    "cloudcode-pa.googleapis.com",
    "daily-cloudcode-pa.googleapis.com",
    "aisandbox-pa.googleapis.com",
    "generativelanguage.googleapis.com",
    "oauth2.googleapis.com",
    "policies.google.com",
    "myaccount.google.com",
    "payments.google.com",
    "chatgpt.com",
    "openai.com",
    "api.openai.com",
    "auth.openai.com",
)


def _resolve_proxy_leaf(name: str, proxies: dict) -> str:
    cur = str(name or "").strip()
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        info = proxies.get(cur)
        if not isinstance(info, dict):
            break
        nxt = str(info.get("now") or "").strip()
        if not nxt:
            break
        cur = nxt
    return cur


def check_egress_preflight_guard(
    connections: Optional[list] = None,
    proxies: Optional[dict] = None,
) -> dict:
    """切号前纯本地只读出口预检：检查 AI 认证域是否存在 DIRECT 泄漏或跨节点出口分裂。"""
    if connections is None or proxies is None:
        try:
            sock = detect_clash_socket()
            if not sock:
                return {"blocked": False, "code": "", "reason": "", "leaks": [], "nodes": []}
            if connections is None:
                c_code, c_data = _clash_request(sock, "GET", "/connections", timeout=1.5)
                if c_code != 200 or not isinstance(c_data, dict):
                    return {"blocked": False, "code": "", "reason": "", "leaks": [], "nodes": []}
                connections = c_data.get("connections") or []
            if proxies is None:
                p_code, p_data = _clash_request(sock, "GET", "/proxies", timeout=1.5)
                proxies = (p_data.get("proxies") or {}) if (p_code == 200 and isinstance(p_data, dict)) else {}
        except Exception:
            return {"blocked": False, "code": "", "reason": "", "leaks": [], "nodes": []}

    leaks: list = []
    ai_nodes: set = set()
    for conn in connections:
        if not isinstance(conn, dict):
            continue
        meta = conn.get("metadata") or {}
        host = str(meta.get("host") or "").strip().lower()
        if not host:
            continue
        if not any(host == suf or host.endswith("." + suf) for suf in _EGRESS_AI_AUTH_SUFFIXES):
            continue
        chains = conn.get("chains") or []
        if not chains:
            continue
        leaf = _resolve_proxy_leaf(chains[0], proxies)
        if leaf.upper() == "DIRECT" or any(str(ch).upper() == "DIRECT" for ch in chains):
            if host not in leaks:
                leaks.append(host)
        elif leaf and leaf.upper() != "REJECT":
            ai_nodes.add(leaf)

    if leaks:
        sample = "、".join(leaks[:4])
        return {
            "blocked": True,
            "code": "EGRESS_LEAK_BLOCKED",
            "reason": f"检测到 AI 域名走 DIRECT 泄漏（{sample}），极易触发 Google ToS 封禁！已拦截切号，请先检查 Clash 规则或运行 agys --cli-egress-audit 自愈",
            "leaks": leaks,
            "nodes": sorted(ai_nodes),
        }
    if len(ai_nodes) >= 2:
        nodes_txt = " / ".join(sorted(ai_nodes)[:3])
        return {
            "blocked": True,
            "code": "EGRESS_SPLIT_BLOCKED",
            "reason": f"检测到当前 AI 连接出口分裂（{nodes_txt}），同号跨节点易触发异常登录风控；已拦截切号，请先统一出口或清理旧连接后重试",
            "leaks": [],
            "nodes": sorted(ai_nodes),
        }
    return {"blocked": False, "code": "", "reason": "", "leaks": [], "nodes": sorted(ai_nodes)}


def collect_egress_health() -> dict:
    """纯本地只读汇总 VPS+ISP 出口状态、并发连接分布与 DIRECT 泄漏检查（供 App 体检页直调）。"""
    sock = detect_clash_socket()
    if not sock:
        return {
            "ok": False,
            "clash_online": False,
            "egress_group": "",
            "egress_node": "",
            "total_connections": 0,
            "isp_connections": 0,
            "vps_connections": 0,
            "direct_connections": 0,
            "leaks": [],
            "split_nodes": [],
            "summary": "未检测到运行中的 Clash Verge / mihomo 内核",
        }
    p_code, p_data = _clash_request(sock, "GET", "/proxies", timeout=1.5)
    c_code, c_data = _clash_request(sock, "GET", "/connections", timeout=1.5)
    proxies = (p_data.get("proxies") or {}) if (p_code == 200 and isinstance(p_data, dict)) else {}
    conns = (c_data.get("connections") or []) if (c_code == 200 and isinstance(c_data, dict)) else []

    egress_group = ""
    egress_node = ""
    for cand in ("🚀 代理出口", "🔍 Google", "🚀 BiuBiu", "♻️ 美区自动", "♻️ 美港自动"):
        if cand in proxies:
            egress_group = cand
            egress_node = _resolve_proxy_leaf(cand, proxies)
            break

    isp_cnt = 0
    vps_cnt = 0
    direct_cnt = 0
    for c in conns:
        chains = c.get("chains") or []
        if not chains:
            continue
        leaf = _resolve_proxy_leaf(chains[0], proxies)
        leaf_l = leaf.lower()
        if leaf.upper() == "DIRECT" or any(str(ch).upper() == "DIRECT" for ch in chains):
            direct_cnt += 1
        elif any(k in leaf_l for k in ("isp", "1024proxy", "住宅", "cn2", "rcn", "att")):
            isp_cnt += 1
        elif any(k in leaf_l for k in ("vps", "个人专线", "hysteria", "reality", "cnix")):
            vps_cnt += 1

    guard = check_egress_preflight_guard(connections=conns, proxies=proxies)
    ok = not guard.get("blocked", False)
    if not ok:
        summary = guard.get("reason") or "检测到出口异常"
    elif isp_cnt >= 200:
        summary = f"出口同源正常（{egress_node or '未知'}），注意 ISP 并发偏高（{isp_cnt} 条）"
    else:
        summary = f"出口同源无泄漏 · {egress_node or '未知'}（ISP {isp_cnt} / VPS {vps_cnt} / 直连 {direct_cnt}）"

    return {
        "ok": ok,
        "clash_online": True,
        "egress_group": egress_group,
        "egress_node": egress_node,
        "total_connections": len(conns),
        "isp_connections": isp_cnt,
        "vps_connections": vps_cnt,
        "direct_connections": direct_cnt,
        "leaks": guard.get("leaks") or [],
        "split_nodes": guard.get("nodes") or [],
        "summary": summary,
    }


def format_statusline_output(status_data: dict) -> str:
    """生成极短单行终端状态（借鉴 CodexBar + ccusage），纯本地只读。"""
    running_id = str(status_data.get("running_id") or "")
    accounts = status_data.get("accounts") or []
    ready_cnt = sum(
        1 for a in accounts
        if not a.get("running") and a.get("logged_in") and a.get("health") != "cooldown"
        and a.get("app_exists", True) and not a.get("is_flagged")
    )
    active_lbl = running_id or "idle"
    return f"AGY: {active_lbl} · 余{ready_cnt}"


def check_long_session_guard(
    running_id: str,
    workspace: str,
    sessions: list,
    context_limit: int = 150000,
    turn_limit: int = 15,
    auto_handoff: bool = True,
    yellow_limit: int = 120000,
) -> dict:
    """检查当前运行实例最近会话是否超过 120k 黄线 / 150k 红线或 15 轮，必要时自动刷新 HANDOFF_AUTO.md。"""
    empty = {
        "should_warn": False,
        "risk_level": "green",
        "conv_id": "",
        "turns": 0,
        "context_tokens": 0,
        "handoff_refreshed": False,
        "reason": "",
    }
    if not running_id or not sessions:
        return empty
    now = time.time()
    target_tr = ""
    for s in sessions:
        if s.get("account_id") != running_id:
            continue
        p = str(s.get("path") or "")
        if not p or not os.path.isfile(p):
            continue
        try:
            if (now - os.path.getmtime(p)) <= 1800:
                target_tr = p
                break
        except OSError:
            continue
    if not target_tr:
        return empty
    try:
        usage = _parse_transcript_usage(target_tr)
    except Exception:
        return empty
    turns = int(usage.get("turns") or 0)
    ctx = int(usage.get("latest_context_tokens") or 0)
    conv_id = str(usage.get("conv_id") or "")
    risk_level = "red" if ctx >= context_limit else ("yellow" if ctx >= yellow_limit else "green")
    reasons = []
    if ctx >= context_limit:
        reasons.append(f"上下文约 {ctx // 1000}k（已破 150K 红线，建议立即 /compact）")
    elif ctx >= yellow_limit:
        reasons.append(f"上下文约 {ctx // 1000}k（已过 120K 黄线，建议尽快 /compact）")
    if turns >= turn_limit:
        reasons.append(f"已聊 {turns} 轮")
    should_warn = bool(reasons)
    refreshed = False
    if should_warn and auto_handoff and workspace:
        hf_path = Path(workspace) / "HANDOFF_AUTO.md"
        try:
            need_refresh = (not hf_path.exists()) or ((now - hf_path.stat().st_mtime) > 300)
            if need_refresh:
                generate_handoff(workspace, transcript_path=target_tr)
                refreshed = True
        except Exception:
            pass
    return {
        "should_warn": should_warn,
        "risk_level": risk_level,
        "conv_id": conv_id,
        "turns": turns,
        "context_tokens": ctx,
        "handoff_refreshed": refreshed,
        "reason": "、".join(reasons),
    }


def detect_exit_ip_collisions(state: dict, window_hours: int = 24) -> dict:
    """检测最近 window_hours 小时内是否有多个账号共用同一出口 IP。"""
    records = state.get("account_exit_ips") or {}
    cutoff = int(time.time()) - window_hours * 3600
    ip_to_accs = {}
    for acc_id, info in records.items():
        if not isinstance(info, dict):
            continue
        ip = str(info.get("ip") or "").strip()
        ts = int(info.get("updated_ts") or 0)
        if not ip or ts < cutoff:
            continue
        ip_to_accs.setdefault(ip, []).append(str(acc_id))
    collisions = {ip: sorted(accs) for ip, accs in ip_to_accs.items() if len(accs) >= 2}
    return {"has_collision": bool(collisions), "collisions": collisions}


def run_doctor(state: dict, read_only: bool = False) -> dict:
    """本地运行环境深度体检（CLI --cli-doctor 默认 read_only=True：零公网探测、零 state/cache 写入）"""
    checks = []

    running_procs = []
    try:
        out = subprocess.check_output(["ps", "-eo", "pid,rss,command"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if (
                "Antigravity.app/Contents/MacOS/Electron" in line
                or "Antigravity.app/Contents/MacOS/Antigravity" in line
            ) and "--type=" not in line:
                parts = line.strip().split(None, 2)
                if len(parts) >= 2:
                    running_procs.append((int(parts[0]), round(int(parts[1]) / 1024, 1)))
    except Exception:
        pass

    if len(running_procs) == 0:
        checks.append({"name": "Antigravity 运行实例", "status": "ok", "detail": "当前未运行任何实例（随时可安全启动任意账号）"})
    elif len(running_procs) == 1:
        pid, mem = running_procs[0]
        checks.append({"name": "Antigravity 运行实例", "status": "ok", "detail": f"单实例安全运行中 · PID {pid} · 主进程内存 {mem} MB"})
    else:
        pids = ", ".join(str(p[0]) for p in running_procs)
        checks.append({"name": "Antigravity 运行实例", "status": "warn", "detail": f"检测到 {len(running_procs)} 个实例同时运行 (PID: {pids})，建议只开 1 个防 Keychain 串号"})

    inst_dirs = [d for d in MULTI_DIR.iterdir() if d.is_dir()] if MULTI_DIR.exists() else []
    missing_apps = [d.name for d in inst_dirs if not (APP_DIR / f"Antigravity-{d.name}.app").exists()]
    if not inst_dirs:
        checks.append({"name": "多开隔离实例", "status": "warn", "detail": f"未在 {MULTI_DIR} 找到隔离实例"})
    elif not missing_apps:
        checks.append({"name": "多开启动器 (.app)", "status": "ok", "detail": f"{len(inst_dirs)}/{len(inst_dirs)} 个隔离实例均有对应桌面启动器"})
    else:
        checks.append({"name": "多开启动器 (.app)", "status": "error", "detail": f"缺少启动器: {', '.join(missing_apps[:3])}"})

    canon_skills_real = (HOME / ".gemini" / "config" / "skills").resolve()
    canon_plugins_real = (HOME / ".gemini" / "config" / "plugins").resolve()
    misaligned_skills = [
        d.name for d in inst_dirs
        if not (d / ".gemini" / "config" / "skills").exists()
        or (d / ".gemini" / "config" / "skills").resolve() != canon_skills_real
    ]
    misaligned_plugins = [
        d.name for d in inst_dirs
        if not (d / ".gemini" / "config" / "plugins").exists()
        or (d / ".gemini" / "config" / "plugins").resolve() != canon_plugins_real
    ]
    skill_cnt = len([p for p in canon_skills_real.iterdir() if p.is_dir() and not p.name.startswith(".")]) if canon_skills_real.exists() else 0
    plugin_cnt = len([p for p in canon_plugins_real.iterdir() if p.is_dir() and not p.name.startswith(".")]) if canon_plugins_real.exists() else 0

    if not misaligned_skills and not misaligned_plugins:
        checks.append({
            "name": "全账号 Skills 与官方插件共享",
            "status": "ok",
            "detail": f"全部 {len(inst_dirs)} 个隔离实例已统一共享 {skill_cnt} 个 Skills 与 {plugin_cnt} 个官方插件",
        })
    else:
        issues = []
        if misaligned_skills:
            issues.append(f"Skills 未统一({len(misaligned_skills)}个)")
        if misaligned_plugins:
            issues.append(f"Plugins 未共享({len(misaligned_plugins)}个)")
        checks.append({
            "name": "全账号 Skills 与官方插件共享",
            "status": "warn",
            "detail": f"检测到 {', '.join(issues)}，点击右上角「一键对齐 Skills 与插件」即可全池打通",
        })

    ws = Path(state.get("workspace", DEFAULT_WORKSPACE))
    hf = ws / "HANDOFF_AUTO.md"
    if not ws.exists():
        checks.append({"name": "接力工作区与交接单", "status": "error", "detail": f"工作区目录不存在: {ws}"})
    elif hf.exists():
        upd = datetime.fromtimestamp(hf.stat().st_mtime).strftime("%m-%d %H:%M")
        kb = round(hf.stat().st_size / 1024, 1)
        checks.append({"name": "接力工作区与交接单", "status": "ok", "detail": f"工作区正常 · HANDOFF_AUTO.md 就绪 ({kb} KB, 更新于 {upd})"})
    else:
        checks.append({"name": "接力工作区与交接单", "status": "warn", "detail": "工作区正常，但尚未生成 HANDOFF_AUTO.md"})

    shared_brains = [d.name for d in inst_dirs if (d / ".gemini" / "antigravity" / "brain").is_symlink()]
    if not shared_brains:
        checks.append({"name": "对话日志隔离 (brain)", "status": "ok", "detail": "所有隔离实例均拥有独立 brain 日志目录"})
    else:
        checks.append({"name": "对话日志隔离 (brain)", "status": "warn", "detail": f"{', '.join(shared_brains)} 的历史 brain 软链到了主账号（v5.0 新切号仅共享 conversations 索引，不再软链 brain）"})

    notes = state.get("notes") or {}
    flagged_accs = [k for k, v in notes.items() if parse_family_meta(v)["flagged"]]
    grouped_accs = [k for k, v in notes.items() if parse_family_meta(v)["family_group"]]
    if flagged_accs:
        checks.append({
            "name": "家庭组与风控标记",
            "status": "warn",
            "detail": f"已标注 {len(grouped_accs)} 个家庭组账号；检测到异常/待验证标记：{', '.join(flagged_accs)}（自动选号已跳过）",
        })
    else:
        checks.append({
            "name": "家庭组与风控标记",
            "status": "ok",
            "detail": f"已标注 {len(grouped_accs)} 个家庭组账号，无风控或二次验证警告",
        })

    relay_bin = HOME / ".local" / "bin" / "agy-relay"
    if relay_bin.exists() and os.access(relay_bin, os.X_OK):
        checks.append({"name": "agy-relay 接力脚本", "status": "ok", "detail": f"就绪 ({relay_bin})"})
    else:
        checks.append({"name": "agy-relay 接力脚本", "status": "warn", "detail": "未找到 ~/.local/bin/agy-relay（不影响本 App 内置接力）"})

    if os.environ.get("AGY_ENABLE_3TB", "").strip().lower() not in ("1", "true", "yes"):
        checks.append({"name": "3TB 中心仓 (SSOT)", "status": "ok", "detail": "已关闭 3TB 网络宗卷探测（仅本地交接单，免网络卷权限弹窗）"})
    else:
        tb3_dir = detect_3tb_brain_dir()
        if tb3_dir:
            checks.append({"name": "3TB 中心仓 (SSOT)", "status": "ok", "detail": f"已在线挂载 ({tb3_dir})，交接单自动原子镜像"})
        else:
            checks.append({"name": "3TB 中心仓 (SSOT)", "status": "warn", "detail": "未检测到 3TB SMB 挂载卷（交接单仍保存在本地，不影响切号）"})

    if read_only:
        net = read_cached_network_status(max_age_sec=0) or {}
        if net.get("clean_for_antigravity"):
            region_txt = f"{net.get('country') or '未知地区'} {net.get('region') or ''}".strip()
            checks.append({"name": "反重力代理节点哨兵", "status": "ok", "detail": f"本地缓存快照 · {region_txt} ({net.get('latency_ms', 0)}ms · {net.get('exit_ip') or 'IP未知'} · 零公网探测)"})
        elif net:
            err_txt = net.get("error_message") or f"出口地区 ({net.get('country') or '未知'}) 或鉴权异常"
            checks.append({"name": "反重力代理节点哨兵", "status": "warn", "detail": f"本地缓存快照：{err_txt}（只读体检未触发公网探测）"})
        else:
            checks.append({"name": "反重力代理节点哨兵", "status": "ok", "detail": "只读体检跳过公网探测（暂无本地网络缓存，点网络测速可手动刷新）"})
    else:
        net = probe_network_quality(save_cache=True)
        exit_ip = str(net.get("exit_ip") or "").strip()
        if exit_ip:
            rid_cur, _ = detect_running_instance()
            if rid_cur:
                ip_entry = {
                    "ip": exit_ip,
                    "country": str(net.get("country") or ""),
                    "updated_ts": int(time.time()),
                }
                state.setdefault("account_exit_ips", {})[rid_cur] = ip_entry
                try:
                    with state_lock(shared=False):
                        fresh_state = load_state()
                        fresh_state.setdefault("account_exit_ips", {})[rid_cur] = ip_entry
                        save_state(fresh_state)
                except Exception:
                    pass
        if net.get("clean_for_antigravity"):
            region_txt = f"{net.get('country') or '未知地区'} {net.get('region') or ''}".strip()
            checks.append({"name": "反重力代理节点哨兵", "status": "ok", "detail": f"鉴权通道畅通 · {region_txt} ({net.get('latency_ms', 0)}ms · {net.get('exit_ip') or 'IP未知'})"})
        else:
            err_txt = net.get("error_message") or f"出口地区 ({net.get('country') or '未知'}) 或鉴权异常"
            checks.append({"name": "反重力代理节点哨兵", "status": "error", "detail": f"{err_txt} · 请在 Clash Verge 切至美/日有效节点"})

    rp = audit_antigravity_risk_posture(state)
    checks.append({
        "name": "官方原版签名校验",
        "status": "ok" if rp["official_signed"] else "error",
        "detail": "Antigravity.app 官方签名完整 (EQHXZ8M8AV)" if rp["official_signed"] else "未检测到官方签名，存在被篡改或自动更新失效风险",
    })
    if rp["active_proxy_procs"]:
        checks.append({
            "name": "第三方反代与风控隔离",
            "status": "error",
            "detail": f"检测到运行中的反代进程 ({len(rp['active_proxy_procs'])} 个)，违反 Google 2026 ToS，建议立即停止",
        })
    elif rp["dormant_proxy_dirs"]:
        checks.append({
            "name": "第三方反代与风控隔离",
            "status": "warn",
            "detail": f"无活跃反代进程；仅发现 {len(rp['dormant_proxy_dirs'])} 个历史休眠残留目录（只读提示，未自动删除）",
        })
    else:
        checks.append({
            "name": "第三方反代与风控隔离",
            "status": "ok",
            "detail": "无第三方反代进程或残留目录，纯官方原生运行",
        })

    if rp["cockpit_recently_active"] or rp.get("cockpit_running") or rp.get("cockpit_auto_refresh_on") or rp.get("cockpit_risky_flags") or rp["switches_1h"] >= 4:
        reasons = []
        if rp.get("cockpit_running"):
            reasons.append("Cockpit Tools 正在运行（切号务必仅用 AGY Switch）")
        if rp.get("cockpit_auto_refresh_on"):
            reasons.append("Cockpit Tools 后台自动刷新未关闭（建议设为 -1）")
        if rp.get("cockpit_risky_flags"):
            reasons.append(f"Cockpit 开启高危项: {', '.join(rp['cockpit_risky_flags'])}")
        if rp["cockpit_recently_active"]:
            reasons.append("Cockpit Tools 近 10 分钟有活跃写入（建议关闭自动唤醒/高频轮询）")
        if rp["switches_1h"] >= 4:
            reasons.append(f"近 1 小时切号 {rp['switches_1h']} 次偏频（建议放缓切号节奏）")
        checks.append({
            "name": "Cockpit 轮询与切号频率护盾",
            "status": "warn",
            "detail": "；".join(reasons),
        })
    else:
        checks.append({
            "name": "Cockpit 轮询与切号频率护盾",
            "status": "ok",
            "detail": f"切号节奏平稳（10m: {rp['switches_10m']} / 1h: {rp['switches_1h']} / 24h: {rp['switches_24h']}）",
        })

    doh = check_browser_doh_guard()
    if doh["ok"]:
        checks.append({
            "name": "浏览器安全 DNS (DoH) 防偷渡",
            "status": "ok",
            "detail": "Chrome / Tabbit / ego lite 已全部关闭 DnsOverHttpsMode (off)",
        })
    else:
        checks.append({
            "name": "浏览器安全 DNS (DoH) 防偷渡",
            "status": "warn",
            "detail": f"以下浏览器未关闭 DoH（可能绕过代理直连）: {', '.join(doh['leaking'])}",
        })

    dock_chk = check_dock_single_antigravity()
    if dock_chk["ok"]:
        checks.append({
            "name": "Dock 单图标一致性",
            "status": "ok",
            "detail": f"Dock 仅保留 {dock_chk['persistent_count']} 个 Antigravity 主入口图标，无多开包装器残留",
        })
    else:
        checks.append({
            "name": "Dock 单图标一致性",
            "status": "warn",
            "detail": f"检测到 Dock 存在 {dock_chk['persistent_count']} 个 Antigravity 图标 / {dock_chk['wrapper_count']} 个包装器残留（可运行 --cli-sync-dock 一键去重）",
        })

    col = detect_exit_ip_collisions(state)
    if col["has_collision"]:
        col_desc = "；".join(f"{ip} ({', '.join(accs)})" for ip, accs in col["collisions"].items())
        checks.append({
            "name": "出口 IP 碰撞预警",
            "status": "warn",
            "detail": f"近 24 小时多账号共用同一出口 IP：{col_desc}（建议为不同账号绑定独立美国家宽节点）",
        })
    else:
        checks.append({
            "name": "出口 IP 碰撞预警",
            "status": "ok",
            "detail": "近 24 小时未发现多账号共用同一出口 IP",
        })

    rid_radar, _ = detect_running_instance()
    if not rid_radar:
        checks.append({
            "name": "本地日志风控雷达",
            "status": "ok",
            "detail": "当前无运行实例，本地日志静默",
        })
    else:
        radar = scan_instance_risk_signals(rid_radar)
        if radar["has_risk"]:
            sig_desc = "、".join(f"{s['signal']}({s['file']})" for s in radar["signals"][:3])
            checks.append({
                "name": "本地日志风控雷达",
                "status": "error",
                "detail": f"检测到风控/鉴权异常信号：{sig_desc}（请先排查账号状态与出口 IP）",
            })
        else:
            checks.append({
                "name": "本地日志风控雷达",
                "status": "ok",
                "detail": f"已扫描当前实例本地日志 ({radar['scanned_files']} 个文件)，未发现 Google 风控或鉴权异常信号",
            })

    doctor_accounts = ["main"] + sorted(d.name for d in inst_dirs)
    checks.append(browser_guard.audit_browser_multi_account_risk(state, doctor_accounts))
    checks.append(clash_ledger.audit_clash_dual_channel_health())
    checks.append(powertools_bridge.audit_powertools_doctor_check(HOME, MULTI_DIR))
    checks.append(third_party_cli_guard.audit_third_party_cli_whitelist(HOME, MULTI_DIR))

    return {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "checks": checks,
    }


def _should_auto_cooldown(src_acc: Optional[dict], state: dict) -> bool:
    """切号时是否给旧号自动挂 5h 冷却：5 分钟内快速试切不冷却；仅在快照新鲜且 G4 <= 10% 时冷却。"""
    if not src_acc:
        return False
    hist = state.get("switch_history") or []
    if hist and hist[0].get("to_id") == src_acc.get("id"):
        ts = float(hist[0].get("ts") or 0)
        if ts > 0 and (time.time() - ts) < 300:
            return False
        try:
            last = datetime.strptime(f"{datetime.now().year}-{hist[0].get('time', '')}", "%Y-%m-%d %H:%M")
            if (datetime.now() - last).total_seconds() < 300:
                return False
        except Exception:
            pass
    cq = src_acc.get("cockpit_quota") if isinstance(src_acc.get("cockpit_quota"), dict) else None
    if cq:
        age_min = int(cq.get("updated_age_min", -1))
        g4 = cq.get("g4_neon_pct")
        if g4 is None:
            g4 = cq.get("g4_carbon_pct")
        if g4 is not None and 0 <= age_min <= 120:
            return g4 <= 10
    return int(src_acc.get("turns_5h") or 0) >= 20


# 工作区 git 探测缓存：这块只是展示「当前工作区的分支/脏文件数」，
# 但在 workspace 下挂着十几个大仓库时，`git status` 逐个跑要 20s+，
# 直接把 --cli-status 拖到超时（UI 因此显示「账号池 0」）。改为「总时限 + 缓存」。
_WORKSPACE_GIT_CACHE: Dict[str, tuple] = {}
_WORKSPACE_GIT_BUDGET = 2.0


class _GitProbeBudgetExceeded(Exception):
    pass


def inspect_workspace_git(workspace_path: str, budget_sec: float = _WORKSPACE_GIT_BUDGET) -> dict:
    """只读探测当前工作区或一级子目录的 Git 分支、脏文件数与 Worktree 数量。

    带总预算：超过 budget_sec 立即带着已探测到的部分返回，绝不阻塞状态刷新；
    结果按 workspace 路径缓存（完整 120s / 不完整 15s）。
    """
    ws = Path(workspace_path)
    key = str(ws)
    now = time.time()
    hit = _WORKSPACE_GIT_CACHE.get(key)
    if hit:
        ts, ttl, payload = hit
        if now - ts < ttl:
            return payload

    if not ws.is_dir():
        _WORKSPACE_GIT_CACHE[key] = (now, 120.0, {"is_repo": False, "repos": []})
        return {"is_repo": False, "repos": []}

    deadline = now + max(0.2, budget_sec)
    partial = {"flag": False}

    def _left() -> float:
        return deadline - time.time()

    def _probe_repo(repo_dir: Path) -> Optional[dict]:
        if _left() <= 0:
            partial["flag"] = True
            return None
        try:
            br = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=max(0.3, _left()), check=False,
            )
            if br.returncode != 0:
                return None
            branch = br.stdout.strip() or "HEAD"
            if _left() <= 0:
                partial["flag"] = True
                return {"name": repo_dir.name, "branch": branch, "dirty": 0, "worktrees": 1}
            st = subprocess.run(
                ["git", "-C", str(repo_dir), "status", "--porcelain"],
                capture_output=True, text=True, timeout=max(0.3, _left()), check=False,
            )
            dirty = len([l for l in st.stdout.splitlines() if l.strip()]) if st.returncode == 0 else 0
            if _left() <= 0:
                partial["flag"] = True
                return {"name": repo_dir.name, "branch": branch, "dirty": dirty, "worktrees": 1}
            wt = subprocess.run(
                ["git", "-C", str(repo_dir), "worktree", "list", "--porcelain"],
                capture_output=True, text=True, timeout=max(0.3, _left()), check=False,
            )
            worktrees = sum(1 for l in wt.stdout.splitlines() if l.startswith("worktree ")) if wt.returncode == 0 else 1
            return {"name": repo_dir.name, "branch": branch, "dirty": dirty, "worktrees": max(1, worktrees)}
        except subprocess.TimeoutExpired:
            partial["flag"] = True
            return None
        except Exception:
            return None

    is_repo = (ws / ".git").exists()
    repos = []
    if is_repo:
        one = _probe_repo(ws)
        if one:
            repos.append(one)

    skip_dirs = {"archive", "node_modules"}
    try:
        for sub in sorted(ws.iterdir()):
            if _left() <= 0:
                partial["flag"] = True
                break
            if (
                sub.is_dir()
                and not sub.name.startswith(".")
                and sub.name not in skip_dirs
                and (sub / ".git").exists()
            ):
                info = _probe_repo(sub)
                if info:
                    repos.append(info)
                if len(repos) >= 8:
                    break
    except Exception:
        pass

    payload = {"is_repo": is_repo, "repos": repos, "partial": bool(partial["flag"])}
    ttl = 120.0 if not partial["flag"] else 15.0
    _WORKSPACE_GIT_CACHE[key] = (time.time(), ttl, payload)
    return payload


def _read_state_snapshot() -> dict:
    with state_lock(shared=True):
        return load_state()


def main():
    parser = argparse.ArgumentParser(description=f"AGY Switch v{APP_VERSION} CLI Engine")
    parser.add_argument("--cli-status", action="store_true", help="输出当前账号池状态 JSON（零公网阻塞）")
    parser.add_argument("--cli-network", action="store_true", help="并发探测当前代理节点与反重力鉴权通道并刷新缓存")
    parser.add_argument("--cli-clash-switch", nargs=2, metavar=("GROUP", "NODE"), help="切换指定 Clash 代理组节点（GROUP 可为空串自动匹配）")
    parser.add_argument("--cli-clash-auto", nargs="?", const="", default=None, metavar="GROUP", help="自动对当前代理组节点并发测活并切至最快健康节点")
    parser.add_argument("--cli-doctor", action="store_true", help="输出本地运行环境体检 JSON")
    parser.add_argument("--cli-analytics", action="store_true", help="输出全池本地只读 Token/缓存/热力图用量分析 JSON")
    parser.add_argument("--days", type=int, default=30, help="配合 --cli-analytics 指定统计天数（0=全部）")
    parser.add_argument("--account", default="", help="配合 --cli-analytics / --cli-search 按指定账号筛选")
    parser.add_argument("--cli-search", metavar="QUERY", help="跨账号全池历史对话全文检索（本地只读 FTS）")
    parser.add_argument("--limit", type=int, default=30, help="配合 --cli-search 指定最大返回条数")
    parser.add_argument("--cli-sync-assets", action="store_true", help="一键合流并全池共享 Skills / Plugins / Rules")
    parser.add_argument("--cli-add", nargs=2, metavar=("ACC_ID", "NOTE"), help="新增隔离账号实例与启动器")
    parser.add_argument("--cli-delete", metavar="ACC_ID", help="安全删除隔离账号（移入废纸篓）")
    parser.add_argument("--cli-note", nargs=2, metavar=("ACC_ID", "NOTE"), help="更新账号备注")
    parser.add_argument("--cli-set-tier", nargs=2, metavar=("ACC_ID", "TIER"), help="手动设置账号模型版本标签 (auto|g4_neon|g4_carbon|g4|g38)")
    parser.add_argument("--cli-calibrate", nargs=3, metavar=("ACC_ID", "PCT_5H", "PCT_7D"), help="校准账号真实剩余百分比")
    parser.add_argument("--cli-autostart", choices=["status", "on", "off"], help="查询或开关 macOS 开机自启")
    parser.add_argument("--cli-autopaste", choices=["status", "on", "off"], help="查询或开关切号后自动粘贴接力词")
    parser.add_argument("--cli-zh-ui", choices=["status", "on", "off", "apply"], help="查询、开关或立即应用 Antigravity 免改包简体中文")
    parser.add_argument("--cli-zh-ui-delayed", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cli-auto-paste-delayed", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cli-group-node", nargs=2, metavar=("GROUP", "NODE"), help="为指定家庭组绑定专属 Clash 节点（NODE 为空串则解绑）")
    parser.add_argument("--cli-set-account-node", nargs=2, metavar=("ACC_ID", "NODE"), help="设置或清除账号专属绑定的 Clash 节点")
    parser.add_argument("--cli-set-country", nargs=2, metavar=("ACC_ID", "COUNTRY"), help="设置或清除账号预期出口国家（2位ISO码，clear清除）")
    parser.add_argument("--cli-statusline", action="store_true", help="输出极短单行终端状态（纯本地只读）")
    parser.add_argument("--cli-archive-old", nargs="?", const=30, type=int, metavar="DAYS", help="将超过指定天数的旧会话归档到 3TB")
    parser.add_argument("--cli-check-upstream", action="store_true", help="并发检查反重力生态上游仓库最新版本")
    parser.add_argument("--cli-cache-audit", action="store_true", help="扫描全池 Brain/Browser/Electron 缓存体积")
    parser.add_argument("--cli-cache-clean", action="store_true", help="安全清理非运行中账号的可再生 Electron 缓存")
    parser.add_argument("--cli-powertools-status", action="store_true", help="只读检测 Agy Powertools 安装与协同冲突状态")
    parser.add_argument("--cli-powertools-install", action="store_true", help="一键下载安装 Agy Powertools 并完成全池协同优化")
    parser.add_argument("--cli-powertools-optimize", action="store_true", help="一键关闭 Powertools 与 AGY Switch 冲突的开关并优化性能")
    parser.add_argument("--clean-cache", action="store_true", help="配合 --cli-powertools-optimize 清理非运行实例的 Powertools 大缓存")
    parser.add_argument("--cli-phase1-audit", action="store_true", help="一期纯只读体检：全账号 MCP/Skills/插件差异 + 20K水位 + 爆额红绿灯 + 全机CLI盘点")
    parser.add_argument("--cli-burn-guard", action="store_true", help="120K黄/150K红会话爆额红绿灯体检（纯本地只读）")
    parser.add_argument("--cli-export-cli-manifest", action="store_true", help="脱敏导出 cli-inventory.json 与 cli-manifest.draft.json 至 ~/.agy-switch/manifests/")
    parser.add_argument("--cli-phase2-mcp-dryrun", nargs=2, metavar=("ACCOUNT_ID", "SERVER_NAME"), help="二期 Step1 只读 dry-run：单号单条无凭据 MCP 规划（零写入，验证前后哈希）")
    parser.add_argument("--cli-phase2-intel-dryrun", metavar="CLI_NAME", help="二期 Step1 只读 dry-run：黑苹果单条已批准 Intel 原生 CLI 安装规划（拒收草案/混批/哈希不符）")
    parser.add_argument("--cli-phase2-sandbox-rehearsal", action="store_true", help="二期 Step2 纯沙盒演练：零生产写入，验证路径防逃逸/硬链/递归凭据/原子写入/幂等/并发回滚/正式入口门禁全套 10 项")
    parser.add_argument("--cli-phase2-m5-pilot-apply", action="store_true", help="二期 Step2 专用正式受限入口：仅允许 M5/3-rewihbhsuh/context7/add-only，强制绑定条目摘要、基线摘要与实时空闲证明")
    parser.add_argument("--cli-phase2-m5-verified-apply", metavar="ACCOUNT_ID", help="二期推广受限入口：仅允许 M5 已审计白名单账号(3/6/10号)执行 context7 add-only 写入，强制绑定摘要与实时空闲证明")
    parser.add_argument("--cli-approve-cli-manifest", action="store_true", help="将已校验的 cli-manifest.draft.json 原子定稿为 cli-manifest.approved.json 并更新 latest-snapshot.json")
    parser.add_argument("--cli-governance-snapshot", action="store_true", help="输出供原生 UI 使用的轻量治理快照 JSON（爆额红绿灯 + 20K池 + MCP漂移 + CLI清单状态）")
    parser.add_argument("--cli-mcp-profiles", action="store_true", help="只读预览目标配置下的场景化 MCP Profile 切换效果与预计省额")
    parser.add_argument("--cli-burn-microscope", action="store_true", help="输出纯本地 WBU 烧额显微镜 + 5h 滑动回血 + 黄金 /compact 拐点 + Eco-Code 底噪与回落守卫 JSON")
    parser.add_argument("--cli-smart-handoff", action="store_true", help="纯本地生成 <=800 字 .agy_handoff.md 并输出极简冷启动恢复提示词")
    parser.add_argument("--cli-mcp-mode", choices=["eco-code", "dev", "full"], help="一键切换语义作战模式（eco-code / dev / full）并返回底噪差值")
    parser.add_argument("--account-id", default="", help="配合 --cli-burn-microscope / --cli-smart-handoff 指定账号目录名（默认自动取当前活跃账号）")
    parser.add_argument("--to-account", default="", help="配合 --cli-smart-handoff 标明目标切入账号")
    parser.add_argument("--workspace-dir", default="", help="配合 --cli-smart-handoff / --cli-offload-gemini 指定工作区路径（默认取当前 state.workspace）")
    parser.add_argument("--cli-offload-gemini", action="store_true", help="将大文件或剪贴板文本分流给本机 Gemini App，落盘 <2KB 简报到 .agy_briefs/ 并计入省额账本")
    parser.add_argument("--offload-file", action="append", default=[], help="配合 --cli-offload-gemini 指定待分流文件路径（可多次传入）")
    parser.add_argument("--offload-text", default="", help="配合 --cli-offload-gemini 直接传入待分流文本")
    parser.add_argument("--offload-clipboard", action="store_true", help="配合 --cli-offload-gemini 读取当前系统剪贴板文本作为输入")
    parser.add_argument("--offload-hint", default="", help="配合 --cli-offload-gemini 附加任务意图说明")
    parser.add_argument("--offload-live", action="store_true", help="配合 --cli-offload-gemini 同步通过 agy_gemini_bridge.py 派发到本机 Gemini App")
    parser.add_argument("--cli-savings-summary", action="store_true", help="汇总三大省额战果（MCP 降噪 + rtk 截断 + Gemini App 外包分流）JSON")
    parser.add_argument("--cli-mcp-profile-apply", metavar="PROFILE_ID", help="按场景 Profile 原子切换目标 mcp_config.json 的 disabled 开关（绝不增删条目或动凭据）")
    parser.add_argument("--cli-mcp-profile-restore", action="store_true", help="一键原子回滚目标 mcp_config.json 到最近一次 Profile 切换前备份")
    parser.add_argument("--cli-mcp-toggle", action="store_true", help="按非互斥多选叠加方式开关指定 MCP server（配合 --enable / --disable）")
    parser.add_argument("--enable", action="append", default=[], help="配合 --cli-mcp-toggle 启用指定 MCP server（可多次传入）")
    parser.add_argument("--disable", action="append", default=[], help="配合 --cli-mcp-toggle 禁用指定 MCP server（可多次传入）")
    parser.add_argument("--cli-clean-ghost-caches", action="store_true", help="安全清理 antigravity*/mcp 三处孤立幽灵缓存")
    parser.add_argument("--profile-target", default="master", help="配合 --cli-mcp-profile* 指定目标（master 或隔离账号目录名，默认 master）")
    parser.add_argument("--dry-run", action="store_true", help="配合 --cli-mcp-profile-apply 仅预览不写盘")
    parser.add_argument("--expected-entry-sha256", default="", help="配合 --cli-phase2-m5-pilot-apply 强制绑定已批准的 context7 条目 SHA-256")
    parser.add_argument("--expected-before-sha256", default="", help="配合 --cli-phase2-m5-pilot-apply 强制绑定 3-rewihbhsuh 原 mcp_config.json 基线 SHA-256")
    parser.add_argument("--manifest-dir", default="", help="配合 --cli-phase2-intel-dryrun 指定清单目录（默认 ~/.agy-switch/manifests）")
    parser.add_argument("--manifest-file", default="cli-manifest.approved.json", help="配合 --cli-phase2-intel-dryrun 指定清单文件名（默认 cli-manifest.approved.json）")
    parser.add_argument("--summary", action="store_true", help="配合 --cli-phase1-audit 输出精简可读摘要")
    parser.add_argument("--audit-days", type=int, default=1, help="配合 --cli-phase1-audit / --cli-burn-guard 指定扫描天数（默认 1=今日）")
    parser.add_argument("--cli-workspace-group", nargs=2, metavar=("WORKSPACE", "GROUP"), help="为指定工作区绑定首选家庭组")
    parser.add_argument("--cli-sync-agy-cli", choices=["on", "off"], help="开关切号时自动同步终端 agy CLI 凭证作用域")
    parser.add_argument("--cli-handoff", action="store_true", help="生成 HANDOFF_AUTO.md 并复制接力词")
    parser.add_argument("--cli-handoff-save", nargs=2, metavar=("TRANSCRIPT", "NOTE"), help="按指定日志与特别交代生成交接单")
    parser.add_argument("--cli-config", nargs=3, metavar=("WORKSPACE", "LIMIT_5H", "LIMIT_7D"), help="更新工作区与预警阈值")
    parser.add_argument("--cli-switch", nargs="?", const="", default=None, help="一键切换账号（空串=跨家庭组智能选满血号）")
    parser.add_argument("--cli-relay-plan", action="store_true", help="输出接力决策计划 JSON（候选排名 + 是否建议切换 + 理由，纯本地只读）")
    parser.add_argument("--relay-strategy", choices=["balanced", "most-quota", "consume-first", "rotate"], default="balanced", help="接力排序策略（配合 --cli-relay-plan）")
    parser.add_argument("--relay-pool", choices=["gemini", "claude", "all"], default="gemini", help="按哪个配额池判定余量（配合 --cli-relay-plan）")
    parser.add_argument("--relay-emergency", action="store_true", help="容灾模式：豁免滞回与切换冷却（配合 --cli-relay-plan）")
    parser.add_argument("--force", action="store_true", help="配合 --cli-switch 跳过网络哨兵拦截强制启动")
    parser.add_argument("--sync-gemini", action="store_true", help="配合 --cli-switch 双端联动切换同名 Gemini App 隔离账号")
    parser.add_argument("--cli-gemini-detect", action="store_true", help="探测本机 Gemini App 安装路径与底层框架")
    parser.add_argument("--cli-gemini-status", action="store_true", help="输出 Gemini App 多账号隔离池状态 JSON")
    parser.add_argument("--cli-gemini-add", nargs=2, metavar=("ACC_ID", "NOTE"), help="新增 Gemini App 隔离账号与桌面启动器")
    parser.add_argument("--cli-gemini-switch", nargs="?", const="main", default=None, help="切换 Gemini App 隔离账号并复制工作区接力词")
    parser.add_argument("--cli-gemini-handoff", nargs="?", const="", default=None, metavar="NOTE", help="为 Gemini App 生成 HANDOFF_GEMINI.md 并复制带工作区绝对路径的续接提示词")
    parser.add_argument("--cli-gemini-sync", action="store_true", help="将 Desktop 工作区与 Skills/GEMINI.md/MCP 配置同步桥接到所有 Gemini 隔离实例")
    parser.add_argument("--cli-gemini-bind", nargs=2, metavar=("SLOT", "EMAIL"), help="绑定或解绑 Gemini 原生槽位邮箱（空串=解绑）")
    parser.add_argument("--cli-gemini-cooldown", nargs=2, metavar=("SLOT", "HOURS"), help="设置 Gemini 原生槽位纯本地手动冷却小时数（0=解除）")
    parser.add_argument("--cli-cooldown", nargs=2, metavar=("ACC_ID", "HOURS"), help="设置账号冷却小时数（0=恢复满血）")
    parser.add_argument("--cli-clear-cooldowns", action="store_true", help="一键解除全部账号冷却")
    parser.add_argument("--cli-restore-handoff", metavar="FILENAME", help="从 .handoff_history 恢复指定交接单")
    parser.add_argument("--cli-workspaces", nargs=2, metavar=("ACTION", "PATH"), help="管理常用工作区列表 (add|use|remove)")
    parser.add_argument("--cli-sync-models", action="store_true", help="统一同步全池账号的 Orchestrator/Executor 默认模型与插件配置")
    parser.add_argument("--cli-sync-dock", action="store_true", help="清理 Dock 重复 Antigravity 图标并统一为主应用入口")
    parser.add_argument("--cli-sync-projects", action="store_true", help="跨全池同步 .gemini/config/projects/ 工作区配置（跳过 sidecar）")
    parser.add_argument("--cli-list-ego-profiles", action="store_true", help="只读列出本机 Ego Profile 及绑定与观察锁状态")
    parser.add_argument("--cli-bind-ego-profile", nargs=2, metavar=("ACC_ID", "PROFILE_DIR"), help="为账号绑定或解绑 1-to-1 专属 Ego Profile（空串解绑）")
    parser.add_argument("--cli-create-ego-profile", metavar="ACC_ID", help="为指定账号一键新建全新干净 1-to-1 Ego Profile 并自动绑定")
    parser.add_argument("--cli-egress-health", action="store_true", help="输出纯本地 VPS+ISP 出口健康、并发水位与 DIRECT 泄漏检查 JSON")
    parser.add_argument("--cli-egress-heal", action="store_true", help="执行规则守护与 DIRECT 泄漏自愈（严禁自动换节点）")
    parser.add_argument("--cli-mark-exhausted", metavar="ACC_ID", help="标记账号已撞限额（置 0%% 冷却并用当前加权消耗自适应校准 5h 上限）")
    parser.add_argument("--cli-set-assignment", nargs=2, metavar=("ACC_ID", "LABEL"), help="为账号标记专属用途/外部设备占用（空串表示取消并恢复自动接力）")
    parser.add_argument("--cli-open-ego-profile", metavar="ACC_ID", help="打开账号已绑定的专属 Ego Profile 窗口")
    parser.add_argument("--cli-set-watch-lock", nargs=2, metavar=("ACC_ID", "HOURS"), help="设置或解除账号高敏观察锁（小时数，0=解除）")
    parser.add_argument("--reason", default="", help="配合 --cli-set-watch-lock 填写观察锁原因")
    parser.add_argument("--cli-fleet-snapshot", action="store_true", help="输出全舰队统一只读快照 JSON（AGY池/Gemini槽位/6条Lane/观察锁/浏览器风控）")
    parser.add_argument("--cli-browser-matrix", action="store_true", help="输出 Chrome / Tabbit / ego lite 3 浏览器隔离分工矩阵 JSON")
    parser.add_argument("--cli-traffic-summary", action="store_true", help="输出 Clash 双通道流量账本与 BiuBiu Top10 统计 JSON")
    parser.add_argument("--cli-traffic-hours", type=int, default=24, help="--cli-traffic-summary 统计窗口小时数（默认 24）")
    parser.add_argument("--cli-add-offload-domain", default=None, help="将漏网非 AI 域名安全追加到 BiuBiu 分流脚本 downloadDomains")
    parser.add_argument("--cli-bind-tabbit", metavar="EMAIL", help="绑定或清除 Tabbit Browser 专职日常主力 2 号邮箱（空串清除）")
    parser.add_argument("--cli-open-browser", nargs=2, metavar=("BROWSER", "PROFILE_DIR"), help="打开指定浏览器 (chrome|tabbit|ego) 的指定 Profile 窗口")
    parser.add_argument("--cli-third-party-cli-status", action="store_true", help="只读查看纯第三方开发 CLI（gh/vercel/supabase）全池共享状态 JSON")
    parser.add_argument("--cli-sync-third-party-cli", nargs="+", metavar="ARG", help="显式开启或关闭纯第三方 CLI 白名单软链共享：<on|off> [gh|vercel|supabase...]")
    parser.add_argument("--cli-diagnostic-report", action="store_true", help="输出自动脱敏的 19 项体检 Markdown 诊断报告（隐藏邮箱与真实用户名路径）")
    args = parser.parse_args()

    try:
        if args.cli_third_party_cli_status:
            print(json.dumps(third_party_cli_guard.get_third_party_cli_status(HOME, MULTI_DIR), ensure_ascii=False))
            return

        if args.cli_sync_third_party_cli:
            mode = (args.cli_sync_third_party_cli[0] or "").strip().lower()
            if mode not in ("on", "off"):
                print(json.dumps({"ok": False, "error": "首参数必须为 on 或 off"}, ensure_ascii=False))
                return
            keys = [k.strip().lower() for k in args.cli_sync_third_party_cli[1:] if k.strip()] or None
            with state_lock(shared=False):
                res = third_party_cli_guard.sync_third_party_cli(HOME, MULTI_DIR, enable=(mode == "on"), keys=keys)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_diagnostic_report:
            state = _read_state_snapshot()
            doc = run_doctor(state)
            cli_st = third_party_cli_guard.get_third_party_cli_status(HOME, MULTI_DIR)
            md = third_party_cli_guard.build_redacted_diagnostic_markdown(APP_VERSION, doc, cli_st)
            print(json.dumps({"ok": True, "version": APP_VERSION, "markdown": md}, ensure_ascii=False))
            return

        if args.cli_gemini_detect:
            print(json.dumps(detect_gemini_app(), ensure_ascii=False))
            return

        if args.cli_gemini_status:
            state = _read_state_snapshot()
            app_info, g_accounts, g_running = list_gemini_accounts(state)
            native_info = inspect_gemini_native_state()
            slot_details, unlinked_agy = build_gemini_native_account_map(
                state,
                native_info["native_slots"],
                native_info["active_slot"],
                slot_birth_times=native_info.get("slot_birth_times"),
            )
            ws = state.get("workspace", DEFAULT_WORKSPACE)
            check_and_handle_gemini_slot_change(ws, native_info["active_slot"])
            gh_file = Path(ws) / "HANDOFF_GEMINI.md"
            gh_updated = (
                datetime.fromtimestamp(gh_file.stat().st_mtime).strftime("%m-%d %H:%M")
                if gh_file.is_file()
                else ""
            )
            print(json.dumps({
                "app": app_info,
                "running_id": g_running,
                "workspace": ws,
                "accounts": g_accounts,
                "native_slots": native_info["native_slots"],
                "active_slot": native_info["active_slot"],
                "native_slot_details": slot_details,
                "unlinked_agy_accounts": unlinked_agy,
                "recent_tasks": native_info["recent_tasks"],
                "handoff_updated": gh_updated,
            }, ensure_ascii=False))
            return

        if args.cli_gemini_handoff is not None:
            state = _read_state_snapshot()
            ws = state.get("workspace", DEFAULT_WORKSPACE)
            res = generate_gemini_handoff(ws, note=args.cli_gemini_handoff)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_gemini_sync:
            print(json.dumps(sync_gemini_shared_assets(), ensure_ascii=False))
            return

        if args.cli_gemini_bind:
            with state_lock(shared=False):
                state = load_state()
                print(json.dumps(bind_gemini_native_email(args.cli_gemini_bind[0], args.cli_gemini_bind[1], state), ensure_ascii=False))
            return

        if args.cli_gemini_cooldown:
            with state_lock(shared=False):
                state = load_state()
                print(json.dumps(set_gemini_native_cooldown(args.cli_gemini_cooldown[0], float(args.cli_gemini_cooldown[1]), state), ensure_ascii=False))
            return

        if args.cli_gemini_add:
            with state_lock(shared=False):
                state = load_state()
                print(json.dumps(add_gemini_account(args.cli_gemini_add[0], args.cli_gemini_add[1], state), ensure_ascii=False))
            return

        if args.cli_gemini_switch is not None:
            snap = _read_state_snapshot()
            res = switch_gemini_account(
                args.cli_gemini_switch,
                snap,
                workspace=snap.get("workspace", DEFAULT_WORKSPACE),
                auto_paste=bool(snap.get("auto_paste", False)),
            )
            with state_lock(shared=False):
                st = load_state()
                st["last_gemini_switch"] = f"{datetime.now().strftime('%m-%d %H:%M')} · Gemini → {res['target_id']}"
                save_state(st)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_network:
            net = probe_network_quality(save_cache=True)
            net["clash"] = get_clash_status()
            print(json.dumps(net, ensure_ascii=False))
            return

        if args.cli_analytics:
            running_id, _ = detect_running_instance()
            data = collect_usage_analytics(
                days=args.days,
                account_filter=args.account,
                running_id=running_id,
            )
            print(json.dumps(data, ensure_ascii=False))
            return

        if args.cli_search is not None:
            data = search_all_conversations(
                query=args.cli_search,
                account_filter=args.account,
                limit=args.limit,
            )
            print(json.dumps(data, ensure_ascii=False))
            return

        if args.cli_clash_switch:
            grp, node = args.cli_clash_switch
            print(json.dumps(switch_clash_node(node=node, group=grp), ensure_ascii=False))
            return

        if args.cli_clash_auto is not None:
            print(json.dumps(auto_select_clash_node(group=args.cli_clash_auto), ensure_ascii=False))
            return

        if args.cli_autopaste:
            if args.cli_autopaste == "status":
                st = _read_state_snapshot()
                print(json.dumps({"enabled": bool(st.get("auto_paste", False))}, ensure_ascii=False))
            else:
                enabled = args.cli_autopaste == "on"
                with state_lock(shared=False):
                    st = load_state()
                    st["auto_paste"] = enabled
                    save_state(st)
                print(json.dumps({"ok": True, "enabled": enabled}, ensure_ascii=False))
            return

        if args.cli_sync_models:
            print(json.dumps(sync_orchestrator_model_settings(), ensure_ascii=False))
            return

        if args.cli_sync_dock:
            print(json.dumps(sync_dock_antigravity_icon(), ensure_ascii=False))
            return

        if args.cli_statusline:
            st_sl = _read_state_snapshot()
            accs_sl, _, run_sl, _ = list_accounts(st_sl)
            print(format_statusline_output({"running_id": run_sl, "accounts": accs_sl}))
            return

        if args.cli_set_country:
            acc_id, raw_country = args.cli_set_country
            c = raw_country.strip().upper()
            with state_lock(shared=False):
                st = load_state()
                mapping = st.setdefault("account_expected_countries", {})
                if c in ("", "CLEAR", "NONE", "-"):
                    mapping.pop(acc_id, None)
                    c_saved = ""
                else:
                    if len(c) != 2 or not c.isalpha():
                        print(json.dumps({"ok": False, "error": f"无效国家码: {raw_country}（需2位字母如 US/JP，或 clear）"}, ensure_ascii=False))
                        return
                    mapping[acc_id] = c
                    c_saved = c
                save_state(st)
            print(json.dumps({"ok": True, "account_id": acc_id, "expected_country": c_saved}, ensure_ascii=False))
            return

        if args.cli_sync_projects:
            print(json.dumps(sync_all_projects("main"), ensure_ascii=False))
            return

        if args.cli_zh_ui:
            if args.cli_zh_ui == "status":
                st = _read_state_snapshot()
                print(json.dumps({"enabled": bool(st.get("zh_ui_enabled", False))}, ensure_ascii=False))
            elif args.cli_zh_ui == "apply":
                st_cur = _read_state_snapshot()
                accs_cur, _, run_cur, _ = list_accounts(st_cur)
                cur_acc = next((a for a in accs_cur if a["id"] == run_cur), None)
                lbl = f"{cur_acc['id']} · {cur_acc['mismatch_hint'] if cur_acc.get('email_mismatch') else (cur_acc.get('family_group') or '独立') + '组'}" if cur_acc else ""
                res = _cdp_eval_on_pages(_build_zh_i18n_js(True, instance_label=lbl, is_mismatch=bool(cur_acc and cur_acc.get("email_mismatch"))))
                print(json.dumps(res, ensure_ascii=False))
            else:
                enabled = args.cli_zh_ui == "on"
                with state_lock(shared=False):
                    st = load_state()
                    st["zh_ui_enabled"] = enabled
                    save_state(st)
                cdp_res = _cdp_eval_on_pages(_build_zh_i18n_js(enabled))
                print(json.dumps({"ok": True, "enabled": enabled, "cdp": cdp_res}, ensure_ascii=False))
            return

        if args.cli_zh_ui_delayed:
            st_cur = _read_state_snapshot()
            accs_cur, _, run_cur, _ = list_accounts(st_cur)
            cur_acc = next((a for a in accs_cur if a["id"] == run_cur), None)
            lbl = f"{cur_acc['id']} · {cur_acc['mismatch_hint'] if cur_acc.get('email_mismatch') else (cur_acc.get('family_group') or '独立') + '组'}" if cur_acc else ""
            js = _build_zh_i18n_js(True, instance_label=lbl, is_mismatch=bool(cur_acc and cur_acc.get("email_mismatch")))
            for delay_s in (3.0, 2.0, 2.0):
                time.sleep(delay_s)
                if _cdp_eval_on_pages(js).get("ok"):
                    break
            return

        if args.cli_auto_paste_delayed:
            deadline = time.time() + 12.0
            ready = False
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{ZH_UI_CDP_PORT}/json", timeout=0.6) as resp:
                        targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    if isinstance(targets, list) and any(t.get("type") == "page" for t in targets):
                        ready = True
                        break
                except Exception:
                    pass
                if time.time() > (deadline - 7.5):
                    break
                time.sleep(0.4)
            time.sleep(1.2 if ready else 0.6)
            try:
                paste_text = RELAY_PROMPT
                # 若最近 120 秒内刚生成了新版 Smart HANDOFF，优先使用其冷启动恢复词，绝不被旧 RELAY_PROMPT 冲掉
                _now_p = time.time()
                _state_p = _read_state_snapshot()
                _ws_p = Path(str(_state_p.get("workspace") or DEFAULT_WORKSPACE)).expanduser()
                for _cand in (HOME / ".agy-switch" / "handoffs" / "latest_handoff.md", _ws_p / ".agy_handoff.md"):
                    try:
                        if _cand.is_file() and (_now_p - _cand.stat().st_mtime) <= 120.0:
                            paste_text = f"请只读 `{_cand}` 后直接续做当前任务（不要重扫整个代码库，直接围绕交接文件中列出的目标与改动文件推进）。"
                            break
                    except OSError:
                        continue
                subprocess.run(["/usr/bin/pbcopy"], input=paste_text, text=True, check=False, timeout=2)
                # 严格按当前真实运行的精确 PID 置前激活，绝不调用 `tell application "Antigravity" to activate`
                # （避免隔离实例启动间隙被 macOS 误拉起原生 /Applications/Antigravity.app 即 0702！）
                _cur_rid, _cur_pid = detect_running_instance(force=True)
                if _cur_pid > 0:
                    paste_sc = (
                        f'tell application "System Events"\n'
                        f'    set frontmost of first process whose unix id is {_cur_pid} to true\n'
                        f'    delay 0.5\n'
                        f'    keystroke "n" using {{command down}}\n'
                        f'    delay 0.5\n'
                        f'    keystroke "v" using {{command down}}\n'
                        f'end tell'
                    )
                    subprocess.run(["/usr/bin/osascript", "-e", paste_sc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            except Exception:
                pass
            return
        if args.cli_autostart:
            plist = HOME / "Library" / "LaunchAgents" / "io.agyswitch.app.plist"
            if args.cli_autostart == "status":
                print(json.dumps({"enabled": plist.exists()}, ensure_ascii=False))
            elif args.cli_autostart == "on":
                plist.parent.mkdir(parents=True, exist_ok=True)
                plist.write_text(
                    """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>io.agyswitch.app</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/open</string>
    <string>-a</string>
    <string>/Applications/AGY Switch.app</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
""",
                    encoding="utf-8",
                )
                print(json.dumps({"ok": True, "enabled": True}, ensure_ascii=False))
            else:
                if plist.exists():
                    plist.unlink()
                print(json.dumps({"ok": True, "enabled": False}, ensure_ascii=False))
            return

        # 只读命令：毫秒级读取快照后立即释放共享锁，绝不阻塞并发写操作
        if args.cli_doctor:
            state = _read_state_snapshot()
            print(json.dumps(run_doctor(state, read_only=True), ensure_ascii=False))
            return

        if args.cli_powertools_status:
            print(json.dumps(powertools_bridge.inspect_powertools_status(HOME, MULTI_DIR), ensure_ascii=False))
            return

        if args.cli_phase1_audit:
            state = _read_state_snapshot()
            ws = Path(state.get("workspace", DEFAULT_WORKSPACE))
            report = audit_engine.run_phase1_audit(
                HOME,
                MULTI_DIR,
                workspace_dir=ws if ws.is_dir() else None,
                days=args.audit_days,
                include_cli_inventory=True,
            )
            if args.summary:
                print(audit_engine.format_phase1_summary(report))
            else:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            return

        if args.cli_burn_guard:
            res = audit_engine.audit_session_burn(HOME, MULTI_DIR, days=args.audit_days)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_export_cli_manifest:
            state = _read_state_snapshot()
            ws = Path(state.get("workspace", DEFAULT_WORKSPACE))
            res = audit_engine.export_cli_manifests(
                HOME,
                STATE_DIR / "manifests",
                workspace_dir=ws if ws.is_dir() else None,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_phase2_mcp_dryrun:
            acc_id, srv_name = args.cli_phase2_mcp_dryrun
            res = phase2_planner.plan_single_account_mcp_dry_run(HOME, MULTI_DIR, acc_id, srv_name)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_phase2_intel_dryrun:
            mdir = Path(args.manifest_dir).expanduser() if args.manifest_dir else (STATE_DIR / "manifests")
            res = phase2_planner.plan_intel_cli_dry_run(
                mdir,
                args.cli_phase2_intel_dryrun,
                manifest_filename=args.manifest_file,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_phase2_sandbox_rehearsal:
            res = phase2_planner.run_step2_sandbox_rehearsal(real_home_dir=HOME)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_phase2_m5_pilot_apply:
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = phase2_planner.apply_m5_pilot_account3_context7(
                HOME,
                MULTI_DIR,
                expected_entry_sha256=args.expected_entry_sha256,
                expected_before_sha256=args.expected_before_sha256,
                is_instance_active_fn=strict_idle_probe,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_phase2_m5_verified_apply:
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = phase2_planner.apply_m5_verified_account_context7(
                HOME,
                MULTI_DIR,
                args.cli_phase2_m5_verified_apply,
                expected_entry_sha256=args.expected_entry_sha256,
                expected_before_sha256=args.expected_before_sha256,
                is_instance_active_fn=strict_idle_probe,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_approve_cli_manifest:
            mdir = Path(args.manifest_dir).expanduser() if args.manifest_dir else (STATE_DIR / "manifests")
            res = phase2_planner.approve_cli_manifest_bundle(mdir)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_governance_snapshot:
            mdir = Path(args.manifest_dir).expanduser() if args.manifest_dir else (STATE_DIR / "manifests")
            res = phase2_planner.build_governance_snapshot(
                HOME, MULTI_DIR, mdir, days=max(1, int(args.audit_days or 1))
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_mcp_profiles:
            res = mcp_profiles.preview_mcp_profiles(
                HOME, MULTI_DIR, target=args.profile_target or "master"
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_burn_microscope:
            state = _read_state_snapshot()
            running_id = args.account_id.strip() if args.account_id else ""
            # 严格走纯只读身份探针，绝不复用可能写校准状态的 list_accounts()
            if not running_id:
                try:
                    _rid, _rpid = detect_running_account()
                    running_id = _rid or ""
                except Exception:
                    running_id = ""
            if not running_id:
                running_id = str(state.get("last_account") or "").strip()
            if not running_id:
                running_id = burn_microscope.detect_most_recent_instance_id(MULTI_DIR)

            inst_dir = (MULTI_DIR / running_id) if running_id else MULTI_DIR
            inst_mcp_cfg = (MULTI_DIR / running_id / ".gemini" / "config" / "mcp_config.json") if running_id else None
            has_own_mcp = bool(inst_mcp_cfg and inst_mcp_cfg.is_file() and not inst_mcp_cfg.is_symlink())
            read_target = running_id if has_own_mcp else "master"
            mcp_est = mcp_profiles.estimate_active_mcp_schema_tokens(HOME, MULTI_DIR, target=read_target)
            fallback_to_master = False
            if not mcp_est.get("ok") and read_target != "master":
                mcp_est = mcp_profiles.estimate_active_mcp_schema_tokens(HOME, MULTI_DIR, target="master")
                read_target = "master"
                fallback_to_master = True
            # 严格拆开读取来源与授权写入目标：实例回退读 master 时一律只读，严禁省额卡静默覆写主模板
            mcp_est["read_target"] = read_target
            mcp_est["write_allowed"] = bool(has_own_mcp and not fallback_to_master)
            mcp_est["write_target"] = running_id if (has_own_mcp and not fallback_to_master) else ""
            mcp_tokens = int(mcp_est.get("est_tokens_per_turn") or 0) if mcp_est.get("ok") else 0

            cal_wbu = (state.get("calibrated_wbu_budgets") or {}).get(running_id)
            budget_wbu = float(cal_wbu) if cal_wbu else burn_microscope.DEFAULT_5H_WBU_BUDGET

            burn = burn_microscope.analyze_instance_burn(
                inst_dir,
                account_id=running_id,
                mcp_schema_tokens=mcp_tokens,
                window_budget_wbu=budget_wbu,
            )
            ci = burn.get("compact_inputs") or {}
            compact_inflection = phase2_planner.evaluate_compact_inflection(
                context_tokens=int(ci.get("context_tokens") or 0),
                recent_tool_deltas=list(ci.get("recent_tool_deltas") or []),
                active_images=int(ci.get("active_images") or 0),
                had_cache_miss=bool(ci.get("had_cache_miss")),
                cache_ttl_state=str(ci.get("cache_ttl_state") or "warm"),
            )
            burn["compact_inflection"] = compact_inflection
            burn["mcp_mode"] = mcp_est
            print(json.dumps(burn, ensure_ascii=False, indent=2))
            return

        if args.cli_smart_handoff:
            state = _read_state_snapshot()
            ws = Path(args.workspace_dir.strip() or state.get("workspace") or DEFAULT_WORKSPACE).expanduser()
            acc_id = args.account_id.strip() if args.account_id else ""
            # 严格走纯只读身份探针，保证 --dry-run 与只读路径 100% 零写盘
            if not acc_id:
                try:
                    _rid, _rpid = detect_running_account()
                    acc_id = _rid or ""
                except Exception:
                    acc_id = ""
            if not acc_id:
                acc_id = str(state.get("last_account") or "").strip()
            if not acc_id:
                acc_id = burn_microscope.detect_most_recent_instance_id(MULTI_DIR)
            inst_dir = (MULTI_DIR / acc_id) if acc_id else MULTI_DIR
            private_handoff_dir = HOME / ".agy-switch" / "handoffs"
            res = handoff_generator.generate_handoff(
                inst_dir,
                ws,
                from_account=acc_id,
                to_account=args.to_account.strip(),
                write_file=not bool(args.dry_run),
                private_dir=private_handoff_dir,
            )
            if res.get("ok") and res.get("written") and res.get("verified") and res.get("cold_start_prompt"):
                try:
                    subprocess.run(["pbcopy"], input=res["cold_start_prompt"].encode("utf-8"), timeout=2, check=False)
                    res["copied_to_clipboard"] = True
                except Exception:
                    res["copied_to_clipboard"] = False
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_mcp_mode:
            target = args.profile_target or "master"
            before_est = mcp_profiles.estimate_active_mcp_schema_tokens(HOME, MULTI_DIR, target=target)
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = mcp_profiles.apply_mcp_profile(
                HOME,
                MULTI_DIR,
                profile_id=args.cli_mcp_mode,
                target=target,
                dry_run=bool(args.dry_run),
                is_instance_active_fn=strict_idle_probe,
            )
            after_est = mcp_profiles.estimate_active_mcp_schema_tokens(HOME, MULTI_DIR, target=target)
            res["before_est_tokens"] = int(before_est.get("est_tokens_per_turn") or 0)
            res["after_est_tokens"] = int(after_est.get("est_tokens_per_turn") or 0)
            res["delta_est_tokens"] = res["before_est_tokens"] - res["after_est_tokens"]
            res["mcp_mode"] = after_est
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_offload_gemini:
            state = _read_state_snapshot()
            ws = Path(args.workspace_dir.strip() or state.get("workspace") or DEFAULT_WORKSPACE).expanduser()
            raw_txt = args.offload_text or ""
            if args.offload_clipboard and not raw_txt:
                try:
                    pb = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=2, check=False)
                    if pb.returncode == 0:
                        raw_txt = pb.stdout
                except Exception:
                    raw_txt = ""
            res = savings_ledger.offload_to_gemini_app(
                HOME,
                ws,
                file_paths=list(args.offload_file or []),
                raw_text=raw_txt,
                task_hint=args.offload_hint or "",
                dispatch_live=bool(args.offload_live),
                dry_run=bool(args.dry_run),
            )
            if res.get("ok") and res.get("agy_read_hint") and not bool(args.dry_run):
                try:
                    subprocess.run(["pbcopy"], input=res["agy_read_hint"].encode("utf-8"), timeout=2, check=False)
                    res["copied_hint_to_clipboard"] = True
                except Exception:
                    res["copied_hint_to_clipboard"] = False
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_savings_summary:
            state = _read_state_snapshot()
            ws = Path(args.workspace_dir.strip() or state.get("workspace") or DEFAULT_WORKSPACE).expanduser()
            acc_id = args.account_id.strip() if args.account_id else ""
            if not acc_id:
                acc_id = burn_microscope.detect_most_recent_instance_id(MULTI_DIR)
            turns_today = 0
            if acc_id:
                try:
                    b = burn_microscope.analyze_instance_burn(MULTI_DIR / acc_id, account_id=acc_id)
                    turns_today = int(b.get("turns_5h") or 0)
                except Exception:
                    turns_today = 0
            res = savings_ledger.build_savings_summary(
                HOME,
                MULTI_DIR,
                ws,
                mcp_target="master",
                turns_today=turns_today,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_mcp_profile_apply:
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = mcp_profiles.apply_mcp_profile(
                HOME,
                MULTI_DIR,
                profile_id=args.cli_mcp_profile_apply,
                target=args.profile_target or "master",
                dry_run=bool(args.dry_run),
                is_instance_active_fn=strict_idle_probe,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_mcp_profile_restore:
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = mcp_profiles.restore_last_mcp_profile_backup(
                HOME,
                MULTI_DIR,
                target=args.profile_target or "master",
                is_instance_active_fn=strict_idle_probe,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_mcp_toggle:
            strict_idle_probe = phase2_planner.make_strict_instance_idle_probe(MULTI_DIR)
            res = mcp_profiles.toggle_mcp_servers(
                HOME,
                MULTI_DIR,
                enable=args.enable,
                disable=args.disable,
                target=args.profile_target or "master",
                is_instance_active_fn=strict_idle_probe,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_clean_ghost_caches:
            res = mcp_profiles.clean_mcp_ghost_caches(HOME, MULTI_DIR)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return

        if args.cli_powertools_install:
            res = powertools_bridge.install_powertools(HOME, MULTI_DIR, sync_assets_fn=unify_shared_assets)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_powertools_optimize:
            running_id, _ = detect_running_instance()
            res = powertools_bridge.optimize_powertools(
                HOME,
                MULTI_DIR,
                clean_cache=bool(args.clean_cache),
                running_account_id=running_id or "",
            )
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_fleet_snapshot:
            state = _read_state_snapshot()
            accounts, _, running_id, _ = list_accounts(state)
            native_info = inspect_gemini_native_state()
            snap = fleet_telemetry.build_fleet_snapshot(
                state=state,
                accounts=accounts,
                running_id=running_id,
                gemini_native_info=native_info,
            )
            print(json.dumps(snap, ensure_ascii=False))
            return

        if args.cli_list_ego_profiles:
            state = _read_state_snapshot()
            print(json.dumps({
                "ok": True,
                "profiles": browser_guard.list_ego_profiles(state=state),
                "watch_locks": browser_guard.get_active_watch_locks(state),
            }, ensure_ascii=False))
            return

        if args.cli_browser_matrix:
            state = _read_state_snapshot()
            print(json.dumps(browser_guard.get_browser_matrix(state), ensure_ascii=False))
            return

        if args.cli_traffic_summary:
            print(json.dumps(clash_ledger.query_traffic_summary(hours=max(1, int(args.cli_traffic_hours or 24))), ensure_ascii=False))
            return

        if args.cli_add_offload_domain is not None:
            print(json.dumps(clash_ledger.add_domain_to_biubiu_offload(args.cli_add_offload_domain), ensure_ascii=False))
            return

        if args.cli_open_browser:
            b_key, pdir = args.cli_open_browser
            print(json.dumps(browser_guard.open_browser_app(b_key, pdir), ensure_ascii=False))
            return

        if args.cli_bind_tabbit is not None:
            with state_lock(shared=False):
                state = load_state()
                res = browser_guard.bind_tabbit_account(state, args.cli_bind_tabbit)
                save_state(state)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_open_ego_profile:
            state = _read_state_snapshot()
            res = browser_guard.open_ego_profile(state, args.cli_open_ego_profile)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_bind_ego_profile:
            acc_id, profile_dir = args.cli_bind_ego_profile
            if acc_id != "main":
                acc_id = validate_isolated_acc_id(acc_id)
            with state_lock(shared=False):
                state = load_state()
                res = browser_guard.bind_ego_profile(state, acc_id, profile_dir)
                save_state(state)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_create_ego_profile:
            acc_id = args.cli_create_ego_profile.strip()
            if acc_id != "main":
                acc_id = validate_isolated_acc_id(acc_id)
            with state_lock(shared=False):
                state = load_state()
                res = browser_guard.create_and_bind_clean_ego_profile(state, acc_id)
                save_state(state)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_egress_health:
            print(json.dumps(collect_egress_health(), ensure_ascii=False))
            return

        if args.cli_mark_exhausted:
            target_id = args.cli_mark_exhausted.strip()
            with state_lock():
                state = load_state()
                accounts, _, _, _ = list_accounts(state)
                matched = next((a for a in accounts if a["id"] == target_id), None)
                if not matched:
                    print(json.dumps({"ok": False, "error": f"未找到账号 {target_id}"}, ensure_ascii=False))
                    return
                res = apply_exhausted_calibration(
                    state,
                    acc_id=target_id,
                    weighted_5h=float(matched.get("weighted_turns_5h") or matched.get("turns_5h") or 0),
                    turns_5h=int(matched.get("turns_5h") or 0),
                    turns_7d=int(matched.get("turns_7d") or 0),
                    reset_5h_min=int(matched.get("reset_5h_min") or 0),
                    wbu_5h=float(matched.get("wbu_5h") or 0.0),
                )
                save_state(state)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_set_assignment:
            acc_id, label = args.cli_set_assignment[0].strip(), args.cli_set_assignment[1].strip()
            with state_lock():
                state = load_state()
                assigns = state.setdefault("account_assignments", {})
                if label:
                    assigns[acc_id] = label
                else:
                    assigns.pop(acc_id, None)
                save_state(state)
            print(json.dumps({"ok": True, "acc_id": acc_id, "assigned_to": label, "excluded_from_relay": bool(label)}, ensure_ascii=False))
            return

        if args.cli_egress_heal:
            script_path = Path(__file__).resolve().parent / "scripts" / "egress_guard.py"
            if not script_path.is_file():
                script_path = Path.home() / "Desktop" / "workspace" / "agy-switch" / "scripts" / "egress_guard.py"
            if not script_path.is_file():
                print(json.dumps({"ok": False, "error": f"未找到 egress_guard.py: {script_path}"}, ensure_ascii=False))
                return
            r = subprocess.run(
                [sys.executable, str(script_path), "--heal"],
                capture_output=True, text=True, timeout=25,
            )
            health = collect_egress_health()
            print(json.dumps({
                "ok": r.returncode == 0 and health.get("ok", False),
                "returncode": r.returncode,
                "output": (r.stdout or r.stderr or "").strip()[-1500:],
                "health": health,
            }, ensure_ascii=False))
            return

        if args.cli_set_watch_lock:
            acc_id, hours_str = args.cli_set_watch_lock
            if acc_id != "main":
                acc_id = validate_isolated_acc_id(acc_id)
            with state_lock(shared=False):
                state = load_state()
                res = browser_guard.set_watch_lock(state, acc_id, float(hours_str), reason=args.reason)
                save_state(state)
            print(json.dumps(res, ensure_ascii=False))
            return

        if args.cli_check_upstream:
            print(json.dumps(check_upstream_releases(), ensure_ascii=False))
            return

        if args.cli_archive_old is not None:
            print(json.dumps(archive_old_sessions_to_3tb(days=args.cli_archive_old), ensure_ascii=False))
            return

        if args.cli_cache_audit:
            print(json.dumps(audit_cache_volumes(), ensure_ascii=False))
            return

        if args.cli_cache_clean:
            print(json.dumps(clean_safe_caches(), ensure_ascii=False))
            return

        if args.cli_sync_assets:
            with state_lock(shared=False):
                print(json.dumps(unify_shared_assets(), ensure_ascii=False))
            return

        if args.cli_status:
            _trace_stage("enter", force=True)
            state = _read_state_snapshot()
            _trace_stage("state_snapshot")
            ws = state.get("workspace", DEFAULT_WORKSPACE)
            before_cd = set((state.get("cooldowns") or {}).keys())
            accounts, sessions, running_id, recommended_ids = list_accounts(state)
            _trace_stage("list_accounts")
            cleared_cd = before_cd - set((state.get("cooldowns") or {}).keys())
            if cleared_cd:
                with state_lock(shared=False):
                    st_disk = load_state()
                    cd_disk = st_disk.get("cooldowns") or {}
                    for cid in cleared_cd:
                        cd_disk.pop(cid, None)
                    st_disk["cooldowns"] = cd_disk
                    save_state(st_disk)
            hf_path = Path(ws) / "HANDOFF_AUTO.md"
            hf_preview = ""
            hf_updated = ""
            if hf_path.exists():
                try:
                    hf_preview = hf_path.read_text(encoding="utf-8", errors="replace")[:4000]
                    hf_updated = datetime.fromtimestamp(hf_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass
            hist_items = []
            hist_dir = Path(ws) / ".handoff_history"
            if hist_dir.exists():
                for p in sorted(hist_dir.glob("HANDOFF_*.md"), key=lambda x: x.stat().st_mtime, reverse=True)[:10]:
                    st = p.stat()
                    hist_items.append({
                        "name": p.name,
                        "kb": round(st.st_size / 1024, 1),
                        "time": datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M"),
                    })
            ws_list = list(dict.fromkeys([ws] + [w for w in (state.get("workspaces") or []) if w]))
            tb3_dir = detect_3tb_brain_dir()
            cached_net = read_cached_network_status(max_age_sec=300.0)

            # 接力决策计划（纯本地只读，零网络；异常时降级为 null，绝不阻断状态输出）
            _trace_stage("before_relay")
            relay_plan = None
            try:
                from relay_strategy import StrategyConfig as _RelayCfg
                from relay_strategy import explain as _relay_explain
                from relay_strategy import rank_candidates as _relay_rank
                from relay_strategy import should_switch as _relay_should

                _pref = (state.get("workspace_groups") or {}).get(ws, "")
                _cfg = _RelayCfg(
                    strategy=getattr(args, "relay_strategy", "balanced") or "balanced",
                    pool=getattr(args, "relay_pool", "gemini") or "gemini",
                ).normalized()
                _ranked = _relay_rank(accounts, running_id, _cfg, preferred_group=_pref, include_blocked=True)
                _decision = _relay_should(
                    accounts, running_id, _cfg,
                    preferred_group=_pref,
                    emergency=bool(getattr(args, "relay_emergency", False)),
                )
                relay_plan = {
                    "strategy": _cfg.strategy,
                    "pool": _cfg.pool,
                    "emergency": bool(getattr(args, "relay_emergency", False)),
                    "should_switch": _decision.should_switch,
                    "blocked_reason": _decision.blocked_reason,
                    "reason": _decision.reason,
                    "running_label": next((a.get("label", "") for a in accounts if a.get("id") == running_id), ""),
                    "delta_remain_pct": _decision.delta_remain,
                    "reason_lines": _relay_explain(_decision, _ranked).splitlines()[:12],
                }
            except Exception:
                relay_plan = None

            print(json.dumps({
                "version": APP_VERSION,
                "relay_plan": relay_plan,
                "relay_prompt": RELAY_PROMPT,
                "workspace": ws,
                "workspaces": ws_list,
                "running_id": running_id,
                "recommended_ids": recommended_ids,
                "accounts": accounts,
                "sessions": sessions[:8],
                "warn_5h_limit": int(state.get("warn_5h_limit", WARN_5H_LIMIT)),
                "warn_7d_limit": int(state.get("warn_7d_limit", WARN_7D_LIMIT)),
                "handoff_preview": hf_preview,
                "handoff_updated": hf_updated,
                "handoff_history": hist_items,
                "last_switch": state.get("last_switch", ""),
                "switch_history": (state.get("switch_history") or [])[:10],
                "auto_paste": bool(state.get("auto_paste", False)),
                "zh_ui_enabled": bool(state.get("zh_ui_enabled", False)),
                "group_nodes": state.get("group_nodes") or {},
                "account_nodes": state.get("account_nodes") or {},
                "workspace_git": inspect_workspace_git(ws),
                "workspace_groups": state.get("workspace_groups") or {},
                "sync_agy_cli": bool(state.get("sync_agy_cli", True)),
                "risk_posture": audit_antigravity_risk_posture(state),
                "family_pools": compute_family_group_pools(accounts),
                "tb3_online": bool(tb3_dir),
                "tb3_mount": str(tb3_dir or ""),
                "network": cached_net,
                "clash": get_clash_status(),
                "long_session_guard": check_long_session_guard(running_id, ws, sessions),
            }, ensure_ascii=False))
            return

        if args.cli_relay_plan:
            from relay_strategy import StrategyConfig, explain, rank_candidates, should_switch

            state = _read_state_snapshot()
            ws = state.get("workspace", DEFAULT_WORKSPACE)
            accounts, _sessions, running_id, _rec = list_accounts(state)
            cfg = StrategyConfig(
                strategy=args.relay_strategy,
                pool=args.relay_pool,
            ).normalized()
            pref = (state.get("workspace_groups") or {}).get(ws, "")

            last_switch_ts = None
            raw_last = str(state.get("last_switch") or "").strip()
            if raw_last:
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                    try:
                        last_switch_ts = datetime.strptime(raw_last, fmt).timestamp()
                        break
                    except ValueError:
                        continue

            ranked = rank_candidates(accounts, running_id, cfg, preferred_group=pref, include_blocked=True)
            decision = should_switch(
                accounts, running_id, cfg,
                last_switch_ts=last_switch_ts,
                preferred_group=pref,
                emergency=bool(args.relay_emergency),
            )
            active = next((a for a in accounts if a.get("id") == running_id), None)
            print(json.dumps({
                "ok": True,
                "strategy": cfg.strategy,
                "pool": cfg.pool,
                "emergency": bool(args.relay_emergency),
                "running_id": running_id,
                "running_label": (active or {}).get("label", ""),
                "preferred_group": pref,
                "last_switch": raw_last,
                "should_switch": decision.should_switch,
                "blocked_reason": decision.blocked_reason,
                "reason": decision.reason,
                "delta_remain_pct": decision.delta_remain,
                "target": decision.target.as_dict() if decision.target else None,
                "candidates": [c.as_dict() for c in ranked if c.eligible][:8],
                "excluded_count": sum(1 for c in ranked if not c.eligible),
                "excluded": [
                    {"label": c.label, "reason": c.blocked_reason}
                    for c in ranked if not c.eligible
                ][:12],
                "human": explain(decision, ranked),
            }, ensure_ascii=False, indent=2))
            return

        if args.cli_restore_handoff:
            state = _read_state_snapshot()
            ws = Path(state.get("workspace", DEFAULT_WORKSPACE))
            fname = os.path.basename(args.cli_restore_handoff)
            src = ws / ".handoff_history" / fname
            if not fname or not src.is_file():
                print(json.dumps({"error": "历史交接单不存在"}, ensure_ascii=False))
                return
            (ws / "HANDOFF_AUTO.md").write_bytes(src.read_bytes())
            try:
                paste_text = RELAY_PROMPT
                # 若最近 120 秒内刚生成了新版 Smart HANDOFF，优先使用其冷启动恢复词，绝不被旧 RELAY_PROMPT 冲掉
                _now_p = time.time()
                _state_p = _read_state_snapshot()
                _ws_p = Path(str(_state_p.get("workspace") or DEFAULT_WORKSPACE)).expanduser()
                for _cand in (HOME / ".agy-switch" / "handoffs" / "latest_handoff.md", _ws_p / ".agy_handoff.md"):
                    try:
                        if _cand.is_file() and (_now_p - _cand.stat().st_mtime) <= 120.0:
                            paste_text = f"请只读 `{_cand}` 后直接续做当前任务（不要重扫整个代码库，直接围绕交接文件中列出的目标与改动文件推进）。"
                            break
                    except OSError:
                        continue
                subprocess.run(["/usr/bin/pbcopy"], input=paste_text, text=True, check=False, timeout=2)
            except Exception:
                pass
            print(json.dumps({"ok": True, "restored": src.name}, ensure_ascii=False))
            return

        if args.cli_handoff_save:
            state = _read_state_snapshot()
            tr, note = args.cli_handoff_save
            res = generate_handoff(state.get("workspace", DEFAULT_WORKSPACE), tr, extra_note=note)
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return

        if args.cli_handoff:
            state = _read_state_snapshot()
            res = generate_handoff(state.get("workspace", DEFAULT_WORKSPACE))
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return

        # 切号命令：先在锁外扫描并执行退旧号/拉新号，仅在切换真正成功后的毫秒级临界区内写入 state.json！
        if args.cli_switch is not None:
            target_id = args.cli_switch.strip()
            snap = _read_state_snapshot()
            accounts, sessions, running_id, _ = list_accounts(snap)
            if not target_id:
                ranked = pick_best_candidates(accounts, running_id)
                if not ranked:
                    print(json.dumps({"error": "没有可用的已登录账号（请检查冷却或风控状态）"}, ensure_ascii=False))
                    return
                target = ranked[0]
            else:
                if target_id != "main":
                    target_id = validate_isolated_acc_id(target_id)
                matched = [a for a in accounts if a["id"] == target_id]
                if not matched:
                    print(json.dumps({"error": f"未找到账号 {target_id}"}, ensure_ascii=False))
                    return
                target = matched[0]
                if not target["app_exists"]:
                    print(json.dumps({"error": f"桌面启动器不存在: {target['app_path']}"}, ensure_ascii=False))
                    return

            is_login = not bool(target.get("logged_in", False))
            is_same_account_restart = bool(running_id and running_id == target["id"] and not is_login)

            # 切号前活跃 Agent 对话防误杀拦截（支持 --force 强制中断）
            if not args.force and not is_login and running_id and running_id != target["id"]:
                turn_state = detect_active_agent_turn(running_id)
                if turn_state.get("active"):
                    print(json.dumps({
                        "error": f"检测到当前账号 {running_id} 正在执行对话（{turn_state['age_sec']}s 前仍在输出），已拦截切号防止中断任务；如确认中断请点「强制切号」",
                        "code": "ACTIVE_TURN_BLOCKED",
                        "target_id": target["id"],
                        "running_id": running_id,
                    }, ensure_ascii=False))
                    return
                rapid_guard = check_rapid_switch_guard(snap, target["id"], min_interval_sec=600)
                if rapid_guard.get("blocked"):
                    print(json.dumps({
                        "error": rapid_guard["reason"],
                        "code": rapid_guard["code"],
                        "target_id": target["id"],
                        "running_id": running_id,
                    }, ensure_ascii=False))
                    return

            # 先切目标家庭组专属 Clash 节点（仅当节点存在于当前订阅时切换），再做健康探测与自愈
            if not is_login:
                tgt_grp_upper = (target.get("family_group") or "").strip().upper()
                bound_node = str((snap.get("account_nodes") or {}).get(target["id"]) or "").strip()
                if not bound_node:
                    bound_node = str((snap.get("group_nodes") or {}).get(tgt_grp_upper) or "").strip()
                if bound_node:
                    try:
                        sock = detect_clash_socket()
                        if sock:
                            c_code, c_data = _clash_request(sock, "GET", "/proxies", timeout=1.2)
                            if c_code == 200 and bound_node in (c_data.get("proxies") or {}):
                                switch_clash_node(node=bound_node, group="")
                    except Exception:
                        pass

            # 本机禁用 / 外部设备专享账号硬拦截：即使传 --force 也不允许随便启动，必须先解除禁用
            assigned_owner = str((snap.get("account_assignments") or {}).get(target["id"]) or "").strip()
            if assigned_owner and not is_login:
                print(json.dumps({
                    "error": f"账号 {target['label']} ({target['id']}) 已设为「{assigned_owner}」禁用本机启动！为防跨机/Bot 并发撞车风控已硬拦截。如需在本机使用，请先在「账号与安全」右键解除禁用。",
                    "code": "ASSIGNED_EXTERNAL_BLOCKED",
                    "target_id": target["id"],
                    "assigned_to": assigned_owner,
                    "allow_force": False,
                }, ensure_ascii=False))
                return

            # 启动前出口预检与节点健康门禁：严禁自动换节点（防跨 IP 跳变），支持 --force 强制旁路
            if not args.force and not is_login:
                egress_guard = check_egress_preflight_guard()
                if egress_guard.get("blocked"):
                    print(json.dumps({
                        "error": egress_guard["reason"],
                        "code": egress_guard["code"],
                        "target_id": target["id"],
                        "leaks": egress_guard.get("leaks") or [],
                        "nodes": egress_guard.get("nodes") or [],
                    }, ensure_ascii=False))
                    return
                net_status = probe_network_quality(save_cache=True)
                if not net_status.get("clean_for_antigravity", False):
                    err_tip = net_status.get("error_message") or f"当前代理节点处于不可用地区({net_status.get('country') or '未知'})或鉴权失败"
                    print(json.dumps({
                        "error": f"节点网络异常，已拦截启动（不自动换节点以防跨 IP 跳变）：{err_tip}。请在 Clash Verge 手动确认有效出口后重试！",
                        "code": "NETWORK_BLOCKED",
                        "target_id": target["id"],
                        "network": net_status,
                    }, ensure_ascii=False))
                    return
                vps_cap = check_vps_shared_ip_cap(snap, str(net_status.get("exit_ip") or ""), target["id"])
                if vps_cap["blocked"]:
                    used_txt = "、".join(vps_cap["used_accounts"])
                    print(json.dumps({
                        "error": f"独享 VPS ({vps_cap['exit_ip']}) 近 24h 已使用 {len(vps_cap['used_accounts'])} 个账号（{used_txt}），为防全池串 IP 风控已拦截启用第 {len(vps_cap['used_accounts']) + 1} 个新号 {target['id']}；建议仅轮换已用号或点「仍要强制启动」",
                        "code": "VPS_SHARED_IP_CAP_BLOCKED",
                        "target_id": target["id"],
                        "used_accounts": vps_cap["used_accounts"],
                    }, ensure_ascii=False))
                    return
                country_guard = check_account_country_guard(snap, str(net_status.get("country") or ""), target["id"])
                if country_guard["blocked"]:
                    print(json.dumps({
                        "error": f"账号 {target['id']} 绑定预期出口国家为 {country_guard['expected_country']}，当前节点实际出口为 {country_guard['actual_country']}，已拦截启动，请切换对应国家节点后重试",
                        "code": "COUNTRY_MISMATCH_BLOCKED",
                        "target_id": target["id"],
                        "expected_country": country_guard["expected_country"],
                        "actual_country": country_guard["actual_country"],
                    }, ensure_ascii=False))
                    return

            ws = snap.get("workspace", DEFAULT_WORKSPACE)
            latest_tr = next(
                (s["path"] for s in sessions if s.get("account_id") == running_id),
                sessions[0]["path"] if sessions else "",
            )
            if not is_login and not is_same_account_restart:
                try:
                    generate_handoff(ws, transcript_path=latest_tr)
                except Exception:
                    pass

            # 先执行安全退出与拉起（若旧实例拒绝退出则抛异常直接返回 error，不污染冷却与历史状态！）
            perform_switch(
                target["app_path"],
                target["label"],
                running_id or "main",
                target["id"],
                auto_paste=bool(snap.get("auto_paste", False)) and not is_same_account_restart,
                is_login=is_login,
                workspace=ws,
                zh_ui=bool(snap.get("zh_ui_enabled", False)),
            )

            if snap.get("sync_agy_cli", True) and not is_login:
                try:
                    sync_agy_cli_scope(target["id"])
                except Exception:
                    pass

            gemini_synced = False
            if args.sync_gemini and not is_login:
                try:
                    g_launcher = GEMINI_APP_DIR / f"Gemini-{target['id']}.app"
                    if target["id"] == "main" or g_launcher.exists():
                        switch_gemini_account(target["id"], snap, workspace=ws)
                        gemini_synced = True
                except Exception:
                    pass

            src_acc = next((a for a in accounts if a["id"] == running_id), None)
            src_grp = src_acc["family_group"] if src_acc else ""
            tgt_grp = target["family_group"]
            cross_group = bool(not src_grp or not tgt_grp or src_grp != tgt_grp)
            now_fmt = datetime.now().strftime("%m-%d %H:%M")
            reason_str = target.get("recommend_reason") or "手动指定"

            with state_lock(shared=False):
                state = load_state()
                if running_id and running_id != target["id"] and _should_auto_cooldown(src_acc, state):
                    state.setdefault("cooldowns", {})[running_id] = time.time() + 5 * 3600
                if is_same_account_restart:
                    # 同号平滑重启不算跨号切换：不污染 switch_history，避免误触发 10 分钟高频切号守卫
                    state["last_switch"] = f"{now_fmt} · 重启 {target['id']}"
                else:
                    state["last_switch"] = f"{now_fmt} · {running_id or '无'} → {target['id']}"
                    hist = list(state.get("switch_history") or [])
                    hist.insert(0, {
                        "ts": int(time.time()),
                        "time": now_fmt,
                        "from_id": running_id or "无",
                        "to_id": target["id"],
                        "from_group": src_grp,
                        "to_group": tgt_grp,
                        "cross_group": cross_group,
                        "reason": reason_str,
                    })
                    state["switch_history"] = hist[:60]
                cached_ip = str((load_network_cache() or {}).get("exit_ip") or "").strip()
                cached_cc = str((load_network_cache() or {}).get("country") or "").strip()
                if cached_ip:
                    state.setdefault("account_exit_ips", {})[target["id"]] = {
                        "ip": cached_ip,
                        "country": cached_cc,
                        "updated_ts": int(time.time()),
                    }
                save_state(state)

            print(json.dumps({
                "ok": True,
                "switched_to": target["label"],
                "target_id": target["id"],
                "restarted": is_same_account_restart,
                "reason": "同号平滑重启" if is_same_account_restart else reason_str,
                "cross_group": cross_group,
                "workspace": ws,
                "gemini_synced": gemini_synced,
            }, ensure_ascii=False))
            return

        # 其余纯状态修改命令：极短排他锁临界区
        with state_lock(shared=False):
            state = load_state()

            if args.cli_add:
                print(json.dumps(add_account(args.cli_add[0], args.cli_add[1], state), ensure_ascii=False))
                return

            if args.cli_delete:
                print(json.dumps(delete_account(args.cli_delete, state), ensure_ascii=False))
                return

            if args.cli_calibrate:
                acc_id, p5, p7 = args.cli_calibrate
                if acc_id != "main":
                    acc_id = validate_isolated_acc_id(acc_id)
                accounts, _, _, _ = list_accounts(state)
                matched = [a for a in accounts if a["id"] == acc_id]
                base_5h = matched[0]["turns_5h"] if matched else 0
                base_7d = matched[0]["turns_7d"] if matched else 0
                base_w5 = float(matched[0].get("weighted_turns_5h", base_5h)) if matched else 0.0
                base_w7 = float(matched[0].get("weighted_turns_7d", base_7d)) if matched else 0.0
                reset_5h_min = int(matched[0].get("reset_5h_min", 0)) if matched else 0
                now_cal = time.time()
                window_reset_ts = now_cal + min(5 * 3600, reset_5h_min * 60) if reset_5h_min > 0 else now_cal + 5 * 3600
                state.setdefault("calibrations", {})[acc_id] = {
                    "pct_5h": max(0, min(100, int(float(p5)))),
                    "pct_7d": max(0, min(100, int(float(p7)))),
                    "base_5h": base_5h,
                    "base_7d": base_7d,
                    "base_w5": base_w5,
                    "base_w7": base_w7,
                    "window_reset_ts": window_reset_ts,
                    "ts": now_cal,
                    "updated_at": datetime.now().strftime("%m-%d %H:%M"),
                }
                save_state(state)
                print(json.dumps({"ok": True}, ensure_ascii=False))
                return

            if args.cli_group_node:
                grp_key = (args.cli_group_node[0] or "").strip().upper()
                node_val = (args.cli_group_node[1] or "").strip()
                if not grp_key:
                    raise ValueError("家庭组名称不能为空")
                gn = dict(state.get("group_nodes") or {})
                if node_val:
                    gn[grp_key] = node_val
                else:
                    gn.pop(grp_key, None)
                state["group_nodes"] = gn
                save_state(state)
                print(json.dumps({"ok": True, "group_nodes": gn}, ensure_ascii=False))
                return

            if args.cli_set_account_node:
                acc_key = (args.cli_set_account_node[0] or "").strip()
                node_val = (args.cli_set_account_node[1] or "").strip()
                if not acc_key:
                    raise ValueError("账号 ID 不能为空")
                an = dict(state.get("account_nodes") or {})
                if node_val:
                    an[acc_key] = node_val
                else:
                    an.pop(acc_key, None)
                state["account_nodes"] = an
                save_state(state)
                print(json.dumps({"ok": True, "account_nodes": an}, ensure_ascii=False))
                return

            if args.cli_workspace_group:
                ws_key = args.cli_workspace_group[0].strip()
                grp = args.cli_workspace_group[1].strip().upper()
                wg = dict(state.get("workspace_groups") or {})
                if grp:
                    wg[ws_key] = grp
                else:
                    wg.pop(ws_key, None)
                state["workspace_groups"] = wg
                save_state(state)
                print(json.dumps({"ok": True, "workspace_groups": wg}, ensure_ascii=False))
                return

            if args.cli_sync_agy_cli:
                enabled = args.cli_sync_agy_cli == "on"
                state["sync_agy_cli"] = enabled
                save_state(state)
                print(json.dumps({"ok": True, "sync_agy_cli": enabled}, ensure_ascii=False))
                return

            if args.cli_note:
                acc_id, note = args.cli_note
                if acc_id != "main":
                    acc_id = validate_isolated_acc_id(acc_id)
                if note.strip():
                    state.setdefault("notes", {})[acc_id] = note.strip()
                else:
                    state.setdefault("notes", {}).pop(acc_id, None)
                save_state(state)
                print(json.dumps({"ok": True}, ensure_ascii=False))
                return

            if args.cli_set_tier:
                acc_id, tier = args.cli_set_tier
                if acc_id != "main":
                    acc_id = validate_isolated_acc_id(acc_id)
                tier_norm = (tier or "").strip().lower()
                if tier_norm in ("", "auto", "unknown"):
                    state.setdefault("model_tiers", {}).pop(acc_id, None)
                elif tier_norm in _MODEL_TIER_META:
                    state.setdefault("model_tiers", {})[acc_id] = tier_norm
                else:
                    raise ValueError(f"不支持的模型版本标签: {tier}")
                save_state(state)
                print(json.dumps({"ok": True, "account_id": acc_id, "tier": tier_norm or "auto"}, ensure_ascii=False))
                return

            if args.cli_workspaces:
                act, path_val = args.cli_workspaces
                path_val = path_val.strip()
                ws_list = list(state.get("workspaces") or [DEFAULT_WORKSPACE])
                if act in ("add", "use"):
                    if not os.path.isdir(path_val):
                        raise ValueError(f"工作区目录不存在: {path_val}")
                    if path_val not in ws_list:
                        ws_list.append(path_val)
                    state["workspaces"] = ws_list
                    state["workspace"] = path_val
                    save_state(state)
                elif act == "remove":
                    ws_list = [w for w in ws_list if w != path_val] or [DEFAULT_WORKSPACE]
                    state["workspaces"] = ws_list
                    if state.get("workspace") == path_val:
                        state["workspace"] = ws_list[0]
                    save_state(state)
                print(json.dumps({"ok": True, "workspace": state["workspace"], "workspaces": state.get("workspaces", ws_list)}, ensure_ascii=False))
                return

            if args.cli_config:
                ws, l5, l7 = args.cli_config
                if ws and os.path.isdir(ws):
                    state["workspace"] = ws
                state["warn_5h_limit"] = max(10, int(float(l5)))
                state["warn_7d_limit"] = max(50, int(float(l7)))
                save_state(state)
                print(json.dumps({"ok": True}, ensure_ascii=False))
                return

            if args.cli_clear_cooldowns:
                state["cooldowns"] = {}
                save_state(state)
                print(json.dumps({"ok": True}, ensure_ascii=False))
                return

            if args.cli_cooldown:
                acc_id, hours_str = args.cli_cooldown
                if acc_id != "main":
                    acc_id = validate_isolated_acc_id(acc_id)
                hours = float(hours_str)
                if hours <= 0:
                    state.setdefault("cooldowns", {}).pop(acc_id, None)
                else:
                    state.setdefault("cooldowns", {})[acc_id] = time.time() + hours * 3600
                save_state(state)
                print(json.dumps({"ok": True}, ensure_ascii=False))
                return

    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
