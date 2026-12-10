#!/usr/bin/env python3
"""
fleet_telemetry.py 纯离线单元测试 (使用 tempfile.TemporaryDirectory，零接触真实目录与 3TB)
"""

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List

import fleet_telemetry as ft


def _make_gaia_b64(emails: List[str]) -> str:
    payload = b"".join(f"\x0auser\x1a{e}\x22url".encode("utf-8") for e in emails)
    return base64.b64encode(payload).decode("ascii")


def _write_fake_ego(root: Path, profiles: Dict[str, List[str]]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    info_cache = {}
    for dname, emails in profiles.items():
        info_cache[dname] = {"name": dname, "user_name": ""}
        pdir = root / dname
        pdir.mkdir(parents=True, exist_ok=True)
        pref = {"gaia_cookie": {"last_list_accounts_binary_data": _make_gaia_b64(emails)}}
        (pdir / "Preferences").write_text(json.dumps(pref), encoding="utf-8")
    ls = {"profile": {"last_used": next(iter(profiles.keys()), ""), "info_cache": info_cache}}
    (root / "Local State").write_text(json.dumps(ls), encoding="utf-8")


class TestLocalRotationAndBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rotation_and_bridge_metrics_within_window(self) -> None:
        now = 1796900000.0
        state = {
            "switch_history": [
                {"ts": int(now - 3600), "from_id": "a", "to_id": "b", "cross_group": True},
                {"ts": int(now - 7200), "from_id": "b", "to_id": "c", "cross_group": False},
                {"ts": int(now - 40 * 86400), "from_id": "c", "to_id": "a", "cross_group": True},  # 超出 30 天
            ]
        }
        log_path = self.base / "bridge_history.jsonl"
        entries = [
            {"event": "delegate_done", "lane": "agy-switch-dev", "elapsed_sec": 4.0, "ts": now - 1000},
            {"event": "delegate_done", "lane": "orca-lab", "elapsed_sec": 8.0, "ts": now - 2000},
            {"event": "delegate_async", "lane": "agy-switch-dev", "ts": now - 3000},
            {"event": "delegate_timeout", "lane": "ops-radar", "elapsed_sec": 240.0, "ts": now - 4000},
            {"event": "delegate_done", "lane": "old-lane", "elapsed_sec": 99.0, "ts": now - 50 * 86400},
        ]
        log_path.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n{broken_json\n",
            encoding="utf-8",
        )

        res = ft.summarize_local_rotation_and_bridge(state, bridge_log_path=log_path, days=30, now_ts=now)
        self.assertEqual(res["rotation"]["total_switches"], 2)
        self.assertEqual(res["rotation"]["cross_group_switches"], 1)
        self.assertEqual(res["rotation"]["cross_group_rate"], 0.5)
        self.assertAlmostEqual(res["rotation"]["daily_avg_switches"], round(2 / 30.0, 2))

        bridge = res["bridge"]
        self.assertEqual(bridge["total_dispatches"], 4)
        self.assertEqual(bridge["delegate_done"], 2)
        self.assertEqual(bridge["delegate_async"], 1)
        self.assertEqual(bridge["delegate_timeout"], 1)
        self.assertEqual(bridge["avg_done_elapsed_sec"], 6.0)
        self.assertEqual(bridge["by_lane"]["agy-switch-dev"], 2)
        self.assertNotIn("old-lane", bridge["by_lane"])

    def test_empty_state_and_missing_bridge_log(self) -> None:
        res = ft.summarize_local_rotation_and_bridge({}, bridge_log_path=self.base / "missing.jsonl", days=7)
        self.assertEqual(res["rotation"]["total_switches"], 0)
        self.assertEqual(res["rotation"]["cross_group_rate"], 0.0)
        self.assertEqual(res["bridge"]["total_dispatches"], 0)
        self.assertEqual(res["bridge"]["avg_done_elapsed_sec"], 0.0)


class TestSyncProjectsAndLanesTo3TB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ws = self.base / "workspace"
        self.tb3 = self.base / "tb3_brain"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_unmounted_3tb_returns_cleanly(self) -> None:
        res = ft.sync_projects_and_lanes_to_3tb(self.ws, self.base / "not_mounted")
        self.assertFalse(res["ok"])
        self.assertFalse(res["mounted"])
        self.assertEqual(res["copied_count"], 0)

    def test_incremental_mirror_skips_unchanged_and_never_overwrites_newer(self) -> None:
        self.tb3.mkdir(parents=True)
        proj_dir = self.ws / ".handoff_projects"
        proj_dir.mkdir(parents=True)
        p1 = proj_dir / "agy-switch.md"
        p1.write_text("# v1 handoff", encoding="utf-8")

        lane_out = self.ws / "gemini-lanes" / "agy-switch-dev" / "outbox"
        lane_out.mkdir(parents=True)
        l1 = lane_out / "report.md"
        l1.write_text("# lane output", encoding="utf-8")

        # 既有旧归档文件（绝不能被删除或改动）
        archive_keep = self.tb3 / "06-Codex对话" / "AGY_Handoff" / "old_archive.md"
        archive_keep.parent.mkdir(parents=True, exist_ok=True)
        archive_keep.write_text("legacy archive", encoding="utf-8")

        # 第一次全量镜像
        r1 = ft.sync_projects_and_lanes_to_3tb(self.ws, self.tb3)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["copied_count"], 2)
        self.assertEqual(r1["skipped_unchanged"], 0)
        self.assertTrue(archive_keep.is_file())

        # 第二次无变更 -> 全部跳过
        r2 = ft.sync_projects_and_lanes_to_3tb(self.ws, self.tb3)
        self.assertEqual(r2["copied_count"], 0)
        self.assertEqual(r2["skipped_unchanged"], 2)

        # 目标端比源端更新 -> 绝不覆盖更新的文件
        dst_p1 = self.tb3 / "06-Codex对话" / "AGY_Handoff" / "projects" / "agy-switch.md"
        dst_p1.write_text("# newer on 3TB", encoding="utf-8")
        newer_ts = p1.stat().st_mtime + 120.0
        os.utime(dst_p1, (newer_ts, newer_ts))

        r3 = ft.sync_projects_and_lanes_to_3tb(self.ws, self.tb3)
        self.assertEqual(r3["copied_count"], 0)
        self.assertEqual(r3["skipped_newer"], 1)
        self.assertEqual(dst_p1.read_text(encoding="utf-8"), "# newer on 3TB")


class TestBuildFleetSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_unified_snapshot_aggregates_all_subsystems(self) -> None:
        now = 1796900000.0
        ego_root = self.base / "ego lite"
        _write_fake_ego(
            ego_root,
            {
                "Profile 12": ["a@gmail.com", "b@gmail.com", "c@gmail.com", "d@gmail.com", "e@gmail.com"],
                "Profile 3": ["acc1@gmail.com"],
            },
        )

        outbox = self.base / "lanes" / "agy-switch-dev" / "outbox"
        outbox.mkdir(parents=True)
        (outbox / "step2.md").write_text("done", encoding="utf-8")

        lanes_reg = self.base / "lanes.json"
        lanes_reg.write_text(
            json.dumps({
                "lanes": {
                    "agy-switch-dev": {
                        "slug": "agy-switch-dev",
                        "name": "06-AGY-Switch迭代优化",
                        "conversation_id": "conv_123",
                        "conversation_title": "AGY Switch",
                        "outbox_dir": str(outbox),
                    },
                    "ops-radar": {
                        "slug": "ops-radar",
                        "name": "01-云端运维与雷达",
                        "conversation_id": "",
                        "outbox_dir": str(self.base / "lanes" / "ops-radar" / "outbox"),
                    },
                }
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        state = {
            "account_ego_profiles": {"1-acc": "Profile 3"},
            "account_watch_locks": {
                "6-tomyi0705": {"until_ts": now + 36 * 3600, "hours": 48.0, "reason": "二次校验保护"}
            },
            "gemini_cooldowns": {"slot_b": now + 2 * 3600},
            "switch_history": [
                {"ts": int(now - 600), "from_id": "1-acc", "to_id": "6-tomyi0705", "cross_group": True}
            ],
        }
        accounts = [
            {"id": "1-acc", "label": "1-acc", "email": "acc1@gmail.com", "family_group": "A", "logged_in": True, "health": "ok", "has_gemini4": True, "turns_5h": 3, "turns_7d": 12, "cooldown_remaining_min": 0},
            {"id": "6-tomyi0705", "label": "6-tomyi0705", "email": "tomyi0705@gmail.com", "family_group": "B", "logged_in": True, "health": "cooldown", "has_gemini4": False, "turns_5h": 0, "turns_7d": 5, "cooldown_remaining_min": 120},
        ]
        gemini_native = {"active_slot": "slot_a", "native_slots": ["slot_a", "slot_b"]}

        snap = ft.build_fleet_snapshot(
            state=state,
            accounts=accounts,
            running_id="1-acc",
            gemini_native_info=gemini_native,
            lanes_registry_path=lanes_reg,
            bridge_log_path=self.base / "no_bridge.jsonl",
            browser_roots={"ego": ("ego lite", ego_root)},
            now_ts=now,
        )

        self.assertEqual(snap["schema_version"], "1.0")
        self.assertEqual(snap["antigravity"]["running_id"], "1-acc")
        self.assertEqual(snap["antigravity"]["pool"]["total"], 2)
        self.assertEqual(snap["antigravity"]["pool"]["ready"], 1)
        self.assertEqual(snap["antigravity"]["pool"]["cooldown"], 1)
        self.assertEqual(snap["antigravity"]["pool"]["g4_count"], 1)
        self.assertEqual(snap["gemini"]["active_slot"], "slot_a")
        self.assertEqual(snap["gemini"]["cooldown_count"], 1)
        self.assertEqual(snap["lanes"]["total"], 2)
        self.assertEqual(snap["lanes"]["active_count"], 1)
        self.assertEqual(snap["watch_locks"]["active_count"], 1)
        self.assertEqual(snap["watch_locks"]["accounts"]["6-tomyi0705"]["remaining_hours"], 36.0)
        self.assertEqual(snap["browser_risk"]["status"], "error")
        self.assertEqual(snap["browser_risk"]["mixed_profile_count"], 1)
        self.assertEqual(snap["browser_risk"]["unbound_account_count"], 1)
        self.assertEqual(snap["telemetry_7d"]["rotation"]["total_switches"], 1)


if __name__ == "__main__":
    unittest.main()
