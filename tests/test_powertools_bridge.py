import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import powertools_bridge


class PowertoolsBridgeTests(unittest.TestCase):
    def _make_pool(self, tmp: Path):
        home = tmp / "home"
        instances = tmp / "instances"
        (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
        (instances / "1-acct01" / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
        return home, instances

    def test_uninstalled_status_and_doctor(self):
        with tempfile.TemporaryDirectory() as td:
            home, instances = self._make_pool(Path(td))
            st = powertools_bridge.inspect_powertools_status(home, instances)
            self.assertFalse(st["installed"])
            self.assertEqual(st["conflict_count"], 0)
            self.assertEqual(st["total_instances"], 2)

            doc = powertools_bridge.audit_powertools_doctor_check(home, instances)
            self.assertEqual(doc["status"], "ok")
            self.assertIn("尚未安装", doc["detail"])

    def test_conflict_detection_and_atomic_optimize(self):
        with tempfile.TemporaryDirectory() as td:
            home, instances = self._make_pool(Path(td))
            p_dir = home / ".gemini" / "config" / "plugins" / "agy-powertools"
            p_dir.mkdir(parents=True, exist_ok=True)
            (p_dir / "plugin.json").write_text(json.dumps({"name": "agy-powertools", "version": "2.20.7"}), encoding="utf-8")

            settings_path = home / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools" / "settings.json"
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(
                json.dumps({
                    "enabled": True,
                    "multiAccount": True,
                    "macAutoRelaunch": True,
                    "animationFps": 0,
                    "includeSafetyMonitor": False,
                    "customUserField": "keep-me",
                }),
                encoding="utf-8",
            )

            st = powertools_bridge.inspect_powertools_status(home, instances)
            self.assertTrue(st["installed"])
            self.assertEqual(st["conflict_count"], 2)
            self.assertTrue(st["needs_optimize"])

            doc = powertools_bridge.audit_powertools_doctor_check(home, instances)
            self.assertEqual(doc["status"], "warn")

            opt = powertools_bridge.optimize_powertools(home, instances, clean_cache=False)
            self.assertTrue(opt["ok"])
            self.assertEqual(opt["fixed_conflicts"], 2)
            self.assertEqual(opt["updated_files"], 1)
            self.assertTrue((settings_path.with_name("settings.json.bak")).is_file())

            updated = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertFalse(updated["multiAccount"])
            self.assertFalse(updated["macAutoRelaunch"])
            self.assertEqual(updated["animationFps"], 30)
            self.assertTrue(updated["includeSafetyMonitor"])
            self.assertEqual(updated["customUserField"], "keep-me")
            self.assertEqual(opt["status"]["conflict_count"], 0)

    def test_clean_cache_protects_running_instance(self):
        with tempfile.TemporaryDirectory() as td:
            home, instances = self._make_pool(Path(td))
            main_dd = home / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools"
            acct_dd = instances / "1-acct01" / ".gemini" / "antigravity" / "plugin_data" / "agy-powertools"
            main_dd.mkdir(parents=True, exist_ok=True)
            acct_dd.mkdir(parents=True, exist_ok=True)

            (main_dd / "settings.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
            (main_dd / "db-events-cache.json").write_bytes(b"x" * 2048)
            (acct_dd / "db-events-cache.json").write_bytes(b"y" * 4096)

            opt = powertools_bridge.optimize_powertools(
                home,
                instances,
                clean_cache=True,
                running_account_id="main",
            )
            self.assertTrue((main_dd / "db-events-cache.json").is_file())
            self.assertFalse((acct_dd / "db-events-cache.json").exists())
            self.assertEqual(opt["freed_bytes"], 4096)

    def test_safe_extract_blocks_zip_slip(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            bad_zip = td_path / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../../evil.txt", "boom")
            with self.assertRaises(ValueError):
                powertools_bridge._safe_extract_zip(bad_zip, td_path / "out")

    def test_install_powertools_mocked(self):
        with tempfile.TemporaryDirectory() as td:
            home, instances = self._make_pool(Path(td))
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("agy-powertools-2.20.7/plugin.json", json.dumps({"name": "agy-powertools", "version": "2.20.7"}))
                zf.writestr("agy-powertools-2.20.7/scripts/install.mjs", "console.log('ok')")
            zip_bytes = buf.getvalue()

            release_json = json.dumps({
                "assets": [{"name": "agy-powertools.zip", "browser_download_url": "https://example.com/pt.zip"}]
            }).encode("utf-8")

            def fake_http(url, timeout=20):
                return release_json if "releases/latest" in url else zip_bytes

            def fake_run(cmd, cwd=None, capture_output=True, text=True, timeout=60):
                p_dir = home / ".gemini" / "config" / "plugins" / "agy-powertools"
                p_dir.mkdir(parents=True, exist_ok=True)
                (p_dir / "plugin.json").write_text(json.dumps({"name": "agy-powertools", "version": "2.20.7"}), encoding="utf-8")
                return mock.Mock(returncode=0, stdout='{"version":"2.20.7"}\n', stderr="")

            synced_called = []
            with mock.patch.object(powertools_bridge, "_find_compatible_node", return_value="/usr/local/bin/node"), \
                 mock.patch.object(powertools_bridge, "_http_get_bytes", side_effect=fake_http), \
                 mock.patch.object(powertools_bridge.subprocess, "run", side_effect=fake_run):
                res = powertools_bridge.install_powertools(
                    home,
                    instances,
                    sync_assets_fn=lambda: synced_called.append(True) or {"ok": True},
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["version"], "2.20.7")
            self.assertTrue(res["synced"])
            self.assertEqual(len(synced_called), 1)
            self.assertTrue(res["status"]["installed"])


if __name__ == "__main__":
    unittest.main()
