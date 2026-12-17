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


if __name__ == "__main__":
    unittest.main()
