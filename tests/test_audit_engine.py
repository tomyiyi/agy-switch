import datetime
import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

import audit_engine


class TestAuditEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.instances = self.home / ".antigravity_multi_instances"
        self.ws = self.root / "workspace"
        (self.home / ".gemini" / "config" / "plugins" / "heavy-plugin" / "skills" / "s1").mkdir(parents=True)
        (self.home / ".gemini" / "config" / "plugins" / "heavy-plugin" / "skills" / "s1" / "SKILL.md").write_text(
            "---\nname: s1\ndescription: A sample skill for testing\n---\nbody\n", encoding="utf-8"
        )
        (self.home / ".gemini" / "config" / "rules").mkdir(parents=True)
        (self.home / ".gemini" / "config" / "skills" / "only-cfg").mkdir(parents=True)
        (self.home / ".gemini" / "config" / "skills" / "only-cfg" / "SKILL.md").write_text(
            "---\nname: only-cfg\ndescription: only in config\n---\n", encoding="utf-8"
        )
        (self.home / ".gemini" / "antigravity" / "skills" / "only-agy").mkdir(parents=True)
        (self.home / ".gemini" / "antigravity" / "skills" / "only-agy" / "SKILL.md").write_text(
            "---\nname: only-agy\ndescription: only in agy\n---\n", encoding="utf-8"
        )
        (self.home / ".gemini" / "config" / "mcp_config.json").write_text(
            json.dumps({
                "mcpServers": {
                    "srv-a": {"command": "/usr/local/bin/srv-a", "env": {"API_SECRET": "master-secret-val"}},
                    "srv-b": {"command": "/usr/local/bin/srv-b"},
                }
            }),
            encoding="utf-8",
        )

        # Instance 1: synced symlink to master mcp & config/skills
        i1 = self.instances / "1-acc" / ".gemini"
        (i1 / "config").mkdir(parents=True)
        (i1 / "antigravity" / "mcp" / "big-mcp").mkdir(parents=True)
        for n in range(10):
            (i1 / "antigravity" / "mcp" / "big-mcp" / f"tool_{n}.json").write_text("{}", encoding="utf-8")
        os.symlink(self.home / ".gemini" / "config" / "mcp_config.json", i1 / "config" / "mcp_config.json")
        os.symlink(self.home / ".gemini" / "config" / "skills", i1 / "config" / "skills")
        os.symlink(self.home / ".gemini" / "config" / "plugins", i1 / "config" / "plugins")
        os.symlink(self.home / ".gemini" / "config" / "rules", i1 / "config" / "rules")
        (i1 / "config" / "config.json").write_text(
            json.dumps({
                "plugins": {"heavy-plugin": {"enabled": True}},
                "sidecars": {"secret-uuid-should-not-leak": {"id": "uuid-123"}},
            }),
            encoding="utf-8",
        )

        # Instance 2: same-name MCP with different command & env value, broken rules link, corrupt config.json
        i2 = self.instances / "2-acc" / ".gemini"
        (i2 / "config").mkdir(parents=True)
        (i2 / "config" / "mcp_config.json").write_text(
            json.dumps({
                "mcpServers": {
                    "srv-a": {"command": "/opt/old/srv-a", "env": {"API_SECRET": "inst-secret-val"}},
                    "legacy-srv": {"command": "legacy"},
                }
            }),
            encoding="utf-8",
        )
        os.symlink(self.home / ".gemini" / "antigravity" / "skills", i2 / "config" / "skills")
        os.symlink(self.home / ".gemini" / "config" / "plugins", i2 / "config" / "plugins")
        os.symlink(self.home / ".gemini" / "config" / "nonexistent-rules", i2 / "config" / "rules")
        (i2 / "config" / "config.json").write_text("{corrupt-json", encoding="utf-8")

        # External codex skills static dir
        (self.home / ".codex" / "skills" / "ext1").mkdir(parents=True)
        (self.home / ".codex" / "skills" / "ext2").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_audit_accounts_detects_mcp_field_diff_parse_error_and_redacts_secrets(self):
        res = audit_engine.audit_accounts_and_cli(self.home, self.instances, workspace_dir=self.ws)
        self.assertTrue(res["ok"])
        self.assertEqual(res["account_count"], 2)
        ds = res["drift_summary"]
        self.assertEqual(ds["mcp_drift_count"], 1)
        self.assertEqual(ds["mcp_drift_accounts"], ["2-acc"])
        self.assertEqual(ds["mcp_config_mismatch_count"], 1)
        self.assertEqual(ds["parse_error_count"], 1)
        self.assertEqual(ds["parse_error_accounts"], ["2-acc"])
        self.assertEqual(ds["broken_links_count"], 1)

        acc2 = next(a for a in res["accounts"] if a["account_id"] == "2-acc")
        mismatches = acc2["mcp_config"]["config_mismatches"]
        self.assertEqual(len(mismatches), 1)
        self.assertEqual(mismatches[0]["server"], "srv-a")
        self.assertIn("command", mismatches[0]["diff_fields"])
        self.assertIn("env_values_differ", mismatches[0]["diff_fields"])
        self.assertTrue(acc2["parse_errors"]["config_json"])

        raw_json = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("secret-uuid-should-not-leak", raw_json)
        self.assertNotIn("uuid-123", raw_json)
        self.assertNotIn("master-secret-val", raw_json)
        self.assertNotIn("inst-secret-val", raw_json)

    def test_audit_session_burn_midnight_filter_dedup_malformed_and_active_vs_peak(self):
        tdir = self.instances / "1-acc" / ".gemini" / "antigravity" / "brain" / "abcd1234-test" / ".system_generated" / "logs"
        tdir.mkdir(parents=True)
        local_tz = datetime.datetime.now().astimezone().tzinfo
        now_dt = datetime.datetime(2026, 12, 16, 12, 0, 0, tzinfo=local_tz)
        yesterday_iso = (now_dt - datetime.timedelta(hours=18)).isoformat()
        today_1_iso = (now_dt - datetime.timedelta(hours=2)).isoformat()
        today_2_iso = (now_dt - datetime.timedelta(hours=1)).isoformat()
        today_3_iso = (now_dt - datetime.timedelta(minutes=10)).isoformat()

        lines = [
            # Yesterday event: must be excluded from today's totals
            json.dumps({"step_index": 1, "created_at": yesterday_iso, "type": "PLANNER_RESPONSE", "model": "m-old", "input_tokens": 999000, "cache_read_tokens": 0, "output_tokens": 9000}),
            # Malformed line: skipped cleanly
            "{not valid json",
            # Today step 2 (duplicated to test dedup)
            json.dumps({"step_index": 2, "created_at": today_1_iso, "type": "PLANNER_RESPONSE", "model": "m-a", "input_tokens": 5000, "cache_read_tokens": 155000, "output_tokens": 1000}),
            json.dumps({"step_index": 2, "created_at": today_1_iso, "type": "PLANNER_RESPONSE", "model": "m-a", "input_tokens": 5000, "cache_read_tokens": 155000, "output_tokens": 1000}),
            # Image path clue while in >150K context
            json.dumps({"step_index": 3, "created_at": today_1_iso, "type": "GENERIC", "content": "inspect /tmp/screen.png"}),
            # Today step 4: model switch with cache_read_tokens=0 -> suspected cache miss
            json.dumps({"step_index": 4, "created_at": today_2_iso, "type": "PLANNER_RESPONSE", "model": "m-b", "input_tokens": 165000, "cache_read_tokens": 0, "output_tokens": 800}),
            # Today step 5: compacted down to 40K AND cache_read_tokens missing -> active_risk should be green while historical_peak_risk is red!
            json.dumps({"step_index": 5, "created_at": today_3_iso, "type": "PLANNER_RESPONSE", "model": "m-b", "input_tokens": 40000, "output_tokens": 200}),
        ]
        tfile = tdir / "transcript.jsonl"
        tfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(tfile, (now_dt.timestamp(), now_dt.timestamp()))

        res = audit_engine.audit_session_burn(self.home, self.instances, days=1, now_ts=now_dt.timestamp())
        self.assertTrue(res["ok"])
        self.assertEqual(res["overall_light"], "green")
        self.assertEqual(res["active_red_count"], 0)
        self.assertEqual(res["historical_peak_red_count"], 1)
        self.assertEqual(res["totals"]["malformed_lines_skipped"], 1)
        self.assertEqual(res["totals"]["cache_field_missing_calls"], 1)

        s = res["top_sessions"][0]
        self.assertEqual(s["calls"], 3)
        self.assertEqual(s["uncached_input_tokens"], 5000 + 165000 + 40000)
        self.assertEqual(s["active_risk"], "green")
        self.assertEqual(s["historical_peak_risk"], "red")
        self.assertEqual(s["last_context_tokens"], 40000)
        self.assertEqual(s["peak_context_tokens"], 165000)
        self.assertEqual(s["suspected_cache_miss_events"], 1)
        self.assertEqual(s["image_path_mentions_in_large_ctx"], 1)

    def test_never_executes_codex_even_when_on_path(self):
        fake_bin = self.home / ".local" / "bin"
        fake_bin.mkdir(parents=True)
        sentinel = self.root / "codex_was_executed"
        fake_codex = fake_bin / "codex"
        fake_codex.write_text(f"#!/bin/sh\ntouch '{sentinel}'\nexit 99\n", encoding="utf-8")
        os.chmod(fake_codex, 0o755)

        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{fake_bin}:{old_path}"
        try:
            res = audit_engine.build_cli_inventory_and_manifest(
                self.home, workspace_dir=self.ws, include_package_managers=False
            )
            audit_res = audit_engine.run_phase1_audit(
                self.home, self.instances, workspace_dir=self.ws, include_cli_inventory=True
            )
        finally:
            os.environ["PATH"] = old_path

        self.assertFalse(sentinel.exists(), "codex binary must NEVER be executed by audit_engine")
        self.assertTrue(audit_res["ok"])
        codex_entry = next(x for x in res["inventory"]["static_only_clis"] if x["name"] == "codex")
        self.assertTrue(codex_entry["present_in_path"])
        self.assertEqual(codex_entry["version"], "unknown")
        self.assertFalse(codex_entry["probed"])
        draft_names = [x["name"] for x in res["manifest_draft"]["standalone_clis"]]
        self.assertNotIn("codex", draft_names)

    def test_export_cli_manifests_private_perms_snapshot_id_and_secret_filter(self):
        lbin = self.home / ".local" / "bin"
        lbin.mkdir(parents=True)
        (lbin / "native_bin").write_bytes(b"\xcf\xfa\xed\xfe\x00\x00\x00\x00")
        (lbin / "my_script").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        (lbin / "secret_script").write_text("#!/bin/sh\nAPI_KEY=sk-1234567890abcdef\n", encoding="utf-8")

        ws_bin = self.ws / "bin"
        ws_bin.mkdir(parents=True)
        (ws_bin / "agy-use").write_text("#!/bin/sh\necho use\n", encoding="utf-8")
        (ws_bin / "bad-leak").write_text("#!/bin/sh\nTOKEN=ghp_1234567890abcdef\n", encoding="utf-8")

        out_dir = self.home / ".agy-switch" / "manifests"
        res = audit_engine.export_cli_manifests(
            self.home, out_dir, workspace_dir=self.ws, include_package_managers=False
        )
        self.assertTrue(res["ok"])

        inv_p = Path(res["inventory_path"])
        man_p = Path(res["manifest_draft_path"])
        mrk_p = Path(res["marker_path"])

        self.assertEqual(stat.S_IMODE(out_dir.stat().st_mode), 0o700)
        for p in (inv_p, man_p, mrk_p):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

        inv = json.loads(inv_p.read_text(encoding="utf-8"))
        man = json.loads(man_p.read_text(encoding="utf-8"))
        mrk = json.loads(mrk_p.read_text(encoding="utf-8"))

        self.assertEqual(inv["snapshot_id"], res["snapshot_id"])
        self.assertEqual(man["snapshot_id"], res["snapshot_id"])
        self.assertEqual(mrk["snapshot_id"], res["snapshot_id"])
        self.assertEqual(mrk["files"]["cli-inventory.json"]["sha256"], hashlib.sha256(inv_p.read_bytes()).hexdigest())
        self.assertEqual(mrk["files"]["cli-manifest.draft.json"]["sha256"], hashlib.sha256(man_p.read_bytes()).hexdigest())

        self.assertEqual(inv["local_bin_counts"]["mach_o_binary"], 1)
        self.assertEqual(inv["local_bin_counts"]["text_script"], 2)
        self.assertEqual([x["name"] for x in man["text_scripts_whitelist"]], ["agy-use"])
        self.assertEqual(man["status"], "draft_pending_approval")

    def test_boundary_fixes_symlink_escape_missing_created_at_and_empty_config(self):
        # 1. Symlink inside trusted ~/.local/bin pointing outside trusted roots must be rejected
        lbin = self.home / ".local" / "bin"
        lbin.mkdir(parents=True, exist_ok=True)
        outside = self.root / "outside_tool"
        outside.write_text("#!/bin/sh\necho bad\n", encoding="utf-8")
        os.chmod(outside, 0o755)
        os.symlink(outside, lbin / "escaped_tool")
        self.assertFalse(audit_engine._is_trusted_tool_path(str(lbin / "escaped_tool"), self.home))

        # 2. Missing created_at event goes to unknown_timestamp_events, not today's totals
        tdir = self.instances / "1-acc" / ".gemini" / "antigravity" / "brain" / "notime01-test" / ".system_generated" / "logs"
        tdir.mkdir(parents=True)
        local_tz = datetime.datetime.now().astimezone().tzinfo
        now_dt = datetime.datetime(2026, 12, 16, 12, 0, 0, tzinfo=local_tz)
        lines = [
            json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "model": "m-a", "input_tokens": 500000, "cache_read_tokens": 0, "output_tokens": 1000}),
        ]
        tfile = tdir / "transcript.jsonl"
        tfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(tfile, (now_dt.timestamp(), now_dt.timestamp()))
        burn = audit_engine.audit_session_burn(self.home, self.instances, days=1, now_ts=now_dt.timestamp())
        self.assertEqual(burn["totals"]["calls"], 0)
        self.assertEqual(burn["totals"]["uncached_input_tokens"], 0)
        self.assertEqual(burn["totals"]["unknown_timestamp_events"], 1)

        # 3. 0-byte mcp_config.json marked blocked(empty_config), NOT counted as missing 2 servers
        i3 = self.instances / "3-empty" / ".gemini"
        (i3 / "config").mkdir(parents=True)
        (i3 / "config" / "mcp_config.json").write_text("", encoding="utf-8")
        (i3 / "config" / "config.json").write_text(json.dumps({"plugins": {}}), encoding="utf-8")
        res = audit_engine.audit_accounts_and_cli(self.home, self.instances, workspace_dir=self.ws)
        acc3 = next(a for a in res["accounts"] if a["account_id"] == "3-empty")
        self.assertEqual(acc3["mcp_config"]["status"], "blocked(empty_config)")
        self.assertEqual(acc3["mcp_config"]["missing_vs_master"], [])
        self.assertIn("3-empty", res["drift_summary"]["empty_config_accounts"])
        self.assertNotIn("3-empty", res["drift_summary"]["mcp_drift_accounts"])


if __name__ == "__main__":
    unittest.main()
