#!/usr/bin/env python3
"""阶段 1（P0-1 / P0-2 / P0-3 省额止血）全量单元测试。"""

from __future__ import annotations

import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path

import burn_microscope
import handoff_generator
import mcp_profiles
import phase2_planner
import relay_strategy


class TestStage1QuotaHemostasis(unittest.TestCase):
    def test_wbu_formula_and_model_tiers(self) -> None:
        std = burn_microscope.compute_wbu(
            input_tokens=1000,
            cache_create_tokens=2000,
            cache_read_tokens=10000,
            output_tokens=500,
            model_name="gemini-4-neon-medium",
        )
        # 1.0 * (1000 + 2500 + 1000 + 2500) = 7000
        self.assertAlmostEqual(std, 7000.0, places=2)

        heavy = burn_microscope.compute_wbu(
            input_tokens=1000,
            cache_create_tokens=2000,
            cache_read_tokens=10000,
            output_tokens=500,
            model_name="claude-opus-4",
        )
        self.assertAlmostEqual(heavy, 7000.0 * 3.2, places=2)

        light = burn_microscope.compute_wbu(
            input_tokens=1000,
            cache_create_tokens=2000,
            cache_read_tokens=10000,
            output_tokens=500,
            model_name="gemini-flash",
        )
        self.assertAlmostEqual(light, 7000.0 * 0.35, places=2)

    def test_cache_cliff_top_culprit_and_rolling_5h_release(self) -> None:
        now = 1_797_500_000.0
        # 4h40m 前发生第一波操作（20 分钟后滑出 5h 窗口）
        t1 = now - (5 * 3600 - 20 * 60)
        # 停顿 6 分钟 (360s > 300s) 后触发 100K 缓存重建
        t2 = t1 + 360
        records = [
            {
                "type": "USER_INPUT",
                "created_at": t1 - 5,
                "content": "开始排查问题",
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": t1,
                "model": "gemini-4-neon-medium",
                "input_tokens": 1000,
                "cache_read_tokens": 95000,
                "output_tokens": 300,
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": t2,
                "model": "gemini-4-neon-medium",
                "input_tokens": 100000,
                "cache_read_tokens": 0,
                "output_tokens": 400,
            },
        ]
        res = burn_microscope.analyze_transcript_streams(
            [("sess-cliff", records)],
            now_ts=now,
            mcp_schema_tokens=4000,
            window_budget_wbu=500_000.0,
        )
        self.assertEqual(res["top_culprit"], "cache_cliff")
        rolling = res["rolling_release"]
        self.assertTrue(rolling["has_pending_release"])
        self.assertEqual(rolling["next_release_in_min"], 20)
        self.assertGreater(rolling["next_release_pct"], 20.0)
        # 距上次写入已超过 4 小时 -> 离座静默防误报
        self.assertFalse(res["activity"]["is_actively_working"])
        self.assertFalse(res["activity"]["should_alert_low_quota"])

    def test_cache_ttl_expiring_and_active_working_alert(self) -> None:
        now = 1_797_500_000.0
        # 4m30s (270s) 前写入，上下文 85K，且把 5h 预算压低触发 <=20%
        t_last = now - 270
        records = [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": t_last,
                "model": "gemini-4-neon-high",
                "input_tokens": 85000,
                "cache_read_tokens": 0,
                "output_tokens": 1000,
            }
        ]
        res = burn_microscope.analyze_transcript_streams(
            [("sess-warm", records)],
            now_ts=now,
            window_budget_wbu=300_000.0,
        )
        self.assertTrue(res["activity"]["is_actively_working"])
        self.assertTrue(res["activity"]["should_alert_low_quota"])
        self.assertEqual(res["cache_ttl"]["state"], "expiring")
        self.assertEqual(res["cache_ttl"]["remain_sec"], 30)

    def test_relay_strategy_prefers_wbu_local_when_present(self) -> None:
        acc = {
            "id": "acc-1",
            "remain_5h_pct": 80,
            "wbu_remain_5h_pct": 25,
            "remain_7d_pct": 90,
            "reset_5h_min": 45,
        }
        q = relay_strategy.estimate_from_local(acc)
        self.assertIsNotNone(q)
        assert q is not None
        self.assertEqual(q.source, "wbu_local")
        self.assertAlmostEqual(q.remain_pct or 0.0, 25.0, places=1)

    def test_compact_inflection_three_states(self) -> None:
        hold = phase2_planner.evaluate_compact_inflection(
            context_tokens=36_000,
            recent_tool_deltas=[1200, 1500],
            active_images=0,
            had_cache_miss=False,
            cache_ttl_state="warm",
        )
        self.assertEqual(hold["state"], "hold")

        suggest = phase2_planner.evaluate_compact_inflection(
            context_tokens=82_000,
            recent_tool_deltas=[2000, 2500],
            active_images=0,
            had_cache_miss=True,
            cache_ttl_state="cold",
        )
        self.assertEqual(suggest["state"], "suggest")
        self.assertTrue(suggest["compact_prompt"].startswith("/compact "))

        urgent = phase2_planner.evaluate_compact_inflection(
            context_tokens=88_000,
            recent_tool_deltas=[8000, 7500, 9000],
            active_images=3,
            had_cache_miss=True,
            cache_ttl_state="cold",
        )
        self.assertEqual(urgent["state"], "urgent")
        self.assertIn("截图", urgent["compact_prompt"])

    def test_smart_handoff_length_redaction_and_no_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inst = root / "5-tomyi0703"
            ws = root / "workspace"
            ws.mkdir(parents=True)
            tp = inst / ".gemini" / "antigravity" / "brain" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
            tp.parent.mkdir(parents=True)
            lines = [
                json.dumps({
                    "type": "USER_INPUT",
                    "created_at": "2026-12-17T08:00:00Z",
                    "content": "请升级 AGY Switch 省额模块，token=supersecret12345678 不要泄露 sk-abcdefghijklmnop1234",
                }),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-17T08:01:00Z",
                    "content": "已完成 burn_microscope.py 编写并跑通本地单测。" * 30,
                    "tool_calls": [{"name": "write_file"}, {"name": "run_command"}],
                }),
            ]
            tp.write_text("\n".join(lines) + "\n", encoding="utf-8")

            res = handoff_generator.generate_handoff(
                inst,
                ws,
                from_account="5-tomyi0703",
                to_account="10-sutftdywy",
                write_file=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["written"])
            self.assertLessEqual(res["char_count"], 800)
            self.assertNotIn("supersecret12345678", res["content"])
            self.assertNotIn("sk-abcdefghijklmnop1234", res["content"])
            self.assertIn("[REDACTED]", res["content"])
            handoff_file = Path(res["handoff_path"])
            self.assertTrue(handoff_file.is_file())
            self.assertFalse(handoff_file.is_symlink())
            self.assertIn(".agy_handoff.md", res["cold_start_prompt"])

    def test_eco_code_mode_and_full_45min_fallback_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            inst_root = home / ".antigravity_multi_instances"
            acc_cfg = inst_root / "5-tomyi0703" / ".gemini" / "config" / "mcp_config.json"
            acc_cfg.parent.mkdir(parents=True)
            sample = {
                "mcpServers": {
                    "context7": {"command": "npx"},
                    "agy-gemini-bridge": {"command": "python3"},
                    "chrome-devtools": {"command": "npx", "disabled": True},
                    "codebase-memory-mcp": {"command": "npx", "disabled": True},
                    "notebooklm-mcp": {"command": "npx", "disabled": True},
                }
            }
            acc_cfg.write_text(json.dumps(sample, indent=2), encoding="utf-8")

            # 1) 切到 full，验证记录时间戳且底噪高
            r_full = mcp_profiles.apply_mcp_profile(
                home, inst_root, "full", target="5-tomyi0703",
                is_instance_active_fn=lambda _a: (False, "idle"),
            )
            self.assertTrue(r_full["ok"])
            est_full = mcp_profiles.estimate_active_mcp_schema_tokens(
                home, inst_root, target="5-tomyi0703",
                now_ts=time.time() + 50 * 60,  # 模拟 50 分钟后
            )
            self.assertTrue(est_full["ok"])
            self.assertEqual(est_full["semantic_mode"], "full")
            self.assertTrue(est_full["full_guard"]["should_remind_fallback"])
            self.assertGreater(est_full["est_tokens_per_turn"], 5000)

            # 2) 一键退回 eco-code，底噪立刻显著下降，且回落守卫解除
            r_eco = mcp_profiles.apply_mcp_profile(
                home, inst_root, "eco-code", target="5-tomyi0703",
                is_instance_active_fn=lambda _a: (False, "idle"),
            )
            self.assertTrue(r_eco["ok"])
            est_eco = mcp_profiles.estimate_active_mcp_schema_tokens(
                home, inst_root, target="5-tomyi0703",
            )
            self.assertEqual(est_eco["semantic_mode"], "eco-code")
            self.assertLess(est_eco["est_tokens_per_turn"], est_full["est_tokens_per_turn"])
            self.assertFalse(est_eco["full_guard"]["should_remind_fallback"])


if __name__ == "__main__":
    unittest.main()
