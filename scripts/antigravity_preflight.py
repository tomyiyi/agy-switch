#!/usr/bin/env python3
"""反重力启动前检查 / 账号健康巡检。

起因：2026-12-12 账号 `tomyi0705` 被判 tos_violation。事后定位到三件事叠加：
  1. 启动后第 8 秒有请求从中国大陆出口出去（Clash 内核重载窗口期，规则回落直连）
  2. 自愈把出口从机房 IP 跨到住宅 IP，Google 看到登录地突变
  3. 3 个账号同时从同一个出口 IP 跑反重力

本脚本只做检查，不改任何配置。设计原则：**能查出问题，就不许启动**。

用法：
  python3 antigravity_preflight.py            # 完整预检
  python3 antigravity_preflight.py --status   # 只看账号有没有被封
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
from typing import Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

INSTANCES_DIR = os.path.expanduser("~/.antigravity_multi_instances")
SHARED_LOG = os.path.expanduser("~/Library/Logs/Antigravity/language_server.log")

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


def _instances() -> List[str]:
    if not os.path.isdir(INSTANCES_DIR):
        return []
    return sorted(
        d for d in os.listdir(INSTANCES_DIR)
        if os.path.isdir(os.path.join(INSTANCES_DIR, d)) and not d.startswith(".")
    )


def _running_instances() -> Dict[str, int]:
    """统计当前正在跑的反重力实例（按 user-data-dir 归类进程数）。"""
    try:
        out = subprocess.run(
            ["ps", "aux"], capture_output=True, text=True, timeout=10
        ).stdout
    except Exception:
        return {}
    counts: Dict[str, int] = {}
    for line in out.splitlines():
        if "antigravity_multi_instances" not in line or "grep" in line:
            continue
        # 只算 Antigravity 本体。实例目录下还会跑 colab / claude-server-commander
        # 等工具，它们的命令行里同样带这个路径，不排掉就会误报"多开"。
        if "/Applications/Antigravity.app" not in line:
            continue
        m = re.search(r"antigravity_multi_instances/([^/\s]+)", line)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return counts


def _account_email(inst: str) -> str:
    """从实例的 token 文件读邮箱（不读 token 本身）。"""
    p = os.path.join(INSTANCES_DIR, inst, ".gemini", "jetski-standalone-oauth-token")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get("id_token_email") or "?")
    except Exception:
        return "?"


def check_leak() -> Tuple[bool, List[str]]:
    """有 AI 流量走 DIRECT = 从国内出口暴露给 Google。"""
    try:
        from scripts.egress_guard import detect_leak
    except Exception as e:
        return True, [f"无法加载出口检查模块: {e}"]
    leaks = detect_leak()
    return (not leaks), leaks


def check_multi_instance() -> Tuple[bool, str]:
    """同时跑多个账号 = 同 IP 多账号，是判定「账号农场」的最强特征。"""
    running = _running_instances()
    if not running:
        return True, "当前没有反重力实例在跑"
    if len(running) == 1:
        only = list(running)[0]
        return True, f"只跑 1 个实例：{only}（{running[only]} 个进程）"
    detail = "、".join(f"{k}({v})" for k, v in sorted(running.items()))
    return False, f"同时跑 {len(running)} 个实例：{detail}"


def check_ban() -> Tuple[bool, List[str]]:
    """扫共享日志里有没有 tos_violation。"""
    if not os.path.exists(SHARED_LOG):
        return True, []
    hits: List[str] = []
    try:
        with open(SHARED_LOG, encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "tos_violation" in line or "service has been disabled" in line:
                    m = re.search(r"([IWEF])(\d{4}) (\d\d:\d\d:\d\d)", line)
                    stamp = f"{m.group(2)} {m.group(3)}" if m else "?"
                    hits.append(stamp)
    except Exception:
        pass
    return (not hits), sorted(set(hits))


def check_exit_ip() -> Tuple[bool, str]:
    """报出 AI 流量真正走的出口。

    不能拿 cloudflare.com 的 trace 判断 —— 那个域名被分流到下载组（VPS），
    测出来的不是 Google 族走的那条线。正确做法是看活跃连接里 Google 域名的
    实际出口节点，再用节点名反查它属于哪个 IP 族。
    """
    try:
        from scripts.egress_guard import (
            _connections, _proxies, GOOGLE_SUFFIXES, OPENAI_SUFFIXES,
        )
        from collections import Counter

        # 只统计「AI 认证域名」——mtalk.google.com（Chrome 推送）、
        # content-autofill、optimizationguide 这些是浏览器的杂项流量，
        # 混进来只会让"出口分散"变成假警报。
        auth_suffixes = tuple(GOOGLE_SUFFIXES + OPENAI_SUFFIXES)

        def _is_auth_domain(host: str) -> bool:
            return bool(host) and host.endswith(auth_suffixes)

        # chains 的最后一跳有时是策略组名（🚀 BiuBiu），有时是具体节点名
        # （CNIX-美国E05-Gemini）—— 但它们可能是同一个出口。必须先把组
        # 解析成它当前选中的节点，否则会把自己和自己判成"两个出口"。
        proxies_cache = _proxies()

        def _resolve(node: str) -> str:
            seen = set()
            cur = node
            while cur and cur not in seen:
                seen.add(cur)
                p = proxies_cache.get(cur) or {}
                if p.get("type") in ("Selector", "Fallback", "URLTest", "LoadBalance"):
                    nxt = p.get("now")
                    if not nxt:
                        return cur
                    cur = nxt
                else:
                    return cur
            return cur

        tail: Counter = Counter()
        hosts_by_node: Dict[str, List[str]] = {}
        for v in _connections():
            md = v.get("metadata") or {}
            host = str(md.get("host") or "").lower()
            if not _is_auth_domain(host):
                continue
            ch = v.get("chains") or []
            if ch:
                node = _resolve(str(ch[-1]))
                tail[node] += 1
                hosts_by_node.setdefault(node, []).append(host)
        if tail:
            node, n = tail.most_common(1)[0]
            spread = len(tail)
            if spread > 1:
                detail = "、".join(f"{k}({c})" for k, c in tail.most_common(3))
                return False, f"AI 流量分散在 {spread} 个出口：{detail}"
            if "HK" in node or "香港" in node:
                return False, f"AI 流量走香港出口：{node}（{n} 条）"
            return True, f"{node}（{n} 条 AI 连接全部同源）"
    except Exception:
        pass

    # 没有活跃 Google 连接时退化为探针
    try:
        out = subprocess.run(
            ["curl", "-x", "http://127.0.0.1:7897", "-s", "--max-time", "8",
             "https://www.googleapis.com/generate_204", "-o", "/dev/null", "-w", "%{http_code}"],
            capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if out in ("204", "200", "302"):
            return True, f"探针可达（HTTP {out}），无活跃连接可判分组"
        return False, f"Google 探针失败：HTTP {out or '000'}"
    except Exception as e:
        return False, f"出口检测失败: {e}"


def check_clash_rules() -> Tuple[bool, str]:
    """确认 AI 规则还在，没被订阅刷新冲掉。"""
    try:
        from scripts.egress_guard import audit
        r = audit(verbose=False)
        if r.get("ok"):
            return True, "AI 出口规则完整（全部指向正确分组）"
        probs = r.get("problems") or []
        return False, f"规则不完整：{probs[:2]}"
    except Exception as e:
        return False, f"规则检查失败: {e}"


def cmd_status() -> int:
    print("账号封禁状态")
    ok, stamps = check_ban()
    if ok:
        print(f"  {OK} 日志中没有 tos_violation 记录")
    else:
        print(f"  {BAD} 检出封禁记录（{len(stamps)} 处）：")
        for s in stamps[-5:]:
            print(f"      · {s}")
    print()
    print("实例与账号")
    for inst in _instances():
        email = _account_email(inst)
        running = _running_instances().get(inst, 0)
        mark = OK if running else "·"
        print(f"  {mark} {inst:<16} {email:<30} {'运行中(' + str(running) + ' 进程)' if running else '未运行'}")
    return 0 if ok else 1


def cmd_preflight() -> int:
    print("反重力启动前检查")
    print()
    failed = 0

    ok, msg = check_leak()
    print(f"  {OK if ok else BAD} 泄漏    {msg if isinstance(msg, str) else ('无 AI 流量走 DIRECT' if ok else '检出 ' + str(len(msg)) + ' 条走 DIRECT: ' + str(msg[:4]))}")
    failed += 0 if ok else 1

    ok, msg = check_multi_instance()
    print(f"  {OK if ok else BAD} 多开    {msg}")
    failed += 0 if ok else 1

    ok, msg = check_clash_rules()
    print(f"  {OK if ok else BAD} 规则    {msg}")
    failed += 0 if ok else 1

    ok, msg = check_exit_ip()
    print(f"  {OK if ok else BAD} 出口    {msg}")
    failed += 0 if ok else 1

    ok, stamps = check_ban()
    if ok:
        print(f"  {OK} 封禁    无 tos_violation 记录")
    else:
        print(f"  {BAD} 封禁    有账号已被判违规：{stamps[-3:]}")
        failed += 1

    print()
    if failed:
        print(f"{BAD} 有 {failed} 项不合格 —— 现在启动反重力有封号风险，建议先处理。")
        return 1
    print(f"{OK} 全部通过，可以启动。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="反重力启动前检查")
    ap.add_argument("--status", action="store_true", help="只看账号封禁状态与实例列表")
    args = ap.parse_args()
    return cmd_status() if args.status else cmd_preflight()


if __name__ == "__main__":
    raise SystemExit(main())
