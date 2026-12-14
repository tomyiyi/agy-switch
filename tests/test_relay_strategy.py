#!/usr/bin/env python3
"""relay_strategy 单测：覆盖配额池分离、过期快照、滞回、冷却、容灾豁免、失败去重、门禁与并发槽位。"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from relay_strategy import (  # noqa: E402
    FailoverCoordinator,
    estimate_from_local,
    StrategyConfig,
    available_slots,
    exclusion_reason,
    explain,
    rank_candidates,
    read_quota,
    should_switch,
)


def acc(
    aid="a1",
    group="A",
    remain=80,
    claude=None,
    logged_in=True,
    health="ok",
    running=False,
    solo=False,
    turns_5h=0,
    turns_7d=0,
    age_hours=0.5,
    reset_min=None,
    email=None,
    **extra,
):
    """构造一个与 server.py 输出结构一致的账号字典。"""
    now = time.time()
    cq = {"updated_ts": now - age_hours * 3600}
    if remain is not None:
        cq["g4_neon_pct"] = int(100 - remain)
        cq["g4_carbon_pct"] = int(100 - remain)
        cq["g4_flash_pct"] = int(100 - remain)
    if claude is not None:
        cq["claude_pct"] = int(100 - claude)
    if reset_min is not None:
        cq["g4_reset_in_min"] = reset_min
    base = {
        "id": aid,
        "label": aid.upper(),
        "email": email,
        "family_group": group,
        "logged_in": logged_in,
        "health": health,
        "running": running,
        "app_exists": True,
        "solo_group": solo,
        "turns_5h": turns_5h,
        "turns_7d": turns_7d,
        "has_gemini4": True,
        "model_tier": "g4",
        "cockpit_quota": cq,
    }
    base.update(extra)
    return base


class TestQuotaReading(unittest.TestCase):
    def test_gemini_pool_takes_worst_of_three(self):
        cq = {"updated_ts": time.time(), "g4_neon_pct": 20, "g4_carbon_pct": 70, "g4_flash_pct": 30}
        q = read_quota(cq, "gemini")
        self.assertEqual(q.used_pct, 70.0, "同一 Gemini 池取最大已用（最保守）")
        self.assertEqual(q.remain_pct, 30.0)

    def test_claude_pool_is_separate(self):
        cq = {"updated_ts": time.time(), "g4_neon_pct": 90, "claude_pct": 10}
        self.assertEqual(read_quota(cq, "claude").used_pct, 10.0)
        self.assertEqual(read_quota(cq, "gemini").used_pct, 90.0)

    def test_all_pool_takes_worst_across_pools(self):
        cq = {"updated_ts": time.time(), "g4_neon_pct": 30, "claude_pct": 85}
        self.assertEqual(read_quota(cq, "all").used_pct, 85.0)

    def test_stale_snapshot_is_unknown(self):
        q = read_quota({"updated_ts": time.time() - 5 * 3600, "g4_neon_pct": 10}, "gemini")
        self.assertTrue(q.is_stale)
        self.assertFalse(q.is_known, "过期快照不得被当作可用")

    def test_missing_cockpit_returns_none(self):
        self.assertIsNone(read_quota(None, "gemini"))

    def test_absent_field_is_unknown_not_zero(self):
        q = read_quota({"updated_ts": time.time()}, "claude")
        self.assertIsNone(q.used_pct)
        self.assertFalse(q.is_known)


class TestGate(unittest.TestCase):
    def test_exclusions(self):
        cases = [
            ({"logged_in": False}, "未登录"),
            ({"health": "cooldown"}, "冷却中"),
            ({"app_exists": False}, "启动器缺失"),
            ({"flagged": True}, "带风控标记"),
            ({"watch_locked": True}, "48h 观察锁"),
            ({"email_mismatch": True}, "需重登"),
            ({"duplicate_of": "x"}, "重复实例"),
        ]
        for override, expect in cases:
            a = {"id": "b", "logged_in": True, "health": "ok", "app_exists": True}
            a.update(override)
            self.assertIn(expect, exclusion_reason(a, "running"))

    def test_same_email_as_active_is_excluded(self):
        a = {"id": "b", "logged_in": True, "health": "ok", "app_exists": True, "email": "x@y.com"}
        self.assertIn("同邮箱", exclusion_reason(a, "running", active_email="X@Y.com"))

    def test_running_account_excluded(self):
        a = {"id": "b", "logged_in": True, "health": "ok", "app_exists": True, "running": True}
        self.assertIn("运行中", exclusion_reason(a, "running"))


class TestRanking(unittest.TestCase):
    def test_cross_group_beats_same_group(self):
        accounts = [acc("cur", group="A"), acc("same", group="A", remain=95), acc("other", group="B", remain=95)]
        ranked = [c for c in rank_candidates(accounts, "cur", StrategyConfig()) if c.eligible]
        self.assertEqual(ranked[0].account_id, "other", "同余量下跨组优先")

    def test_unknown_quota_never_wins_over_known_full(self):
        accounts = [acc("cur", group="A", remain=50), acc("unknown", group="B", remain=None), acc("full", group="C", remain=99)]
        ranked = [c for c in rank_candidates(accounts, "cur", StrategyConfig()) if c.eligible]
        self.assertEqual(ranked[0].account_id, "full")
        unknown = next(c for c in ranked if c.account_id == "unknown")
        self.assertFalse(unknown.quota.is_known)

    def test_low_short_window_is_demoted(self):
        accounts = [acc("cur", group="A"), acc("low", group="B", remain=5), acc("ok", group="C", remain=60)]
        ranked = [c for c in rank_candidates(accounts, "cur", StrategyConfig()) if c.eligible]
        self.assertEqual(ranked[0].account_id, "ok")
        self.assertLess(
            next(c.score for c in ranked if c.account_id == "low"),
            next(c.score for c in ranked if c.account_id == "ok"),
        )

    def test_most_quota_strategy_flattens_group_bonus(self):
        accounts = [acc("cur", group="A"), acc("other", group="B", remain=60), acc("same", group="A", remain=99)]
        cfg = StrategyConfig(strategy="most-quota")
        ranked = [c for c in rank_candidates(accounts, "cur", cfg) if c.eligible]
        self.assertEqual(ranked[0].account_id, "same", "most-quota 下余量差距足够大时应压过同组惩罚")

    def test_most_quota_still_penalizes_same_group_when_close(self):
        accounts = [acc("cur", group="A"), acc("other", group="B", remain=95), acc("same", group="A", remain=99)]
        cfg = StrategyConfig(strategy="most-quota")
        ranked = [c for c in rank_candidates(accounts, "cur", cfg) if c.eligible]
        self.assertEqual(ranked[0].account_id, "other", "余量接近时跨组仍是硬底线")

    def test_consume_first_prefers_soon_expiring(self):
        accounts = [
            acc("cur", group="A", remain=50),
            acc("fresh", group="B", remain=70, reset_min=7 * 24 * 60),   # 一周后才重置
            acc("burn", group="C", remain=55, reset_min=3 * 60),          # 3 小时后重置
        ]
        cfg = StrategyConfig(strategy="consume-first")
        ranked = [c for c in rank_candidates(accounts, "cur", cfg) if c.eligible]
        self.assertEqual(ranked[0].account_id, "burn", "即将重置的余额应优先消耗")

    def test_blocked_sorted_last(self):
        accounts = [acc("cur", group="A"), acc("ok", group="B"), acc("bad", group="C", flagged=True)]
        ranked = rank_candidates(accounts, "cur", StrategyConfig())
        self.assertFalse(ranked[-1].eligible)


class TestSwitchDecision(unittest.TestCase):
    def test_no_switch_when_current_healthy(self):
        accounts = [acc("cur", group="A", remain=80), acc("other", group="B", remain=99)]
        d = should_switch(accounts, "cur", StrategyConfig())
        self.assertFalse(d.should_switch)
        self.assertEqual(d.blocked_reason, "current_healthy")

    def test_switch_when_current_low_and_target_much_better(self):
        accounts = [acc("cur", group="A", remain=8), acc("other", group="B", remain=90)]
        d = should_switch(accounts, "cur", StrategyConfig())
        self.assertTrue(d.should_switch)
        self.assertEqual(d.target.account_id, "other")

    def test_hysteresis_blocks_pingpong(self):
        accounts = [acc("cur", group="A", remain=10), acc("other", group="B", remain=15)]
        d = should_switch(accounts, "cur", StrategyConfig(hysteresis_pct=10))
        self.assertFalse(d.should_switch)
        self.assertEqual(d.blocked_reason, "hysteresis")

    def test_switch_cooldown(self):
        accounts = [acc("cur", group="A", remain=5), acc("other", group="B", remain=95)]
        d = should_switch(accounts, "cur", StrategyConfig(), last_switch_ts=time.time() - 10)
        self.assertFalse(d.should_switch)
        self.assertEqual(d.blocked_reason, "switch_cooldown")

    def test_cooldown_expired_allows_switch(self):
        accounts = [acc("cur", group="A", remain=5), acc("other", group="B", remain=95)]
        d = should_switch(accounts, "cur", StrategyConfig(), last_switch_ts=time.time() - 3600)
        self.assertTrue(d.should_switch)

    def test_emergency_bypasses_hysteresis_and_cooldown(self):
        accounts = [acc("cur", group="A", remain=10), acc("other", group="B", remain=12)]
        d = should_switch(accounts, "cur", StrategyConfig(), last_switch_ts=time.time() - 1, emergency=True)
        self.assertTrue(d.should_switch, "容灾时不看滞回与冷却")

    def test_no_candidate(self):
        accounts = [acc("cur", group="A", remain=5)]
        d = should_switch(accounts, "cur", StrategyConfig())
        self.assertFalse(d.should_switch)
        self.assertEqual(d.blocked_reason, "no_eligible_candidate")

    def test_unknown_current_quota_does_not_trigger_proactive_switch(self):
        # remain=None 且不带本地轮次字段 => 三级来源全空
        accounts = [acc("cur", group="A", remain=None), acc("other", group="B", remain=90)]
        d = should_switch(accounts, "cur", StrategyConfig())
        self.assertFalse(d.should_switch, "连本地轮次都没有时不得主动切号")
        self.assertEqual(d.blocked_reason, "current_quota_no_data")

    def test_unknown_current_quota_still_fails_over_in_emergency(self):
        accounts = [acc("cur", group="A", remain=None), acc("other", group="B", remain=90)]
        d = should_switch(accounts, "cur", StrategyConfig(), emergency=True)
        self.assertTrue(d.should_switch, "真实报错时必须容灾")


class TestLocalEstimate(unittest.TestCase):
    """本地轮次估算：Cockpit 常年关闭时排序仍须有依据。"""

    def _local_only(self, aid, group, r5, r7, idle=1.0, calibrated=False, **extra):
        a = {
            "id": aid, "label": aid.upper(), "family_group": group,
            "logged_in": True, "health": "ok", "running": False, "app_exists": True,
            "cockpit_quota": None,
            "remain_5h_pct": r5, "remain_7d_pct": r7,
            "calibrated": calibrated,
            "turns_5h": 0, "turns_7d": 0,
            "has_gemini4": True, "model_tier": "g4",
        }
        a.update(extra)
        return a

    def test_falls_back_to_local_turns_when_cockpit_missing(self):
        a = self._local_only("a", "A", 100, 77)
        q = read_quota(None, "gemini", acc=a)
        self.assertIsNotNone(q)
        self.assertTrue(q.is_known)
        self.assertTrue(q.estimated)
        self.assertEqual(q.source, "local_turns")
        self.assertEqual(q.remain_pct, 77.0, "两窗口取剩余更少者")

    def test_stale_cockpit_prefers_local_estimate(self):
        stale = {"updated_ts": time.time() - 200 * 3600, "g4_neon_pct": 5, "g4_carbon_pct": 5}
        a = self._local_only("a", "A", 100, 88)
        a["cockpit_quota"] = stale
        q = read_quota(stale, "gemini", acc=a)
        self.assertTrue(q.estimated, "8 天前的快照不可信，应让位给本地轮次")
        self.assertEqual(q.remain_pct, 88.0)
        self.assertEqual(q.source, "local_turns")

    def test_fresh_cockpit_wins_over_estimate(self):
        fresh = {"updated_ts": time.time(), "g4_neon_pct": 40, "g4_carbon_pct": 40}
        a = self._local_only("a", "A", 100, 92)
        a["cockpit_quota"] = fresh
        q = read_quota(fresh, "gemini", acc=a)
        self.assertFalse(q.estimated)
        self.assertEqual(q.source, "cockpit")
        self.assertEqual(q.remain_pct, 60.0)

    def test_calibrated_marked_as_such(self):
        a = self._local_only("a", "A", 55, 60, calibrated=True)
        q = read_quota(None, "gemini", acc=a)
        self.assertEqual(q.source, "calibrated_local")

    def test_no_local_fields_returns_none(self):
        a = {"id": "a", "remain_5h_pct": None, "remain_7d_pct": None, "cockpit_quota": None}
        self.assertIsNone(estimate_from_local(a))

    def test_local_estimate_enables_proactive_decision(self):
        # 当前账号本地估算见底 + 另一个账号估算充足 => 应当可以主动切
        cur = self._local_only("cur", "A", 5, 8)
        other = self._local_only("other", "B", 100, 95)
        d = should_switch([cur, other], "cur", StrategyConfig())
        self.assertTrue(d.should_switch, "有本地估算就不该再卡在未知不动")
        self.assertEqual(d.target.account_id, "other")

    def test_local_estimate_hysteresis_still_applies(self):
        # delta = 18 - 12 = 6pct，小于 10pct 门槛
        cur = self._local_only("cur", "A", 10, 12)
        other = self._local_only("other", "B", 18, 18)
        d = should_switch([cur, other], "cur", StrategyConfig(hysteresis_pct=10))
        self.assertFalse(d.should_switch)
        self.assertEqual(d.blocked_reason, "hysteresis")

    def test_estimation_listed_in_reasons(self):
        accounts = [self._local_only("cur", "A", 5, 5), self._local_only("other", "B", 95, 95)]
        ranked = [c for c in rank_candidates(accounts, "cur", StrategyConfig()) if c.eligible]
        self.assertTrue(any("估算" in r for r in ranked[0].reasons), "估算值必须在理由里标明")

    def test_balanced_prefers_earlier_reset_tiebreaker(self):
        cur = self._local_only("cur", "A", 5, 5)
        early = self._local_only("early", "B", 80, 80)
        early["reset_7d_min"] = 6 * 60  # 6h 后重置
        late = self._local_only("late", "C", 80, 80)
        late["reset_7d_min"] = 40 * 60  # 40h 后重置
        ranked = [c for c in rank_candidates([cur, late, early], "cur", StrategyConfig(strategy="balanced")) if c.eligible]
        self.assertEqual(ranked[0].account_id, "early")
        self.assertTrue(any("较早重置" in r for r in ranked[0].reasons))

    def test_consume_first_ranks_4h_ahead_of_20h_reset(self):
        cur = self._local_only("cur", "A", 5, 5)
        r4 = self._local_only("r4", "B", 70, 70)
        r4["reset_7d_min"] = 4 * 60
        r20 = self._local_only("r20", "C", 70, 70)
        r20["reset_7d_min"] = 20 * 60
        ranked = [c for c in rank_candidates([cur, r20, r4], "cur", StrategyConfig(strategy="consume-first")) if c.eligible]
        self.assertEqual(ranked[0].account_id, "r4")


class TestCoordinator(unittest.TestCase):
    def test_same_event_only_once_per_window(self):
        c = FailoverCoordinator(window_sec=90)
        self.assertTrue(c.claim("acc1", "quota_exhausted"))
        self.assertFalse(c.claim("acc1", "quota_exhausted"), "同账号同原因 90s 内只处理一次")
        self.assertTrue(c.claim("acc1", "auth_revoked"), "不同原因算新事件")
        self.assertTrue(c.claim("acc2", "quota_exhausted"), "不同账号算新事件")

    def test_window_expiry_allows_retry(self):
        c = FailoverCoordinator(window_sec=30)
        t0 = time.time()
        self.assertTrue(c.claim("a", "k", now_ts=t0))
        self.assertFalse(c.claim("a", "k", now_ts=t0 + 10))
        self.assertTrue(c.claim("a", "k", now_ts=t0 + 31))

    def test_max_hops_cap(self):
        c = FailoverCoordinator(window_sec=0, max_hops=2)
        self.assertTrue(c.claim("a", "k"))
        self.assertTrue(c.claim("b", "k"))
        self.assertFalse(c.claim("c", "k"), "超过 max_hops 后停止切换，避免连环切号")
        self.assertEqual(c.hops, 2)

    def test_reset(self):
        c = FailoverCoordinator(window_sec=90)
        c.claim("a", "k")
        c.reset()
        self.assertTrue(c.claim("a", "k"))


class TestSlots(unittest.TestCase):
    def test_idle_account_has_slots(self):
        self.assertEqual(available_slots({"running": False}, StrategyConfig(parallel_per_account=2)), 2)

    def test_running_consumes_one_slot(self):
        self.assertEqual(available_slots({"running": True}, StrategyConfig(parallel_per_account=2)), 1)

    def test_custom_parallel_limit(self):
        self.assertEqual(available_slots({"running": True, "parallel_limit": 4}), 3)

    def test_no_negative_slots(self):
        self.assertEqual(available_slots({"running": True, "parallel_limit": 1}), 0)


class TestExplain(unittest.TestCase):
    def test_explain_mentions_target_and_reasons(self):
        accounts = [acc("cur", group="A", remain=5), acc("other", group="B", remain=95), acc("bad", group="C", flagged=True)]
        cfg = StrategyConfig()
        ranked = rank_candidates(accounts, "cur", cfg)
        d = should_switch(accounts, "cur", cfg)
        text = explain(d, ranked)
        self.assertIn("OTHER", text)
        self.assertIn("已排除", text)
        self.assertIn("结论", text)


class TestConfigNormalization(unittest.TestCase):
    def test_invalid_strategy_falls_back(self):
        self.assertEqual(StrategyConfig(strategy="nonsense").normalized().strategy, "balanced")

    def test_invalid_pool_falls_back(self):
        self.assertEqual(StrategyConfig(pool="nonsense").normalized().pool, "gemini")

    def test_threshold_clamped(self):
        self.assertEqual(StrategyConfig(short_window_threshold=500).normalized().short_window_threshold, 100)
        self.assertEqual(StrategyConfig(hysteresis_pct=-5).normalized().hysteresis_pct, 0)


if __name__ == "__main__":
    unittest.main()
