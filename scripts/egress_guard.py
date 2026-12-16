#!/usr/bin/env python3
"""
egress_guard.py — AI 出口一致性守卫（AGY Switch 侧）

存在理由
--------
2026-12-12 实测发现的真实故障：同一时刻，一个 Antigravity 会话的请求分散在三个地区——

    accounts.google.com               → 🇭🇰 HK 香港01
    www.googleapis.com                → 🇭🇰 HK 香港01
    aicode.googleapis.com             → CNIX 美国机房
    signaler-pa.googleapis.com        → VPS 美国 LA
    daily-cloudcode-pa.googleapis.com → CNIX 与 香港03 同时存在

根因是 ♻️ 美港自动 为 fallback 组，成员横跨「美国10 + 香港8 + CNIX8 + VPS1」，
fallback 对每条新连接独立挑第一个健康节点，于是同一账号的出口漂移。

官方依据
--------
· Antigravity Additional ToS §6：使用第三方软件、工具或服务访问服务即构成违约，
  可作为暂停或终止 Antigravity / Gemini CLI 账号的理由。
· Google 账号帮助《调查帐号中的可疑活动》：发现异常登录或可疑登录方式时，
  Google 会「停用这种登录方式」并通知，30 天内未确认即从账号中删除。
  → 跨地区 IP 漂移正属「可疑的登录方式」。

本脚本做三件事
--------------
1. audit()  —— 读 mihomo /rules 与 /connections，判定 AI 域名是否「单一出口」，输出问题清单
2. heal()   —— 自动修复：把 AI 规则注入运行时配置文本 → payload 热重载 → 重新固定住宅节点
3. watch_official() —— 抓官方文档算正文摘要，变化即告警（政策/条款改动比任何猜测都重要）

用法
----
    ./bin/agys --cli-egress-audit        # 只检查（等价 audit）
    python3 scripts/egress_guard.py --audit
    python3 scripts/egress_guard.py --heal
    python3 scripts/egress_guard.py --watch-official

设计约束
--------
· 只读 mihomo 本地 unix socket，不联网（watch_official 除外）
· 不调用 Google 任何后端接口，不读 OAuth Token —— 与 relay_strategy 的「零轮询」原则一致
· heal 只改「运行时配置文本 + 热重载」，不动订阅源，不改 profiles.yaml 的 current
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

STATE_DIR = Path.home() / ".agy-switch"
OFFICIAL_SNAPSHOT = STATE_DIR / "official_snapshot.json"
EGRESS_STATE = STATE_DIR / "egress_state.json"
CLASH_DIR = Path.home() / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev"

# ── 配置 ──────────────────────────────────────────────────────────────

# ── 两套账号体系，分开出口 ─────────────────────────────────────────────
#
# 为什么不是全都走同一个节点：
#   Google 的《调查帐号中的可疑活动》把「同一账号的登录域与会话域来自不同地区」
#   判定为可疑活动，因此 antigravity / gemini / accounts 这一组必须同源。
#   但 OpenAI 是另一套账号体系，跟 Google 账号没有任何关联，
#   把 ChatGPT 也挤在住宅节点上只会互相抢配额 —— 实测住宅节点撑不住
#   chatgpt.com + api.openai.com + auth.openai.com + ab.chatgpt.com 四路并发，
#   结果 api/auth/ab 全 000，ChatGPT 桌面端连不上云端，dot 的设备桥(62211)因此起不来。

# Google 系：登录域 + 会话域 + 心跳域，一个都不能漏，必须走住宅固定节点
GOOGLE_SUFFIXES = [
    "antigravity.google",
    "gemini.google.com",
    "accounts.google.com",
    "aistudio.google.com",
    "notebooklm.google.com",
    "ai.google.dev",
    "aicode.googleapis.com",
    "jetski-webchannel.googleapis.com",
    "cloudcode-pa.googleapis.com",
    "daily-cloudcode-pa.googleapis.com",
    "aisandbox-pa.googleapis.com",
    "generativelanguage.googleapis.com",
    "signaler-pa.googleapis.com",
    "robinfrontend-pa.googleapis.com",
    "oauth2.googleapis.com",
    "www.googleapis.com",
    "alkalimakersuite-pa.clients6.google.com",
    # 2026-12-12 补：实测这三类会掉进兜底/大流量组，从 VPS 出口出去，
    # 与主流量形成「同一 Google 账号两个 IP」，是关联判定的直接诱因。
    "clients6.google.com",              # signaler-pa.clients6 / alkalimakersuite-pa.clients6
    "firestore.googleapis.com",         # Orca Helper 实时数据库
    "mtalk.google.com",                 # Google 云消息推送，多个浏览器 Helper 常驻
    "firebasestorage.googleapis.com",
    # 2026-12-14 补：Google 账号/改区/付款/订阅/YouTube Music 必须与 accounts.google.com 同源
    "policies.google.com",
    "myaccount.google.com",
    "payments.google.com",
    "one.google.com",
    "play.google.com",
    "music.youtube.com",
    "www.google.com",
]

GOOGLE_PROCESS_NAMES = [
    "Antigravity",
    "Antigravity Helper",
    "Gemini",
    "agy.bin",
    "language_server",
]

# OpenAI 系：独立账号体系，走机房快线。机房 IP 对 OpenAI 的风险远低于对 Google 账号，
# 而且 ChatGPT 桌面端、Codex、dot 桥都需要低延迟多路长连接，住宅给不了。
OPENAI_SUFFIXES = [
    "chatgpt.com",
    "ab.chatgpt.com",
    "openai.com",
    "api.openai.com",
    "auth.openai.com",
    "codex-cloud-backend.chatgpt.com",
    "chatgpt.livekit.cloud",
]

OPENAI_PROCESS_NAMES = [
    "ChatGPT",
    "ChatGPT Helper",
    "ChatGPT for Chrome",
]

# 兼容旧引用：审计口径仍然是「所有这些都要有明确规则」
AI_DOMAIN_SUFFIXES = GOOGLE_SUFFIXES + OPENAI_SUFFIXES
AI_PROCESS_NAMES = GOOGLE_PROCESS_NAMES + OPENAI_PROCESS_NAMES

# 纯静态资源：不参与账号身份校验，允许走快链路
STATIC_EXEMPT_SUFFIXES = [
    "oaistatic.com",
    "oaiusercontent.com",
    "gstatic.com",
    "storage.googleapis.com",
    "play.googleapis.com",
    "dl.google.com",
]

# Cloudflare 人机验证（Turnstile / JS Challenge）。
# 实测单次验证可产生 10MB 量级流量，是 AI 出口配额的隐形消耗源。
# 它不携带账号身份，放同 IP 的独立连接池即可：出口 IP 与主流量一致
# （Cloudflare 只看 IP 信誉，验证难度不变），但走 Hysteria2 而非 AnyTLS，
# 不挤占反重力/ChatGPT 的长连接并发。
CF_CHALLENGE_SUFFIXES = [
    "challenges.cloudflare.com",
]

# Google 系落点：这个策略组只包含美国节点。
# 注意：不同订阅的组名完全不同，这里只是默认值，实际以 _refresh_egress_group()
# 在运行时探测到的组为准（见下方）。硬编码会让换订阅后 audit 全部误报。
EGRESS_GROUP = "🔍 Google"

# OpenAI 系落点：跟随 Google 同一个出口组，保证 ChatGPT 不落日本/香港。
OPENAI_EGRESS = "🔍 Google"

# 候选出口组，按优先级排列。换订阅后自动挑第一个存在的。
_EGRESS_GROUP_CANDIDATES = [
    "🔍 Google",        # cnix-原订阅
    "🚀 代理出口",       # Tom-AI-Personal-1T.yaml（个人 VPS / 1024Proxy 链式）
    "🚀 BiuBiu",        # BiuBiu / BiuBiu -清洗
    "♻️ 美区自动",       # BiuBiu fallback 组
    "♻️ 美港自动",
]


def _refresh_egress_group() -> str:
    """按当前实际加载的订阅确定 AI 出口组名。

    换订阅是常事（本轮就从 cnix-原订阅 切到了 BiuBiu -清洗），组名从
    🔍 Google 变成 🚀 BiuBiu，硬编码常量会让 audit 把正确配置判成错误、
    让 heal 往不存在的组里注入规则（mihomo 直接 400）。
    这里每次执行前用 /proxies 实测一遍，挑第一个存在的候选组。
    """
    global EGRESS_GROUP, OPENAI_EGRESS
    try:
        _, data = _api("GET", "/proxies", timeout=5)
        ps = (data or {}).get("proxies") or {}
    except Exception:
        return EGRESS_GROUP
    for name in _EGRESS_GROUP_CANDIDATES:
        if name in ps:
            EGRESS_GROUP = name
            OPENAI_EGRESS = name
            return name
    return EGRESS_GROUP

# 自建 VPS（Hysteria2，独立公网 IP，洛杉矶）。
# 实测 5 端点 × 3 轮：15/15、183–510ms，优于 CNIX 的 14/15、最高 1441ms。
# 它是池子里唯一「独立 IP + 独立带宽 + 不限额」的出口，但与 CNIX 不同机不同 IP，
# 切换会让 Google/ChatGPT 看到新的登录地，所以只作为可选备选挂在组里，不擅自切换。
VPS_NODE = "VPS-美国-LA-Hysteria2"

# 节点质量探测用的判定端点。404 也算通 —— 它证明 TLS 握手 + HTTP 往返都成立。
PROBE_TARGETS = [
    ("accounts.google.com", "https://accounts.google.com/"),
    ("aicode.googleapis.com", "https://aicode.googleapis.com/"),
]
PROBE_OK_CODES = {"200", "204", "301", "302", "303", "307", "401", "403", "404"}

# 允许出现在出口链路里、但本身不参与 AI 身份判定的节点名特征
# 绝对不能作为 AI 出口的节点特征：香港会让美区账号跨地区（Google 明确判可疑），
# VPS 是下载专用且机房段更差。CNIX 不在此列——它是机房但确实是当前唯一能撑住
# 反重力多路连接的通道，作为「降级可用」保留，由 audit 单独给风险提示。
HOSTILE_NODE_TOKENS = ("香港", "HK ", "HK-", "VPS", "Hysteria")

OFFICIAL_PAGES = {
    "antigravity_terms": "https://antigravity.google/terms",
    "antigravity_docs": "https://antigravity.google/docs",
    "antigravity_releases": "https://antigravity.google/releases",
    "google_suspicious_activity": "https://support.google.com/accounts/answer/140921",
}


# ── mihomo 访问 ───────────────────────────────────────────────────────


def _sock() -> str:
    from server import detect_clash_socket  # 复用既有实现，避免两套 socket 发现逻辑

    return detect_clash_socket()


def _api(method: str, path: str, body: Any = None, timeout: float = 3.0) -> Tuple[int, Any]:
    from server import _clash_request

    sock = _sock()
    if not sock:
        raise RuntimeError("未检测到 mihomo 控制通道 (verge-mihomo.sock)")
    return _clash_request(sock, method, path, body=body, timeout=timeout)


def _proxies() -> Dict[str, Any]:
    code, data = _api("GET", "/proxies", timeout=2.0)
    if code != 200:
        raise RuntimeError(f"读取 /proxies 失败 HTTP {code}")
    return data.get("proxies") or {}


def _rules() -> List[Dict[str, Any]]:
    code, data = _api("GET", "/rules", timeout=3.0)
    if code != 200:
        raise RuntimeError(f"读取 /rules 失败 HTTP {code}")
    return data.get("rules") or []


def _connections() -> List[Dict[str, Any]]:
    code, data = _api("GET", "/connections", timeout=3.0)
    if code != 200:
        return []
    return [v for v in (data.get("connections") or []) if isinstance(v, dict)]


def _rule_target_map(rules: List[Dict[str, Any]]) -> Dict[str, str]:
    """按「顺序匹配」语义，取每个 payload 第一次出现时指向的组——这才是真正生效的那条。"""
    out: Dict[str, str] = {}
    for r in rules:
        pl = str(r.get("payload") or "").strip()
        if pl and pl not in out:
            out[pl] = str(r.get("proxy") or "")
    return out


# ── 审计 ──────────────────────────────────────────────────────────────


def audit(verbose: bool = True) -> Dict[str, Any]:
    _refresh_egress_group()
    """检查两件事：① 规则指向是否统一 ② 活跃连接的实际出口是否单一。"""
    problems: List[str] = []
    warnings: List[str] = []

    proxies = _proxies()
    rules = _rules()
    target = _rule_target_map(rules)

    # ① 规则层：按组分别校验落点
    rule_ok = 0
    for d in GOOGLE_SUFFIXES:
        tgt = target.get(d)
        if tgt is None:
            problems.append(f"规则缺失: {d} 没有任何规则，会落到 MATCH 兜底")
        elif tgt != EGRESS_GROUP:
            problems.append(f"[Google] 规则指向错误: {d} → {tgt}（应为 {EGRESS_GROUP}）")
        else:
            rule_ok += 1

    for d in OPENAI_SUFFIXES:
        tgt = target.get(d)
        if tgt is None:
            problems.append(f"规则缺失: {d} 没有任何规则，会落到 MATCH 兜底")
        elif tgt != OPENAI_EGRESS:
            problems.append(f"[OpenAI] 规则指向错误: {d} → {tgt}（应为 {OPENAI_EGRESS}）")
        else:
            rule_ok += 1

    for proc in GOOGLE_PROCESS_NAMES:
        tgt = target.get(proc)
        if tgt is None:
            warnings.append(f"进程规则缺失: {proc}（未列举的域名可能漂移）")
        elif tgt != EGRESS_GROUP:
            problems.append(f"[Google] 进程规则指向错误: {proc} → {tgt}")

    for proc in OPENAI_PROCESS_NAMES:
        tgt = target.get(proc)
        if tgt is None:
            warnings.append(f"进程规则缺失: {proc}")
        elif tgt != OPENAI_EGRESS:
            problems.append(f"[OpenAI] 进程规则指向错误: {proc} → {tgt}")

    for d in STATIC_EXEMPT_SUFFIXES:
        tgt = target.get(d)
        if tgt is None:
            warnings.append(f"静态资源未分流: {d} 会占用住宅带宽")

    # ② 出口节点层
    cur_node = ""
    grp = proxies.get(EGRESS_GROUP) or {}
    if grp:
        cur_node = str(grp.get("now") or "")
        if grp.get("type") != "Selector":
            problems.append(f"{EGRESS_GROUP} 类型是 {grp.get('type')}，不是 Selector —— 无法手动固定")
        if any(tok.lower() in cur_node.lower() for tok in HOSTILE_NODE_TOKENS) and "1024proxy" not in cur_node.lower() and "原生isp" not in cur_node.lower():
            problems.append(f"{EGRESS_GROUP} 当前落在 {cur_node}，属于香港/VPS 节点，必须换掉")
        elif "CNIX" in cur_node:
            warnings.append(
                f"{EGRESS_GROUP} 当前使用机房出口 {cur_node}（8 个 CNIX 共用 142.252.100.67，"
                "AS46783 数据中心段）。可用性最好，但对 Google 账号的风险高于住宅——"
                "住宅节点属于限额式，撑不住反重力的多路长连接，这是当前唯一能稳定跑的选择"
            )

    # ③ 活跃连接层（真实证据，比规则更可信）
    # 分组各自判定：同一组内必须单一出口；两组之间允许不同（Google 走住宅、OpenAI 走机房）
    conns = _connections()
    by_node: Dict[str, set] = {}
    google_nodes: Dict[str, set] = {}
    openai_nodes: Dict[str, set] = {}
    for v in conns:
        md = v.get("metadata") or {}
        host = str(md.get("host") or "").split(":")[0]
        in_google = any(host.endswith(d) for d in GOOGLE_SUFFIXES)
        in_openai = any(host.endswith(d) for d in OPENAI_SUFFIXES)
        if not (in_google or in_openai):
            continue
        chains = v.get("chains") or []
        node = str(chains[-1]) if chains else "?"
        by_node.setdefault(node, set()).add(host)
        if in_google:
            google_nodes.setdefault(node, set()).add(host)
        if in_openai:
            openai_nodes.setdefault(node, set()).add(host)

    if len(google_nodes) > 1:
        detail = "; ".join(f"{n}←{','.join(sorted(h)[:3])}" for n, h in google_nodes.items())
        problems.append(f"[Google] 出口分裂: 同时走 {len(google_nodes)} 个节点 → {detail}")

    if len(openai_nodes) > 1:
        detail = "; ".join(f"{n}←{','.join(sorted(h)[:3])}" for n, h in openai_nodes.items())
        warnings.append(f"[OpenAI] 出口分散: 同时走 {len(openai_nodes)} 个节点 → {detail}")

    # ④ 静态 ISP / DNS / 国内直连健康检查（2026-12-14 实战防坑）
    dns_cfg_path = CLASH_DIR / "dns_config.yaml"
    if dns_cfg_path.exists():
        try:
            dns_txt = dns_cfg_path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"^\s*-\s*['\"]?\+?\.?cloudflare\.com['\"]?\s*$", dns_txt, flags=re.M):
                problems.append(
                    "dns_config.yaml 的 fake-ip-filter 含过宽的 +.cloudflare.com，"
                    "会导致 challenges.cloudflare.com 用国内 DNS 解析并引发人机验证死循环"
                )
        except Exception:
            pass

    direct_grp = proxies.get("🎯 国内直连")
    if isinstance(direct_grp, dict) and str(direct_grp.get("now") or "") not in ("", "DIRECT"):
        problems.append(
            f"🎯 国内直连 当前误选为 {direct_grp.get('now')}，应切回 DIRECT 避免国内大流量挤爆代理通道"
        )

    egress_active_conns = sum(
        1 for v in conns if cur_node and (v.get("chains") or [""])[0] == cur_node
    )
    if cur_node and ("1024proxy" in cur_node.lower() or "原生isp" in cur_node.lower()) and egress_active_conns > 150:
        warnings.append(
            f"静态 ISP 节点 {cur_node} 当前活跃并发 {egress_active_conns} 条（>150），"
            "单 IP 住宅代理高并发易触发断流，建议把大流量/非 AI 站点分流出去"
        )

    result = {
        "ok": not problems,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "egress_group": EGRESS_GROUP,
        "egress_node": cur_node,
        "egress_active_conns": egress_active_conns,
        "openai_egress": OPENAI_EGRESS,
        "rules_total": len(rules),
        "ai_domain_rules_ok": rule_ok,
        "ai_domain_rules_expected": len(AI_DOMAIN_SUFFIXES),
        "active_egress_nodes": {k: sorted(v) for k, v in by_node.items()},
        "google_nodes": {k: sorted(v) for k, v in google_nodes.items()},
        "openai_nodes": {k: sorted(v) for k, v in openai_nodes.items()},
        "problems": problems,
        "warnings": warnings,
    }

    if verbose:
        print(f"AI 出口一致性审计  {result['checked_at']}")
        print(f"  出口组      {EGRESS_GROUP} → {cur_node or '(未知)'}（并发 {egress_active_conns} 条）")
        print(f"  规则指向    {rule_ok}/{len(AI_DOMAIN_SUFFIXES)} 个 AI 域名指向正确")
        print(f"  运行时规则  {len(rules)} 条")
        if by_node:
            print("  活跃出口:")
            for node, hosts in by_node.items():
                print(f"    {node:<32} {', '.join(sorted(hosts)[:4])}")
        if problems:
            print(f"\n  ✗ {len(problems)} 个问题:")
            for p in problems:
                print(f"    · {p}")
        if warnings:
            print(f"\n  ! {len(warnings)} 条提示:")
            for w in warnings:
                print(f"    · {w}")
        if not problems and not warnings:
            print("\n  ✓ 一致：AI 域名全部走同一个节点，无漂移")

    _save_state(result)
    return result


def _save_state(payload: Dict[str, Any]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        EGRESS_STATE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


SWITCH_STAMP = STATE_DIR / "last_node_switch"
STICKY_NODE = STATE_DIR / "sticky_node"


def _last_switch_ts() -> float:
    try:
        return float(SWITCH_STAMP.read_text(encoding="utf-8").strip())
    except Exception:
        return 0.0


def _mark_switched() -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SWITCH_STAMP.write_text(str(time.time()), encoding="utf-8")
    except Exception:
        pass


def _sticky() -> str:
    """上次实测双通的节点。粘住它，避免每次巡检随机选中不同节点造成 IP 漂移。"""
    try:
        return (STICKY_NODE.read_text(encoding="utf-8").strip())
    except Exception:
        return ""


def _set_sticky(name: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if _sticky() != name:
            STICKY_NODE.write_text(name, encoding="utf-8")
    except Exception:
        pass


# ── 自愈 ──────────────────────────────────────────────────────────────


def _build_prepend_rules() -> List[str]:
    _refresh_egress_group()
    """顺序即优先级：静态资源直连 → Google 进程与域名 → OpenAI 进程与域名。

    cnix-原订阅 自带 DomainSuffix google.com/googleapis.com 分流，但漏了两类：
    1. `.google` 顶级域（antigravity.google 就是它）—— 不加会掉进 🐟 漏网之鱼
    2. OpenAI 全系 —— 订阅里没有专门的 OpenAI 组，MATCH 兜底是日本节点

    静态资源（CDN、Cloudflare 挑战页）改走 DIRECT：不参与 AI 身份判定，
    直连反而省出口配额、降延迟，也不会因为走机房节点拉低 IP 信誉。
    """
    out: List[str] = [
        # 顶部拦截 QUIC (UDP 443)，防止浏览器/客户端通过 HTTP/3 绕过代理规则泄漏
        "AND,((NETWORK,UDP),(DST-PORT,443)),REJECT",
    ]
    # 静态资源仍走 AI 出口而非 DIRECT：gstatic.com / storage.googleapis.com 这类
    # 域名在中国大陆根本直连不通，走 DIRECT 只会让反重力拉不到资源、并留下
    # 「Google 域名走国内 IP」的泄漏痕迹。它们不占账号配额，跟着主出口最稳。
    for d in STATIC_EXEMPT_SUFFIXES:
        out.append(f"DOMAIN-SUFFIX,{d},{EGRESS_GROUP}")
    # Cloudflare 人机验证页必须与主站同出口（绝不能走 DIRECT，否则主站美区 IP + 验证框中国 IP 必触发 Turnstile 无限转圈）
    for d in CF_CHALLENGE_SUFFIXES:
        out.append(f"DOMAIN-SUFFIX,{d},{EGRESS_GROUP}")
    # .google 是 Google 自有的 gTLD，整段归 Google 出口
    out.append(f"DOMAIN-SUFFIX,google,{EGRESS_GROUP}")
    for p in GOOGLE_PROCESS_NAMES:
        out.append(f"PROCESS-NAME,{p},{EGRESS_GROUP}")
    for d in GOOGLE_SUFFIXES:
        out.append(f"DOMAIN-SUFFIX,{d},{EGRESS_GROUP}")
    for p in OPENAI_PROCESS_NAMES:
        out.append(f"PROCESS-NAME,{p},{OPENAI_EGRESS}")
    for d in OPENAI_SUFFIXES:
        out.append(f"DOMAIN-SUFFIX,{d},{OPENAI_EGRESS}")
    return out


def _rebuild_prepend_in_runtime() -> int:
    """整段重建注入区。

    与增量注入的区别：增量只能把新规则叠到最前面，旧的错误规则还留在后面，
    会把 OpenAI 那几条继续钉在住宅节点上。这里改成「先删掉本模块的管理区，再整段重写」。
    管理区用起止标记包裹，绝不碰订阅自带的规则。
    """
    target = CLASH_DIR / "clash-verge.yaml"
    if not target.exists():
        raise RuntimeError(f"找不到运行时配置: {target}")
    raw = target.read_text(encoding="utf-8")
    lines = raw.splitlines()

    # 移除旧的注入行（本模块写过的两种形态：带标记的、以及历史遗留的无标记版）
    marker_start, marker_end = "# >>> agy-egress-guard", "# <<< agy-egress-guard"
    if marker_start in raw and marker_end in raw:
        keep: List[str] = []
        skip = False
        for l in lines:
            if l.strip() == marker_start:
                skip = True
                continue
            if l.strip() == marker_end:
                skip = False
                continue
            if not skip:
                keep.append(l)
        lines = keep

    managed = {f"- {r}" for r in _build_prepend_rules()}

    def _is_stale_ai_rule(line: str) -> bool:
        """判定某行是不是「本模块管的 AI 域名/进程规则」，不论它指向哪个组。

        必须按 payload 判而不是按整行文本判：订阅自带的和历史上注入的规则可能指向
        🚀 BiuBiu 或 ♻️ 美港自动，整行文本对不上，但它们是同一条 payload，
        留着就会在顺序上盖过新规则。
        """
        s = line.strip()
        if not s.startswith("- "):
            return False
        parts = s[2:].split(",")
        if len(parts) < 3:
            return False
        payload = parts[1].strip()
        return payload in AI_DOMAIN_SUFFIXES or payload in AI_PROCESS_NAMES

    before = len(lines)
    lines = [l for l in lines if l.strip() not in managed and not _is_stale_ai_rule(l)]
    removed = before - len(lines)

    try:
        idx = next(i for i, l in enumerate(lines) if re.match(r"^rules:\s*$", l))
    except StopIteration:
        raise RuntimeError("运行时配置里没有找到 rules: 段")

    block = [f"  {marker_start}"] + [f"- {r}" for r in _build_prepend_rules()] + [f"  {marker_end}"]
    out = lines[: idx + 1] + block + lines[idx + 1:]
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    # 新订阅（cnix-原订阅）的 🔍 Google 组只含订阅自带节点，没有 VPS 成员。
    # 往组里塞 VPS 会让该组引用一个 proxies 里存在但组未授权的成员，属配置风险，
    # 因此不再自动挂载；VPS 需要用时由用户手动在 GUI 里添加。
    return len(_build_prepend_rules())


def _ensure_vps_in_egress_group() -> bool:
    """把 VPS 挂进 Google 出口组，作为可选备选 —— 不改变当前选中项。

    订阅生成的 🚀 BiuBiu 只有 19 个成员，VPS 不在其中，所以
    PUT /proxies/🚀 BiuBiu 选 VPS 会返回 400（组内没有这个成员）。
    实测 VPS 比 CNIX 更稳，但两者出口 IP 不同，切换等于换登录地，
    因此这里只保证「随时能切」，不替用户切。
    """
    target = CLASH_DIR / "clash-verge.yaml"
    raw = target.read_text(encoding="utf-8")
    marker = f"- name: {EGRESS_GROUP}\n  type: select\n  proxies:\n"
    i = raw.find(marker)
    if i < 0:
        return False
    seg_start = i + len(marker)
    seg_end = raw.find("\n- name:", seg_start)
    seg = raw[seg_start: seg_end if seg_end > 0 else len(raw)]
    if VPS_NODE in seg:
        return False
    target.write_text(raw[:seg_start] + f"  - {VPS_NODE}\n" + raw[seg_start:], encoding="utf-8")
    return True


def _inject_into_runtime() -> int:
    """统一入口：整段重建注入区，永远插在 rules: 之后第一行。

    历史上这里有两个同名定义，后面的「增量注入」把前面的「整段重建」覆盖了，
    导致注入规则只能追加、不能前移：订阅的 GEOSITE/GEOLOCATION-CN 列表里
    含 gstatic.com 一类 Google 域名，排在注入规则之前，于是 ssl.gstatic.com
    被判定走 DIRECT，形成国内出口泄漏。只保留这一个实现，杜绝再次被覆盖。
    """
    return _rebuild_prepend_in_runtime()


def _probe_url(url: str, timeout: float) -> Tuple[str, float]:
    """返回 (http_code, total_seconds)。code=000 表示失败。"""
    import subprocess

    try:
        r = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}|%{time_total}",
             "--max-time", str(timeout), url],
            capture_output=True, text=True, timeout=timeout + 6,
        )
        code, _, total = (r.stdout.strip() or "000|0").partition("|")
        return code or "000", float(total or 0)
    except Exception:
        return "000", timeout


def _datacenter_candidates(proxies: Dict[str, Any]) -> List[str]:
    """CNIX 机房节点（AnyTLS）。

    为什么会走到这里：biubiu 的美国住宅节点是「限额式」——
    切过去第一轮能通，紧接着第二轮就全 000（固定 5 秒即拒），
    说明每个住宅 IP 有很低的请求配额，撑不住反重力的多路长连接。
    实测同一时刻：
        美国08 CenturyLink  第1轮 302，第2/3轮 accounts/aicode/jetski/daily 全 000
        CNIX-美国E05        3 轮 × 5 个端点全部 302/404/200
    所以可用性上只有机房能给反重力用的通道。代价是 8 个 CNIX 共用一个出口 IP
    且属于数据中心段，Google 侧的账号风险高于住宅——这一点在 audit 里单独提示。
    """
    grp = proxies.get(EGRESS_GROUP) or {}
    # 只收 🚀 BiuBiu 组内成员。VPS 虽然在同一个出口 IP 上（实测都是
    # 142.252.100.67 / AS46783），但它不属于这个组，PUT 会返回 400 切不过去，
    # 放进候选池只会让每轮巡检多记一次失败。要用 VPS 得改规则指向，不是改组。
    return [n for n in (grp.get("all") or []) if n.startswith("CNIX") and n in proxies]


def _residential_candidates(proxies: Dict[str, Any]) -> List[str]:
    """从出口组的成员里挑出「类住宅」节点，剔除香港 / 机房 / VPS。"""
    grp = proxies.get(EGRESS_GROUP) or {}
    out: List[str] = []
    for name in grp.get("all") or []:
        low = name.lower()
        if any(tok.lower() in low for tok in HOSTILE_NODE_TOKENS):
            continue
        # CNIX / VPS 是机房族，已由 _datacenter_candidates 单独收录，
        # 这里必须排除，否则同一节点会被测两遍、统计口径也会重复计数
        if name.startswith("CNIX") or name.startswith("VPS-"):
            continue
        if "美区自动" in name or "美港自动" in name or "下载" in name:
            continue
        if name not in proxies:
            continue
        out.append(name)
    return out


def probe_nodes(verbose: bool = True, timeout: float = 9.0) -> List[Dict[str, Any]]:
    """逐个实测节点，按可用性 + 延迟排序。

    候选池 = CNIX 机房 + 美国住宅。机房排在前面是基于实测：
    住宅节点第一轮能通、第二轮起全 000（配额极低），机房能连续三轮全通。
    这不是偏好机房，是住宅撑不住反重力的多路长连接。
    """
    proxies = _proxies()
    dc = _datacenter_candidates(proxies)
    res = _residential_candidates(proxies)
    cands = dc + res
    if not cands:
        if verbose:
            print("没有可探测的节点")
        return []

    enc = urllib.parse.quote(EGRESS_GROUP, safe="")
    original = str((proxies.get(EGRESS_GROUP) or {}).get("now") or "")
    results: List[Dict[str, Any]] = []

    if verbose:
        print(f"节点质量巡检（{len(dc)} 机房 + {len(res)} 住宅，每项超时 {timeout}s）")
        print(f"  {'节点':<30} {'账号域':<20} {'aicode':<20} 得分")

    for name in cands:
        code, _ = _api("PUT", f"/proxies/{enc}", body={"name": name}, timeout=4.0)
        if code != 204:
            continue
        time.sleep(0.8)
        row: Dict[str, Any] = {"node": name, "score": 0, "probes": {}}
        for label, url in PROBE_TARGETS:
            # 每个端点连打两次：住宅节点是「限额式」，第一次能通、第二次就 000。
            # 只测一次会把这种节点误判成可用，装上去用几分钟就断——这是本轮排查
            # 反复踩的坑（CenturyLink 第1轮 302、第2/3轮全 000）。
            c1, t1 = _probe_url(url, timeout)
            c2, t2 = _probe_url(url, timeout)
            ok = c1 in PROBE_OK_CODES and c2 in PROBE_OK_CODES
            row["probes"][label] = {
                "code": f"{c1}/{c2}",
                "sec": round(t1 + t2, 2),
                "ok": ok,
                "first_only": c1 in PROBE_OK_CODES and c2 not in PROBE_OK_CODES,
            }
            if ok:
                row["score"] += 1
        row["latency"] = round(
            sum(p["sec"] for p in row["probes"].values() if p["ok"]) / max(row["score"], 1), 2
        )
        row["datacenter"] = name.startswith("CNIX")
        results.append(row)
        if verbose:
            def fmt(label: str) -> str:
                p = row["probes"][label]
                if p["ok"]:
                    return f"{p['code']}/{p['sec']}s"
                if p["first_only"]:
                    return f"{p['code']} 首通即断"
                return f"{p['code']}/✗"
            print(f"  {name:<30} {fmt('accounts.google.com'):<20} {fmt('aicode.googleapis.com'):<20} {row['score']}/2")

    # 排序：机房全通优先。不是偏好机房，是住宅兑现不了连续可用——
    # 实测只有 CNIX 能做到「3 轮 × 5 端点全通」，住宅最好的一轮也只扛住两轮，
    # 第三轮必挂。账号安全的前提是这个账号还能用，所以可用性排在第一。
    sticky = _sticky()
    results.sort(
        key=lambda r: (
            0 if (r["score"] == len(PROBE_TARGETS) and r["datacenter"]) else
            1 if r["score"] == len(PROBE_TARGETS) else 2,
            0 if r["node"] == sticky else 1,
            r["latency"],
        )
    )
    best = ""
    for r in results:
        if r["score"] == len(PROBE_TARGETS):
            best = r["node"]
            break
    if best:
        _set_sticky(best)

    if original and (not best or best == original):
        _api("PUT", f"/proxies/{enc}", body={"name": original}, timeout=4.0)
    elif best:
        _api("PUT", f"/proxies/{enc}", body={"name": best}, timeout=4.0)
    elif original:
        _api("PUT", f"/proxies/{enc}", body={"name": original}, timeout=4.0)

    if verbose:
        avail = [r["node"] for r in results if r["score"] == len(PROBE_TARGETS)]
        res_avail = [r["node"] for r in results if r["score"] == len(PROBE_TARGETS) and not r["datacenter"]]
        broken = [r["node"] for r in results if any(p.get("first_only") for p in r["probes"].values())]
        print(f"\n  连打两轮全通: {len(avail)}/{len(results)}" + (f" → {avail[0]}" if avail else " → 无一可用"))
        print(f"  其中住宅: {len(res_avail)} 个")
        if broken:
            print(f"  首通即断（限额式，勿用）: {broken}")
        if not avail:
            print("  ⚠ 没有任何节点能连打两轮全通，需要补充订阅")

    _save_state({"probe_at": time.strftime("%Y-%m-%d %H:%M:%S"), "nodes": results})
    return results


def _node_family(name: str) -> str:
    """节点的出口 IP 族 —— 同族意味着 Google 看到的来源 IP 不变。

    2026-12-12 事故：自愈曾把出口从 CNIX（142.252.100.67 / AS46783 / 洛杉矶）
    切到 `US 美国08 CenturyLink`（149.19.158.66 / AS3561 / 另一个城市），
    同一 Google 账号在几分钟内换了 IP、换了 ASN、换了地理城市。
    这正是《调查帐号中的可疑活动》里「可疑登录方式」的典型形态，
    随后该账号被判 ToS 违规、服务禁用。

    所以自动切换必须限制在同族内：CNIX 只换 CNIX（同一 IP 的 8 个入口），
    绝不跨族兜底。跨族切换是人工决策，不是定时任务该做的事。
    """
    n = (name or "").strip()
    if n.startswith("CNIX"):
        return "cnix"
    if n.startswith("VPS"):
        return "vps"
    m = re.match(r"US\s*美国(\d+)", n)
    if m:
        return f"us{m.group(1)}"
    if n.startswith("HK") or "香港" in n:
        return "hk"
    return n.split()[0] if n else ""


# AI 流量的域名特征。任何一条命中这些特征却走 DIRECT 的连接，
# 都意味着请求从中国大陆出口发出去 —— Google 会看到 CN，这是账号风险最高的状态。
LEAK_MARKERS = ("google", "googleapis", "gstatic", "googleusercontent", "openai", "chatgpt")


def detect_leak() -> List[str]:
    """列出当前走了 DIRECT 的 AI 相关连接。

    2026-12-12 事故链：11:07:55 反重力启动，11:08:03 `fetchLicenses` 被判
    `Detected location: CN`，12:37:16 账号被判 tos_violation。
    也就是 Clash 内核重载/规则回落到订阅默认的那几秒里，AI 请求直连了出去。
    这件事说明：规则守护不能停，一旦停掉，重启一次就等于主动暴露一次。
    """
    leaks: List[str] = []
    for v in _connections():
        md = v.get("metadata") or {}
        host = str(md.get("host") or md.get("destinationIP") or "")
        chains = v.get("chains") or []
        if chains and str(chains[-1]).upper() == "DIRECT":
            if any(m in host.lower() for m in LEAK_MARKERS):
                leaks.append(host)
    return sorted(set(leaks))


def heal(allow_switch: bool = False) -> Dict[str, Any]:
    _refresh_egress_group()
    """审计 → 修规则 → 查泄漏 → 复检。

    allow_switch 默认 False：**自动流程永不更换出口节点**。
    换节点会改变出口 IP，等于改变 Google 看到的登录地，只能人工决定。
    默认关闭是 2026-12-12 封号事故后的硬性约束。
    """
    before = audit(verbose=False)
    actions: List[str] = []

    n = _inject_into_runtime()
    if n:
        actions.append(f"注入运行时规则 {n} 条")

    try:
        payload = (CLASH_DIR / "clash-verge.yaml").read_text(encoding="utf-8")
        code, _ = _api("PUT", "/configs?force=true", body={"payload": payload}, timeout=25)
        actions.append(f"payload 热重载 HTTP {code}")
    except Exception as e:
        actions.append(f"热重载失败: {e}")

    # 泄漏检查：有 AI 流量走了 DIRECT 就等于从国内出口暴露给 Google。
    # 这是比节点快慢严重一个等级的问题 —— 一旦被发现就是 tos_violation。
    try:
        time.sleep(1.0)
        leaks = detect_leak()
        if leaks:
            actions.append(f"⚠ 检出 {len(leaks)} 条 AI 流量走 DIRECT（等于国内出口）: {leaks[:4]}")
            dc, _ = _api("DELETE", "/connections", timeout=5.0)
            actions.append(f"已清空连接强制重连 (HTTP {dc})")
        else:
            actions.append("泄漏检查: 无 AI 流量走 DIRECT")
    except Exception as e:
        actions.append(f"泄漏检查失败: {e}")

    # 出口节点健康度：只做体检和告警，**不自动更换**。
    # 换节点会改变出口 IP = 改变 Google 看到的登录地，只能人工决定。
    proxies = _proxies()
    cur = str((proxies.get(EGRESS_GROUP) or {}).get("now") or "")
    healthy = False
    if cur:
        codes = [_probe_url(url, 9.0)[0] for _, url in PROBE_TARGETS]
        hits = [c for c in codes if c in PROBE_OK_CODES]
        # 抖动大：只要有一个判定端点通，就认为节点是活的。
        # 判据不能设成「全通」，否则每轮都会误判成故障并去整池巡检，
        # 而巡检本身的高频请求会加重上游限流 —— 越修越坏。
        healthy = bool(hits)
        if healthy:
            actions.append(f"当前节点可用: {cur}（{len(hits)}/{len(codes)} 端点通过 {codes}）")
        else:
            actions.append(f"⚠ 当前节点不通: {cur}（仅告警，不自动更换）")
    else:
        actions.append("⚠ 当前节点为空（仅告警，不自动更换）")

    if not healthy and allow_switch:
        ranked = probe_nodes(verbose=False)
        fam = _node_family(cur)
        # 只在同族内挑：同族 = 同一个出口 IP，Google 看到的来源不变。
        same_fam = [
            r["node"] for r in ranked
            if r["score"] == len(PROBE_TARGETS) and _node_family(r["node"]) == fam
        ]
        if same_fam:
            best = same_fam[0]
            enc = urllib.parse.quote(EGRESS_GROUP, safe="")
            code, _ = _api("PUT", f"/proxies/{enc}", body={"name": best}, timeout=4.0)
            actions.append(f"切换到同族节点 {best} (HTTP {code})")
            try:
                dc, _ = _api("DELETE", "/connections", timeout=5.0)
                actions.append(f"清空旧连接强制重建 (HTTP {dc})")
            except Exception as e:
                actions.append(f"清空连接失败: {e}")
            _mark_switched()
        elif ranked:
            others = [r["node"] for r in ranked if r["score"] == len(PROBE_TARGETS)]
            actions.append(
                f"⚠ 同族（{fam or '未知'}）内无可用节点；"
                f"他族可用 {others[:3]} 但拒绝自动切换 —— "
                "跨 IP 切换会改变 Google 看到的登录地，触发《可疑活动》判定。需人工决定。"
            )
        else:
            actions.append("⚠ 整池无可用节点，保持原节点")

    time.sleep(1.0)
    after = audit(verbose=False)
    out = {
        "before_ok": before["ok"],
        "after_ok": after["ok"],
        "actions": actions,
        "still_broken": after["problems"],
        "state": after,
    }
    print("AI 出口自愈")
    for a in actions:
        print(f"  · {a}")
    print(f"  修复前: {'一致' if before['ok'] else '不一致'} → 修复后: {'一致' if after['ok'] else '仍不一致'}")
    if after["problems"]:
        print("  剩余问题:")
        for p in after["problems"]:
            print(f"    · {p}")
    _save_state({**after, "heal_actions": actions})
    return out


# ── 官方资料监控 ──────────────────────────────────────────────────────


def _detect_http_proxy() -> str:
    """在未开 TUN 仅开系统代理时，为后台 curl 自动读取 macOS HTTPProxy。"""
    import subprocess

    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val
    try:
        out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=3).stdout or ""
        if re.search(r"HTTPSEnable\s*:\s*1", out):
            host_m = re.search(r"HTTPSProxy\s*:\s*(\S+)", out)
            port_m = re.search(r"HTTPSPort\s*:\s*(\d+)", out)
            if host_m and port_m:
                return f"http://{host_m.group(1)}:{port_m.group(1)}"
        if re.search(r"HTTPEnable\s*:\s*1", out):
            host_m = re.search(r"HTTPProxy\s*:\s*(\S+)", out)
            port_m = re.search(r"HTTPPort\s*:\s*(\d+)", out)
            if host_m and port_m:
                return f"http://{host_m.group(1)}:{port_m.group(1)}"
    except Exception:
        pass
    return ""


def _notify_macos(title: str, message: str) -> None:
    """发送 macOS 原生通知（静默容错，无外部依赖）。"""
    import subprocess

    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        pass


def _fetch_text(url: str, timeout: int = 20) -> str:
    import subprocess

    cmd = [
        "curl", "-sSL", "--max-time", str(timeout), "-A",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    ]
    proxy = _detect_http_proxy()
    if proxy:
        cmd.extend(["-x", proxy])
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        return r.stdout or ""
    except Exception:
        return ""


def _normalize(html: str, url: str = "") -> str:
    """粗暴但稳定：去标签、压空白，只留可见文本。support.google.com 仅取 <article> 防动态噪音误报。"""
    source = html
    if "support.google.com" in url:
        m = re.search(r"(?is)<article\b[^>]*>.*?</article>", html)
        if m:
            source = m.group(0)
    txt = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", source)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def watch_official(write: bool = True) -> Dict[str, Any]:
    """抓官方页面，正文摘要变化即告警并弹 macOS 通知。第一次运行只建立基线。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    prev: Dict[str, Any] = {}
    if OFFICIAL_SNAPSHOT.exists():
        try:
            prev = json.loads(OFFICIAL_SNAPSHOT.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    prev_pages: Dict[str, Any] = prev.get("pages") if isinstance(prev.get("pages"), dict) else prev

    now: Dict[str, Any] = {}
    changed: List[str] = []
    failed: List[str] = []

    for name, url in OFFICIAL_PAGES.items():
        raw = _fetch_text(url)
        if not raw or len(raw) < 500:
            failed.append(name)
            if name in prev_pages:
                now[name] = prev_pages[name]
            continue
        text = _normalize(raw, url)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        item = {
            "url": url,
            "digest": digest,
            "chars": len(text),
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "head": text[:280],
        }
        now[name] = item
        old = prev_pages.get(name) or {}
        if old.get("digest") and old["digest"] != digest:
            changed.append(name)

    result = {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "changed": changed,
        "failed": failed,
        "pages": now,
        "baseline_created": not prev_pages,
    }
    if write:
        OFFICIAL_SNAPSHOT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"官方资料巡检  {result['checked_at']}")
    if result["baseline_created"]:
        print("  已建立基线（下次起比对变化）")
    for name, item in now.items():
        mark = "CHANGED" if name in changed else "ok"
        print(f"  [{mark:<7}] {name:<28} {item['chars']:>7} 字符  {item['digest']}")
    if failed:
        print(f"  ! 抓取失败: {failed}")
    if changed:
        print("\n  ⚠ 官方条款/文档已变化，需要人工复核：")
        for c in changed:
            print(f"    · {c} {OFFICIAL_PAGES[c]}")
        _notify_macos(
            "AGY Switch 官方条款/发版更新",
            "检测到变化：" + "、".join(changed) + "，请查看 official_watch.log",
        )
    watch_upstream_releases(write=write)
    return result


WATCHED_GITHUB_REPOS = [
    "farion1231/cc-switch",
    "jlcodes99/cockpit-tools",
    "lbjlaq/Antigravity-Manager",
    "pingdotgg/t3code",
    "Duoasa/QuotaView",
    "Duoasa/Liquid-Glass-Design-Spec",
]
UPSTREAM_RELEASES_SNAPSHOT = Path.home() / ".agy-switch" / "upstream_releases_snapshot.json"


def _fetch_github_latest(repo: str) -> Optional[dict]:
    """优先拉取 GitHub latest release，无 release 时退化拉取 main 最新 commit。"""
    for kind, url in (
        ("release", f"https://api.github.com/repos/{repo}/releases/latest"),
        ("commit", f"https://api.github.com/repos/{repo}/commits/main"),
    ):
        raw = _fetch_text(url, timeout=12.0)
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if kind == "release" and isinstance(obj, dict) and obj.get("tag_name"):
            return {
                "kind": "release",
                "version": str(obj.get("tag_name") or ""),
                "published_at": str(obj.get("published_at") or "")[:10],
                "title": str(obj.get("name") or obj.get("tag_name") or "")[:80],
                "url": str(obj.get("html_url") or f"https://github.com/{repo}/releases"),
            }
        if kind == "commit" and isinstance(obj, dict) and obj.get("sha"):
            msg = str(((obj.get("commit") or {}).get("message") or "")).splitlines()[0][:80]
            dt = str((((obj.get("commit") or {}).get("committer") or {}).get("date") or ""))[:10]
            return {
                "kind": "commit",
                "version": str(obj.get("sha"))[:7],
                "published_at": dt,
                "title": msg,
                "url": str(obj.get("html_url") or f"https://github.com/{repo}"),
            }
    return None


def watch_upstream_releases(write: bool = True) -> dict:
    """定时巡检关注的竞品/标杆 GitHub 仓库新版本，发现更新立刻弹 macOS 系统通知。"""
    UPSTREAM_RELEASES_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    prev_repos: dict = {}
    if UPSTREAM_RELEASES_SNAPSHOT.exists():
        try:
            prev_raw = json.loads(UPSTREAM_RELEASES_SNAPSHOT.read_text(encoding="utf-8"))
            if isinstance(prev_raw, dict) and isinstance(prev_raw.get("repos"), dict):
                prev_repos = prev_raw["repos"]
        except Exception:
            prev_repos = {}

    now_repos: dict = {}
    updated: List[str] = []
    failed: List[str] = []

    for repo in WATCHED_GITHUB_REPOS:
        info = _fetch_github_latest(repo)
        if not info:
            failed.append(repo)
            if repo in prev_repos:
                now_repos[repo] = prev_repos[repo]
            continue
        now_repos[repo] = info
        old = prev_repos.get(repo) or {}
        if old.get("version") and old["version"] != info["version"]:
            updated.append(f"{repo.split('/')[-1]} {old['version']}→{info['version']}")

    result = {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated": updated,
        "failed": failed,
        "repos": now_repos,
        "baseline_created": not prev_repos,
    }
    if write:
        UPSTREAM_RELEASES_SNAPSHOT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n竞品/上游 GitHub 版本雷达  {result['checked_at']}")
    if result["baseline_created"]:
        print("  已建立竞品版本基线（每日 09:20 自动比对并在有新版本时弹系统通知）")
    for repo, item in now_repos.items():
        short = repo.split("/")[-1]
        print(f"  · {short:<26} {item['version']:<16} ({item['published_at']}) {item['title']}")
    if updated:
        summary = "、".join(updated)
        print(f"\n  🔔 检测到竞品/上游新版本：{summary}")
        _notify_macos("AGY Switch · 竞品/上游新版本提醒", f"有新更新：{summary}")
    return result


# ── CLI ───────────────────────────────────────────────────────────────


def main() -> int:
    ap = argparse.ArgumentParser(description="AI 出口一致性守卫")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--audit", action="store_true", help="只检查，不修改")
    g.add_argument("--heal", action="store_true", help="修规则 + 查泄漏（默认不换节点）")
    g.add_argument("--allow-switch", action="store_true", help="配合 --heal：允许在同族内更换节点（人工显式启用）")
    g.add_argument("--leak", action="store_true", help="只检查是否有 AI 流量走 DIRECT（国内出口）")
    g.add_argument("--watch-official", action="store_true", help="巡检官方文档变化与竞品 GitHub 版本更新")
    g.add_argument("--watch-upstream", action="store_true", help="仅巡检关注的竞品/上游 GitHub 仓库新版本")
    g.add_argument("--probe", action="store_true", help="实测整池住宅节点的 Google 可达性并选出最优")
    args = ap.parse_args()

    if args.audit:
        r = audit(verbose=True)
        return 0 if r["ok"] else 1
    if args.leak:
        leaks = detect_leak()
        if leaks:
            print(f"⚠ 检出 {len(leaks)} 条 AI 流量走 DIRECT（= 国内出口，高风险）:")
            for h in leaks[:20]:
                print(f"    · {h}")
            return 1
        print("泄漏检查通过：无 AI 流量走 DIRECT")
        return 0
    if args.probe:
        rows = probe_nodes(verbose=True)
        return 0 if any(r["score"] == len(PROBE_TARGETS) for r in rows) else 1
    if args.heal:
        r = heal(allow_switch=bool(args.allow_switch))
        return 0 if r["after_ok"] else 1
    if args.watch_upstream:
        watch_upstream_releases()
        return 0
    watch_official()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
