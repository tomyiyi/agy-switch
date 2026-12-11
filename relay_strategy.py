#!/usr/bin/env python3
"""relay_strategy.py — 跨家庭组接力候选策略引擎（零网络 · 纯本地只读）

================================ 设计来源 ================================
本模块吸收三家同赛道开源项目的策略层，并按 AGY Switch 的只读红线重写：

  · zcop/agy-cli-manager
      - quota pool 分组（多个配额池分别判定）
      - ranked account pool（按"更满更健康"排序，而非按名字轮转）
      - 短窗阈值 short_usage_threshold / 刷新失败计数
      - 一次失败 → 一次受管切换 + 一次重试（coordinated failover）
  · hrmasss/antigravity-swap
      - hysteresis 滞回（目标必须明显更空闲，防乒乓）
      - 切换动作级冷却（两次主动切换的最小间隔）
      - consume-first 策略（优先消耗即将重置的配额）
      - best / rotate 分离（容灾用最优，手动切用轮转）
      - quarantine（登录失效应隔离而非反复尝试）
  · pStrikeZ/agy-crew
      - Gemini 池与 Claude/GPT 池分离
      - 每账号并发槽位（parallel）
      - 冷却到 reset 时间，无 reset 时默认 60 分钟

============================== 与它们的不同 ==============================
三家都会**主动调用 Google 的 loadCodeAssist / retrieveUserQuotaSummary** 去
刷新配额。那需要读取 OAuth Token 并用同 IP 并发请求 Google 后端，正是
AGY Switch 明确拒绝的风控高危动作（会触发 VALIDATION_REQUIRED / TOS_VIOLATION）。

因此本模块：
  · 不发起任何网络请求；
  · 不读取、不写入、不解析任何 OAuth Token；
  · 全部配额数字来自已有的本地只读快照（Cockpit 本地缓存 / transcript 统计）；
  · 快照过期即视为「未知」，未知**从不**被当作「可用」。

============================== 用法 ==============================
    from relay_strategy import StrategyConfig, rank_candidates, should_switch

    cfg = StrategyConfig(strategy="consume-first", pool="gemini")
    ranked = rank_candidates(accounts, running_id, cfg)
    decision = should_switch(accounts, running_id, cfg)
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# ---- 配额池字段映射 -------------------------------------------------------
# cockpit_quota 由本仓库只读订阅 Cockpit Tools 的本地 SQLite 快照得来。
GEMINI_POOL_FIELDS = ("g4_neon_pct", "g4_carbon_pct", "g4_flash_pct")
CLAUDE_POOL_FIELDS = ("claude_pct",)

# 快照超过该时长即视为未知（沿用 pick_best_candidates 的历史口径）
QUOTA_STALE_SEC = 4 * 3600

VALID_STRATEGIES = ("balanced", "most-quota", "consume-first", "rotate")
VALID_POOLS = ("gemini", "claude", "all")


@dataclass
class StrategyConfig:
    """策略参数。全部有安全默认值，不传即等同历史行为。"""

    strategy: str = "balanced"
    pool: str = "gemini"

    # 短窗健康阈值：剩余百分比低于此值视为「不健康」，排序时降级
    short_window_threshold: int = 15
    # 连续刷新失败多少次后主动降级该账号（本地计数，不联网）
    refresh_failure_threshold: int = 3

    # 滞回：主动切换时，目标必须比当前账号「多空出」这么多百分点
    hysteresis_pct: int = 10
    # 切换动作级冷却：两次主动切换的最小间隔（秒）
    switch_cooldown_sec: int = 300

    # 无 reset 时间时的默认冷却时长（分钟）
    cooldown_default_min: int = 60

    # 单次接力最多跨几个账号（0 = 每个账号一次）
    max_hops: int = 0

    # 每账号并发槽位
    parallel_per_account: int = 1

    # 每个账号最近的连续刷新失败次数 {account_id: count}
    refresh_failures: Dict[str, int] = field(default_factory=dict)

    def normalized(self) -> "StrategyConfig":
        if self.strategy not in VALID_STRATEGIES:
            self.strategy = "balanced"
        if self.pool not in VALID_POOLS:
            self.pool = "gemini"
        self.short_window_threshold = max(0, min(100, int(self.short_window_threshold)))
        self.hysteresis_pct = max(0, min(100, int(self.hysteresis_pct)))
        self.switch_cooldown_sec = max(0, int(self.switch_cooldown_sec))
        return self


@dataclass
class QuotaReading:
    """一个配额池的只读读数。"""

    used_pct: Optional[float]
    resets_in_min: Optional[int] = None
    age_sec: Optional[float] = None
    source: str = "cockpit_local"

    @property
    def remain_pct(self) -> Optional[float]:
        if self.used_pct is None:
            return None
        return max(0.0, 100.0 - float(self.used_pct))

    @property
    def is_stale(self) -> bool:
        return self.age_sec is not None and self.age_sec > QUOTA_STALE_SEC

    @property
    def is_known(self) -> bool:
        return self.used_pct is not None and not self.is_stale


@dataclass
class RankedCandidate:
    """一个排名后的候选账号。"""

    account_id: str
    label: str
    score: float
    eligible: bool
    reasons: List[str] = field(default_factory=list)
    blocked_reason: str = ""
    quota: Optional[QuotaReading] = None
    family_group: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.account_id,
            "label": self.label,
            "score": round(self.score, 1),
            "eligible": self.eligible,
            "reasons": list(self.reasons),
            "blocked_reason": self.blocked_reason,
            "remain_pct": None if self.quota is None else self.quota.remain_pct,
            "used_pct": None if self.quota is None else self.quota.used_pct,
            "resets_in_min": None if self.quota is None else self.quota.resets_in_min,
            "quota_known": bool(self.quota and self.quota.is_known),
            "quota_age_sec": None if self.quota is None else self.quota.age_sec,
            "quota_stale": bool(self.quota and self.quota.is_stale),
            "family_group": self.family_group,
        }


# ---- 配额读取（纯本地） ---------------------------------------------------

def _safe_int(v) -> Optional[int]:
    try:
        if v is None:
            return None
        return int(v)
    except (TypeError, ValueError):
        return None


def read_quota(cockpit_quota: Optional[dict], pool: str, now_ts: Optional[float] = None) -> Optional[QuotaReading]:
    """从本地只读快照提取指定池的读数。返回 None 表示该池不存在，used_pct=None 表示未知。"""
    if not isinstance(cockpit_quota, dict):
        return None

    now_ts = time.time() if now_ts is None else now_ts
    updated_ts = cockpit_quota.get("updated_ts")
    age: Optional[float] = None
    if updated_ts:
        try:
            age = max(0.0, now_ts - float(updated_ts))
        except (TypeError, ValueError):
            age = None

    if pool == "claude":
        fields: Tuple[str, ...] = CLAUDE_POOL_FIELDS
    elif pool == "gemini":
        fields = GEMINI_POOL_FIELDS
    else:
        fields = GEMINI_POOL_FIELDS + CLAUDE_POOL_FIELDS

    values = [v for v in (_safe_int(cockpit_quota.get(f)) for f in fields) if v is not None]
    if not values:
        return QuotaReading(used_pct=None, resets_in_min=None, age_sec=age)

    # 同一池内多个模型分开计时，取「最大已用」= 最保守估计（余量最小者才决定能否继续跑）
    used = float(max(values))
    return QuotaReading(
        used_pct=used,
        resets_in_min=_safe_int(cockpit_quota.get("g4_reset_in_min")),
        age_sec=age,
    )


# ---- 硬门禁 ---------------------------------------------------------------

def exclusion_reason(acc: dict, running_id: str, active_email: str = "") -> str:
    """返回排除原因；空字符串表示通过门禁。"""
    if not acc.get("logged_in"):
        return "未登录"
    if acc.get("health") == "cooldown":
        return "冷却中"
    if not acc.get("app_exists"):
        return "启动器缺失"
    if acc.get("id") == running_id or acc.get("running"):
        return "当前运行中"
    if acc.get("flagged"):
        return "带风控标记"
    if acc.get("watch_locked"):
        return "48h 观察锁"
    if acc.get("email_mismatch"):
        return "需重登（串号）"
    if acc.get("duplicate_of"):
        return "同邮箱重复实例"
    active_email = (active_email or "").strip().lower()
    if active_email and (acc.get("email") or "").strip().lower() == active_email:
        return "同邮箱（与当前账号共配额）"
    return ""


# ---- 评分 -----------------------------------------------------------------

def _consume_urgency_minutes(acc: dict, quota: Optional[QuotaReading]) -> Optional[int]:
    """估算「周窗口还有多久重置」。本地 transcript 与快照里能拿到的都试一遍。"""
    if quota is not None and quota.resets_in_min is not None:
        return int(quota.resets_in_min)
    for key in ("reset_7d_min", "reset_5h_min"):
        v = _safe_int(acc.get(key))
        if v and v > 0:
            return v
    return None


def score_account(
    acc: dict,
    cfg: StrategyConfig,
    active_group: str = "",
    preferred_group: str = "",
    active_quota: Optional[QuotaReading] = None,
    now_ts: Optional[float] = None,
) -> Tuple[float, List[str], Optional[QuotaReading]]:
    """给单个账号打分（0~100）。只读，不联网。"""
    now_ts = time.time() if now_ts is None else now_ts
    cfg = cfg.normalized()
    reasons: List[str] = []

    quota = read_quota(acc.get("cockpit_quota"), cfg.pool, now_ts)
    remain = quota.remain_pct if quota and quota.is_known else None

    score = 50.0

    # --- 家庭组维度（AGY Switch 独有的差异化能力，权重最高） ---
    grp = (acc.get("family_group") or "").strip().upper()
    if active_group and grp == active_group:
        score -= 10.0
        reasons.append(f"同组兜底({grp})")
    elif grp:
        score += 15.0
        reasons.append(f"跨组({grp})")
    if acc.get("solo_group"):
        score += 8.0
        reasons.append("独享组")
    pref = (preferred_group or "").strip().upper()
    if pref and pref != active_group and grp == pref:
        score += 10.0
        reasons.append(f"项目首选({grp})")

    # --- 配额维度 ---
    if remain is None:
        # 未知配额从不加分：保守按中性处理，且不给"全血"奖励
        reasons.append("配额未知(按中性)")
    else:
        score += remain * 0.40          # 0~40
        if remain >= 90:
            score += 8.0
            reasons.append(f"接近全血({remain:.0f}%)")
        elif remain <= cfg.short_window_threshold:
            score -= 25.0
            reasons.append(f"短窗见底({remain:.0f}%)")
        else:
            reasons.append(f"余量{remain:.0f}%")

    # --- consume-first：即将重置的配额要先用掉，否则过期作废 ---
    if cfg.strategy == "consume-first" and remain is not None:
        reset_min = _consume_urgency_minutes(acc, quota)
        if reset_min is not None and 5 <= reset_min <= 24 * 60 and remain >= 40:
            score += 25.0
            reasons.append(f"周配额 {reset_min // 60}h 后重置，先用")

    # --- 模型能力 ---
    if acc.get("has_gemini4"):
        score += 5.0
        if acc.get("model_tier") == "g38":
            score -= 6.0
            reasons.append("仅 G3.8")
    elif acc.get("model_tier") == "g38":
        score -= 8.0
        reasons.append("仅 G3.8")
    elif acc.get("model_tier") == "unknown":
        score -= 3.0
        reasons.append("模型未探测")

    # --- 负载维度 ---
    turns_5h = _safe_int(acc.get("turns_5h")) or 0
    turns_7d = _safe_int(acc.get("turns_7d")) or 0
    if turns_5h > 0:
        score -= 6.0
        reasons.append("5h 内已用过")
    if turns_7d >= 240:
        score -= 12.0
        reasons.append("周负荷重载")

    # --- 刚切出的账号短时间内别再切回（避免来回抖） ---
    last_out = _safe_int(acc.get("last_switch_out_ts"))
    if last_out and (now_ts - last_out) < 1800:
        score -= 20.0
        reasons.append("刚切出不足 30 分钟")

    # --- 刷新失败计数（本地累计，不联网） ---
    fails = cfg.refresh_failures.get(acc.get("id", ""), 0)
    if fails >= cfg.refresh_failure_threshold:
        score -= 15.0
        reasons.append(f"本地刷新失败 ×{fails}")

    # --- 策略覆盖 ---
    if cfg.strategy == "most-quota" and remain is not None:
        # 把余量权重拉满，弱化其他因子
        score = 40.0 + remain * 0.60
        if active_group and grp == active_group:
            score -= 5.0
    elif cfg.strategy == "rotate":
        # 轮转：越久没用越靠前，几乎不看余量
        last_used = _safe_int(acc.get("last_used_ts")) or 0
        idle_hours = (now_ts - last_used) / 3600.0 if last_used else 999.0
        score = 50.0 + min(idle_hours, 100.0) * 0.4

    score = max(0.0, min(100.0, score))
    return score, reasons, quota


# ---- 排名 -----------------------------------------------------------------

def rank_candidates(
    accounts: List[dict],
    running_id: str,
    cfg: Optional[StrategyConfig] = None,
    preferred_group: str = "",
    include_blocked: bool = True,
) -> List[RankedCandidate]:
    """返回按分数降序的候选列表。include_blocked=False 时只返回可通过门禁的账号。"""
    cfg = (cfg or StrategyConfig()).normalized()
    now_ts = time.time()

    active = next((a for a in accounts if a.get("id") == running_id), None)
    active_group = ((active or {}).get("family_group") or "").strip().upper()
    active_email = ((active or {}).get("email") or "").strip().lower()
    active_quota = read_quota((active or {}).get("cockpit_quota"), cfg.pool, now_ts)

    out: List[RankedCandidate] = []
    for acc in accounts:
        if acc.get("id") == running_id and not include_blocked:
            continue
        blocked = exclusion_reason(acc, running_id, active_email if acc.get("id") != running_id else "")
        score, reasons, quota = score_account(
            acc, cfg, active_group, preferred_group, active_quota, now_ts
        )
        item = RankedCandidate(
            account_id=acc.get("id", ""),
            label=acc.get("label") or acc.get("id", ""),
            score=score if not blocked else 0.0,
            eligible=not blocked,
            reasons=reasons,
            blocked_reason=blocked,
            quota=quota,
            family_group=(acc.get("family_group") or ""),
        )
        if blocked:
            item.reasons = [f"排除：{blocked}"] + reasons
        out.append(item)

    out.sort(key=lambda c: (c.eligible, c.score), reverse=True)
    if not include_blocked:
        out = [c for c in out if c.eligible]
    return out


# ---- 切换决策（滞回 + 冷却） ----------------------------------------------

@dataclass
class Decision:
    should_switch: bool
    target: Optional[RankedCandidate]
    reason: str
    blocked_reason: str = ""
    delta_remain: Optional[float] = None


def should_switch(
    accounts: List[dict],
    running_id: str,
    cfg: Optional[StrategyConfig] = None,
    last_switch_ts: Optional[float] = None,
    preferred_group: str = "",
    emergency: bool = False,
    now_ts: Optional[float] = None,
) -> Decision:
    """判断是否应当切换，以及切给谁。

    emergency=True 表示容灾场景（当前账号直接报错/额度耗尽），此时**豁免**滞回与
    冷却——这正是 antigravity-swap 的语义：主动优化要克制，被动容灾要立刻。
    """
    cfg = (cfg or StrategyConfig()).normalized()
    now_ts = time.time() if now_ts is None else now_ts

    ranked = rank_candidates(accounts, running_id, cfg, preferred_group, include_blocked=False)
    if not ranked:
        return Decision(False, None, "无可用候选", "no_eligible_candidate")

    target = ranked[0]
    active = next((a for a in accounts if a.get("id") == running_id), None)
    active_quota = read_quota((active or {}).get("cockpit_quota"), cfg.pool, now_ts)
    active_remain = active_quota.remain_pct if active_quota and active_quota.is_known else None
    target_remain = target.quota.remain_pct if target.quota and target.quota.is_known else None

    delta: Optional[float] = None
    if active_remain is not None and target_remain is not None:
        delta = target_remain - active_remain

    if emergency:
        return Decision(True, target, "容灾切换（豁免滞回与冷却）", "", delta)

    # 主动切换：先看冷却
    if last_switch_ts and (now_ts - float(last_switch_ts)) < cfg.switch_cooldown_sec:
        wait = int(cfg.switch_cooldown_sec - (now_ts - float(last_switch_ts)))
        return Decision(False, target, f"切换冷却中，还需 {wait}s", "switch_cooldown", delta)

    # 当前账号配额未知时，不主动切换。
    # 未知 ≠ 耗尽：盲目切号会让「一次快照过期」变成一次真实的风控暴露。
    # 只有 emergency（当前账号确实报错/请求失败）才允许在未知状态下切换。
    if active_remain is None:
        return Decision(
            False, target,
            "当前账号配额未知（Cockpit 快照过期或未同步），不主动切换；如需换号请显式指定或使用 --relay-emergency",
            "current_quota_unknown", delta,
        )

    # 再看待切换账户是不是真的快没额度了
    if active_remain > cfg.short_window_threshold:
        return Decision(
            False, target,
            f"当前账号余量 {active_remain:.0f}% 仍健康，不主动切换",
            "current_healthy", delta,
        )

    # 最后看滞回：目标必须明显更空
    if delta is not None and delta < cfg.hysteresis_pct:
        return Decision(
            False, target,
            f"目标仅多 {delta:.0f} 个百分点，未达滞回门槛 {cfg.hysteresis_pct}%，避免乒乓",
            "hysteresis", delta,
        )

    return Decision(True, target, f"当前余量告急，切入 {target.label}（+{delta:.0f}pct）" if delta is not None else f"当前余量告急，切入 {target.label}", "", delta)


# ---- 协调失败转移（一次失败只触发一次切换） ------------------------------

class FailoverCoordinator:
    """把「一次失败事件」收敛成「一次受管切换 + 一次重试」。

    agy-cli-manager 的 coordinated runtime failover 和 antigravity-swap 的
    「只认结束本轮的那个配额错误，不认重试中的错误」都在解决同一个问题：
    重试风暴会让一次故障演变成连环切号，反而更容易触发风控。

    用法::

        coord = FailoverCoordinator()
        if coord.claim(account_id, "quota_exhausted"):
            do_switch_once()
    """

    def __init__(self, window_sec: float = 90.0, max_hops: int = 0):
        self.window_sec = float(window_sec)
        self.max_hops = int(max_hops)
        self._events: Dict[str, float] = {}
        self._hops = 0

    def claim(self, account_id: str, kind: str, now_ts: Optional[float] = None) -> bool:
        """声明处理一次失败事件。返回 True 表示本次应当处理，False 表示已在窗口内处理过。"""
        now_ts = time.time() if now_ts is None else now_ts
        if self.max_hops and self._hops >= self.max_hops:
            return False
        key = f"{account_id}:{kind}"
        last = self._events.get(key)
        if last is not None and (now_ts - last) < self.window_sec:
            return False
        self._events[key] = now_ts
        self._hops += 1
        return True

    def reset(self) -> None:
        self._events.clear()
        self._hops = 0

    @property
    def hops(self) -> int:
        return self._hops


# ---- 并发槽位（agy-crew 的 parallel 语义） --------------------------------

def available_slots(acc: dict, cfg: Optional[StrategyConfig] = None) -> int:
    """该账号还剩几个可用并发槽位。实时会话数取自本地快照。"""
    cfg = (cfg or StrategyConfig()).normalized()
    limit = max(1, int(acc.get("parallel_limit") or cfg.parallel_per_account))
    live = _safe_int(acc.get("live_sessions")) or (1 if acc.get("running") else 0)
    return max(0, limit - live)


# ---- 人读说明 -------------------------------------------------------------

def explain(decision: Decision, ranked: List[RankedCandidate], top_n: int = 3) -> str:
    """生成一段可直接展示给人看的中文说明。"""
    lines = [f"结论：{decision.reason}"]
    if decision.target:
        lines.append(f"建议目标：{decision.target.label}（{decision.target.score:.0f} 分）")
    lines.append("")
    lines.append(f"候选前 {top_n}：")
    shown = 0
    for cand in ranked:
        if not cand.eligible:
            continue
        q = "未知" if not cand.quota or not cand.quota.is_known else f"{cand.quota.remain_pct:.0f}%"
        lines.append(f"  {shown + 1}. {cand.label}  {cand.score:.0f} 分  余量 {q}  {'；'.join(cand.reasons)}")
        shown += 1
        if shown >= top_n:
            break
    blocked = [c for c in ranked if not c.eligible]
    if blocked:
        lines.append("")
        lines.append(f"已排除 {len(blocked)} 个：" + "、".join(f"{c.label}({c.blocked_reason})" for c in blocked[:6]))
    return "\n".join(lines)
