#!/usr/bin/env python3
"""
Automated Clash Verge node probe & cleaner for CNIX.yaml-清选 (RPHP2rKxKDTD).

Tests candidate nodes (JP / SG / TW / CA / US) through http://127.0.0.1:7897 for:
  1. Exit IP & Country in {US, JP, SG, TW, CA} & not in DIRTY_EXIT_IPS (38.114.92.97)
  2. Antigravity (antigravity.google + accounts.google.com/generate_204)
  3. Gemini App / Web (gemini.google.com + generativelanguage.googleapis.com)
  4. Codex / OpenAI (api.openai.com/v1/models + chatgpt.com)

With --apply, writes passing nodes into VERIFIED_US_NODES in sI0DYry28S5Z.js,
validates with Node.js vm, reloads Clash Verge, and locks the fastest clean node.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import http.client
import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

MIHOMO_SOCK = "/var/run/clash-verge-service/users/501/verge-mihomo.sock"
PROXY_URL = "http://127.0.0.1:7897"
GROUP_NAME = "🚀 节点选择"
SCRIPT_PATH = os.environ.get(
    "CLASH_SCRIPT_PATH",
    os.path.expanduser("~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/profiles/script.js"),
)
PROFILE_YAML = os.environ.get(
    "CLASH_PROFILE_YAML",
    os.path.expanduser("~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/profiles/profile.yaml"),
)
DIRTY_EXIT_IPS = {"38.114.92.97", "142.252.100.67", "142.252.100.108"}
ALLOWED_COUNTRIES = {"US", "JP", "SG", "TW", "CA"}
BLOCKED_COUNTRIES = {"HK", "CN", "MO", "RU", "IR"}

REGION_BUCKETS = [
    ("JP", re.compile(r"日本|\bJP\b|Japan", re.I)),
    ("SG", re.compile(r"新加坡|狮城|\bSG\b|Singapore", re.I)),
    ("TW", re.compile(r"台湾|台灣|\bTW\b|Taiwan", re.I)),
    ("CA", re.compile(r"加拿大|\bCA\b|Canada", re.I)),
    ("US", re.compile(r"美国|\bUS\b|United States", re.I)),
]


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 10.0):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


def mihomo_request(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 10.0) -> tuple[int, Any]:
    conn = UnixHTTPConnection(MIHOMO_SOCK, timeout=timeout)
    headers = {"Content-Type": "application/json"}
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = raw
        return resp.status, data
    finally:
        conn.close()


def get_group_candidates() -> tuple[str | None, list[str]]:
    status, data = mihomo_request("GET", "/proxies")
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"Mihomo /proxies failed: HTTP {status}")
    proxies = data.get("proxies", {})
    group = proxies.get(GROUP_NAME)
    if not isinstance(group, dict):
        raise RuntimeError(f"Group {GROUP_NAME!r} not found in Mihomo /proxies")
    current = group.get("now")
    candidates = [
        n for n in group.get("all", [])
        if n not in {"DIRECT", "REJECT", "PASS", "COMPATIBLE"}
    ]
    return current, candidates


def switch_group_node(node_name: str) -> None:
    encoded_group = urllib.parse.quote(GROUP_NAME, safe="")
    status, data = mihomo_request("PUT", f"/proxies/{encoded_group}", {"name": node_name})
    if status not in (200, 204):
        raise RuntimeError(f"Failed to switch {GROUP_NAME} -> {node_name}: HTTP {status} {data}")


def test_mihomo_delay(node_name: str, timeout_ms: int = 3500) -> int | None:
    encoded = urllib.parse.quote(node_name, safe="")
    url = urllib.parse.quote("https://www.gstatic.com/generate_204", safe="")
    try:
        status, data = mihomo_request(
            "GET",
            f"/proxies/{encoded}/delay?timeout={timeout_ms}&url={url}",
            timeout=(timeout_ms / 1000.0) + 2.0,
        )
        if status == 200 and isinstance(data, dict) and isinstance(data.get("delay"), int) and data["delay"] > 0:
            return int(data["delay"])
    except Exception:
        pass
    return None


def proxy_fetch(url: str, timeout: float = 6.5) -> tuple[int, str]:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL})
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(4096).decode("utf-8", errors="replace")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read(2048).decode("utf-8", errors="replace") if exc.fp else ""
        return exc.code, body


def check_exit_ip() -> tuple[bool, str, str, str]:
    for url in ("https://ipwho.is/", "https://ipinfo.io/json"):
        try:
            status, body = proxy_fetch(url, timeout=6.5)
            if status != 200:
                continue
            data = json.loads(body)
            ip = str(data.get("ip") or "").strip()
            cc = str(data.get("country_code") or data.get("country") or "").strip().upper()
            isp = str(
                (data.get("connection") or {}).get("isp")
                or data.get("org")
                or ""
            ).strip()
            if ip:
                if cc in BLOCKED_COUNTRIES or cc not in ALLOWED_COUNTRIES:
                    return False, ip, cc, f"禁区/非目标({cc})"
                if ip in DIRTY_EXIT_IPS:
                    return False, ip, cc, f"脏IP({ip})"
                return True, ip, cc, isp or cc
        except Exception:
            continue
    return False, "-", "-", "IP查询超时"


def check_antigravity() -> tuple[bool, str]:
    try:
        s1, _ = proxy_fetch("https://antigravity.google", timeout=6.5)
        s2, _ = proxy_fetch("https://accounts.google.com/generate_204", timeout=6.5)
        if s1 in (200, 301, 302) and s2 in (200, 204):
            return True, f"{s1}/{s2}"
        return False, f"HTTP {s1}/{s2}"
    except Exception as exc:
        return False, f"超时({type(exc).__name__})"


def check_gemini() -> tuple[bool, str]:
    try:
        s1, b1 = proxy_fetch("https://gemini.google.com", timeout=6.5)
        if s1 not in (200, 301, 302) or "not available in your country" in b1.lower():
            return False, f"gemini={s1}"
        s2, _ = proxy_fetch("https://generativelanguage.googleapis.com", timeout=6.5)
        if s2 in (200, 301, 302, 400, 403, 404):
            return True, f"{s1}/{s2}"
        return False, f"api={s2}"
    except Exception as exc:
        return False, f"超时({type(exc).__name__})"


def check_codex() -> tuple[bool, str]:
    try:
        s1, _ = proxy_fetch("https://api.openai.com/v1/models", timeout=6.5)
        s2, _ = proxy_fetch("https://chatgpt.com", timeout=6.5)
        if s1 in (200, 401) and s2 in (200, 301, 302, 403):
            if s2 == 403:
                return True, f"API={s1}(CF403)"
            return True, f"{s1}/{s2}"
        return False, f"API={s1}/Web={s2}"
    except Exception as exc:
        return False, f"超时({type(exc).__name__})"


def probe_one_node(name: str, delay: int) -> dict[str, Any]:
    switch_group_node(name)
    time.sleep(0.2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_ip = pool.submit(check_exit_ip)
        f_ag = pool.submit(check_antigravity)
        f_gm = pool.submit(check_gemini)
        f_cx = pool.submit(check_codex)
        ip_ok, ip, cc, ip_note = f_ip.result()
        ag_ok, ag_note = f_ag.result()
        gm_ok, gm_note = f_gm.result()
        cx_ok, cx_note = f_cx.result()

    all_ok = ip_ok and ag_ok and gm_ok and cx_ok
    return {
        "name": name,
        "delay": delay,
        "ip_ok": ip_ok,
        "ip": ip,
        "cc": cc,
        "ip_note": ip_note,
        "ag_ok": ag_ok,
        "ag_note": ag_note,
        "gm_ok": gm_ok,
        "gm_note": gm_note,
        "cx_ok": cx_ok,
        "cx_note": cx_note,
        "all_ok": all_ok,
    }


def update_script_whitelist(passing_nodes: list[str]) -> None:
    text = open(SCRIPT_PATH, encoding="utf-8").read()
    replacement = f"const VERIFIED_US_NODES = {json.dumps(passing_nodes, ensure_ascii=False)};"
    new_text, count = re.subn(
        r"const VERIFIED_US_NODES = \[[^\]]*\];",
        replacement,
        text,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"Could not find VERIFIED_US_NODES in {SCRIPT_PATH}")
    with open(SCRIPT_PATH, "w", encoding="utf-8") as f:
        f.write(new_text)


def dry_run_node_vm() -> None:
    js = r"""
const fs = require('fs');
const vm = require('vm');
const yamlText = fs.readFileSync(process.argv[1], 'utf8');
const scriptText = fs.readFileSync(process.argv[2], 'utf8');
const proxies = [];
for (const line of yamlText.split(/\r?\n/)) {
  const m = line.match(/^- name:\s*(.+)$/);
  if (m) proxies.push({ name: m[1].trim() });
}
const ctx = { console, Set, Map, Array, String, RegExp };
vm.createContext(ctx);
vm.runInContext(scriptText, ctx);
const out = ctx.main({ proxies, rules: [] }, 'CNIX.yaml-清选');
console.log(JSON.stringify({
  ipv6: out.ipv6,
  kept: out.proxies.length,
  first: out.proxies[0] && out.proxies[0].name,
  groups: out['proxy-groups'].map(g => `${g.name}:${g.proxies.length}`)
}));
"""
    res = subprocess.run(
        ["node", "-e", js, PROFILE_YAML, SCRIPT_PATH],
        capture_output=True,
        text=True,
        check=True,
    )
    print(f"[dry-run] {res.stdout.strip()}")


def select_candidates_by_region(alive: list[tuple[str, int]], limit_per_region: int, include_us: bool) -> list[tuple[str, int]]:
    if limit_per_region <= 0:
        return sorted(alive, key=lambda x: x[1])
    buckets: dict[str, list[tuple[str, int]]] = {code: [] for code, _ in REGION_BUCKETS}
    for name, delay in sorted(alive, key=lambda x: x[1]):
        for code, regex in REGION_BUCKETS:
            if regex.search(name):
                if code == "US" and not include_us:
                    break
                if len(buckets[code]) < limit_per_region:
                    buckets[code].append((name, delay))
                break
    selected: list[tuple[str, int]] = []
    for code, _ in REGION_BUCKETS:
        selected.extend(buckets[code])
    return sorted(selected, key=lambda x: x[1])


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe and clean CNIX.yaml-清选 nodes")
    parser.add_argument("--apply", action="store_true", help="Write passing nodes to sI0DYry28S5Z.js and reload Clash Verge")
    parser.add_argument("--limit-per-region", type=int, default=6, help="Max alive nodes to probe per region (default: 6)")
    parser.add_argument("--include-us", action="store_true", help="Also probe US nodes (skipped by default since B-line US all hit 38.114.92.97)")
    args = parser.parse_args()

    original_node, candidates = get_group_candidates()
    print(f"当前分组: {GROUP_NAME} | 候选节点数: {len(candidates)} | 原选中: {original_node}")

    alive: list[tuple[str, int]] = []
    dead: list[str] = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(test_mihomo_delay, name): name for name in candidates}
        for fut in as_completed(futures):
            name = futures[fut]
            delay = fut.result()
            if delay is not None:
                alive.append((name, delay))
            else:
                dead.append(name)

    print(f"阶段1并发快筛: 存活 {len(alive)} 个, 超时/死节点 {len(dead)} 个")
    to_probe = select_candidates_by_region(alive, args.limit_per_region, args.include_us)
    print(f"阶段2实测抽样: {len(to_probe)} 个 (每区最多 {args.limit_per_region} 个, include_us={args.include_us})")

    results: list[dict[str, Any]] = []
    for name, delay in to_probe:
        try:
            r = probe_one_node(name, delay)
        except Exception as exc:
            print(f"[SKIP] {name} ({delay}ms) | {exc}")
            continue
        results.append(r)
        mark = "PASS" if r["all_ok"] else "FAIL"
        print(f"[{mark}] {name} ({delay}ms) | IP={r['ip']}({r['cc']}) {r['ip_note']} | AG={r['ag_note']} | GM={r['gm_note']} | Codex={r['cx_note']}")

    passing = [r["name"] for r in results if r["all_ok"]]
    print(f"\n汇总: 全绿可用节点 {len(passing)} 个: {passing}")

    if args.apply:
        if not passing:
            print("ERROR: 无全绿节点，拒绝写入 VERIFIED_US_NODES！", file=sys.stderr)
            if original_node and original_node in candidates:
                switch_group_node(original_node)
            return 2
        update_script_whitelist(passing)
        dry_run_node_vm()
        subprocess.run(["pkill", "-x", "clash-verge"], check=False)
        for _ in range(15):
            if subprocess.run(["pgrep", "-x", "clash-verge"], capture_output=True).returncode != 0:
                break
            time.sleep(0.3)
        subprocess.run(["open", "-a", "/Applications/Clash Verge.app"], check=True)
        for _ in range(25):
            try:
                _, new_cands = get_group_candidates()
                if passing[0] in new_cands:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        switch_group_node(passing[0])
        print(f"已写入白名单并锁定最优节点: {passing[0]}")

    return 0 if passing else 1


if __name__ == "__main__":
    raise SystemExit(main())
