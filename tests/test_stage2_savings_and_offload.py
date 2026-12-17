#!/usr/bin/env python3
"""阶段 2（P0-4 Gemini App 外包分流阀 + 三大省额战果账本）单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import savings_ledger


class TestStage2SavingsAndOffload(unittest.TestCase):
    def test_offload_large_log_generates_under_2kb_brief_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "workspace"
            home.mkdir()
            ws.mkdir()

            big_log = ws / "build_fail.log"
            # 构造 ~80KB 含报错与敏感令牌的大日志
            lines = [f"[INFO] compiling step {i} module_alpha.swift" for i in range(1600)]
            lines.insert(400, "ERROR: Swift compiler failed token=my_secret_token_999999 sk-abcdefghijklmnop9999")
            lines.append("FATAL: exit code 1")
            big_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertGreater(big_log.stat().st_size, 60_000)

            res = savings_ledger.offload_to_gemini_app(
                home,
                ws,
                file_paths=[str(big_log)],
                task_hint="定位构建报错根因",
                dispatch_live=False,
                dry_run=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["written"])
            self.assertLessEqual(res["brief_chars"], 1800)
            self.assertGreater(res["saved_tokens_est"], 10_000)
            self.assertNotIn("my_secret_token_999999", res["brief_preview"])
            self.assertNotIn("sk-abcdefghijklmnop9999", res["brief_preview"])
            self.assertIn("[REDACTED]", res["brief_preview"])
            self.assertTrue(Path(res["brief_path"]).is_file())

    def test_savings_summary_aggregates_mcp_and_offload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            inst_root = home / ".antigravity_multi_instances"
            ws = root / "workspace"
            cfg = home / ".gemini" / "config" / "mcp_config.json"
            cfg.parent.mkdir(parents=True)
            inst_root.mkdir(parents=True)
            ws.mkdir()
            cfg.write_text(json.dumps({
                "mcpServers": {
                    "context7": {"command": "npx"},
                    "chrome-devtools": {"command": "npx", "disabled": True},
                    "codebase-memory-mcp": {"command": "npx", "disabled": True},
                }
            }), encoding="utf-8")

            savings_ledger.offload_to_gemini_app(
                home,
                ws,
                raw_text="Error: timeout on endpoint\n" * 300,
                task_hint="总结超时日志",
                dispatch_live=False,
                dry_run=False,
            )

            summary = savings_ledger.build_savings_summary(
                home,
                inst_root,
                ws,
                mcp_target="master",
                turns_today=12,
                probe_rtk=False,
            )
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["mcp_noise_reduction"]["saved_per_turn"], 4000)
            self.assertEqual(summary["mcp_noise_reduction"]["saved_today"], 48000)
            self.assertEqual(summary["gemini_offload"]["count_today"], 1)
            self.assertEqual(summary["gemini_offload"]["briefs_count"], 1)
            self.assertGreater(summary["total_saved_tokens_today"], 48000)


if __name__ == "__main__":
    unittest.main()
