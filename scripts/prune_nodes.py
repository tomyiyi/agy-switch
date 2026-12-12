#!/usr/bin/env python3
"""订阅节点瘦身：147 个节点砍到 30 个，只留真正用得到的。

为什么需要单独一个脚本
    订阅每刷新一次就会把节点表恢复成机场给的全量（当前 147 个），
    手动在 GUI 里删的会全部回来。所以清理必须可重复执行：
    刷新订阅 → 跑一次 prune → 30 个节点、策略组成员同步收敛。

保留规则
    1. 五个「美国 B0x IPv6双栈 Gemini」—— AI 出口，绝不能删
    2. 各策略组当前选中的节点 —— 删了组会失去当前项
    3. 每个地区保留前 2 个（B01/B02 这类最优线路），保证换地区还有得选
    4. 兜底组当前链路（IPv6 日本 B01）—— 漏网之鱼靠它

删除规则
    - 实测不可用或极慢的特殊节点（国泰航空 9.4s、美国东部 000、官网 3.8s）
    - 同地区第 3 个及以后的全部

同步
    删节点后必须过滤每个 proxy-group 的 proxies 列表，否则 mihomo 会因为
    引用不存在的成员而拒绝加载（HTTP 400）。空组回退为 DIRECT。

用法
    /opt/homebrew/bin/python3 scripts/prune_nodes.py            # 执行
    /opt/homebrew/bin/python3 scripts/prune_nodes.py --dry-run  # 只看不删
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.egress_guard import CLASH_DIR, _api  # noqa: E402

PROFILE = CLASH_DIR / "clash-verge.yaml"

# 绝对不能删：AI 出口 + 兜底链路
PINNED = {
    "美国 B01 IPv6双栈 Gemini",
    "美国 B05 IPv6双栈 Gemini",
    "美国 B09 IPv6双栈 Gemini",
    "美国 B13 IPv6双栈 Gemini",
    "美国 B17 IPv6双栈 Gemini",
    "IPv6 日本 B01 移动宽带优化",
}

# 实测无实用价值（延迟 >3s 或直接不通）
DEAD = {
    "国泰航空机上Wifi免认证",   # 9.4s
    "美国东部",                 # 000 不通
    "1 官网 tcp.bet",           # 3.8s，机场广告页
}

REGIONS = ["美国", "香港", "台湾", "日本", "新加坡", "加拿大",
           "德国", "法国", "英国", "澳大利亚", "韩国", "印度"]
PER_REGION = 2

BUILTIN = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"}


def _current_choices(groups: list[dict]) -> set[str]:
    """从运行时 API 取各组当前选中的节点名，这些必须保留。"""
    _, data = _api("GET", "/proxies", timeout=5)
    ps = (data or {}).get("proxies") or {}
    out: set[str] = set()
    for g in groups:
        now = (ps.get(g["name"]) or {}).get("now")
        if now:
            out.add(str(now))
    return out


def build_keep(doc: dict) -> tuple[set[str], list[str]]:
    names = [p["name"] for p in doc["proxies"]]
    keep: set[str] = {n for n in PINNED if n in names}
    keep |= _current_choices(doc.get("proxy-groups") or [])
    for r in REGIONS:
        cand = sorted(n for n in names
                      if n.startswith(r + " ") and "Gemini" not in n and n not in DEAD)
        keep |= set(cand[:PER_REGION])
    keep = {n for n in keep if n in names and n not in DEAD}
    dropped = [n for n in names if n not in keep]
    return keep, dropped


def prune(dry_run: bool = False) -> int:
    if not PROFILE.exists():
        raise SystemExit(f"找不到运行时配置: {PROFILE}")

    doc = yaml.safe_load(PROFILE.read_text(encoding="utf-8"))
    before = len(doc["proxies"])
    keep, dropped = build_keep(doc)

    print(f"  节点 {before} → {len(keep)}，删除 {len(dropped)}")
    if dry_run:
        for n in dropped:
            print("    - " + n)
        return 0

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(PROFILE, PROFILE.with_suffix(f".yaml.bak_prune_{stamp}"))

    doc["proxies"] = [p for p in doc["proxies"] if p["name"] in keep]

    gnames = {g["name"] for g in doc["proxy-groups"]}
    for g in doc["proxy-groups"]:
        members = [m for m in (g.get("proxies") or [])
                   if m in keep or m in gnames or m in BUILTIN]
        g["proxies"] = members or ["DIRECT"]

    raw = yaml.dump(doc, allow_unicode=True, sort_keys=False,
                    default_flow_style=False, width=10 ** 9)
    PROFILE.write_text(raw, encoding="utf-8")

    code, _ = _api("PUT", "/configs?force=true", body={"payload": raw}, timeout=30)
    print(f"  重载 HTTP {code}")
    if code != 204:
        bak = PROFILE.with_suffix(f".yaml.bak_prune_{stamp}")
        shutil.copy2(bak, PROFILE)
        raise SystemExit(f"重载失败（{code}），已回滚到 {bak.name}")

    _api("DELETE", "/connections", timeout=8)
    print("  已清空连接强制重连")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印将删除的节点")
    a = ap.parse_args()
    sys.exit(prune(a.dry_run))
