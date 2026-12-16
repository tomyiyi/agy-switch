import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

import mcp_profiles


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestMcpProfiles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.instances = self.root / "instances"
        self.master_cfg = self.home / ".gemini" / "config" / "mcp_config.json"
        self.master_cfg.parent.mkdir(parents=True, exist_ok=True)
        self.instances.mkdir(parents=True, exist_ok=True)

        self.sample_data = {
            "mcpServers": {
                "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
                "agy-gemini-bridge": {"command": "/usr/bin/python3", "args": ["bridge.py"]},
                "chrome-devtools": {"command": "npx", "args": ["chrome-devtools-mcp"]},
                "jianying-official": {"command": "jianying-mcp", "env": {"KEEP_SECRET": "do_not_touch"}},
                "notebooklm-mcp": {"command": "notebooklm-mcp"},
                "codebase-memory-mcp": {"command": "codebase-memory-mcp"},
            }
        }
        self.master_cfg.write_text(json.dumps(self.sample_data, indent=2) + "\n", encoding="utf-8")
        os.chmod(self.master_cfg, 0o644)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_preview_profiles_and_savings(self) -> None:
        res = mcp_profiles.preview_mcp_profiles(self.home, self.instances, target="master")
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_servers"], 6)
        self.assertEqual(res["enabled_count"], 6)
        self.assertEqual(res["active_profile_id"], "full")
        light = next(p for p in res["profiles"] if p["id"] == "light")
        self.assertEqual(light["enabled_count"], 2)
        self.assertEqual(light["disabled_count"], 4)
        self.assertGreater(light["est_saved_tokens"], 5000)

    def test_apply_light_preserves_env_mode_and_restores(self) -> None:
        orig_sha = _sha256(self.master_cfg)
        # dry-run 不写入
        dry = mcp_profiles.apply_mcp_profile(self.home, self.instances, "light", target="master", dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["status"], "planned")
        self.assertEqual(dry["writes_performed"], 0)
        self.assertEqual(_sha256(self.master_cfg), orig_sha)

        # 正式切换 light
        res = mcp_profiles.apply_mcp_profile(self.home, self.instances, "light", target="master")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "applied")
        self.assertEqual(res["writes_performed"], 1)
        self.assertTrue(res["requires_restart"])
        self.assertEqual(res["enabled_count"], 2)
        self.assertEqual(res["disabled_count"], 4)

        # 原文件权限保留 0o644，备份权限 0o600
        self.assertEqual(stat.S_IMODE(os.lstat(self.master_cfg).st_mode), 0o644)
        bak_path = Path(res["backup_path"])
        self.assertTrue(bak_path.is_file())
        self.assertEqual(stat.S_IMODE(os.lstat(bak_path).st_mode), 0o600)

        # 检查 env 完整保留、仅切了 disabled
        after = json.loads(self.master_cfg.read_text(encoding="utf-8"))
        self.assertEqual(after["mcpServers"]["jianying-official"]["env"]["KEEP_SECRET"], "do_not_touch")
        self.assertTrue(after["mcpServers"]["jianying-official"]["disabled"])
        self.assertNotIn("disabled", after["mcpServers"]["context7"])

        # 二次切换幂等 noop
        res2 = mcp_profiles.apply_mcp_profile(self.home, self.instances, "light", target="master")
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["status"], "noop")
        self.assertEqual(res2["writes_performed"], 0)

        # 一键恢复快照 -> 逐字节还原原始 SHA-256
        restored = mcp_profiles.restore_last_mcp_profile_backup(self.home, self.instances, target="master")
        self.assertTrue(restored["ok"])
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(_sha256(self.master_cfg), orig_sha)

    def test_security_guards_block_unsafe_targets(self) -> None:
        # 1. 0 字节文件拒绝
        acc_empty = self.instances / "1-empty" / ".gemini" / "config" / "mcp_config.json"
        acc_empty.parent.mkdir(parents=True, exist_ok=True)
        acc_empty.write_bytes(b"")
        r_empty = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="1-empty", is_instance_active_fn=lambda _: (False, "")
        )
        self.assertFalse(r_empty["ok"])
        self.assertEqual(r_empty["status"], "blocked(empty_config)")
        self.assertEqual(r_empty["writes_performed"], 0)

        # 2. 软链拒绝
        acc_sym = self.instances / "8-sym" / ".gemini" / "config" / "mcp_config.json"
        acc_sym.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.master_cfg, acc_sym)
        r_sym = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="8-sym", is_instance_active_fn=lambda _: (False, "")
        )
        self.assertFalse(r_sym["ok"])
        self.assertEqual(r_sym["status"], "blocked(symlink_target)")

        # 3. 硬链拒绝
        acc_hl = self.instances / "7-hl" / ".gemini" / "config" / "mcp_config.json"
        acc_hl.parent.mkdir(parents=True, exist_ok=True)
        acc_hl.write_text(json.dumps(self.sample_data), encoding="utf-8")
        os.link(acc_hl, self.root / "alias.json")
        r_hl = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="7-hl", is_instance_active_fn=lambda _: (False, "")
        )
        self.assertFalse(r_hl["ok"])
        self.assertEqual(r_hl["status"], "blocked(hardlink_shared_target)")

        # 4. 隔离账号缺空闲证明 / 运行中拒绝
        acc_ok = self.instances / "3-ok" / ".gemini" / "config" / "mcp_config.json"
        acc_ok.parent.mkdir(parents=True, exist_ok=True)
        acc_ok.write_text(json.dumps(self.sample_data), encoding="utf-8")
        r_unproven = mcp_profiles.apply_mcp_profile(self.home, self.instances, "light", target="3-ok")
        self.assertEqual(r_unproven["status"], "blocked(idle_state_unproven)")
        r_active = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="3-ok", is_instance_active_fn=lambda _: (True, "pid=99")
        )
        self.assertEqual(r_active["status"], "blocked(instance_active)")

        # 5. 未知 profile 拒绝
        r_unk = mcp_profiles.apply_mcp_profile(self.home, self.instances, "nonexistent", target="master")
        self.assertEqual(r_unk["status"], "blocked(unknown_profile)")

    def test_conflict_aware_rollback_restore_lock_and_symlink_disclosure(self) -> None:
        import fcntl
        # 1. 建立指向 master 的软链对照账号 -> 必须在预览和切换中披露
        acc_sym = self.instances / "8-sym" / ".gemini" / "config" / "mcp_config.json"
        acc_sym.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.master_cfg, acc_sym)
        prev = mcp_profiles.preview_mcp_profiles(self.home, self.instances, target="master")
        self.assertEqual(prev["affected_symlink_accounts"], ["8-sym"])

        # 2. 写后并发修改 -> 中止回滚不覆盖外部写入
        external_text = '{"mcpServers": {"external_keep": {"command": "ok"}}}\n'
        def _mutate_after(p: Path) -> None:
            p.write_text(external_text, encoding="utf-8")
        r_abort = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="master",
            _test_hook_after_write_before_verify=_mutate_after,
            _test_hook_force_post_verify_fail=True,
        )
        self.assertFalse(r_abort["ok"])
        self.assertEqual(r_abort["status"], "rollback_aborted(concurrent_modification_after_write)")
        self.assertEqual(self.master_cfg.read_text(encoding="utf-8"), external_text)

        # 恢复正常样本后测试：写后校验失败（无并发）-> 干净回滚且回读验真
        self.master_cfg.write_text(json.dumps(self.sample_data, indent=2) + "\n", encoding="utf-8")
        orig_sha = _sha256(self.master_cfg)
        r_rb = mcp_profiles.apply_mcp_profile(
            self.home, self.instances, "light", target="master",
            _test_hook_force_post_verify_fail=True,
        )
        self.assertFalse(r_rb["ok"])
        self.assertEqual(r_rb["status"], "rolled_back(post_verify_failed)")
        self.assertTrue(r_rb["rollback"]["restored_exact_before_sha256"])
        self.assertEqual(_sha256(self.master_cfg), orig_sha)

        # 3. 正常切换后若被手工改动，一键恢复必须拒绝覆盖
        r_ok = mcp_profiles.apply_mcp_profile(self.home, self.instances, "light", target="master")
        self.assertTrue(r_ok["ok"])
        manual_edit = '{"mcpServers": {"manual_added": {"command": "echo"}}}\n'
        self.master_cfg.write_text(manual_edit, encoding="utf-8")
        r_block = mcp_profiles.restore_last_mcp_profile_backup(self.home, self.instances, target="master")
        self.assertFalse(r_block["ok"])
        self.assertEqual(r_block["status"], "blocked(concurrent_modification_since_apply)")
        self.assertEqual(self.master_cfg.read_text(encoding="utf-8"), manual_edit)

        # 4. 验证与 phase2_planner 共享同一锁文件 .agy-switch-mcp.lock
        lock_file = self.master_cfg.parent / ".agy-switch-mcp.lock"
        fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r_busy = mcp_profiles.apply_mcp_profile(self.home, self.instances, "full", target="master")
            self.assertFalse(r_busy["ok"])
            self.assertEqual(r_busy["status"], "blocked(lock_busy)")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def test_layers_multi_toggle_and_ghost_cache_cleanup(self) -> None:
        # 1. 三层分类
        layers = mcp_profiles.classify_mcp_layers(self.home, self.instances, target="master")
        self.assertTrue(layers["ok"])
        base_names = [x["name"] for x in layers["base_servers"]]
        overlay_names = [x["name"] for x in layers["overlay_packs"]]
        cand_names = [x["name"] for x in layers["cli_skill_candidates"]]
        self.assertIn("context7", base_names)
        self.assertIn("chrome-devtools", overlay_names)
        self.assertIn("jianying-official", cand_names)

        # 2. 非互斥多选叠加：只关闭 jianying-official 与 notebooklm-mcp，其余全保留启用
        t1 = mcp_profiles.toggle_mcp_servers(
            self.home, self.instances, disable=["jianying-official", "notebooklm-mcp"], target="master"
        )
        self.assertTrue(t1["ok"])
        self.assertEqual(t1["status"], "applied")
        self.assertEqual(t1["disabled"], ["jianying-official", "notebooklm-mcp"])
        after = json.loads(self.master_cfg.read_text(encoding="utf-8"))
        self.assertTrue(after["mcpServers"]["jianying-official"]["disabled"])
        self.assertNotIn("disabled", after["mcpServers"]["chrome-devtools"])

        # 再单独开启 notebooklm-mcp（不影响 jianying-official 保持关闭）
        t2 = mcp_profiles.toggle_mcp_servers(
            self.home, self.instances, enable=["notebooklm-mcp"], target="master"
        )
        self.assertTrue(t2["ok"])
        self.assertEqual(t2["enabled"], ["notebooklm-mcp"])
        after2 = json.loads(self.master_cfg.read_text(encoding="utf-8"))
        self.assertNotIn("disabled", after2["mcpServers"]["notebooklm-mcp"])
        self.assertTrue(after2["mcpServers"]["jianying-official"]["disabled"])

        # 3. 三处幽灵缓存扫描与清理（保留活跃 context7，清除已不存在的 old-ghost）
        cache_dir = self.home / ".gemini" / "antigravity" / "mcp"
        (cache_dir / "context7").mkdir(parents=True, exist_ok=True)
        (cache_dir / "context7" / "tools.json").write_text("{}", encoding="utf-8")
        (cache_dir / "old-ghost").mkdir(parents=True, exist_ok=True)
        (cache_dir / "old-ghost" / "tools.json").write_text("{\"stale\":true}", encoding="utf-8")

        aud = mcp_profiles.audit_mcp_ghost_caches(self.home, self.instances)
        self.assertEqual(aud["ghost_count"], 1)
        self.assertEqual(aud["entries"][0]["name"], "old-ghost")

        cln = mcp_profiles.clean_mcp_ghost_caches(self.home, self.instances)
        self.assertTrue(cln["ok"])
        self.assertEqual(cln["cleaned_count"], 1)
        self.assertFalse((cache_dir / "old-ghost").exists())
        self.assertTrue((cache_dir / "context7").exists())


class TestLongSessionBurnGuard(unittest.TestCase):
    def test_yellow_and_red_risk_levels(self) -> None:
        import server
        with tempfile.TemporaryDirectory() as tmp:
            tr = Path(tmp) / "transcript.jsonl"
            tr.write_text('{"role":"user","content":"hi"}\n', encoding="utf-8")
            sessions = [{"account_id": "acc1", "path": str(tr)}]
            orig_parse = server._parse_transcript_usage
            try:
                # 1. 绿灯 (<120K)
                server._parse_transcript_usage = lambda _: {"turns": 3, "latest_context_tokens": 50000, "conv_id": "c1"}
                g = server.check_long_session_guard("acc1", "", sessions, auto_handoff=False)
                self.assertEqual(g["risk_level"], "green")
                self.assertFalse(g["should_warn"])

                # 2. 黄灯 (120K - 149K)
                server._parse_transcript_usage = lambda _: {"turns": 5, "latest_context_tokens": 128000, "conv_id": "c1"}
                y = server.check_long_session_guard("acc1", "", sessions, auto_handoff=False)
                self.assertEqual(y["risk_level"], "yellow")
                self.assertTrue(y["should_warn"])
                self.assertIn("120K", y["reason"])

                # 3. 红灯 (>=150K)
                server._parse_transcript_usage = lambda _: {"turns": 6, "latest_context_tokens": 165000, "conv_id": "c1"}
                r = server.check_long_session_guard("acc1", "", sessions, auto_handoff=False)
                self.assertEqual(r["risk_level"], "red")
                self.assertTrue(r["should_warn"])
                self.assertIn("150K", r["reason"])
            finally:
                server._parse_transcript_usage = orig_parse


if __name__ == "__main__":
    unittest.main()
