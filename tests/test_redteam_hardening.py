#!/usr/bin/env python3
"""ChatGPT Dot-2 & Gemini App 双端红队验收回归单测。"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

import burn_microscope
import handoff_generator
import savings_ledger
import server


class TestRedTeamHardening(unittest.TestCase):
    def test_burn_microscope_dedup_future_filter_and_no_logs_status(self) -> None:
        now = 1_797_500_000.0
        dup_rec = {
            "type": "PLANNER_RESPONSE",
            "step_index": 7,
            "created_at": now - 120,
            "model": "gemini-4-neon-medium",
            "input_tokens": 1000,
            "cache_read_tokens": 20000,
            "output_tokens": 400,
        }
        future_rec = {
            "type": "PLANNER_RESPONSE",
            "step_index": 8,
            "created_at": now + 3600,  # 未来 1 小时脏数据
            "model": "claude-opus-4",
            "input_tokens": 90000,
            "cache_read_tokens": 0,
            "output_tokens": 5000,
        }
        res = burn_microscope.analyze_transcript_streams(
            [("s1", [dup_rec, dict(dup_rec), future_rec])],
            now_ts=now,
        )
        self.assertEqual(res["data_status"], "ok")
        self.assertTrue(res["is_estimated"])
        self.assertEqual(res["turns_5h"], 1)
        self.assertEqual(res["skipped_duplicate_events"], 1)
        self.assertEqual(res["skipped_future_events"], 1)

        empty = burn_microscope.analyze_transcript_streams([], now_ts=now)
        self.assertEqual(empty["data_status"], "no_logs")
        self.assertFalse(empty["activity"]["should_alert_low_quota"])

    def test_chinese_brief_strictly_under_2kb_utf8_private_0700_0600_and_missing_ws_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "workspace"
            home.mkdir()
            ws.mkdir()

            # 纯中文超长输入（每字 3 字节，旧实现会膨胀到 5KB+）
            cn_text = ("报错日志：编译失败模块校验未通过，请排查并发锁与权限问题。\n") * 200
            res = savings_ledger.offload_to_gemini_app(
                home,
                ws,
                raw_text=cn_text,
                task_hint="压缩纯中文报错",
                dispatch_live=False,
                dry_run=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["written"])
            self.assertLessEqual(res["brief_bytes"], 2000)

            brief_file = Path(res["brief_path"])
            self.assertTrue(brief_file.is_file())
            self.assertLessEqual(brief_file.stat().st_size, 2005)
            # 确认私有目录 0700 + 文件 0600，且不落入项目工作区
            self.assertFalse(str(brief_file).startswith(str(ws)))
            self.assertEqual(stat.S_IMODE(brief_file.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(brief_file.stat().st_mode), 0o600)

            # 不存在的工作区必须报失败，绝不假成功
            bad = savings_ledger.offload_to_gemini_app(
                home,
                root / "nonexistent_ws",
                raw_text="error line\n" * 10,
                dry_run=False,
            )
            self.assertFalse(bad["ok"])
            self.assertFalse(bad["written"])

    def test_private_handoff_0700_0600_utf8_cap_and_readback_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inst = root / "5-tomyi0703"
            ws = root / "workspace"
            priv = root / "private_handoffs"
            inst.mkdir()
            ws.mkdir()

            res = handoff_generator.generate_handoff(
                inst,
                ws,
                from_account="5-tomyi0703",
                to_account="10-sutftdywy",
                write_file=True,
                private_dir=priv,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["written"])
            self.assertTrue(res["verified"])
            self.assertLessEqual(res["byte_count"], 2000)
            p = Path(res["handoff_path"])
            self.assertEqual(stat.S_IMODE(priv.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_savings_summary_zero_turns_reports_zero_and_splits_measured_vs_estimated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            inst = home / ".antigravity_multi_instances"
            ws = root / "workspace"
            cfg = home / ".gemini" / "config" / "mcp_config.json"
            cfg.parent.mkdir(parents=True)
            inst.mkdir(parents=True)
            ws.mkdir()
            cfg.write_text(json.dumps({
                "mcpServers": {
                    "context7": {"command": "npx"},
                    "chrome-devtools": {"command": "npx", "disabled": True},
                }
            }), encoding="utf-8")

            s = savings_ledger.build_savings_summary(
                home, inst, ws, mcp_target="master", turns_today=0, probe_rtk=False
            )
            self.assertTrue(s["ok"])
            self.assertEqual(s["estimated"]["mcp_saved_24h"], 0)
            self.assertIn("measured", s)
            self.assertIn("estimated", s)

    def test_wbu_exhausted_ema_calibration_and_bounds(self) -> None:
        st: dict = {}
        # 1) 有效撞顶样本（6_000_000 WBU）：4_000_000 * 0.6 + 6_000_000 * 0.4 = 4_800_000
        r1 = server.apply_exhausted_calibration(
            st, acc_id="5-tomyi0703", weighted_5h=120.0, turns_5h=80, wbu_5h=6_000_000.0
        )
        self.assertTrue(r1["ok"])
        self.assertAlmostEqual(r1["calibrated_wbu_budget"], 4_800_000.0, places=1)
        self.assertAlmostEqual(st["calibrated_wbu_budgets"]["5-tomyi0703"], 4_800_000.0, places=1)

        # 2) 低样本 (<200_000) 不覆盖已有校准值
        r2 = server.apply_exhausted_calibration(
            st, acc_id="5-tomyi0703", weighted_5h=10.0, turns_5h=5, wbu_5h=50_000.0
        )
        self.assertAlmostEqual(r2["calibrated_wbu_budget"], 4_800_000.0, places=1)

        # 3) 极端超大样本钳位到 20_000_000 上限
        st_high: dict = {"calibrated_wbu_budgets": {"acc-hi": 19_000_000.0}}
        r3 = server.apply_exhausted_calibration(
            st_high, acc_id="acc-hi", weighted_5h=200.0, turns_5h=150, wbu_5h=50_000_000.0
        )
        self.assertAlmostEqual(r3["calibrated_wbu_budget"], 20_000_000.0, places=1)

    def test_detect_running_instance_clears_cache_on_pgrep_exit_1(self) -> None:
        import subprocess
        from unittest import mock

        server._RUNNING_CACHE["ts"] = 9999999999.0
        server._RUNNING_CACHE["val"] = ("5-tomyi0703", 12345)
        err = subprocess.CalledProcessError(1, ["pgrep", "-fl", "Antigravity"])
        with mock.patch.object(server.subprocess, "check_output", side_effect=err):
            rid, pid = server.detect_running_instance(force=True)
        self.assertEqual((rid, pid), ("", 0))
        self.assertEqual(server._RUNNING_CACHE["val"], ("", 0))


if __name__ == "__main__":
    unittest.main()
