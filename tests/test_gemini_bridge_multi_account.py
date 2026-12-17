#!/usr/bin/env python3
"""跨 Gemini 账号专题自动接力（账号隔离核验 + 敏感文件名拦截）回归单测。"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_gemini_bridge as bridge


class TestGeminiBridgeMultiAccount(unittest.TestCase):
    def test_account_scoped_resolution_blocks_cross_account_mismatch(self) -> None:
        cfg = {
            "conversation_id": "cid_old_slot5",
            "bound_account_key": "slot:user5",
            "latest_conversation_id": "cid_slot2",
            "account_conversations": {
                "slot:user5": {"conversation_id": "cid_old_slot5"},
                "slot:user2": {"conversation_id": "cid_slot2"},
            },
        }
        # 已绑定账号只返回本账号对话，绝不混入他号 ID
        self.assertEqual(bridge._resolve_lane_candidates(cfg, current_account_key="slot:user5"), ["cid_old_slot5"])
        self.assertEqual(bridge._resolve_lane_candidates(cfg, current_account_key="slot:user2"), ["cid_slot2"])
        # 未绑定的新账号返回空列表，触发在当前号新开隔离对话，不碰旧号 ID
        self.assertEqual(bridge._resolve_lane_candidates(cfg, current_account_key="slot:user9"), [])

    def test_outbox_context_disabled_by_default_and_filters_sensitive_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outbox = Path(td)
            files = [
                outbox / "safe_report_v1.md",
                outbox / "safe_summary_v2.md",
                outbox / "用户台账_13800138000.csv",
                outbox / "oauth_token_dump.json",
                outbox / "user@gmail.com_notes.md",
            ]
            for idx, f in enumerate(files):
                f.write_text("x", encoding="utf-8")
                ts = time.time() - (100 - idx * 10)
                os.utime(f, (ts, ts))

            # 默认关闭：未经显式获准跨号共享时绝不外发任何文件名
            self.assertEqual(bridge._collect_recent_outbox_context({"outbox_dir": str(outbox)}), "")

            # 仅有布尔开关但未绑定已预览确认名单时，绝不外发
            self.assertEqual(
                bridge._collect_recent_outbox_context(
                    {"outbox_dir": str(outbox), "allow_cross_account_outbox_hint": True},
                    limit=5,
                ),
                "",
            )

            # 显式获准且已确认名单与当前安全名单完全一致时，才允许外发并过滤敏感名
            ctx = bridge._collect_recent_outbox_context(
                {
                    "outbox_dir": str(outbox),
                    "allow_cross_account_outbox_hint": True,
                    "approved_cross_account_outbox_names": ["safe_summary_v2.md", "safe_report_v1.md"],
                },
                limit=5,
            )
            self.assertIn("safe_summary_v2.md", ctx)
            self.assertIn("safe_report_v1.md", ctx)
            self.assertNotIn("台账", ctx)
            self.assertNotIn("13800138000", ctx)
            self.assertNotIn("token", ctx)
            self.assertNotIn("gmail.com", ctx)

            # 后续目录新增未预览的新文件导致名单漂移时，立即拒绝外发（强制重新预览确认）
            new_file = outbox / "safe_unreviewed_v3.md"
            new_file.write_text("new", encoding="utf-8")
            future_ts = time.time() + 10
            os.utime(new_file, (future_ts, future_ts))
            self.assertEqual(
                bridge._collect_recent_outbox_context(
                    {
                        "outbox_dir": str(outbox),
                        "allow_cross_account_outbox_hint": True,
                        "approved_cross_account_outbox_names": ["safe_summary_v2.md", "safe_report_v1.md"],
                    },
                    limit=5,
                ),
                "",
            )

    def test_delegate_aborts_if_account_drifts_before_send(self) -> None:
        with mock.patch.object(bridge, "_ui_lock"), \
             mock.patch.object(bridge, "_find_gemini_window", return_value={"pid": 1, "window_id": 2}), \
             mock.patch.object(bridge, "_detect_current_gemini_account_key", side_effect=["slot:user1", "slot:user2"]), \
             mock.patch.object(bridge, "_get_tree", return_value=("s1", "[1] AXTextArea\n[2] AXButton (提交)", {})), \
             mock.patch.object(bridge, "_is_generating", return_value=False), \
             mock.patch.object(bridge, "_extract_last_reply", return_value=""), \
             mock.patch.object(bridge, "_cua_call", return_value={"ok": True}):
            res = bridge.gemini_delegate(prompt="hello", wait=False)
            self.assertFalse(res.get("ok"))
            self.assertIn("账号已变化", res.get("error", ""))


if __name__ == "__main__":
    unittest.main()
