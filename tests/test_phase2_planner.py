import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import phase2_planner


def _write_sha(path: Path, data: dict) -> str:
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


class TestPhase2Planner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.instances = self.home / ".antigravity_multi_instances"

        master_mcp = self.home / ".gemini" / "config" / "mcp_config.json"
        _write_sha(master_mcp, {
            "mcpServers": {
                "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
                "secret-srv": {"command": "node", "env": {"API_TOKEN": "super-secret-value"}},
            }
        })

        # Idle valid account
        acc3 = self.instances / "3-idle" / ".gemini" / "config"
        _write_sha(acc3 / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        _write_sha(acc3 / "config.json", {"plugins": {}, "sidecars": {"private-uuid": {"id": "abc"}}})

        # Empty 0-byte account
        acc1 = self.instances / "1-empty" / ".gemini" / "config"
        acc1.mkdir(parents=True)
        (acc1 / "mcp_config.json").write_text("", encoding="utf-8")
        _write_sha(acc1 / "config.json", {"plugins": {}})

        # Symlink control account
        acc8 = self.instances / "8-ctrl" / ".gemini" / "config"
        acc8.mkdir(parents=True)
        os.symlink(master_mcp, acc8 / "mcp_config.json")
        _write_sha(acc8 / "config.json", {"plugins": {}})

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_account_mcp_dry_run_success_and_zero_writes(self):
        res = phase2_planner.plan_single_account_mcp_dry_run(
            self.home, self.instances, "3-idle", "context7"
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "planned")
        self.assertEqual(res["writes_performed"], 0)
        self.assertEqual(res["action"], "add")
        self.assertTrue(res["integrity_proof"]["mcp_unchanged"])
        self.assertTrue(res["integrity_proof"]["config_json_unchanged"])
        self.assertEqual(res["idempotent_second_pass_diff_count"], 0)
        self.assertEqual(res["planned_redacted_diff"]["preserved_other_servers"], ["codegraph"])

    def test_single_account_mcp_dry_run_blocks_empty_symlink_and_credentials(self):
        r_empty = phase2_planner.plan_single_account_mcp_dry_run(
            self.home, self.instances, "1-empty", "context7"
        )
        self.assertFalse(r_empty["ok"])
        self.assertEqual(r_empty["status"], "blocked(empty_config)")
        self.assertTrue(r_empty["integrity_proof"]["mcp_unchanged"])

        r_sym = phase2_planner.plan_single_account_mcp_dry_run(
            self.home, self.instances, "8-ctrl", "context7"
        )
        self.assertFalse(r_sym["ok"])
        self.assertEqual(r_sym["status"], "blocked(symlink_to_master)")

        r_cred = phase2_planner.plan_single_account_mcp_dry_run(
            self.home, self.instances, "3-idle", "secret-srv"
        )
        self.assertFalse(r_cred["ok"])
        self.assertEqual(r_cred["status"], "blocked(contains_credentials)")
        self.assertNotIn("super-secret-value", json.dumps(r_cred, ensure_ascii=False))

    def test_manifest_bundle_rejects_draft_mixed_batch_and_hash_mismatch(self):
        mdir = self.root / "manifests"
        snap = "snap-20261216-0001"
        inv_sha = _write_sha(mdir / "cli-inventory.json", {"snapshot_id": snap})
        draft_sha = _write_sha(mdir / "cli-manifest.draft.json", {"snapshot_id": snap, "status": "draft_pending_approval", "brew_common": []})
        _write_sha(mdir / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "draft_pending_approval",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha},
                "cli-manifest.draft.json": {"sha256": draft_sha},
            },
        })

        # 1. Rejects draft
        r_draft = phase2_planner.plan_intel_cli_dry_run(mdir, "rg", manifest_filename="cli-manifest.draft.json")
        self.assertFalse(r_draft["ok"])
        self.assertEqual(r_draft["status"], "rejected(draft_not_approved)")

        # 2. Rejects mixed batch (snapshot_id mismatch)
        app_sha = _write_sha(mdir / "cli-manifest.approved.json", {"snapshot_id": "snap-OTHER", "status": "approved", "brew_common": []})
        _write_sha(mdir / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "approved",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha},
                "cli-manifest.approved.json": {"sha256": app_sha},
            },
        })
        r_mix = phase2_planner.plan_intel_cli_dry_run(mdir, "rg")
        self.assertFalse(r_mix["ok"])
        self.assertEqual(r_mix["status"], "rejected(mixed_batch_snapshot_mismatch)")

        # 3. Rejects sha256 mismatch
        _write_sha(mdir / "cli-manifest.approved.json", {"snapshot_id": snap, "status": "approved", "brew_common": [{"formula": "ripgrep", "binary": "rg", "verified_version": "14.1.0"}]})
        _write_sha(mdir / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "approved",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha},
                "cli-manifest.approved.json": {"sha256": "deadbeef"},
            },
        })
        r_sha = phase2_planner.plan_intel_cli_dry_run(mdir, "rg")
        self.assertFalse(r_sha["ok"])
        self.assertEqual(r_sha["status"], "rejected(sha256_mismatch)")

    def test_intel_cli_dry_run_succeeds_for_verified_approved_bundle_and_blocks_codex(self):
        mdir = self.root / "manifests_ok"
        snap = "snap-20261216-ok"
        inv_sha = _write_sha(mdir / "cli-inventory.json", {"snapshot_id": snap})
        man_sha = _write_sha(mdir / "cli-manifest.approved.json", {
            "snapshot_id": snap,
            "status": "approved",
            "brew_common": [
                {"formula": "ripgrep", "binary": "rg", "verified_version": "15.1.0", "verify_cmd": "rg --version"}
            ],
        })
        _write_sha(mdir / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "approved",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha},
                "cli-manifest.approved.json": {"sha256": man_sha},
            },
        })

        r_codex = phase2_planner.plan_intel_cli_dry_run(mdir, "codex")
        self.assertFalse(r_codex["ok"])
        self.assertEqual(r_codex["status"], "rejected(static_only_cli_forbidden)")

        r_ok = phase2_planner.plan_intel_cli_dry_run(mdir, "rg")
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["status"], "planned")
        self.assertEqual(r_ok["writes_performed"], 0)
        self.assertFalse(r_ok["carries_m5_account_config"])
        self.assertEqual(r_ok["cli"]["formula"], "ripgrep")
        self.assertEqual(r_ok["cli"]["expected_target_path"], "/usr/local/bin/rg")

    def test_step2_guards_block_parent_symlink_hardlink_and_nested_credentials(self):
        # 1. 父目录 config/ 软链逃逸
        outside = self.root / "outside_cfg"
        _write_sha(outside / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        (self.instances / "acc-psym" / ".gemini").mkdir(parents=True)
        os.symlink(outside, self.instances / "acc-psym" / ".gemini" / "config")
        r_psym = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "acc-psym", "context7")
        self.assertFalse(r_psym["ok"])
        self.assertEqual(r_psym["status"], "blocked(parent_symlink_escape)")

        # 2. 硬链共享目标 (st_nlink > 1)
        acc_hl = self.instances / "acc-hl" / ".gemini" / "config"
        _write_sha(acc_hl / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        os.link(acc_hl / "mcp_config.json", self.root / "hl_alias.json")
        r_hl = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "acc-hl", "context7")
        self.assertFalse(r_hl["ok"])
        self.assertEqual(r_hl["status"], "blocked(hardlink_shared_target)")

        # 3. 递归凭据深检：sandboxConfig 嵌套 token、URL 凭据、命令行 --token 参数
        master_mcp = self.home / ".gemini" / "config" / "mcp_config.json"
        _write_sha(master_mcp, {
            "mcpServers": {
                "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
                "nested-sandbox-token": {
                    "command": "node",
                    "args": ["srv.js"],
                    "sandboxConfig": {"network": {"bearerToken": "ghp_NestedSecretToken999999"}},
                },
                "url-cred": {
                    "command": "npx",
                    "args": ["https://alice:topsecretpass@example.com/mcp"],
                },
                "arg-token": {
                    "command": "npx",
                    "args": ["tool", "--api-key=sk-1234567890abcdefghijklmnop"],
                },
            }
        })
        for srv, leak in (
            ("nested-sandbox-token", "ghp_NestedSecretToken999999"),
            ("url-cred", "topsecretpass"),
            ("arg-token", "sk-1234567890abcdefghijklmnop"),
        ):
            r = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "3-idle", srv)
            self.assertFalse(r["ok"], srv)
            self.assertEqual(r["status"], "blocked(contains_credentials)", srv)
            self.assertNotIn(leak, json.dumps(r, ensure_ascii=False))

    def test_step2_sandbox_apply_idempotent_add_only_and_guards(self):
        plan = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "3-idle", "context7")
        sha = plan["desired_entry_sha256"]

        # 摘要不匹配拒绝
        r_bad_sha = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7", expected_entry_sha256="deadbeef"
        )
        self.assertFalse(r_bad_sha["ok"])
        self.assertEqual(r_bad_sha["status"], "blocked(entry_digest_mismatch)")
        self.assertEqual(r_bad_sha["writes_performed"], 0)

        # 活跃实例拒绝
        r_active = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7",
            expected_entry_sha256=sha,
            is_instance_active_fn=lambda acc: (True, "running_pid=1234"),
        )
        self.assertFalse(r_active["ok"])
        self.assertEqual(r_active["status"], "blocked(instance_active)")
        self.assertEqual(r_active["writes_performed"], 0)

        # 正常首轮 add + 0600 快照 + config.json 未变
        r1 = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7", expected_entry_sha256=sha
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["status"], "applied")
        self.assertEqual(r1["writes_performed"], 1)
        self.assertEqual(r1["snapshot"]["mode"], "0o600")
        self.assertTrue(r1["integrity_proof"]["config_json_unchanged"])

        # 第二轮幂等 noop（零写入）
        r2 = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7", expected_entry_sha256=sha
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["status"], "noop")
        self.assertEqual(r2["writes_performed"], 0)

        # add-only 模式下拒绝覆写已存在但内容不同的条目
        master_mcp = self.home / ".gemini" / "config" / "mcp_config.json"
        _write_sha(master_mcp, {
            "mcpServers": {
                "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp@2.0.0"]},
            }
        })
        r_upd = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7", add_only=True
        )
        self.assertFalse(r_upd["ok"])
        self.assertEqual(r_upd["status"], "blocked(overwrite_forbidden_in_add_only_mode)")
        self.assertEqual(r_upd["writes_performed"], 0)

    def test_step2_concurrent_mod_rollback_and_production_guard(self):
        # 1. 写入前并发改动 -> 拒绝且零覆写
        acc_path = self.instances / "3-idle" / ".gemini" / "config" / "mcp_config.json"
        ext_body = '{"mcpServers": {"codegraph": {"command": "cg"}, "ext": {"command": "x"}}}\n'
        r_before = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7",
            _test_hook_before_write=lambda p: p.write_text(ext_body, encoding="utf-8"),
        )
        self.assertFalse(r_before["ok"])
        self.assertEqual(r_before["status"], "blocked(concurrent_modification_before_write)")
        self.assertEqual(r_before["writes_performed"], 0)
        self.assertEqual(acc_path.read_text(encoding="utf-8"), ext_body)

        # 2. 写入后核验失败且无并发改动 -> 干净回滚恢复字节级一致 SHA-256
        orig_sha = hashlib.sha256(acc_path.read_bytes()).hexdigest()
        r_rb = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7",
            _test_hook_force_post_verify_fail=True,
        )
        self.assertFalse(r_rb["ok"])
        self.assertEqual(r_rb["status"], "rolled_back(post_verify_failed)")
        self.assertTrue(r_rb["rollback"]["performed"])
        self.assertTrue(r_rb["rollback"]["restored_exact_before_sha256"])
        self.assertEqual(hashlib.sha256(acc_path.read_bytes()).hexdigest(), orig_sha)

        # 3. 写入后核验失败且被并发修改 -> 中止回滚不覆盖
        conc_body = '{"mcpServers": {"codegraph": {"command": "cg"}, "winner": {"command": "keep"}}}\n'
        r_abort = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7",
            _test_hook_after_write_before_verify=lambda p: p.write_text(conc_body, encoding="utf-8"),
            _test_hook_force_post_verify_fail=True,
        )
        self.assertFalse(r_abort["ok"])
        self.assertEqual(r_abort["status"], "rollback_aborted(concurrent_modification_after_write)")
        self.assertFalse(r_abort["rollback"]["performed"])
        self.assertTrue(r_abort["rollback"]["conflict_detected"])
        self.assertEqual(acc_path.read_text(encoding="utf-8"), conc_body)

        # 4. 默认沙盒模式禁止生产实例路径
        r_prod = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-idle", "context7",
            production_instances_root=self.instances,
        )
        self.assertFalse(r_prod["ok"])
        self.assertEqual(r_prod["status"], "blocked(production_write_disabled_in_sandbox_mode)")
        self.assertEqual(r_prod["writes_performed"], 0)

        # 5. 一键沙盒演练全套 10 项通过
        rehearsal = phase2_planner.run_step2_sandbox_rehearsal(real_home_dir=self.home)
        self.assertTrue(rehearsal["ok"])
        self.assertEqual(rehearsal["production_writes_performed"], 0)
        self.assertEqual(rehearsal["cases_total"], 10)
        self.assertEqual(rehearsal["cases_passed"], rehearsal["cases_total"])

    def test_step2_pilot_entry_final_replace_check_and_exception_mode_restore(self):
        # 准备名为 3-rewihbhsuh 的沙盒账号用于测试专用正式入口
        acc3 = self.instances / "3-rewihbhsuh" / ".gemini" / "config"
        before_sha = _write_sha(acc3 / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        _write_sha(acc3 / "config.json", {"plugins": {}, "sidecars": {"k": "v"}})
        os.chmod(acc3 / "mcp_config.json", 0o644)

        plan = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "3-rewihbhsuh", "context7")
        entry_sha = plan["desired_entry_sha256"]

        # 1. 非 arm64 / 缺摘要绑定 / 缺空闲证明 / 空闲检测异常 / 基线 SHA-256 不匹配 -> 全拒写
        r_arch = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="x86_64",
        )
        self.assertEqual(r_arch["status"], "blocked(unsupported_arch_for_m5_pilot)")

        r_nobind = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256="",
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="arm64",
        )
        self.assertEqual(r_nobind["status"], "blocked(missing_required_approval_binding)")

        r_noidle = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            is_instance_active_fn=None, arch_override="arm64",
        )
        self.assertEqual(r_noidle["status"], "blocked(idle_state_unproven)")

        def _broken_probe(_):
            raise RuntimeError("ps failed")
        r_erridle = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            is_instance_active_fn=_broken_probe, arch_override="arm64",
        )
        self.assertEqual(r_erridle["status"], "blocked(idle_state_unproven)")

        r_badbase = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256="0000",
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="arm64",
        )
        self.assertEqual(r_badbase["status"], "blocked(target_baseline_sha256_mismatch)")

        # 2. 替换前最后瞬间被并发改动 -> 拒写零覆写
        ext_body = '{"mcpServers": {"codegraph": {"command": "cg"}, "late": {"command": "y"}}}\n'
        r_rep = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-rewihbhsuh", "context7",
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            _test_hook_before_replace=lambda p: p.write_text(ext_body, encoding="utf-8"),
        )
        self.assertEqual(r_rep["status"], "blocked(concurrent_modification_before_replace)")
        self.assertEqual(r_rep["writes_performed"], 0)
        self.assertEqual((acc3 / "mcp_config.json").read_text(encoding="utf-8"), ext_body)

        # 恢复 0o644 原件，测试写后核验抛异常 -> 回滚并还原原权限 0o644
        before_sha2 = _write_sha(acc3 / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        os.chmod(acc3 / "mcp_config.json", 0o644)
        r_exc = phase2_planner.apply_single_account_mcp_sandboxed(
            self.home, self.instances, "3-rewihbhsuh", "context7",
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha2,
            _test_hook_post_verify_exception=True,
        )
        self.assertEqual(r_exc["status"], "rolled_back(post_verify_failed)")
        self.assertTrue(r_exc["rollback"]["restored_exact_before_sha256"])
        self.assertTrue(r_exc["rollback"]["restored_exact_before_mode"])
        self.assertEqual(os.lstat(acc3 / "mcp_config.json").st_mode & 0o777, 0o644)

        # 3. 专用正式入口合法执行 -> 磁盘写入成功但 app_runtime_verified 明确为 False；第二遍 noop
        r_ok = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha2,
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="arm64",
        )
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["status"], "applied")
        self.assertTrue(r_ok["disk_write_verified"])
        self.assertFalse(r_ok["app_runtime_verified"])
        self.assertTrue(r_ok["integrity_proof"]["mcp_full_bytes_matched"])
        self.assertTrue(r_ok["integrity_proof"]["mcp_mode_preserved"])

        after_sha = r_ok["integrity_proof"]["mcp_after_sha256"]
        r_noop = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=after_sha,
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="arm64",
        )
        self.assertTrue(r_noop["ok"])
        self.assertEqual(r_noop["status"], "noop")
        self.assertEqual(r_noop["writes_performed"], 0)

    def test_step2_strict_idle_probe_timeout_and_multi_instance_detection(self):
        import subprocess
        acc3 = self.instances / "3-rewihbhsuh" / ".gemini" / "config"
        before_sha = _write_sha(acc3 / "mcp_config.json", {"mcpServers": {"codegraph": {"command": "cg"}}})
        _write_sha(acc3 / "config.json", {"plugins": {}})
        plan = phase2_planner.plan_single_account_mcp_dry_run(self.home, self.instances, "3-rewihbhsuh", "context7")
        entry_sha = plan["desired_entry_sha256"]

        # 回归 1：进程探测超时必须拒写（绝不降级成空闲）
        def _timeout_ps():
            raise subprocess.TimeoutExpired(cmd=["/bin/ps"], timeout=3.0)
        probe_timeout = phase2_planner.make_strict_instance_idle_probe(self.instances, ps_runner=_timeout_ps)
        r_to = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            is_instance_active_fn=probe_timeout, arch_override="arm64",
        )
        self.assertFalse(r_to["ok"])
        self.assertEqual(r_to["status"], "blocked(idle_state_unproven)")
        self.assertEqual(r_to["writes_performed"], 0)

        # 回归 2：多实例并存（8 号排在前面、3 号排在后面）必须精准识别 3 号仍在运行并拒写
        inst3_real = str((self.instances / "3-rewihbhsuh").resolve())
        inst8_real = str((self.instances / "8-ctrl").resolve())
        multi_ps_out = (
            f"10001 /Applications/Antigravity.app/Contents/MacOS/Electron --user-data-dir={inst8_real}\n"
            f"10002 /Applications/Antigravity.app/Contents/MacOS/Electron --user-data-dir={inst3_real}\n"
        )
        probe_multi = phase2_planner.make_strict_instance_idle_probe(
            self.instances, ps_runner=lambda: (0, multi_ps_out, "")
        )
        r_multi = phase2_planner.apply_m5_pilot_account3_context7(
            self.home, self.instances,
            expected_entry_sha256=entry_sha, expected_before_sha256=before_sha,
            is_instance_active_fn=probe_multi, arch_override="arm64",
        )
        self.assertFalse(r_multi["ok"])
        self.assertEqual(r_multi["status"], "blocked(instance_active)")
        self.assertEqual(r_multi["writes_performed"], 0)

    def test_approve_cli_manifest_and_verified_allowlist_and_governance_snapshot(self):
        # 1. 批准清单：合法草案定稿成功并立即通过 validate_manifest_bundle
        mdir = self.root / "manifests_approve"
        snap = "snap-20261216-app"
        inv_sha = _write_sha(mdir / "cli-inventory.json", {"snapshot_id": snap})
        draft_sha = _write_sha(mdir / "cli-manifest.draft.json", {
            "snapshot_id": snap,
            "status": "draft_pending_approval",
            "brew_common": [{"formula": "ripgrep", "binary": "rg", "verified_version": "15.2.0"}],
            "npm_global": [],
            "uv_tools": [],
            "standalone_clis": [],
        })
        _write_sha(mdir / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "draft_pending_approval",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha},
                "cli-manifest.draft.json": {"sha256": draft_sha},
            },
        })
        res = phase2_planner.approve_cli_manifest_bundle(mdir)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "approved")
        self.assertEqual(os.lstat(mdir / "cli-manifest.approved.json").st_mode & 0o777, 0o600)
        plan_rg = phase2_planner.plan_intel_cli_dry_run(mdir, "rg")
        self.assertTrue(plan_rg["ok"])

        # 2. 含 codex 的草案必须拒批
        mdir_bad = self.root / "manifests_bad"
        inv_sha2 = _write_sha(mdir_bad / "cli-inventory.json", {"snapshot_id": snap})
        draft_sha2 = _write_sha(mdir_bad / "cli-manifest.draft.json", {
            "snapshot_id": snap,
            "status": "draft_pending_approval",
            "standalone_clis": [{"name": "codex"}],
        })
        _write_sha(mdir_bad / "latest-snapshot.json", {
            "snapshot_id": snap,
            "status": "draft_pending_approval",
            "files": {
                "cli-inventory.json": {"sha256": inv_sha2},
                "cli-manifest.draft.json": {"sha256": draft_sha2},
            },
        })
        res_bad = phase2_planner.approve_cli_manifest_bundle(mdir_bad)
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["status"], "rejected(static_only_cli_forbidden)")

        # 3. 白名单校验：非 3/6/10 号（例如 1-empty）直接拦截
        r_deny = phase2_planner.apply_m5_verified_account_context7(
            self.home, self.instances, "1-empty",
            expected_entry_sha256="a", expected_before_sha256="b",
            is_instance_active_fn=lambda _: (False, "idle"), arch_override="arm64",
        )
        self.assertFalse(r_deny["ok"])
        self.assertEqual(r_deny["status"], "blocked(account_not_in_verified_pilot_allowlist)")

        # 4. 治理快照纯只读输出完整字段
        gov = phase2_planner.build_governance_snapshot(self.home, self.instances, mdir, days=1)
        self.assertTrue(gov["ok"])
        self.assertTrue(gov["cli_manifest"]["approved_verified"])
        self.assertIn("burn", gov)
        self.assertIn("pool", gov)
        self.assertIn("mcp_drift", gov)


if __name__ == "__main__":
    unittest.main()
