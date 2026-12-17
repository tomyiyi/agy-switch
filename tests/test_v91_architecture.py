#!/usr/bin/env python3
"""v9.1 架构加固单测：CLI 版本口径一致性 + 只读体检零篡改 state.json 守卫。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = ROOT / "server.py"


class TestV91Architecture(unittest.TestCase):
    def _run_server_cli(self, args: list[str], home_dir: Path) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["PYTHONUTF8"] = "1"
        return subprocess.run(
            [sys.executable, str(SERVER_PY), *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_cli_help_reports_v910_not_v57(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = self._run_server_cli(["--help"], Path(td))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("9.1.0", res.stdout)
            self.assertNotIn("v5.7", res.stdout)

    def test_readonly_egress_and_phase1_audit_never_create_or_mutate_state_json(self) -> None:
        readonly_commands = [
            ["--cli-egress-health"],
            ["--cli-phase1-audit", "--audit-days", "1"],
        ]

        # 1) 沙盒内不存在 state.json：只读命令必须成功且绝不创建 state.json
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            state_file = home / ".agy-switch" / "state.json"
            for cmd in readonly_commands:
                res = self._run_server_cli(cmd, home)
                self.assertEqual(res.returncode, 0, msg=f"{cmd} failed: {res.stderr}")
                payload = json.loads(res.stdout)
                self.assertIsInstance(payload, dict)
                self.assertFalse(
                    state_file.exists(),
                    msg=f"{cmd} unexpectedly created {state_file}",
                )

        # 2) 沙盒内已存在 state.json：只读命令必须成功且字节内容与 mtime 均零变化
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            state_dir = home / ".agy-switch"
            state_dir.mkdir(parents=True, exist_ok=True)
            state_file = state_dir / "state.json"
            initial_bytes = json.dumps({"active": "sentinel", "notes": {"a": "keep"}}, ensure_ascii=False).encode("utf-8")
            state_file.write_bytes(initial_bytes)
            initial_mtime_ns = state_file.stat().st_mtime_ns

            for cmd in readonly_commands:
                res = self._run_server_cli(cmd, home)
                self.assertEqual(res.returncode, 0, msg=f"{cmd} failed: {res.stderr}")
                payload = json.loads(res.stdout)
                self.assertIsInstance(payload, dict)
                self.assertEqual(
                    state_file.read_bytes(),
                    initial_bytes,
                    msg=f"{cmd} mutated state.json content",
                )
                self.assertEqual(
                    state_file.stat().st_mtime_ns,
                    initial_mtime_ns,
                    msg=f"{cmd} touched state.json mtime",
                )

    def test_doctor_readonly_zero_public_network_and_zero_state_dir_writes(self) -> None:
        from unittest import mock
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import server

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            state_dir = home / ".agy-switch"
            state_dir.mkdir(parents=True, exist_ok=True)
            before_files = sorted(p.name for p in state_dir.iterdir())
            with mock.patch.object(server, "probe_network_quality", side_effect=AssertionError("public network probe forbidden in read_only doctor")):
                result = server.run_doctor({"workspace": str(home), "notes": {}}, read_only=True)
            self.assertIsInstance(result, dict)
            self.assertGreaterEqual(len(result.get("checks", [])), 10)
            after_files = sorted(p.name for p in state_dir.iterdir())
            self.assertEqual(before_files, after_files)

    def test_gemini_slot_epoch_detects_reset_and_prevents_stale_email_mismatch(self) -> None:
        from unittest import mock
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import server

        fake_accounts = [
            {"id": "2-old", "label": "2-old", "email": "old@gmail.com", "note": "FREE", "duplicate_of": ""},
            {"id": "5-new", "label": "5-new", "email": "new@gmail.com", "note": "PRO", "duplicate_of": ""},
        ]
        state = {"gemini_native_emails": {}, "gemini_native_slot_epochs": {}}
        with mock.patch.object(server, "save_state"), \
             mock.patch.object(server, "_get_gemini_slot_birth_time", return_value=1700000100), \
             mock.patch.object(server, "list_accounts", return_value=(fake_accounts, "", "", {})):
            server.bind_gemini_native_email("user1", "old@gmail.com", state)
            self.assertEqual(state["gemini_native_slot_epochs"]["user1"], 1700000100)

            # 1. 同目录创建时间：正常展示绑定邮箱
            details, unlinked = server.build_gemini_native_account_map(
                state, ["user1"], "user1", slot_birth_times={"user1": 1700000100}
            )
            self.assertEqual(details[0]["email"], "old@gmail.com")
            self.assertFalse(details[0]["slot_reset"])
            self.assertEqual([x["email"] for x in unlinked], ["new@gmail.com"])

            # 2. 退登重登导致 Data/user1 重建（birthtime 变化）：自动拦截张冠李戴
            details2, unlinked2 = server.build_gemini_native_account_map(
                state, ["user1"], "user1", slot_birth_times={"user1": 1700099999}
            )
            self.assertEqual(details2[0]["email"], "")
            self.assertTrue(details2[0]["slot_reset"])
            self.assertEqual(details2[0]["stale_email"], "old@gmail.com")
            self.assertEqual(sorted(x["email"] for x in unlinked2), ["new@gmail.com", "old@gmail.com"])

        # 3. 重新绑定新号后恢复正常
        with mock.patch.object(server, "save_state"), \
             mock.patch.object(server, "_get_gemini_slot_birth_time", return_value=1700099999), \
             mock.patch.object(server, "list_accounts", return_value=(fake_accounts, "", "", {})):
            server.bind_gemini_native_email("user1", "new@gmail.com", state)
            details3, _ = server.build_gemini_native_account_map(
                state, ["user1"], "user1", slot_birth_times={"user1": 1700099999}
            )
            self.assertEqual(details3[0]["email"], "new@gmail.com")
            self.assertFalse(details3[0]["slot_reset"])


if __name__ == "__main__":
    unittest.main()
