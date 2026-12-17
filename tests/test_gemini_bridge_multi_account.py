#!/usr/bin/env python3
"""跨 Gemini 账号专题自动接力（多 conversation_id + outbox 续接）单测。"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_gemini_bridge as bridge


class TestGeminiBridgeMultiAccount(unittest.TestCase):
    def test_resolve_lane_candidates_preserves_order_and_deduplicates(self) -> None:
        cfg = {
            "conversation_id": "cid_old_busmusbrw",
            "latest_conversation_id": "cid_new_account",
            "account_conversations": {
                "cid_new_account": {"conversation_id": "cid_new_account"},
                "cid_third": {"conversation_id": "cid_third"},
            },
        }
        self.assertEqual(
            bridge._resolve_lane_candidates(cfg),
            ["cid_new_account", "cid_old_busmusbrw", "cid_third"],
        )

    def test_collect_recent_outbox_context_returns_latest_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outbox = Path(td)
            f1 = outbox / "a_old.md"
            f2 = outbox / "b_mid.md"
            f3 = outbox / "c_new.md"
            f4 = outbox / "d_newest.md"
            for idx, f in enumerate([f1, f2, f3, f4]):
                f.write_text("x", encoding="utf-8")
                ts = time.time() - (100 - idx * 10)
                os.utime(f, (ts, ts))
            ctx = bridge._collect_recent_outbox_context({"outbox_dir": str(outbox)}, limit=3)
            self.assertIn("d_newest.md", ctx)
            self.assertIn("c_new.md", ctx)
            self.assertIn("b_mid.md", ctx)
            self.assertNotIn("a_old.md", ctx)


if __name__ == "__main__":
    unittest.main()
