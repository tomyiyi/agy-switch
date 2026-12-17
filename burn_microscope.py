#!/usr/bin/env python3
"""
AGY Switch — 烧额归因显微镜（Burn Microscope）与 5h 滑动释放引擎

安全红线（100% 遵守）：
- 纯本地只读流式解析当前隔离实例下的 `transcript.jsonl` 与本地 MCP 配置；
- 0 外网请求、0 Google API 调用、0 客户端注入、0 跨实例软链。

核心加权烧额公式（WBU, Weighted Burn Units）：
  WBU = M_tier * (1.0 * input + 1.25 * cache_create + 0.10 * cache_read + 5.0 * output_total)
"""

from __future__ import annotations

import datetime
import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# 5h 滑动窗口长度（秒）
WINDOW_5H_SEC = 5 * 3600
# 真实活跃判定窗口（10 分钟内有写入才视为用户在岗，防离座误报）
ACTIVE_WORKING_SEC = 600
# Prompt Cache TTL（5 分钟 = 300s），4m15s (255s) 进入琥珀预警态
CACHE_TTL_SEC = 300
CACHE_TTL_WARN_SEC = 255
CACHE_WARM_CONTEXT_THRESHOLD = 60_000

# 默认 5h 窗口 WBU 预算参考（G4/Pro 起步 4_000_000，允许本地校准覆盖）
DEFAULT_5H_WBU_BUDGET = 4_000_000.0
# 未来时间戳容忍偏差（秒）
FUTURE_TS_TOLERANCE_SEC = 60.0

# 默认模型档位系数 M_tier（按词边界/连字符段匹配，避免 "gemini" 误命中 "mini"）
MODEL_TIER_RULES: List[Tuple[Tuple[str, ...], float, str]] = [
    (("opus", "ultra"), 3.2, "heavy"),
    (("neon-high", "pro-high", "high", "o1", "o3", "thinking", "reasoner"), 2.8, "heavy"),
    (("flash-lite", "lite", "nano"), 0.25, "light"),
    (("flash", "haiku", "mini"), 0.35, "light"),
    (("neon-medium", "sonnet", "pro", "medium", "gpt-4o", "gpt-5"), 1.0, "standard"),
]


def _model_matches_keyword(model_lower: str, kw: str) -> bool:
    if "-" in kw:
        return kw in model_lower
    tokens = [t for t in re.split(r"[^a-z0-9]+", model_lower) if t]
    return kw in tokens


def model_tier_info(
    model_name: str,
    overrides: Optional[Dict[str, float]] = None,
) -> Tuple[float, str]:
    """根据模型名返回 (M_tier, tier_label)。支持本地校准系数覆盖。"""
    m = (model_name or "").strip().lower()
    if overrides and m in overrides:
        val = max(0.1, float(overrides[m]))
        lbl = "heavy" if val >= 2.0 else ("light" if val <= 0.5 else "standard")
        return val, lbl
    for keywords, mult, lbl in MODEL_TIER_RULES:
        if any(_model_matches_keyword(m, k) for k in keywords):
            return mult, lbl
    return 1.0, "standard"


def compute_wbu(
    input_tokens: int = 0,
    cache_create_tokens: int = 0,
    cache_read_tokens: int = 0,
    output_tokens: int = 0,
    model_name: str = "",
    tier_overrides: Optional[Dict[str, float]] = None,
) -> float:
    """计算单次模型响应的加权烧额单位（WBU）。"""
    m_tier, _ = model_tier_info(model_name, tier_overrides)
    raw = (
        1.0 * max(0, int(input_tokens))
        + 1.25 * max(0, int(cache_create_tokens))
        + 0.10 * max(0, int(cache_read_tokens))
        + 5.0 * max(0, int(output_tokens))
    )
    return round(m_tier * raw, 2)


def _parse_ts(raw: Any) -> Optional[float]:
    """解析 ISO8601 或 Unix 时间戳为 epoch 秒。"""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val > 1e12:
            val /= 1000.0
        return val if val > 0 else None
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        try:
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except Exception:
            return None
    return None


def _extract_media_count(rec: Dict[str, Any]) -> int:
    """识别记录中携带的图片/截图/多媒体块数量。"""
    count = 0
    media = rec.get("media")
    if isinstance(media, list):
        count += len(media)
    elif isinstance(media, dict) and media:
        count += 1
    attachments = rec.get("attachments")
    if isinstance(attachments, list):
        for item in attachments:
            if isinstance(item, dict):
                mt = str(item.get("mime_type") or item.get("media_type") or item.get("type") or "").lower()
                if "image" in mt or "png" in mt or "jpeg" in mt or "webp" in mt:
                    count += 1
    content = rec.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                bt = str(block.get("type") or "").lower()
                if bt in ("image", "image_url") or "media_type" in block or "base64" in str(block.get("source", "")):
                    count += 1
    return count


def _extract_token_fields(rec: Dict[str, Any]) -> Tuple[int, int, int, int, bool]:
    """从 Antigravity 或 Anthropic/OpenAI 兼容记录提取 (inp, cache_create, cache_read, out, explicit_cc)。"""
    usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else {}
    inp = int(rec.get("input_tokens") or usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    cc_raw = (
        rec.get("cache_creation_tokens")
        if rec.get("cache_creation_tokens") is not None
        else rec.get("cache_creation_input_tokens")
    )
    if cc_raw is None:
        cc_raw = usage.get("cache_creation_input_tokens")
    explicit_cc = cc_raw is not None
    cc = int(cc_raw or 0)
    cr = int(
        rec.get("cache_read_tokens")
        or rec.get("cache_read_input_tokens")
        or usage.get("cache_read_input_tokens")
        or usage.get("cached_tokens")
        or 0
    )
    out = int(
        rec.get("output_tokens")
        or usage.get("output_tokens")
        or usage.get("completion_tokens")
        or 0
    )
    thinking_tok = int(rec.get("thinking_tokens") or usage.get("thinking_tokens") or 0)
    if thinking_tok > 0 and out < thinking_tok:
        out += thinking_tok
    return max(0, inp), max(0, cc), max(0, cr), max(0, out), explicit_cc


def _is_planner_event(rec: Dict[str, Any]) -> bool:
    t = str(rec.get("type") or "").upper()
    role = str(rec.get("role") or "").lower()
    if t == "PLANNER_RESPONSE" or role == "assistant":
        return True
    return any(k in rec for k in ("input_tokens", "output_tokens", "cache_read_tokens", "usage")) and t != "CHECKPOINT"


def _is_user_event(rec: Dict[str, Any]) -> bool:
    t = str(rec.get("type") or "").upper()
    role = str(rec.get("role") or "").lower()
    return t == "USER_INPUT" or role == "user"


def _is_checkpoint_event(rec: Dict[str, Any]) -> bool:
    t = str(rec.get("type") or "").upper()
    return t == "CHECKPOINT"


def compute_rolling_5h_release(
    events: List[Tuple[float, float]],
    now_ts: float,
    window_budget_wbu: float = DEFAULT_5H_WBU_BUDGET,
    cluster_window_sec: int = 900,
) -> Dict[str, Any]:
    """计算 5h 滑动释放预告：下一波何时滑出、释放多少 WBU 与百分比。"""
    cutoff = now_ts - WINDOW_5H_SEC
    in_win = sorted((ts, wbu) for ts, wbu in events if ts >= cutoff and wbu > 0)
    if not in_win:
        return {
            "has_pending_release": False,
            "next_release_in_min": 0,
            "next_release_wbu": 0.0,
            "next_release_pct": 0.0,
            "next_release_origin_hm": "",
            "summary": "过去 5h 无高耗波峰，窗口充裕",
            "buckets": [],
        }

    first_ts = in_win[0][0]
    wave_end = first_ts + cluster_window_sec
    wave_wbu = sum(w for ts, w in in_win if ts <= wave_end)
    next_in_sec = max(0.0, (first_ts + WINDOW_5H_SEC) - now_ts)
    next_in_min = int(round(next_in_sec / 60.0))
    budget = max(1.0, float(window_budget_wbu))
    wave_pct = min(100.0, round(wave_wbu / budget * 100.0, 1))

    origin_dt = datetime.datetime.fromtimestamp(first_ts).astimezone()
    origin_hm = origin_dt.strftime("%H:%M")

    # 按 30 分钟汇总未来释放队列（最多 10 桶）
    bucket_map: Dict[int, float] = {}
    for ts, wbu in in_win:
        rem_min = max(0, int((ts + WINDOW_5H_SEC - now_ts) // 60))
        b_idx = (rem_min // 30) * 30
        bucket_map[b_idx] = bucket_map.get(b_idx, 0.0) + wbu
    buckets = [
        {
            "in_min_start": b,
            "in_min_end": b + 30,
            "wbu": round(w, 1),
            "pct": min(100.0, round(w / budget * 100.0, 1)),
        }
        for b, w in sorted(bucket_map.items())
    ]

    if next_in_min <= 1:
        summary = f"即将有 {origin_hm} 那波操作滑出 5h 窗口，预计立刻回血 +{wave_pct:.0f}%"
    else:
        summary = f"再过 {next_in_min} 分钟，{origin_hm} 那波操作将滑出 5h 窗口，预计回血 +{wave_pct:.0f}%"

    return {
        "has_pending_release": True,
        "next_release_in_min": next_in_min,
        "next_release_wbu": round(wave_wbu, 1),
        "next_release_pct": wave_pct,
        "next_release_origin_hm": origin_hm,
        "summary": summary,
        "buckets": buckets,
    }


def analyze_transcript_streams(
    streams: Iterable[Tuple[str, Iterable[Dict[str, Any]]]],
    *,
    now_ts: Optional[float] = None,
    mcp_schema_tokens: int = 0,
    window_budget_wbu: float = DEFAULT_5H_WBU_BUDGET,
    tier_overrides: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """对一组会话记录流执行 5h 烧额归因分析。纯函数，便于单测与真实文件复用。"""
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - WINDOW_5H_SEC

    total_wbu = 0.0
    total_turns = 0
    total_user_turns = 0
    wbu_events: List[Tuple[float, float]] = []
    seen_event_keys = set()
    skipped_future_events = 0
    skipped_duplicate_events = 0

    # 5 桶归因累计
    cache_cliff_wbu = 0.0
    cache_cliff_count = 0
    max_pause_sec = 0.0

    tool_snowball_wbu = 0.0
    max_tool_burst = 0
    large_tool_outputs = 0
    tool_counter: Counter = Counter()

    mcp_tax_wbu = 0.0
    image_residency_wbu = 0.0
    active_images_peak = 0
    image_replay_turns = 0

    model_premium_wbu = 0.0
    heavy_turns = 0
    high_output_turns = 0

    # 最新活跃会话快照（用于 Cache TTL 温热灯 & 压缩拐点输入）
    latest_event_ts = 0.0
    latest_context_tokens = 0
    latest_recent_tool_deltas: List[int] = []
    latest_active_images = 0
    latest_had_cache_miss = False
    latest_session_id = ""

    for session_id, records in streams:
        prev_planner_ts: Optional[float] = None
        burst_depth = 0
        burst_wbu_acc = 0.0
        session_images = 0
        session_tool_deltas: List[int] = []
        session_last_ts = 0.0
        session_last_ctx = 0
        session_last_miss = False
        pending_large_tool_chars = 0

        for rec in records:
            if not isinstance(rec, dict):
                continue
            ts = _parse_ts(rec.get("created_at") or rec.get("timestamp") or rec.get("ts"))
            if ts is None:
                continue
            # 过滤未来时间戳（时钟异常或合成脏数据），严禁污染 5h 滑动窗
            if ts > now + FUTURE_TS_TOLERANCE_SEC:
                skipped_future_events += 1
                continue

            in_5h = ts >= cutoff

            if _is_checkpoint_event(rec):
                session_images = 0
                burst_depth = 0
                burst_wbu_acc = 0.0
                continue

            if _is_user_event(rec):
                if in_5h:
                    total_user_turns += 1
                burst_depth = 0
                burst_wbu_acc = 0.0
                media_n = _extract_media_count(rec)
                if media_n > 0:
                    session_images += media_n
                continue

            # 非 PLANNER 的 GENERIC/tool_result：检查大工具输出和图片附件
            if not _is_planner_event(rec):
                media_n = _extract_media_count(rec)
                if media_n > 0:
                    session_images += media_n
                content = rec.get("content")
                if isinstance(content, str) and len(content) > 4000:
                    pending_large_tool_chars += len(content)
                    if in_5h:
                        large_tool_outputs += 1
                continue

            # PLANNER_RESPONSE / assistant 事件
            inp, cc, cr, out, explicit_cc = _extract_token_fields(rec)
            # 事件去重：防止同一 step/时间戳在日志重放或重复流中被双倍计入
            dedup_key = (
                session_id,
                rec.get("step_index"),
                round(ts, 3),
                inp,
                cc,
                cr,
                out,
            )
            if dedup_key in seen_event_keys:
                skipped_duplicate_events += 1
                continue
            seen_event_keys.add(dedup_key)
            model = str(rec.get("model") or "")
            m_tier, tier_lbl = model_tier_info(model, tier_overrides)

            pause_sec = (ts - prev_planner_ts) if prev_planner_ts is not None else 0.0
            prev_planner_ts = ts

            # 若日志无显式 cache_creation 字段，基于 5 分钟 TTL 断崖或冷启动重建推断
            inferred_miss = False
            if not explicit_cc:
                total_in = inp + cr
                if (pause_sec > CACHE_TTL_SEC and inp >= 20_000) or (
                    inp >= 20_000 and cr == 0
                ) or (
                    inp >= 20_000 and total_in > 0 and (inp / float(total_in)) > 0.25
                ):
                    cc = inp
                    inp = 0
                    inferred_miss = True
            else:
                if cc >= 20_000 or (pause_sec > CACHE_TTL_SEC and cc > 5_000):
                    inferred_miss = True

            wbu = compute_wbu(inp, cc, cr, out, model, tier_overrides)
            ctx_now = inp + cc + cr
            session_last_ts = ts
            session_last_ctx = ctx_now
            session_last_miss = inferred_miss

            # 统计工具调用爆发深度
            tcs = rec.get("tool_calls")
            if isinstance(tcs, list):
                for tc in tcs:
                    if isinstance(tc, dict) and tc.get("name"):
                        if in_5h:
                            tool_counter[str(tc["name"])] += 1

            # 近似记录每轮新增工具输出 token
            delta_tok = max(0, pending_large_tool_chars // 4)
            session_tool_deltas.append(delta_tok)
            if len(session_tool_deltas) > 6:
                session_tool_deltas = session_tool_deltas[-6:]
            pending_large_tool_chars = 0

            if not in_5h:
                continue

            total_turns += 1
            total_wbu += wbu
            wbu_events.append((ts, wbu))

            # 1) Cache 断崖税：相比 0.10x 命中的超额 1.15x 成本
            if inferred_miss and cc > 0:
                cliff_extra = m_tier * 1.15 * cc
                cache_cliff_wbu += cliff_extra
                cache_cliff_count += 1
                if pause_sec > max_pause_sec:
                    max_pause_sec = pause_sec

            # 2) 工具滚雪球税：单次用户指令下连续 >8 轮内部循环或大工具返回重放
            burst_depth += 1
            burst_wbu_acc += wbu
            if burst_depth > max_tool_burst:
                max_tool_burst = burst_depth
            if burst_depth > 8:
                tool_snowball_wbu += wbu * 0.65
            elif delta_tok > 1000:
                tool_snowball_wbu += m_tier * delta_tok * 0.5

            # 3) MCP 固定底噪税
            if mcp_schema_tokens > 0:
                # 命中缓存按 0.10x，重建按 1.25x
                mcp_factor = 1.25 if inferred_miss else 0.10
                mcp_tax_wbu += m_tier * mcp_schema_tokens * mcp_factor

            # 4) 多图滞留税
            if session_images > 0:
                if session_images > active_images_peak:
                    active_images_peak = session_images
                image_replay_turns += 1
                img_factor = 1.25 if inferred_miss else 0.10
                image_residency_wbu += m_tier * session_images * 2000.0 * img_factor

            # 5) 重型模型/高输出溢价
            if m_tier > 1.0:
                heavy_turns += 1
                model_premium_wbu += wbu * ((m_tier - 1.0) / m_tier)
            if out >= 3000:
                high_output_turns += 1
                model_premium_wbu += m_tier * (out * 2.5)

        if session_last_ts >= latest_event_ts:
            latest_event_ts = session_last_ts
            latest_context_tokens = session_last_ctx
            latest_recent_tool_deltas = list(session_tool_deltas[-3:])
            latest_active_images = session_images
            latest_had_cache_miss = session_last_miss
            latest_session_id = session_id

    # 归一化 5 桶（让占比之和易于可视化）
    raw_buckets = [
        {
            "key": "cache_cliff",
            "label": "Cache 断崖税",
            "wbu": round(cache_cliff_wbu, 1),
            "evidence": (
                f"{cache_cliff_count} 次缓存重建（最长停顿 {int(max_pause_sec // 60)}m{int(max_pause_sec % 60)}s）"
                if cache_cliff_count > 0
                else "无 5 分钟停顿击穿"
            ),
            "action_hint": "停顿超 5 分钟后优先 /compact 或新开会话",
            "action_id": "copy_compact",
        },
        {
            "key": "tool_snowball",
            "label": "工具滚雪球税",
            "wbu": round(tool_snowball_wbu, 1),
            "evidence": (
                f"最高连续 {max_tool_burst} 轮工具循环 · {large_tool_outputs} 次大输出"
                + (f"（Top: {', '.join(k for k, _ in tool_counter.most_common(2))}）" if tool_counter else "")
            ),
            "action_hint": "保持 rtk 截断并及时在 75K 拐点压缩",
            "action_id": "copy_compact",
        },
        {
            "key": "mcp_tax",
            "label": "MCP 底噪税",
            "wbu": round(mcp_tax_wbu, 1),
            "evidence": (
                f"当前常驻 MCP 约 {mcp_schema_tokens / 1000.0:.1f}K/轮 × {total_turns} 轮"
                if mcp_schema_tokens > 0
                else "已处于低底噪状态"
            ),
            "action_hint": "一键切换 Eco-Code 模式压低至 <6K/轮",
            "action_id": "switch_eco_code",
        },
        {
            "key": "image_residency",
            "label": "多图滞留税",
            "wbu": round(image_residency_wbu, 1),
            "evidence": (
                f"峰值 {active_images_peak} 张截图在上下文滞留重放 {image_replay_turns} 轮"
                if active_images_peak > 0
                else "无截图滞留"
            ),
            "action_hint": "发完截图核验后立刻 /compact 清图",
            "action_id": "copy_compact",
        },
        {
            "key": "model_premium",
            "label": "重型模型/思考溢价",
            "wbu": round(model_premium_wbu, 1),
            "evidence": (
                f"重型模型 {heavy_turns} 轮 · 高输出(>3K) {high_output_turns} 轮"
                if (heavy_turns > 0 or high_output_turns > 0)
                else "模型档位均衡"
            ),
            "action_hint": "长文档/调研分流至本机 Gemini App",
            "action_id": "offload_gemini",
        },
    ]

    bucket_sum = sum(b["wbu"] for b in raw_buckets)
    for b in raw_buckets:
        b["share_pct"] = round((b["wbu"] / bucket_sum) * 100.0, 1) if bucket_sum > 0 else 0.0
    buckets_sorted = sorted(raw_buckets, key=lambda x: x["wbu"], reverse=True)
    top_bucket = buckets_sorted[0] if buckets_sorted and buckets_sorted[0]["wbu"] > 0 else None

    if top_bucket:
        top_culprit_summary = f"头号元凶：{top_bucket['label']}（占 {top_bucket['share_pct']:.0f}%）· {top_bucket['evidence']}"
    else:
        top_culprit_summary = "过去 5h 烧额平稳，暂无异常消耗源"

    # 真实活跃防误报
    elapsed_since_last = max(0.0, now - latest_event_ts) if latest_event_ts > 0 else 999999.0
    is_actively_working = latest_event_ts > 0 and elapsed_since_last <= ACTIVE_WORKING_SEC

    # Cache 5 分钟 TTL 温热灯
    if latest_context_tokens <= CACHE_WARM_CONTEXT_THRESHOLD or latest_event_ts <= 0:
        cache_ttl_state = "light"
        cache_ttl_remain_sec = 0
        cache_ttl_label = "轻量上下文"
    elif elapsed_since_last < CACHE_TTL_WARN_SEC:
        cache_ttl_state = "warm"
        cache_ttl_remain_sec = int(CACHE_TTL_SEC - elapsed_since_last)
        cache_ttl_label = f"缓存热命中（{cache_ttl_remain_sec}s）"
    elif elapsed_since_last < CACHE_TTL_SEC:
        cache_ttl_state = "expiring"
        cache_ttl_remain_sec = int(CACHE_TTL_SEC - elapsed_since_last)
        cache_ttl_label = f"{cache_ttl_remain_sec}s 后缓存过期"
    else:
        cache_ttl_state = "cold"
        cache_ttl_remain_sec = 0
        cache_ttl_label = "缓存已冷却（建议 /compact）"

    budget = max(1.0, float(window_budget_wbu))
    has_data = total_turns > 0
    used_pct_5h = min(100.0, round(total_wbu / budget * 100.0, 1)) if has_data else 0.0
    remain_pct_5h = max(0.0, round(100.0 - used_pct_5h, 1)) if has_data else 100.0
    rolling = compute_rolling_5h_release(wbu_events, now, window_budget_wbu=budget)

    # 仅在用户在岗且有真实日志且余量 <= 20% 时才拉响防误报低额警报
    should_alert_low_quota = bool(has_data and is_actively_working and remain_pct_5h <= 20.0)

    return {
        "ok": True,
        "schema_version": "burn_microscope_v2",
        "is_estimated": True,
        "data_status": "ok" if has_data else "no_logs",
        "budget_source": "custom_or_calibrated" if abs(budget - DEFAULT_5H_WBU_BUDGET) > 1.0 else "default_4m",
        "skipped_future_events": skipped_future_events,
        "skipped_duplicate_events": skipped_duplicate_events,
        "analyzed_at": datetime.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "window_sec": WINDOW_5H_SEC,
        "total_wbu_5h": round(total_wbu, 1),
        "window_budget_wbu": round(budget, 1),
        "used_pct_5h": used_pct_5h,
        "remain_pct_5h": remain_pct_5h,
        "turns_5h": total_turns,
        "user_turns_5h": total_user_turns,
        "top_culprit": top_bucket["key"] if top_bucket else "none",
        "top_culprit_summary": top_culprit_summary,
        "buckets": buckets_sorted,
        "rolling_release": rolling,
        "activity": {
            "is_actively_working": is_actively_working,
            "idle_sec": int(elapsed_since_last) if latest_event_ts > 0 else None,
            "should_alert_low_quota": should_alert_low_quota,
            "suppress_reason": "" if is_actively_working else "最近 10 分钟无写入（离座/空闲），已静默低额弹窗",
        },
        "cache_ttl": {
            "state": cache_ttl_state,
            "remain_sec": cache_ttl_remain_sec,
            "label": cache_ttl_label,
            "context_tokens": latest_context_tokens,
            "latest_session_id": latest_session_id,
        },
        "compact_inputs": {
            "context_tokens": latest_context_tokens,
            "recent_tool_deltas": latest_recent_tool_deltas,
            "active_images": latest_active_images,
            "had_cache_miss": latest_had_cache_miss,
            "cache_ttl_state": cache_ttl_state,
        },
    }


def _iter_jsonl_file(path: Path) -> Iterable[Dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        yield obj
                except Exception:
                    continue
    except OSError:
        return


def collect_instance_transcript_paths(
    instance_dir: Path,
    *,
    now_ts: Optional[float] = None,
    lookback_sec: int = WINDOW_5H_SEC + 3600,
    max_files: int = 24,
) -> List[Path]:
    """收集指定隔离实例下最近活跃的 transcript.jsonl 文件（纯只读）。"""
    brain_dir = instance_dir / ".gemini" / "antigravity" / "brain"
    if not brain_dir.is_dir():
        return []
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - lookback_sec
    candidates: List[Tuple[float, Path]] = []
    try:
        for child in brain_dir.iterdir():
            if not child.is_dir():
                continue
            p = child / ".system_generated" / "logs" / "transcript.jsonl"
            if not p.is_file():
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if mtime >= cutoff:
                candidates.append((mtime, p))
    except OSError:
        return []
    candidates.sort(key=lambda x: x[0], reverse=True)
    return [p for _, p in candidates[:max_files]]


def detect_most_recent_instance_id(instances_root: Path) -> str:
    """当进程表未识别到活跃账号时，按 transcript.jsonl 最新写入时间推断当前活跃隔离账号。"""
    if not instances_root.is_dir():
        return ""
    best_mtime = 0.0
    best_id = ""
    try:
        for inst in instances_root.iterdir():
            if not inst.is_dir() or inst.name.startswith("."):
                continue
            brain_dir = inst / ".gemini" / "antigravity" / "brain"
            if not brain_dir.is_dir():
                continue
            for conv in brain_dir.iterdir():
                tp = conv / ".system_generated" / "logs" / "transcript.jsonl"
                if not tp.is_file():
                    continue
                try:
                    mt = tp.stat().st_mtime
                except OSError:
                    continue
                if mt > best_mtime:
                    best_mtime = mt
                    best_id = inst.name
    except OSError:
        return ""
    return best_id


def analyze_instance_burn(
    instance_dir: Path,
    *,
    account_id: str = "",
    now_ts: Optional[float] = None,
    mcp_schema_tokens: int = 0,
    window_budget_wbu: float = DEFAULT_5H_WBU_BUDGET,
    tier_overrides: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """对单个隔离实例运行纯只读 5h 烧额显微镜分析。"""
    paths = collect_instance_transcript_paths(instance_dir, now_ts=now_ts)
    streams = [(p.parent.parent.parent.name, _iter_jsonl_file(p)) for p in paths]
    result = analyze_transcript_streams(
        streams,
        now_ts=now_ts,
        mcp_schema_tokens=mcp_schema_tokens,
        window_budget_wbu=window_budget_wbu,
        tier_overrides=tier_overrides,
    )
    result["account_id"] = account_id or instance_dir.name
    result["scanned_sessions"] = len(paths)
    return result
