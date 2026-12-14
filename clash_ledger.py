#!/usr/bin/env python3
"""
AGY Switch 纯本地只读 Mihomo 流量账本与双通道防漏哨兵 (Python 3.9 标准库零依赖)

硬红线约束:
  1. 100% 纯本地 Unix Socket / SQLite WAL 读写，绝不触碰任何云端接口。
  2. 绝不调用 PUT /proxies 自动切 AI 节点，出口由容灾组自治：
     ChatGPT/Codex 走 美区→VPS；Gemini/Antigravity 走 美区→香港→VPS（美区住宅为主锚点，
     香港仅容灾兜底，防账号关联地区漂移——详见 audit_clash_dual_channel_health 注释）。
  3. 绝不打印或记录 sG3asWH5EQOT.js 正文与节点密码。
"""

import argparse
import fcntl
import glob
import http.client
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

HOME = Path.home()
DEFAULT_DB_PATH = HOME / ".agy-switch" / "traffic.db"
DEFAULT_PID_PATH = HOME / ".agy-switch" / "clash_ledger.pid"
DEFAULT_BACKUP_DIR = HOME / ".agy-switch" / "backups"
DEFAULT_BIUBIU_SCRIPT_PATH = (
    HOME
    / "Library"
    / "Application Support"
    / "io.github.clash-verge-rev.clash-verge-rev"
    / "profiles"
    / "sG3asWH5EQOT.js"
)

AI_GROUP_NAME = "🚀 BiuBiu"
HK_AUTO_GROUP_NAME = "♻️ 美港自动"
US_AUTO_GROUP_NAME = "♻️ 美区自动"
CNIX_NODE_RE = re.compile(r"^CNIX-", re.IGNORECASE)
DL_GROUP_NAME = "📦 大流量下载(VPS+CNIX)"
VPS_NODE_NAME = "VPS-美国-LA-Hysteria2"
_HK_NODE_RE = re.compile(r"香港|\bHK\b", re.IGNORECASE)

AI_EXPECTED_HOST_SUFFIXES: Tuple[str, ...] = (
    "google.com",
    "googleapis.com",
    "antigravity.google",
    "openai.com",
    "chatgpt.com",
    "oaiusercontent.com",
    "oaistatic.com",
    "claude.ai",
    "claude.com",
    "anthropic.com",
    "recaptcha.net",
    "challenges.cloudflare.com",
)

PROTECTED_AUTH_DOMAINS: Tuple[str, ...] = (
    "accounts.google.com",
    "oauth2.googleapis.com",
    "generativelanguage.googleapis.com",
    "daily-cloudcode-pa.googleapis.com",
    "antigravity.google",
    "gemini.google.com",
    "aistudio.google.com",
    "notebooklm.google.com",
    "google.com",
    "googleapis.com",
    "recaptcha.net",
    "chatgpt.com",
    "ab.chatgpt.com",
    "openai.com",
    "api.openai.com",
    "auth.openai.com",
    "auth0.openai.com",
    "oaiusercontent.com",
    "oaistatic.com",
    "claude.ai",
    "claude.com",
    "anthropic.com",
    "challenges.cloudflare.com",
)

LEAK_ALERT_THRESHOLD_BYTES = 50 * 1024 * 1024  # 50 MB
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_US_NODE_RE = re.compile(r"美国|\bUS\b|United States", re.IGNORECASE)


class _UnixHTTPConnection(http.client.HTTPConnection):
    """通过 Python 标准库 http.client 直连 macOS AF_UNIX 套接字（零 curl fork）。"""

    def __init__(self, sock_path: str, timeout: float = 2.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._sock_path = sock_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._sock_path)
        self.sock = sock


def detect_mihomo_socket() -> str:
    """按优先级自动发现本机 Clash Verge Rev (Mihomo) Unix Socket。"""
    env_sock = os.environ.get("AGY_CLASH_SOCKET", "").strip()
    if env_sock and os.path.exists(env_sock):
        return env_sock

    uid = os.getuid()
    candidates: List[str] = [
        f"/var/run/clash-verge-service/users/{uid}/verge-mihomo.sock",
    ]
    candidates.extend(sorted(glob.glob("/var/run/clash-verge-service/users/*/verge-mihomo.sock")))
    candidates.append("/tmp/verge/verge-mihomo.sock")

    # 兼容非 Service 模式（读取 Clash Verge Rev config.yaml 中的 external-controller-unix）
    verge_cfg = (
        HOME
        / "Library"
        / "Application Support"
        / "io.github.clash-verge-rev.clash-verge-rev"
        / "clash-verge.yaml"
    )
    if verge_cfg.is_file():
        try:
            for line in verge_cfg.read_text(encoding="utf-8", errors="replace").splitlines()[:80]:
                stripped = line.strip()
                if stripped.startswith("external-controller-unix:"):
                    val = stripped.split(":", 1)[1].strip().strip("'\"")
                    if val:
                        candidates.append(val)
                    break
        except Exception:
            pass

    seen = set()
    for p in candidates:
        if p in seen:
            continue
        seen.add(p)
        if os.path.exists(p):
            return p
    return ""


def mihomo_get_json(sock_path: str, path: str, timeout: float = 2.0) -> Tuple[int, Dict[str, Any]]:
    """纯只读 GET 请求本地 Mihomo Unix Socket。"""
    if not sock_path:
        raise FileNotFoundError("未检测到本地 Clash Verge Rev Unix Socket")
    conn = _UnixHTTPConnection(sock_path, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": "localhost"})
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        return resp.status, data if isinstance(data, dict) else {}
    finally:
        conn.close()


def classify_connection(chains: Sequence[str], host: str, process: str) -> Tuple[str, str, str]:
    """
    将 Mihomo 单条连接归类为:
      (outbound_bucket, leaf_node, route_type)
    outbound_bucket: 'ai_biubiu' | 'dl_vps' | 'direct' | 'other'
    route_type:      'ai_expected' | 'download_offload' | 'direct' | 'leak_suspect' | 'other'
    """
    chain_list = [str(c).strip() for c in (chains or []) if str(c).strip()]
    leaf = chain_list[0] if chain_list else "DIRECT"
    host_l = (host or "").strip().lower()
    _ = process

    if any(c.upper() == "DIRECT" for c in chain_list):
        return "direct", "DIRECT", "direct"
    if any(c.upper() == "REJECT" for c in chain_list):
        return "other", "REJECT", "other"
    if any(DL_GROUP_NAME in c or VPS_NODE_NAME in c or "大流量下载" in c for c in chain_list):
        return "dl_vps", leaf, "download_offload"
    if any(AI_GROUP_NAME in c or "BiuBiu" in c for c in chain_list):
        is_ai_host = any(host_l == s or host_l.endswith("." + s) for s in AI_EXPECTED_HOST_SUFFIXES)
        return "ai_biubiu", leaf, ("ai_expected" if is_ai_host else "leak_suspect")
    return "other", leaf, "other"


class TrafficLedger:
    """精简双表 SQLite WAL 流量账本：首轮播种 delta=0 + counter reset + 自动裁剪。"""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._seen: Dict[str, Tuple[int, int]] = {}
        self._alerted_sessions: set = set()
        self._seeded: bool = False
        self._last_prune_ts: float = 0.0
        self._init_db()

    def _connect(self, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            uri = f"file:{self.db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=3.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        conn.execute("PRAGMA busy_timeout=2000")
        return conn

    def _init_db(self) -> None:
        with self._connect(readonly=False) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS traffic_rollups (
                    granularity TEXT    NOT NULL,
                    bucket_ts   INTEGER NOT NULL,
                    process     TEXT    NOT NULL,
                    host        TEXT    NOT NULL,
                    outbound    TEXT    NOT NULL,
                    proxy_chain TEXT    NOT NULL,
                    route_type  TEXT    NOT NULL,
                    upload_b    INTEGER NOT NULL DEFAULT 0,
                    download_b  INTEGER NOT NULL DEFAULT 0,
                    hits        INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (granularity, bucket_ts, process, host, outbound, proxy_chain)
                );
                CREATE INDEX IF NOT EXISTS idx_rollups_gran_bucket
                    ON traffic_rollups (granularity, bucket_ts);

                CREATE TABLE IF NOT EXISTS traffic_alerts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts          INTEGER NOT NULL,
                    process     TEXT    NOT NULL,
                    host        TEXT    NOT NULL,
                    outbound    TEXT    NOT NULL,
                    bytes_total INTEGER NOT NULL,
                    reason      TEXT    NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_alerts_ts
                    ON traffic_alerts (ts);
                """
            )

    def reset_baseline(self) -> None:
        """Unix Socket 断连重连后清空内存基线并重新播种，防止误算增量。"""
        self._seen.clear()
        self._alerted_sessions.clear()
        self._seeded = False

    def ingest_snapshot(
        self,
        connections: Sequence[Dict[str, Any]],
        now_ts: Optional[float] = None,
    ) -> Dict[str, int]:
        """
        摄入一次 Mihomo GET /connections 快照:
          - 首轮扫描仅记录既有连接的 (upload, download) 基线（delta = 0）
          - 后续轮次以 session_key = id|start 追踪精确增量，回退时自动重置基线
          - 非 AI 域名经 BiuBiu 单连接累计超过 50MB 时写 1 条 traffic_alerts（同连接不重复刷屏）
        """
        now = int(now_ts if now_ts is not None else time.time())
        hour_bucket = (now // 3600) * 3600
        day_bucket = (now // 86400) * 86400

        active_keys = set()
        rows_to_upsert: List[Tuple[str, int, str, str, str, str, str, int, int, int]] = []
        alerts_to_insert: List[Tuple[int, str, str, str, int, str]] = []

        for c in connections or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "").strip()
            start = str(c.get("start") or "").strip()
            if not cid:
                continue
            skey = f"{cid}|{start}"
            active_keys.add(skey)

            cur_up = max(0, int(c.get("upload") or 0))
            cur_dn = max(0, int(c.get("download") or 0))

            if not self._seeded:
                self._seen[skey] = (cur_up, cur_dn)
                continue

            prev = self._seen.get(skey)
            if prev is None:
                d_up, d_dn = cur_up, cur_dn
            else:
                d_up = cur_up - prev[0] if cur_up >= prev[0] else cur_up
                d_dn = cur_dn - prev[1] if cur_dn >= prev[1] else cur_dn
            self._seen[skey] = (cur_up, cur_dn)

            if d_up == 0 and d_dn == 0:
                continue

            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            host = str(meta.get("host") or meta.get("destinationIP") or "unknown").strip().lower() or "unknown"
            proc = str(meta.get("process") or "unknown").strip() or "unknown"
            chains = c.get("chains") if isinstance(c.get("chains"), list) else []
            outbound, leaf, rtype = classify_connection(chains, host, proc)

            rows_to_upsert.append(("hour", hour_bucket, proc, host, outbound, leaf, rtype, d_up, d_dn, 1))
            rows_to_upsert.append(("day", day_bucket, proc, host, outbound, leaf, rtype, d_up, d_dn, 1))

            total_cur = cur_up + cur_dn
            if (
                rtype == "leak_suspect"
                and total_cur >= LEAK_ALERT_THRESHOLD_BYTES
                and skey not in self._alerted_sessions
            ):
                self._alerted_sessions.add(skey)
                mb_val = round(total_cur / (1024.0 * 1024.0), 1)
                alerts_to_insert.append(
                    (
                        now,
                        proc,
                        host,
                        outbound,
                        total_cur,
                        f"非 AI 域名 {host}（进程 {proc}）经 BiuBiu 传输 {mb_val} MB",
                    )
                )

        self._seeded = True
        for stale in list(self._seen.keys()):
            if stale not in active_keys:
                self._seen.pop(stale, None)
                self._alerted_sessions.discard(stale)

        if rows_to_upsert or alerts_to_insert:
            with self._connect(readonly=False) as conn:
                if rows_to_upsert:
                    conn.executemany(
                        """
                        INSERT INTO traffic_rollups
                            (granularity, bucket_ts, process, host, outbound, proxy_chain, route_type, upload_b, download_b, hits)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(granularity, bucket_ts, process, host, outbound, proxy_chain)
                        DO UPDATE SET
                            upload_b = upload_b + excluded.upload_b,
                            download_b = download_b + excluded.download_b,
                            hits = hits + excluded.hits
                        """,
                        rows_to_upsert,
                    )
                if alerts_to_insert:
                    conn.executemany(
                        """
                        INSERT INTO traffic_alerts (ts, process, host, outbound, bytes_total, reason)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        alerts_to_insert,
                    )

        if now - self._last_prune_ts >= 3600:
            self.prune(now_ts=now)
            self._last_prune_ts = float(now)

        return {"ingested_rows": len(rows_to_upsert) // 2, "alerts": len(alerts_to_insert)}

    def prune(self, now_ts: Optional[float] = None) -> Dict[str, int]:
        """自动裁剪过期小时/天级账本与告警，并控制数据库文件体积。"""
        now = int(now_ts if now_ts is not None else time.time())
        hour_cutoff = now - 14 * 86400
        day_cutoff = now - 180 * 86400
        alert_cutoff = now - 30 * 86400

        with self._connect(readonly=False) as conn:
            c1 = conn.execute(
                "DELETE FROM traffic_rollups WHERE granularity = 'hour' AND bucket_ts < ?",
                (hour_cutoff,),
            ).rowcount
            c2 = conn.execute(
                "DELETE FROM traffic_rollups WHERE granularity = 'day' AND bucket_ts < ?",
                (day_cutoff,),
            ).rowcount
            c3 = conn.execute(
                "DELETE FROM traffic_alerts WHERE ts < ?",
                (alert_cutoff,),
            ).rowcount
            c4 = conn.execute(
                "DELETE FROM traffic_alerts WHERE id NOT IN (SELECT id FROM traffic_alerts ORDER BY id DESC LIMIT 500)"
            ).rowcount

        if self.db_path.is_file() and self.db_path.stat().st_size > 20 * 1024 * 1024:
            with self._connect(readonly=False) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("PRAGMA incremental_vacuum(200)")

        return {
            "deleted_hours": max(0, c1),
            "deleted_days": max(0, c2),
            "deleted_alerts": max(0, c3) + max(0, c4),
        }


def _is_collector_running(pid_path: Path = DEFAULT_PID_PATH) -> bool:
    if not pid_path.is_file():
        return False
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _probe_vps_status(
    sock_path: Optional[str] = None,
    fetcher: Optional[Callable[[str, str], Tuple[int, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """只读探测 📦 大流量下载(VPS+CNIX) 当前生效节点与 VPS-美国-LA-Hysteria2 存活状态。"""
    resolved_sock = sock_path if sock_path is not None else detect_mihomo_socket()
    get_fn = fetcher if fetcher is not None else mihomo_get_json
    default_status = {
        "available": False,
        "active_node": "",
        "using_vps": False,
        "alive": False,
        "group_name": DL_GROUP_NAME,
    }
    if not resolved_sock and fetcher is None:
        return default_status
    try:
        status_code, data = get_fn(resolved_sock, "/proxies")
        if status_code != 200 or not isinstance(data, dict):
            return default_status
        proxies = data.get("proxies") if isinstance(data.get("proxies"), dict) else {}
        dl_grp = proxies.get(DL_GROUP_NAME) if isinstance(proxies.get(DL_GROUP_NAME), dict) else None
        vps_node = proxies.get(VPS_NODE_NAME) if isinstance(proxies.get(VPS_NODE_NAME), dict) else None
        active_node = str(dl_grp.get("now") or "") if dl_grp else ""
        vps_alive = bool(vps_node.get("alive")) if vps_node else False
        return {
            "available": dl_grp is not None,
            "active_node": active_node,
            "using_vps": active_node == VPS_NODE_NAME,
            "alive": vps_alive,
            "group_name": DL_GROUP_NAME,
        }
    except Exception:
        return default_status


def query_traffic_summary(
    db_path: Path = DEFAULT_DB_PATH,
    hours: int = 24,
    sock_path: Optional[str] = None,
    now_ts: Optional[float] = None,
    fetcher: Optional[Callable[[str, str], Tuple[int, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """
    只读汇总近 hours 小时三通道流量占比、BiuBiu 消耗 Top 10、VPS 存活与漏网告警。
    """
    now = int(now_ts if now_ts is not None else time.time())
    hours_clamped = max(1, min(int(hours or 24), 24 * 180))
    use_day = hours_clamped > 24 * 14
    gran = "day" if use_day else "hour"
    cutoff = now - hours_clamped * 3600

    db = Path(db_path)
    channel_totals: Dict[str, List[int]] = {
        "ai_biubiu": [0, 0],
        "dl_vps": [0, 0],
        "direct": [0, 0],
        "other": [0, 0],
    }
    biubiu_top10: List[Dict[str, Any]] = []
    recent_alerts: List[Dict[str, Any]] = []

    if db.is_file():
        uri = f"file:{db}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.execute("PRAGMA busy_timeout=2000")
        try:
            for outbound, up_b, dn_b in conn.execute(
                """
                SELECT outbound, SUM(upload_b), SUM(download_b)
                FROM traffic_rollups
                WHERE granularity = ? AND bucket_ts >= ?
                GROUP BY outbound
                """,
                (gran, cutoff),
            ):
                key = outbound if outbound in channel_totals else "other"
                channel_totals[key][0] += int(up_b or 0)
                channel_totals[key][1] += int(dn_b or 0)

            for proc, host, rtype, up_b, dn_b, hits in conn.execute(
                """
                SELECT process, host, route_type, SUM(upload_b), SUM(download_b), SUM(hits)
                FROM traffic_rollups
                WHERE granularity = ? AND bucket_ts >= ? AND outbound = 'ai_biubiu'
                GROUP BY process, host, route_type
                ORDER BY (SUM(upload_b) + SUM(download_b)) DESC
                LIMIT 10
                """,
                (gran, cutoff),
            ):
                up_mb = round(int(up_b or 0) / (1024.0 * 1024.0), 2)
                dn_mb = round(int(dn_b or 0) / (1024.0 * 1024.0), 2)
                biubiu_top10.append(
                    {
                        "process": str(proc),
                        "host": str(host),
                        "upload_mb": up_mb,
                        "download_mb": dn_mb,
                        "total_mb": round(up_mb + dn_mb, 2),
                        "route_type": str(rtype),
                        "hits": int(hits or 0),
                    }
                )

            for aid, ts_val, proc, host, outbound, total_b, reason in conn.execute(
                """
                SELECT id, ts, process, host, outbound, bytes_total, reason
                FROM traffic_alerts
                WHERE ts >= ?
                ORDER BY ts DESC
                LIMIT 20
                """,
                (cutoff,),
            ):
                recent_alerts.append(
                    {
                        "id": int(aid),
                        "ts": int(ts_val),
                        "process": str(proc),
                        "host": str(host),
                        "outbound": str(outbound),
                        "bytes_total": int(total_b or 0),
                        "mb_total": round(int(total_b or 0) / (1024.0 * 1024.0), 2),
                        "reason": str(reason),
                    }
                )
        finally:
            conn.close()

    total_bytes = sum(v[0] + v[1] for v in channel_totals.values())
    labels = {
        "ai_biubiu": AI_GROUP_NAME,
        "dl_vps": "📦 VPS+CNIX",
        "direct": "DIRECT",
        "other": "其余通道",
    }
    channels: List[Dict[str, Any]] = []
    for key in ("ai_biubiu", "dl_vps", "direct", "other"):
        up_b, dn_b = channel_totals[key]
        tot_b = up_b + dn_b
        if key == "other" and tot_b == 0:
            continue
        channels.append(
            {
                "key": key,
                "label": labels[key],
                "upload_b": up_b,
                "download_b": dn_b,
                "total_b": tot_b,
                "total_mb": round(tot_b / (1024.0 * 1024.0), 2),
                "share_pct": round((tot_b / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0,
            }
        )

    return {
        "ok": True,
        "hours": hours_clamped,
        "db_exists": db.is_file(),
        "collector_running": _is_collector_running(),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024.0 * 1024.0), 2),
        "channels": channels,
        "biubiu_top10": biubiu_top10,
        "vps_status": _probe_vps_status(sock_path=sock_path, fetcher=fetcher),
        "recent_alerts": recent_alerts,
    }


def audit_clash_dual_channel_health(
    sock_path: Optional[str] = None,
    db_path: Path = DEFAULT_DB_PATH,
    fetcher: Optional[Callable[[str, str], Tuple[int, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """
    健康体检第 18 项：Clash Rule 模式与双通道防漏哨兵。
    核验: mode == rule、顶部 QUIC UDP 443 REJECT、VPS+CNIX 存活、
          🚀 BiuBiu→♻️ 美区自动（ChatGPT/Codex：美区住宅→CNIX美国，VPS 已剔除——
          OpenAI 边缘对其机房 IP 稳定重置 TLS）、
          ♻️ 美港自动（Gemini/Antigravity：美区→香港→CNIX→VPS 四级容灾）。

    2026-12-12 防漂移规则（源自 Google 官方口径 + 社区风控实测）：
      - 美国住宅始终是主锚点（Google 按近一年常用登录地自动调整账号关联地区）；
      - 香港节点只允许作为「美港自动」组的容灾兜底梯队，禁止长期固定；
      - CNIX 出口是共享机房 IP，只许做梯队（美区+香港全灭时顶上）不许做主力；
      - 两组自动组必须 fallback + timeout 2s（梯队优先级：住宅优先于机房）；禁用 url-test（按延迟选点会让 VPS 抢走出口，agent 长连接在机房 IP 上被终止）；
      - 美港自动落到香港/CNIX → warn（预期降级）；
      - 美港自动落到 VPS、美区自动落到 VPS → error（住宅梯队全灭或链路配错）。
    """
    resolved_sock = sock_path if sock_path is not None else detect_mihomo_socket()
    get_fn = fetcher if fetcher is not None else mihomo_get_json

    if not resolved_sock and fetcher is None:
        return {
            "name": "Clash Rule 模式与双通道防漏哨兵",
            "status": "warn",
            "detail": "未检测到本地 Clash Verge Rev 控制通道 (verge-mihomo.sock)",
        }

    try:
        st_cfg, cfg = get_fn(resolved_sock, "/configs")
        st_rules, rules_obj = get_fn(resolved_sock, "/rules")
        st_prox, prox_obj = get_fn(resolved_sock, "/proxies")
    except Exception as e:
        return {
            "name": "Clash Rule 模式与双通道防漏哨兵",
            "status": "warn",
            "detail": f"无法连接 Clash 控制通道: {e}",
        }

    mode = str(cfg.get("mode") or "").strip().lower() if st_cfg == 200 else "unknown"
    rules = rules_obj.get("rules") if (st_rules == 200 and isinstance(rules_obj.get("rules"), list)) else []
    proxies = prox_obj.get("proxies") if (st_prox == 200 and isinstance(prox_obj.get("proxies"), dict)) else {}

    has_quic_reject = False
    for r in rules[:120]:
        if not isinstance(r, dict):
            continue
        payload = str(r.get("payload") or "").upper()
        proxy_target = str(r.get("proxy") or "").upper()
        if "UDP" in payload and "443" in payload and proxy_target == "REJECT":
            has_quic_reject = True
            break

    ai_grp = proxies.get(AI_GROUP_NAME) if isinstance(proxies.get(AI_GROUP_NAME), dict) else None
    hk_grp = proxies.get(HK_AUTO_GROUP_NAME) if isinstance(proxies.get(HK_AUTO_GROUP_NAME), dict) else None
    us_grp = proxies.get(US_AUTO_GROUP_NAME) if isinstance(proxies.get(US_AUTO_GROUP_NAME), dict) else None
    dl_grp = proxies.get(DL_GROUP_NAME) if isinstance(proxies.get(DL_GROUP_NAME), dict) else None
    isp_grp = proxies.get("🚀 代理出口") if isinstance(proxies.get("🚀 代理出口"), dict) else None
    gh_dl_grp = proxies.get("📦 GitHub/大流量自动优选") if isinstance(proxies.get("📦 GitHub/大流量自动优选"), dict) else None

    # 2026-12-14 适配「VPS + 静态原生 ISP」精简双通道架构（存在 🚀 代理出口 且无旧 🚀 BiuBiu 组）
    if isp_grp and not ai_grp:
        isp_now = str(isp_grp.get("now") or "")
        gh_now = str(gh_dl_grp.get("now") or "") if gh_dl_grp else ""
        errors: List[str] = []
        warns: List[str] = []
        if mode != "rule":
            errors.append(f"当前处于 {mode or 'unknown'} 模式（高危换 IP 风险，必须锁定 Rule 模式）")
        if not isp_now:
            errors.append("🚀 代理出口 未选中有效节点")
        elif not _US_NODE_RE.search(isp_now) and "ISP" not in isp_now.upper():
            warns.append(f"🚀 代理出口 当前节点「{isp_now}」非美区/ISP 标识")
        if not has_quic_reject:
            warns.append("规则顶部缺少 UDP 443 (QUIC) REJECT 防漏规则")
        if not gh_dl_grp or not gh_now:
            warns.append("未检测到 📦 GitHub/大流量自动优选 分流组")
        if errors:
            return {"name": "Clash Rule 模式与双通道防漏哨兵", "status": "error", "detail": "；".join(errors + warns)}
        if warns:
            return {"name": "Clash Rule 模式与双通道防漏哨兵", "status": "warn", "detail": "；".join(warns)}
        return {
            "name": "Clash Rule 模式与双通道防漏哨兵",
            "status": "ok",
            "detail": f"Rule 模式正常 · QUIC 已阻断 · 原生出口={isp_now} · 大流量分流={gh_now}",
        }

    ai_now = str(ai_grp.get("now") or "") if ai_grp else ""
    hk_now = str(hk_grp.get("now") or "") if hk_grp else ""
    us_now = str(us_grp.get("now") or "") if us_grp else ""
    dl_now = str(dl_grp.get("now") or "") if dl_grp else ""

    errors: List[str] = []
    warns: List[str] = []

    if mode != "rule":
        errors.append(f"当前处于 {mode or 'unknown'} 模式（高危换 IP 风险，必须锁定 Rule 模式）")
    if not ai_grp or not ai_now:
        errors.append(f"未检测到 {AI_GROUP_NAME} 代理组")
    elif ai_now != US_AUTO_GROUP_NAME and not _US_NODE_RE.search(ai_now) and not CNIX_NODE_RE.search(ai_now):
        if VPS_NODE_NAME not in ai_now:
            warns.append(f"{AI_GROUP_NAME} 当前节点「{ai_now}」非美区/CNIX/兜底 VPS 标识")

    # ♻️ 美区自动（ChatGPT/Codex 两级容灾：美区住宅→CNIX美国，VPS 已剔除）核查
    # 2026-12-12：实测 OpenAI 边缘对 VPS 机房 IP 稳定重置 TLS，ChatGPT 链禁配 VPS。
    if not us_grp or not us_now:
        warns.append(f"未检测到 {US_AUTO_GROUP_NAME} 组（ChatGPT 容灾链缺失，建议升级清洗脚本）")
    elif CNIX_NODE_RE.search(us_now):
        warns.append(
            f"{US_AUTO_GROUP_NAME} 暂走「{us_now}」CNIX 机房 IP（biubiu 美区异常；"
            "属预期降级，biubiu 恢复后自动切回住宅锚点）"
        )
    elif VPS_NODE_NAME in us_now:
        errors.append(f"{US_AUTO_GROUP_NAME} 落到 VPS（ChatGPT 链禁配 VPS，OpenAI 会重置其机房 IP，请核查清洗脚本）")
    elif not _US_NODE_RE.search(us_now):
        warns.append(f"{US_AUTO_GROUP_NAME} 当前节点「{us_now}」无法识别归属")

    # 美港自动（Gemini/Antigravity 四级容灾）核查
    # 注意：VPS 节点名含「美国」字样，必须先于美区正则判断
    if not hk_grp or not hk_now:
        warns.append(f"未检测到 {HK_AUTO_GROUP_NAME} 组（Google AI 四级容灾缺失，建议升级清洗脚本）")
    elif VPS_NODE_NAME in hk_now:
        errors.append(
            f"{HK_AUTO_GROUP_NAME} 已落到「{hk_now}」（美区+香港+CNIX 梯队全灭，"
            "Google AI 暴露 VPS 机房 IP，须立即排查节点或催 biubiu 换端口）"
        )
    elif CNIX_NODE_RE.search(hk_now):
        warns.append(
            f"{HK_AUTO_GROUP_NAME} 暂走「{hk_now}」CNIX 机房 IP（biubiu 美区+香港住宅全灭；"
            "属预期降级，共享出口 IP 勿长期固定）"
        )
    elif _US_NODE_RE.search(hk_now):
        pass  # 美区住宅在线，最优状态
    elif _HK_NODE_RE.search(hk_now):
        warns.append(
            f"{HK_AUTO_GROUP_NAME} 暂走「{hk_now}」香港容灾（美区 2096 疑似被干扰；"
            "短期容灾合法，切勿长期固定香港以防账号关联地区漂移）"
        )
    else:
        warns.append(f"{HK_AUTO_GROUP_NAME} 当前节点「{hk_now}」无法识别归属")

    if not has_quic_reject:
        warns.append("规则顶部缺少 UDP 443 (QUIC) REJECT 防漏规则")
    if not dl_grp:
        warns.append(f"未检测到 {DL_GROUP_NAME} 大流量分流组")
    elif dl_now != VPS_NODE_NAME:
        warns.append(f"{DL_GROUP_NAME} 已回退至「{dl_now or '未知'}」（非 {VPS_NODE_NAME}）")

    # 检查近 24h 是否有非 AI 漏网告警
    alert_count = 0
    if Path(db_path).is_file():
        try:
            summary = query_traffic_summary(db_path=db_path, hours=24, sock_path=resolved_sock, fetcher=get_fn)
            alert_count = len(summary.get("recent_alerts") or [])
            if alert_count > 0:
                warns.append(f"近 24h 检测到 {alert_count} 条非 AI 域名走 BiuBiu 超 50MB 告警")
        except Exception:
            pass

    if errors:
        return {
            "name": "Clash Rule 模式与双通道防漏哨兵",
            "status": "error",
            "detail": "；".join(errors + warns),
        }
    if warns:
        return {
            "name": "Clash Rule 模式与双通道防漏哨兵",
            "status": "warn",
            "detail": "；".join(warns),
        }
    return {
        "name": "Clash Rule 模式与双通道防漏哨兵",
        "status": "ok",
        "detail": f"Rule 模式正常 · QUIC 已阻断 · ChatGPT={ai_now} · GoogleAI={hk_now} · 大流量={dl_now} · 近 24h 零漏网",
    }


def add_domain_to_biubiu_offload(
    domain: str,
    script_path: Path = DEFAULT_BIUBIU_SCRIPT_PATH,
    backup_dir: Path = DEFAULT_BACKUP_DIR,
    run_node_check: bool = True,
) -> Dict[str, Any]:
    """
    安全将非 AI 漏网域名追加至 sG3asWH5EQOT.js 的 downloadDomains 数组:
      1) 拒绝 Google / OpenAI / Claude 鉴权与传图核心域名防误伤
      2) 原子备份原脚本至 ~/.agy-switch/backups/（保留最近 10 份）
      3) 若本机存在 node，则执行 node --check 语法校验后再原子替换
      4) 绝不输出脚本内容或任何密码字段
    """
    cleaned = (domain or "").strip().lower().lstrip(".")
    if not cleaned or not _DOMAIN_RE.match(cleaned):
        raise ValueError(f"无效的域名格式: {domain}")

    for prot in PROTECTED_AUTH_DOMAINS:
        if cleaned == prot or cleaned.endswith("." + prot):
            raise ValueError(f"拒绝将核心 AI/鉴权域名 '{cleaned}' 移出 BiuBiu 通道（防触发风控或传图失败）")

    target = Path(script_path)
    if not target.is_file():
        raise FileNotFoundError(f"未找到 Clash 分流脚本: {target}")

    content = target.read_text(encoding="utf-8")
    pattern = re.compile(r"(const\s+downloadDomains\s*=\s*\[)(.*?)(\n\s*\];)", re.DOTALL)
    match = pattern.search(content)
    if not match:
        raise ValueError("脚本中未找到 const downloadDomains = [...] 定义块")

    block_body = match.group(2)
    existing_domains = {
        m.group(1).strip().lower()
        for m in re.finditer(r"""["']([A-Za-z0-9.-]+)["']""", block_body)
    }
    if cleaned in existing_domains:
        return {
            "ok": True,
            "added": False,
            "already_exists": True,
            "domain": cleaned,
            "backup_path": "",
            "reload_hint": "该域名已在 downloadDomains 中，无需重复添加",
        }

    # 1. 原子备份原脚本（保留最近 10 份）
    bdir = Path(backup_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    backup_file = bdir / f"{target.stem}.{stamp}.js"
    backup_file.write_bytes(target.read_bytes())
    old_backups = sorted(bdir.glob(f"{target.stem}.*.js"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in old_backups[10:]:
        try:
            stale.unlink()
        except Exception:
            pass

    # 2. 追加到 downloadDomains 尾部（确保前一项带逗号）
    stripped_body = block_body.rstrip()
    needs_comma = bool(stripped_body) and not stripped_body.endswith(",") and not stripped_body.endswith("[")
    comma_str = "," if needs_comma else ""
    new_body = f'{stripped_body}{comma_str}\n    "{cleaned}"'
    new_content = content[: match.start(2)] + new_body + content[match.end(2) :]

    # 3. 临时文件 + node --check 语法校验 + 原子替换
    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_text(new_content, encoding="utf-8")
        if run_node_check:
            node_bin = shutil.which("node")
            if node_bin:
                proc = subprocess.run(
                    [node_bin, "--check", str(tmp_path)],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if proc.returncode != 0:
                    raise ValueError("JS 语法预检未通过，已中止写入并保留原脚本")
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass

    return {
        "ok": True,
        "added": True,
        "already_exists": False,
        "domain": cleaned,
        "backup_path": str(backup_file),
        "reload_hint": "已写入 sG3asWH5EQOT.js，请在 Clash Verge Rev 中点击「刷新/重载当前配置」使其生效",
    }


def run_daemon(
    db_path: Path = DEFAULT_DB_PATH,
    pid_path: Path = DEFAULT_PID_PATH,
    interval: float = 5.0,
) -> int:
    """轻量单实例后台采集守护进程（flock 防双开 + nice 10 + 断连退避）。"""
    pid_file = Path(pid_path)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = open(pid_file, "a+", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_fh.close()
        return 0

    lock_fh.seek(0)
    lock_fh.truncate()
    lock_fh.write(str(os.getpid()))
    lock_fh.flush()

    try:
        os.nice(10)
    except Exception:
        pass

    running = True

    def _stop(_signum: int, _frame: Any) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    ledger = TrafficLedger(db_path=db_path)
    poll_sec = max(1.0, float(interval))
    backoff_steps = (1.0, 2.0, 5.0, 15.0)
    err_idx = 0

    try:
        while running:
            sock = detect_mihomo_socket()
            if not sock:
                ledger.reset_baseline()
                time.sleep(backoff_steps[min(err_idx, len(backoff_steps) - 1)])
                err_idx += 1
                continue
            try:
                status_code, data = mihomo_get_json(sock, "/connections", timeout=2.0)
                if status_code == 200 and isinstance(data.get("connections"), list):
                    ledger.ingest_snapshot(data["connections"])
                    err_idx = 0
                    time.sleep(poll_sec)
                else:
                    ledger.reset_baseline()
                    time.sleep(backoff_steps[min(err_idx, len(backoff_steps) - 1)])
                    err_idx += 1
            except Exception:
                ledger.reset_baseline()
                time.sleep(backoff_steps[min(err_idx, len(backoff_steps) - 1)])
                err_idx += 1
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fh.close()
        try:
            pid_file.unlink()
        except Exception:
            pass
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="AGY Switch Mihomo 纯本地只读流量账本")
    parser.add_argument("--daemon", action="store_true", help="启动单实例轻量后台采集守护")
    parser.add_argument("--interval", type=float, default=5.0, help="守护轮询间隔秒数（默认 5）")
    parser.add_argument("--summary", action="store_true", help="输出近 N 小时流量账本 JSON")
    parser.add_argument("--hours", type=int, default=24, help="配合 --summary 指定统计小时数（默认 24）")
    parser.add_argument("--audit", action="store_true", help="运行第 18 项 Clash 双通道防漏体检")
    parser.add_argument("--add-offload", metavar="DOMAIN", help="将非 AI 漏网域名安全追加至 VPS 大流量分流脚本")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="自定义 traffic.db 路径")
    args = parser.parse_args()

    db_path = Path(args.db)
    try:
        if args.daemon:
            sys.exit(run_daemon(db_path=db_path, interval=args.interval))
        if args.summary:
            print(json.dumps(query_traffic_summary(db_path=db_path, hours=args.hours), ensure_ascii=False))
            return
        if args.audit:
            print(json.dumps(audit_clash_dual_channel_health(db_path=db_path), ensure_ascii=False))
            return
        if args.add_offload:
            res = add_domain_to_biubiu_offload(args.add_offload)
            print(json.dumps(res, ensure_ascii=False))
            return
        parser.print_help()
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
