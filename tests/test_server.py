import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server


class TestAgySwitchEngine(unittest.TestCase):
    def test_parse_family_meta(self):
        m1 = server.parse_family_meta("[家庭组B-主] AI Pro管理员(余4名额)")
        self.assertEqual(m1["family_group"], "B")
        self.assertTrue(m1["is_manager"])
        self.assertEqual(m1["clean_note"], "AI Pro管理员(余4名额)")
        self.assertFalse(m1["flagged"])

        m2 = server.parse_family_meta("[家庭组 A · 子] ⚠️触发Google二次验证")
        self.assertEqual(m2["family_group"], "A")
        self.assertFalse(m2["is_manager"])
        self.assertTrue(m2["flagged"])

        m3 = server.parse_family_meta("[家庭组D-主] 独享AI Pro(未共享)")
        self.assertEqual(m3["family_group"], "D")
        self.assertTrue(m3["explicit_solo"])

    def test_validate_isolated_acc_id_blocks_traversal(self):
        for bad in ("", "main", ".", "..", "../etc", "a/b", "-bad", "a"):
            with self.assertRaises(ValueError):
                server.validate_isolated_acc_id(bad)
        self.assertEqual(server.validate_isolated_acc_id("11-new_acc.test"), "11-new_acc.test")

    def test_load_state_handles_null_fields_safely(self):
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            sf.write_text(
                json.dumps({
                    "cooldowns": None,
                    "notes": None,
                    "calibrations": None,
                    "workspaces": None,
                    "switch_history": None,
                    "last_switch": None,
                }),
                encoding="utf-8",
            )
            with mock.patch.object(server, "STATE_FILE", sf):
                st = server.load_state()
                self.assertEqual(st["cooldowns"], {})
                self.assertEqual(st["notes"], {})
                self.assertTrue(isinstance(st["workspaces"], list) and len(st["workspaces"]) >= 1)
                self.assertEqual(st["switch_history"], [])
                self.assertEqual(st["last_switch"], "")

    def test_pick_best_candidates_cross_group_and_solo_first(self):
        accounts = [
            {"id": "3-rew", "family_group": "B", "solo_group": False, "logged_in": True, "health": "ready", "app_exists": True, "running": True, "flagged": False, "turns_5h": 12, "turns_7d": 200, "latest_mtime": 100},
            {"id": "8-0701", "family_group": "B", "solo_group": False, "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 0, "latest_mtime": 10},
            {"id": "10-sut", "family_group": "A", "solo_group": False, "logged_in": True, "health": "warning", "app_exists": True, "running": False, "flagged": True, "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0},
            {"id": "2-dj", "family_group": "A", "solo_group": False, "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 5, "latest_mtime": 50},
            {"id": "6-0705", "family_group": "D", "solo_group": True, "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 20, "latest_mtime": 90},
        ]
        ranked = server.pick_best_candidates(accounts, "3-rew")
        ids = [a["id"] for a in ranked]
        self.assertEqual(ids, ["6-0705", "2-dj", "8-0701"])
        self.assertIn("独享", ranked[0]["recommend_reason"])
        self.assertIn("跨组", ranked[1]["recommend_reason"])
        self.assertIn("同组兜底", ranked[2]["recommend_reason"])

    def test_perform_switch_aborts_if_old_process_refuses_to_exit(self):
        with mock.patch.object(server, "detect_running_instance", return_value=("3-rew", 999999)), \
             mock.patch("subprocess.run"), \
             mock.patch("subprocess.Popen") as popen_mock, \
             mock.patch("os.kill"), \
             mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError):
                server.perform_switch("/tmp/Fake.app", "Fake", "3-rew", "6-0705")
            popen_mock.assert_not_called()

    def test_sync_conversations_preserves_conflicts_and_copies_sqlite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            canon = root / "home" / ".gemini" / "antigravity"
            multi = root / "multi"
            (canon / "conversations").mkdir(parents=True)
            (canon / "conversations" / "shared.pb").write_text("canon-v1", encoding="utf-8")

            src_db = canon / "conversation_summaries.db"
            conn = sqlite3.connect(str(src_db))
            conn.execute("CREATE TABLE t (id INT)")
            conn.execute("INSERT INTO t VALUES (42)")
            conn.commit()
            conn.close()

            tgt_conv = multi / "acc2" / ".gemini" / "antigravity" / "conversations"
            tgt_conv.mkdir(parents=True)
            # 冲突同名文件 + 独有新文件
            (tgt_conv / "shared.pb").write_text("acc2-conflict", encoding="utf-8")
            (tgt_conv / "unique.pb").write_text("acc2-unique", encoding="utf-8")

            with mock.patch.object(server, "HOME", root / "home"), \
                 mock.patch.object(server, "MULTI_DIR", multi):
                server.sync_conversations("main", "acc2")

            # 独有文件已合入主目录
            self.assertEqual((canon / "conversations" / "unique.pb").read_text(encoding="utf-8"), "acc2-unique")
            # 冲突文件被安全重命名备份，未丢失！
            baks = list((multi / "acc2" / ".gemini" / "antigravity").glob("conversations.conflict_bak_*"))
            self.assertEqual(len(baks), 1)
            self.assertEqual((baks[0] / "shared.pb").read_text(encoding="utf-8"), "acc2-conflict")
            # 目标 conversations 已变为软链且 SQLite 已安全备份过去
            self.assertTrue((multi / "acc2" / ".gemini" / "antigravity" / "conversations").is_symlink())
            tgt_db = multi / "acc2" / ".gemini" / "antigravity" / "conversation_summaries.db"
            self.assertTrue(tgt_db.exists())

    def test_atomic_state_and_handoff_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            with mock.patch.object(server, "STATE_DIR", tmp_root / "state"), \
                 mock.patch.object(server, "STATE_FILE", tmp_root / "state" / "state.json"), \
                 mock.patch.object(server, "LOCK_FILE", tmp_root / "state" / "state.lock"), \
                 mock.patch.object(server, "detect_3tb_brain_dir", return_value=None), \
                 mock.patch("subprocess.run"):
                with server.state_lock():
                    st = server.load_state()
                    st["notes"]["acc1"] = "[家庭组A-主] 测试"
                    server.save_state(st)
                    reloaded = server.load_state()
                    self.assertEqual(reloaded["notes"]["acc1"], "[家庭组A-主] 测试")

                ws = tmp_root / "ws"
                ws.mkdir()
                tr = tmp_root / "transcript.jsonl"
                tr.write_text(
                    json.dumps({"type": "USER_INPUT", "created_at": "2026-11-24T10:00:00Z", "content": "继续实现 v5.0"}) + "\n",
                    encoding="utf-8",
                )
                res1 = server.generate_handoff(str(ws), str(tr), extra_note="先跑单测")
                self.assertEqual(res1["turns"], 1)
                self.assertTrue((ws / "HANDOFF_AUTO.md").exists())

                server.generate_handoff(str(ws), str(tr), extra_note="第二次交接")
                hist = list((ws / ".handoff_history").glob("HANDOFF_*.md"))
                self.assertEqual(len(hist), 1)
                self.assertIn("第二次交接", (ws / "HANDOFF_AUTO.md").read_text(encoding="utf-8"))


    def test_unify_shared_assets_merges_skills_and_plugins_without_loss(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            multi = root / "multi"
            state_dir = root / "state"

            # 旧目录独有 skill + 主目录已有 skill
            (home / ".gemini" / "antigravity" / "skills" / "hyperframes").mkdir(parents=True)
            (home / ".gemini" / "config" / "skills" / "oil-ui").mkdir(parents=True)

            # 隔离实例 3 独有官方插件 + config.json
            inst3 = multi / "3-rew"
            (inst3 / ".gemini" / "config" / "plugins" / "modern-web-guidance-plugin").mkdir(parents=True)
            (inst3 / ".gemini" / "config" / "config.json").write_text(
                json.dumps({"plugins": {"modern-web-guidance-plugin": {"enabled": True}}}),
                encoding="utf-8",
            )
            # 隔离实例 6 空插件目录
            inst6 = multi / "6-0705"
            (inst6 / ".gemini" / "config").mkdir(parents=True)

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "STATE_DIR", state_dir):
                res = server.unify_shared_assets()

            self.assertEqual(res["instances_synced"], 2)
            self.assertEqual(res["skills_count"], 2)
            self.assertEqual(res["plugins_count"], 1)
            self.assertTrue((inst6 / ".gemini" / "config" / "skills" / "hyperframes").exists())
            self.assertTrue((inst6 / ".gemini" / "config" / "skills" / "oil-ui").exists())
            self.assertTrue((inst6 / ".gemini" / "config" / "plugins" / "modern-web-guidance-plugin").exists())
            cfg6 = json.loads((inst6 / ".gemini" / "config" / "config.json").read_text(encoding="utf-8"))
            self.assertIn("modern-web-guidance-plugin", cfg6["plugins"])

    def test_sync_handoff_to_3tb_atomic_write(self):
        with tempfile.TemporaryDirectory() as td:
            fake_brain = Path(td) / "tom-brain-2026"
            fake_brain.mkdir(parents=True)
            with mock.patch.object(server, "detect_3tb_brain_dir", return_value=fake_brain):
                out = server.sync_handoff_to_3tb("# Handoff OK", filename="HANDOFF_TEST.md")
            self.assertIsNotNone(out)
            handoff_dir = fake_brain / "06-Codex对话" / "AGY_Handoff"
            self.assertEqual((handoff_dir / "HANDOFF_TEST.md").read_text(encoding="utf-8"), "# Handoff OK")
            self.assertEqual((handoff_dir / "HANDOFF_LATEST.md").read_text(encoding="utf-8"), "# Handoff OK")
            # 确保临时文件已清理
            self.assertEqual(list(handoff_dir.glob("*.tmp")), [])

    def test_probe_network_quality_region_and_ok_flags(self):
        class FakeResp:
            def __init__(self, status, body=b""):
                self.status = status
                self._body = body
            def read(self):
                return self._body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        # 1. 美国干净节点放行
        def urlopen_us(req, timeout=2.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "antigravity.google" in url:
                return FakeResp(200)
            if "accounts.google.com" in url:
                return FakeResp(204)
            return FakeResp(200, json.dumps({"ip": "1.2.3.4", "country": "US", "city": "LA", "region": "CA"}).encode())

        with mock.patch("urllib.request.urlopen", side_effect=urlopen_us):
            res_us = server.probe_network_quality(save_cache=False)
        self.assertTrue(res_us["ok"])
        self.assertTrue(res_us["clean_for_antigravity"])
        self.assertEqual(res_us["country"], "US")

        # 2. 香港受限地区拦截
        def urlopen_hk(req, timeout=2.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "antigravity.google" in url:
                return FakeResp(200)
            if "accounts.google.com" in url:
                return FakeResp(204)
            return FakeResp(200, json.dumps({"ip": "5.6.7.8", "country": "HK"}).encode())

        with mock.patch("urllib.request.urlopen", side_effect=urlopen_hk):
            res_hk = server.probe_network_quality(save_cache=False)
        self.assertTrue(res_hk["ok"])
        self.assertFalse(res_hk["clean_for_antigravity"])
        self.assertIn("HK", res_hk["error_message"])

        # 3. 全链路超时 ok 必须为 False
        with mock.patch("urllib.request.urlopen", side_effect=OSError("timeout")):
            res_fail = server.probe_network_quality(save_cache=False)
        self.assertFalse(res_fail["ok"])
        self.assertFalse(res_fail["clean_for_antigravity"])

    def test_same_email_active_account_infers_family_group_collision(self):
        accounts = [
            {
                "id": "main", "email": "acct09@gmail.com", "family_group": "", "solo_group": False,
                "logged_in": True, "health": "ready", "app_exists": True, "running": True, "flagged": False,
                "turns_5h": 10, "turns_7d": 50, "latest_mtime": 100.0,
            },
            {
                "id": "9-acct09", "email": "acct09@gmail.com", "family_group": "A", "solo_group": False,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False,
                "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0,
            },
            {
                "id": "2-primary", "email": "primary@gmail.com", "family_group": "A", "solo_group": False,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False,
                "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0,
            },
            {
                "id": "5-acct05", "email": "acct05@gmail.com", "family_group": "C", "solo_group": False,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False,
                "turns_5h": 2, "turns_7d": 5, "latest_mtime": 20.0,
            },
        ]
        ranked = server.pick_best_candidates(accounts, "main")
        ids = [a["id"] for a in ranked]
        # 跳过同邮箱重复实例 9-acct09，且识别 main 属 A 组，优先推跨组 C 组而非同组 A 组 2-primary
        self.assertNotIn("9-acct09", ids)
        self.assertEqual(ids[0], "5-acct05")
        self.assertEqual(ids[1], "2-primary")
        self.assertIn("同组兜底", ranked[1]["recommend_reason"])

    def test_perform_switch_auto_paste_respects_flag_and_login_state(self):
        with mock.patch.object(server, "detect_running_instance", return_value=("", 0)), \
             mock.patch.object(server, "sync_dock_antigravity_icon"), \
             mock.patch.object(server, "unify_shared_assets"), \
             mock.patch.object(server, "sync_conversations"), \
             mock.patch.object(server, "notify_macos"), \
             mock.patch("time.sleep"), \
             mock.patch("subprocess.Popen") as popen_mock:
            # 1. 默认 auto_paste=False，仅 open 不发 osascript
            server.perform_switch("/tmp/fake.app", "fake", auto_paste=False, is_login=False)
            self.assertEqual(popen_mock.call_count, 1)

            # 2. auto_paste=True 但 is_login=True，去登录绝不发 Cmd+V
            popen_mock.reset_mock()
            server.perform_switch("/tmp/fake.app", "fake", auto_paste=True, is_login=True)
            self.assertEqual(popen_mock.call_count, 1)

            # 3. auto_paste=True 且非登录，才触发安全校验的 osascript
            popen_mock.reset_mock()
            server.perform_switch("/tmp/fake.app", "fake", auto_paste=True, is_login=False)
            self.assertEqual(popen_mock.call_count, 2)
            script_arg = popen_mock.call_args_list[1][0][0][2]
            self.assertIn("--cli-auto-paste-delayed", script_arg)

    def test_clash_status_graceful_fallback_and_node_filtering(self):
        # 1. Socket 缺失时优雅降级
        with mock.patch.dict(os.environ, {"AGY_CLASH_SOCKET": "/tmp/nonexistent-clash.sock"}):
            res = server.get_clash_status()
            self.assertFalse(res["available"])
            self.assertEqual(res["candidates"], [])

        # 2. Mock Clash proxies 响应：应自动过滤香港/CN/低延迟死节点(delay=0)
        fake_proxies = {
            "proxies": {
                "GLOBAL": {"type": "Selector", "now": "🤖 AI 专用"},
                "🤖 AI 专用": {
                    "type": "Selector",
                    "now": "美国东部",
                    "all": ["美国东部", "香港 01", "美国 B05 Error", "日本 B02", "剩余流量: 99GB"],
                },
                "美国东部": {"type": "AnyTLS", "history": [{"delay": 180}]},
                "香港 01": {"type": "AnyTLS", "history": [{"delay": 35}]},
                "美国 B05 Error": {"type": "AnyTLS", "history": [{"delay": 0}]},
                "日本 B02": {"type": "Vless", "history": [{"delay": 88}]},
                "剩余流量: 99GB": {"type": "Direct", "history": []},
            }
        }
        with mock.patch.object(server, "detect_clash_socket", return_value="/tmp/mock.sock"), \
             mock.patch.object(server, "_clash_request", return_value=(200, fake_proxies)):
            res = server.get_clash_status()
            self.assertTrue(res["available"])
            self.assertEqual(res["active_group"], "🤖 AI 专用")
            self.assertEqual(res["active_node"], "美国东部")
            cand_names = [c["name"] for c in res["candidates"]]
            self.assertEqual(cand_names, ["美国东部", "日本 B02"])
            self.assertNotIn("香港 01", cand_names)
            self.assertNotIn("美国 B05 Error", cand_names)

    def test_perform_switch_passes_workspace_args_when_not_login(self):
        with tempfile.TemporaryDirectory() as ws:
            with mock.patch.object(server, "detect_running_instance", return_value=("", 0)), \
                 mock.patch.object(server, "sync_dock_antigravity_icon"), \
                 mock.patch.object(server, "unify_shared_assets"), \
                 mock.patch.object(server, "sync_conversations"), \
                 mock.patch.object(server, "notify_macos"), \
                 mock.patch("time.sleep"), \
                 mock.patch("subprocess.Popen") as popen_mock:
                server.perform_switch("/tmp/fake.app", "fake", workspace=ws, is_login=False)
                popen_mock.assert_called_once_with(["/usr/bin/open", "-n", "/tmp/fake.app", "--args", ws])

                popen_mock.reset_mock()
                server.perform_switch("/tmp/fake.app", "fake", workspace=ws, is_login=True)
                popen_mock.assert_called_once_with(["/usr/bin/open", "-n", "/tmp/fake.app"])

    def test_gemini_app_detect_add_and_switch_isolation(self):
        import plistlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_app = root / "Gemini.app"
            (fake_app / "Contents" / "MacOS").mkdir(parents=True)
            (fake_app / "Contents" / "Frameworks" / "Electron Framework.framework").mkdir(parents=True)
            with open(fake_app / "Contents" / "Info.plist", "wb") as fp:
                plistlib.dump({
                    "CFBundleExecutable": "Gemini",
                    "CFBundleIdentifier": "com.google.gemini",
                    "CFBundleName": "Gemini",
                    "CFBundleShortVersionString": "1.0.0",
                }, fp)

            info = server.detect_gemini_app(search_paths=[str(fake_app)])
            self.assertTrue(info["installed"])
            self.assertEqual(info["runtime"], "electron")
            self.assertTrue(info["supports_user_data_dir"])

            home = root / "home"
            home.mkdir()
            g_multi = home / ".gemini_app_multi_instances"
            g_apps = home / "Desktop" / "Gemini多开管理"
            ws = root / "ws"
            ws.mkdir()

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "GEMINI_MULTI_DIR", g_multi), \
                 mock.patch.object(server, "GEMINI_APP_DIR", g_apps), \
                 mock.patch.object(server, "STATE_DIR", root / "state"), \
                 mock.patch.object(server, "STATE_FILE", root / "state" / "state.json"), \
                 mock.patch.object(server, "detect_running_gemini_instance", return_value=("", 0)), \
                 mock.patch.object(server, "notify_macos"), \
                 mock.patch("subprocess.run"), \
                 mock.patch("subprocess.Popen") as popen_mock:
                st = server.load_state()
                added = server.add_gemini_account("2-work", "工作号", st, app_info=info)
                self.assertTrue(added["ok"])
                launcher = Path(added["app_path"]) / "Contents" / "MacOS" / "launcher"
                self.assertTrue(launcher.exists())
                self.assertIn("--user-data-dir=", launcher.read_text(encoding="utf-8"))

                sw = server.switch_gemini_account("2-work", st, workspace=str(ws), app_info=info)
                self.assertTrue(sw["ok"])
                popen_mock.assert_called_once_with(["/usr/bin/open", "-n", added["app_path"], "--args", str(ws)])

    def test_collect_usage_analytics_dedup_cache_drop_and_active_context(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            multi = home / ".antigravity_multi_instances"
            state_dir = root / "state"
            cache_file = state_dir / "analytics_cache.json"

            # 账号 1 的真实 transcript：包含正常缓存命中、短间隔异常掉缓存、CHECKPOINT 压缩后重建缓存（不应误报）
            acc1_brain = multi / "1-alpha" / ".gemini" / "antigravity" / "brain" / "conv-aaa111" / ".system_generated" / "logs"
            acc1_brain.mkdir(parents=True)
            now = time.time()
            ts1 = server.datetime.fromtimestamp(now - 180).strftime("%Y-%m-%dT%H:%M:%SZ")
            ts2 = server.datetime.fromtimestamp(now - 120).strftime("%Y-%m-%dT%H:%M:%SZ")
            ts3 = server.datetime.fromtimestamp(now - 90).strftime("%Y-%m-%dT%H:%M:%SZ")
            ts4 = server.datetime.fromtimestamp(now - 60).strftime("%Y-%m-%dT%H:%M:%SZ")
            lines = [
                json.dumps({"type": "USER_INPUT", "created_at": ts1, "content": "hi"}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": ts1, "input_tokens": 5000, "cache_read_tokens": 45000, "output_tokens": 1000}),
                # 60s 内缓存命中率从 90% 骤降至 10% -> 应检出 1 次异常掉缓存
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": ts2, "input_tokens": 46800, "cache_read_tokens": 5200, "output_tokens": 500}),
                # 发生 CHECKPOINT 压缩后，下一轮低缓存不应误报为异常掉缓存
                json.dumps({"type": "CHECKPOINT", "created_at": ts3, "content": "compacted"}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": ts4, "input_tokens": 30000, "cache_read_tokens": 0, "output_tokens": 800}),
                json.dumps({"type": "ERROR_MESSAGE", "created_at": ts4, "content": "err"}),
            ]
            tfile = acc1_brain / "transcript.jsonl"
            tfile.write_text("\n".join(lines) + "\n", encoding="utf-8")

            # 为 main 创建指向同一 brain 目录的软链，验证全池汇总去重
            main_ag = home / ".gemini" / "antigravity"
            main_ag.mkdir(parents=True)
            os.symlink(str(multi / "1-alpha" / ".gemini" / "antigravity" / "brain"), str(main_ag / "brain"))

            # 创建只读 conversation_summaries.db 验证标题读取
            db_path = multi / "1-alpha" / ".gemini" / "antigravity" / "conversation_summaries.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, workspace_uris TEXT)")
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                ("conv-aaa111", "测试看板会话", '["file://~/Desktop/workspace"]'),
            )
            conn.commit()
            conn.close()

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "STATE_DIR", state_dir), \
                 mock.patch.object(server, "ANALYTICS_CACHE_FILE", cache_file):
                res1 = server.collect_usage_analytics(days=30, running_id="1-alpha")
                # 验证去重生效（不会算两遍）
                self.assertEqual(res1["shared_deduped_count"], 1)
                self.assertEqual(res1["summary"]["requests"], 3)
                self.assertEqual(res1["summary"]["turns"], 1)
                self.assertEqual(res1["summary"]["input_tokens"], 132000)
                self.assertEqual(res1["summary"]["cache_read_tokens"], 50200)
                self.assertEqual(res1["summary"]["output_tokens"], 2300)
                self.assertEqual(res1["summary"]["compactions"], 1)
                self.assertEqual(res1["summary"]["errors"], 1)
                self.assertEqual(res1["summary"]["cache_drops"], 1)
                self.assertEqual(len(res1["heatmap"]), 112)
                self.assertEqual(res1["recent_sessions"][0]["title"], "测试看板会话")
                self.assertEqual(res1["recent_sessions"][0]["workspace"], "workspace")
                # 验证 P1 当前活跃上下文健康度
                ctx = res1["active_context"]
                self.assertIsNotNone(ctx)
                self.assertEqual(ctx["account_id"], "1-alpha")
                self.assertEqual(ctx["context_tokens"], 30000)
                self.assertEqual(ctx["alert_level"], "high")  # 发生了 cache_drops -> 标红预警
                # 验证缓存文件落盘且二次调用结果一致
                self.assertTrue(cache_file.is_file())
                res2 = server.collect_usage_analytics(days=30, running_id="1-alpha")
                self.assertEqual(res1["summary"], res2["summary"])

    def test_parse_transcript_usage_hot_cache_context_and_long_session_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "workspace"
            ws.mkdir()
            tfile = root / "transcript.jsonl"
            ts1 = server.datetime.fromtimestamp(time.time() - 10).strftime("%Y-%m-%dT%H:%M:%SZ")
            tfile.write_text(
                json.dumps({"type": "USER_INPUT", "created_at": ts1, "content": "continue"}) + "\n"
                + json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "created_at": ts1,
                    "input_tokens": 3000,
                    "cache_read_tokens": 260000,
                    "output_tokens": 400,
                }) + "\n",
                encoding="utf-8",
            )
            usage = server._parse_transcript_usage(str(tfile))
            self.assertEqual(usage["latest_context_tokens"], 263000)
            self.assertAlmostEqual(usage["latest_cache_hit_rate"], 260000 / 263000, places=4)
            self.assertEqual(usage["input_tokens"], 263000)
            self.assertEqual(usage["cache_read_tokens"], 260000)
            self.assertGreater(server._estimate_cost_usd(263000, 260000, 400), 0.0)

            sessions = [{"account_id": "5-acct05", "path": str(tfile)}]
            res = server.check_long_session_guard("5-acct05", str(ws), sessions, auto_handoff=False)
            self.assertTrue(res["should_warn"])
            self.assertEqual(res["context_tokens"], 263000)
            self.assertIn("/compact", res["reason"])

    def test_search_all_conversations_cross_account_dedup_and_snippet(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            multi = home / ".antigravity_multi_instances"

            def make_db(ag_dir: Path, rows: list):
                ag_dir.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(ag_dir / "conversation_summaries.db"))
                conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, workspace_uris TEXT, last_modified_time TEXT, preview TEXT)")
                conn.execute("CREATE TABLE conversations_fts (conversation_id TEXT, title TEXT, workspace TEXT, user_body TEXT, agent_body TEXT)")
                for cid, title, ws, mod, u_body, a_body in rows:
                    conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)", (cid, title, ws, mod, u_body[:50]))
                    conn.execute("INSERT INTO conversations_fts VALUES (?, ?, ?, ?, ?)", (cid, title, ws, u_body, a_body))
                conn.commit()
                conn.close()

            # 账号 1 与账号 2 均包含 conv-shared，但只有账号 2 本地存在非软链 transcript.jsonl
            make_db(
                multi / "1-first" / ".gemini" / "antigravity",
                [("conv-shared", "跨号测试会话", '["file://~/Desktop/workspace"]', "2026-11-28 10:00:00+00:00", "排查 Clash 节点超时问题", "建议检查 mihomo socket")],
            )
            acc2_ag = multi / "2-owner" / ".gemini" / "antigravity"
            make_db(
                acc2_ag,
                [
                    ("conv-shared", "跨号测试会话", '["file://~/Desktop/workspace"]', "2026-11-28 10:00:00+00:00", "排查 Clash 节点超时问题", "建议检查 mihomo socket"),
                    ("conv-only2", "另一个会话", '["file://~/Desktop/workspace"]', "2026-11-29 12:00:00+00:00", "普通提问", "这里包含 Clash 和 节点 两个关键词"),
                ],
            )
            t_shared = acc2_ag / "brain" / "conv-shared" / ".system_generated" / "logs" / "transcript.jsonl"
            t_shared.parent.mkdir(parents=True)
            t_shared.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "MULTI_DIR", multi):
                res = server.search_all_conversations("Clash 节点")
                self.assertEqual(res["scanned_accounts"], 2)
                self.assertEqual(res["total_hits"], 2)
                # 按时间倒序，conv-only2 在前，conv-shared 在后且归属给拥有本地 transcript 的 2-owner
                self.assertEqual(res["results"][0]["conv_id"], "conv-only2")
                self.assertEqual(res["results"][0]["match_role"], "AI")
                self.assertEqual(res["results"][1]["conv_id"], "conv-shared")
                self.assertEqual(res["results"][1]["account_id"], "2-owner")
                self.assertEqual(res["results"][1]["match_role"], "用户")
                self.assertTrue(res["results"][1]["transcript_path"].endswith("transcript.jsonl"))
                self.assertIn("Clash", res["results"][1]["snippet"])

                # 按账号筛选
                res_acc1 = server.search_all_conversations("Clash", account_filter="1-first")
                self.assertEqual(res_acc1["total_hits"], 1)
                self.assertEqual(res_acc1["results"][0]["account_id"], "1-first")

    def test_gemini_handoff_and_shared_assets_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            (home / "Desktop" / "workspace").mkdir(parents=True)
            (home / ".gemini" / "skills").mkdir(parents=True)
            (home / ".gemini" / "GEMINI.md").write_text("# global rules\n", encoding="utf-8")
            (home / ".gemini" / "tasks" / "c_demo123" / "workspace").mkdir(parents=True)
            (home / ".gemini" / "tasks" / "c_demo123" / "workspace" / "draft.md").write_text("hi", encoding="utf-8")

            gm_app = home / "Library" / "Application Support" / "com.google.GeminiMacOS"
            (gm_app / "Data" / "user1").mkdir(parents=True)
            (gm_app / "Data" / "user2").mkdir(parents=True)
            (gm_app / "Data" / "custom-local-mcp-servers.store").write_text("mcp-db", encoding="utf-8")
            (gm_app / "account_config").write_bytes(b'"\x05user22\t\n\x05user1\x10\x02')

            g_multi = home / ".gemini_app_multi_instances"
            (g_multi / "2-backup").mkdir(parents=True)
            ws = home / "Desktop" / "workspace"
            (ws / "HANDOFF.md").write_text("已完成模块 A，接下来做模块 B", encoding="utf-8")

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "GEMINI_MULTI_DIR", g_multi), \
                 mock.patch("subprocess.run"):
                native = server.inspect_gemini_native_state()
                self.assertEqual(native["native_slots"], ["user1", "user2"])
                self.assertEqual(native["active_slot"], "user2")
                self.assertEqual(len(native["recent_tasks"]), 1)
                self.assertEqual(native["recent_tasks"][0]["id"], "c_demo123")

                sync_res = server.sync_gemini_shared_assets("2-backup")
                self.assertTrue(sync_res["ok"])
                self.assertTrue((g_multi / "2-backup" / "Desktop").is_symlink())
                self.assertTrue((g_multi / "2-backup" / ".gemini" / "skills").is_symlink())
                self.assertTrue((g_multi / "2-backup" / ".gemini" / "GEMINI.md").is_symlink())
                self.assertTrue((g_multi / "2-backup" / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data" / "custom-local-mcp-servers.store").is_file())

                ho = server.generate_gemini_handoff(str(ws), note="请继续整理金花街道宣传稿")
                self.assertTrue(ho["ok"])
                self.assertTrue((ws / "HANDOFF_GEMINI.md").is_file())
                self.assertIn(str(ws), ho["clipboard"])
                self.assertIn("HANDOFF_GEMINI.md", ho["clipboard"])
                self.assertIn("金花街道宣传稿", ho["preview"])
                self.assertIn("已完成模块 A", ho["preview"])

    def test_quota_pace_forecast_levels(self):
        self.assertEqual(server.compute_quota_pace(100, 300)[0], "idle")
        self.assertEqual(server.compute_quota_pace(10, 120)[0], "exhaust")
        self.assertEqual(server.compute_quota_pace(50, 260)[0], "exhaust")
        self.assertEqual(server.compute_quota_pace(45, 100)[0], "tight")
        self.assertEqual(server.compute_quota_pace(85, 100)[0], "ok")

    def test_detect_account_model_tier_priority_and_auto(self):
        res_manual = server._detect_account_model_tier("demo", manual_tier="g4_carbon", note="[G3.8]")
        self.assertEqual(res_manual["model_tier"], "g4_carbon")
        self.assertTrue(res_manual["has_gemini4"])
        self.assertEqual(res_manual["model_tier_source"], "manual")

        res_note = server._detect_account_model_tier("demo", manual_tier="", note="[G3.8] 老号")
        self.assertEqual(res_note["model_tier"], "g38")
        self.assertFalse(res_note["has_gemini4"])
        self.assertEqual(res_note["model_tier_source"], "note")

        with tempfile.TemporaryDirectory() as td:
            multi = Path(td)
            log_dir = multi / "99-test" / ".gemini" / "antigravity" / "brain" / "c1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text('{"model":"gemini-4-neon"}\n', encoding="utf-8")
            with mock.patch.object(server, "MULTI_DIR", multi):
                res_auto = server._detect_account_model_tier("99-test")
                self.assertEqual(res_auto["model_tier"], "g4_neon")
                self.assertTrue(res_auto["has_gemini4"])
                self.assertEqual(res_auto["model_tier_source"], "auto")

    def test_measure_context_breakdown_four_segments(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multi = root / "multi"
            ws = root / "ws"
            gdir = multi / "88-ctx" / ".gemini"
            (gdir / "config" / "skills" / "demo-skill").mkdir(parents=True)
            (gdir / "GEMINI.md").write_text("x" * 300, encoding="utf-8")
            (gdir / "config" / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: A test skill description for breakdown\n---\n",
                encoding="utf-8",
            )
            log_dir = gdir / "antigravity" / "brain" / "conv1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text(
                '{"type":"USER_INPUT","content":"hello world"}\n'
                '{"type":"GENERIC","content":"' + ("T" * 900) + '"}\n',
                encoding="utf-8",
            )
            ws.mkdir(parents=True)
            (ws / "AGENTS.md").write_text("y" * 300, encoding="utf-8")
            with mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "DEFAULT_WORKSPACE", str(ws)):
                bd = server._measure_context_breakdown("88-ctx", "conv1", 5000, time.time() - 30)
                self.assertGreater(bd["rules_tokens"], 0)
                self.assertGreater(bd["skills_tokens"], 0)
                self.assertEqual(bd["skills_count"], 1)
                self.assertGreater(bd["tool_tokens"], bd["chat_tokens"])
                self.assertEqual(bd["vial_max_tokens"], 512_000)
                self.assertGreater(bd["cache_ttl_sec"], 200)

    def test_cockpit_quota_cache_sync_and_low_g4_deprioritization(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cdir = home / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
            cdir.mkdir(parents=True)
            (cdir / "a.json").write_text(json.dumps({
                "email": "full@gmail.com",
                "updatedAt": 1796201293484,
                "payload": {"models": {
                    "gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 1.0}},
                    "claude-opus-5-5-high": {"quotaInfo": {"remainingFraction": 1.0}},
                }},
            }), encoding="utf-8")
            (cdir / "b.json").write_text(json.dumps({
                "email": "low@gmail.com",
                "updatedAt": 1796201293484,
                "payload": {"models": {
                    "gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 0.05}},
                }},
            }), encoding="utf-8")
            with mock.patch.object(server, "HOME", home):
                cmap = server._load_cockpit_quota_cache()
                self.assertEqual(cmap["full@gmail.com"]["g4_neon_pct"], 100)
                self.assertEqual(cmap["full@gmail.com"]["claude_pct"], 100)
                self.assertEqual(cmap["low@gmail.com"]["g4_neon_pct"], 5)

            accounts = [
                {"id": "cur", "email": "cur@gmail.com", "family_group": "A", "solo_group": False, "logged_in": True,
                 "health": "ready", "app_exists": True, "running": True, "flagged": False, "turns_5h": 10, "turns_7d": 10, "latest_mtime": 1.0},
                {"id": "low", "email": "low@gmail.com", "family_group": "B", "solo_group": True, "logged_in": True,
                 "health": "ready", "app_exists": True, "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0,
                 "cockpit_quota": {"g4_neon_pct": 5}},
                {"id": "full", "email": "full@gmail.com", "family_group": "C", "solo_group": False, "logged_in": True,
                 "health": "ready", "app_exists": True, "running": False, "flagged": False, "turns_5h": 2, "turns_7d": 5, "latest_mtime": 2.0,
                 "cockpit_quota": {"g4_neon_pct": 100}},
            ]
            ranked = server.pick_best_candidates(accounts, "cur")
            self.assertEqual(ranked[0]["id"], "full")

    def test_zh_i18n_js_and_cdp_graceful_fallback(self):
        js_on = server._build_zh_i18n_js(True)
        self.assertIn("Orchestrator Settings", js_on)
        self.assertIn("编排器设置", js_on)
        js_off = server._build_zh_i18n_js(False)
        self.assertIn("__agyZhOrigText", js_off)
        # Unused local port should fail gracefully without raising
        res = server._cdp_eval_on_pages(js_on, port=59999, timeout=0.3)
        self.assertFalse(res["ok"])
        self.assertEqual(res["injected"], 0)

    def test_cockpit_reset_time_parsing_py39(self):
        from datetime import datetime, timedelta, timezone
        future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cdir = home / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
            cdir.mkdir(parents=True)
            (cdir / "r.json").write_text(json.dumps({
                "email": "reset@gmail.com",
                "updatedAt": 1796201293484,
                "payload": {"models": {
                    "gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 0.12, "resetTime": future_iso}},
                }},
            }), encoding="utf-8")
            with mock.patch.object(server, "HOME", home):
                cmap = server._load_cockpit_quota_cache()
                self.assertEqual(cmap["reset@gmail.com"]["g4_neon_pct"], 12)
                self.assertTrue(len(cmap["reset@gmail.com"]["g4_reset_at"]) == 5)
                self.assertGreater(cmap["reset@gmail.com"]["g4_reset_in_min"], 60)

    def test_archive_old_sessions_offline_guard_and_zh_regex(self):
        with mock.patch.object(server, "detect_3tb_brain_dir", return_value=None):
            res = server.archive_old_sessions_to_3tb(30)
            self.assertFalse(res["ok"])
            self.assertIn("3TB", res["error"])
        js = server._build_zh_i18n_js(True)
        self.assertIn("分钟前", js)
        self.assertIn("Orchestrator Settings", js)

    def test_pick_best_candidates_skips_email_mismatch(self):
        accounts = [
            {"id": "cur", "email": "cur@gmail.com", "family_group": "E", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": True, "flagged": False, "email_mismatch": False,
             "turns_5h": 1, "turns_7d": 1, "latest_mtime": 1.0},
            {"id": "8-acct08", "email": "acct03@gmail.com", "family_group": "B", "solo_group": False, "logged_in": True,
             "health": "warning", "app_exists": True, "running": False, "flagged": False, "email_mismatch": True,
             "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0},
            {"id": "7-acct00", "email": "acct00@gmail.com", "family_group": "F", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": False, "flagged": False, "email_mismatch": False,
             "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0},
        ]
        ranked = server.pick_best_candidates(accounts, "cur")
        self.assertEqual([a["id"] for a in ranked], ["7-acct00"])

    def test_detect_active_agent_turn_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multi = root / ".antigravity_multi_instances"
            log_dir = multi / "7-acct00" / ".gemini" / "antigravity" / "brain" / "c-live" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            tr = log_dir / "transcript.jsonl"
            tr.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
            with mock.patch.object(server, "MULTI_DIR", multi):
                res_active = server.detect_active_agent_turn("7-acct00", window_sec=15.0)
                self.assertTrue(res_active["active"])
                self.assertEqual(res_active["conv_id"], "c-live")
                old_ts = time.time() - 60.0
                os.utime(tr, (old_ts, old_ts))
                res_idle = server.detect_active_agent_turn("7-acct00", window_sec=15.0)
                self.assertFalse(res_idle["active"])

    def test_ip_type_classification_residential_vs_hosting(self):
        self.assertEqual(server._classify_ip_type("Comcast Cable", hosting=False, proxy=False), ("residential", "住宅/纯净"))
        self.assertEqual(server._classify_ip_type("Amazon.com, Inc.", hosting=True, proxy=False), ("hosting", "机房/IDC"))
        self.assertEqual(server._classify_ip_type("DigitalOcean, LLC"), ("hosting", "机房/IDC"))
        self.assertEqual(server._classify_ip_type("EGIHosting"), ("hosting", "机房/IDC"))
        self.assertEqual(server._classify_ip_type("ColoCrossing"), ("hosting", "机房/IDC"))
        self.assertEqual(server._classify_ip_type("AT&T Services"), ("residential", "住宅/纯净"))

    def test_probe_network_quality_dirty_and_dedicated_vps(self):
        def _make_urlopen(ip: str, org: str, hosting: bool):
            def _fake_urlopen(req, timeout=None):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                resp = mock.MagicMock()
                if "antigravity.google" in url:
                    resp.status = 200
                    resp.read.return_value = b""
                elif "generate_204" in url:
                    resp.status = 204
                    resp.read.return_value = b""
                else:
                    resp.status = 200
                    resp.read.return_value = json.dumps({
                        "status": "success",
                        "countryCode": "US",
                        "regionName": "California",
                        "city": "Los Angeles",
                        "isp": org,
                        "org": org,
                        "hosting": hosting,
                        "proxy": False,
                        "query": ip,
                    }).encode("utf-8")
                resp.__enter__.return_value = resp
                resp.__exit__.return_value = False
                return resp
            return _fake_urlopen

        with mock.patch("urllib.request.urlopen", side_effect=_make_urlopen("142.252.100.67", "EGIHosting", True)):
            dirty_res = server.probe_network_quality(save_cache=False)
            self.assertEqual(dirty_res["ip_type"], "dirty")
            self.assertEqual(dirty_res["ip_type_label"], "风控脏IP")
            self.assertFalse(dirty_res["clean_for_antigravity"])
            self.assertIn("142.252.100.67", dirty_res["error_message"])

        with mock.patch("urllib.request.urlopen", side_effect=_make_urlopen("203.0.113.20", "AS36352 HostPapa", True)), \
             mock.patch.object(server, "DEDICATED_VPS_IPS", {"203.0.113.20"}):
            vps_res = server.probe_network_quality(save_cache=False)
            self.assertEqual(vps_res["ip_type"], "vps_dedicated")
            self.assertEqual(vps_res["ip_type_label"], "独享VPS(过渡)")
            self.assertTrue(vps_res["clean_for_antigravity"])

    def test_detect_running_instance_reads_home_env_for_isolated_app(self):
        # 入口命令已从 `ps -eo` 换成 `pgrep -fl`（全表 ps 在重负载下会卡十几秒），
        # 但「主实例要读 HOME 才能分辨隔离槽位」这一契约不变。
        def _fake_check_output(cmd, text=True, stderr=None, timeout=None):
            if cmd[:2] == ["pgrep", "-fl"]:
                return "32256 /Applications/Antigravity.app/Contents/MacOS/Antigravity\n"
            if cmd[:3] == ["ps", "eww", "-p"]:
                return "32256 ?? S 0:01 /Applications/Antigravity.app/Contents/MacOS/Antigravity HOME=~/.antigravity_multi_instances/3-acct03\n"
            return ""

        server._RUNNING_CACHE.clear()
        with mock.patch("subprocess.check_output", side_effect=_fake_check_output):
            inst_id, pid = server.detect_running_instance(force=True)
            self.assertEqual(inst_id, "3-acct03")
            self.assertEqual(pid, 32256)

    def test_pick_best_candidates_with_workspace_preferred_group(self):
        accounts = [
            {"id": "cur", "email": "cur@gmail.com", "family_group": "F", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": True, "flagged": False, "email_mismatch": False,
             "has_gemini4": True, "model_tier": "g4_neon", "turns_5h": 1, "turns_7d": 1, "latest_mtime": 1.0},
            {"id": "e-solo", "email": "e@gmail.com", "family_group": "E", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": False, "flagged": False, "email_mismatch": False,
             "has_gemini4": True, "model_tier": "g4_neon", "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0},
            {"id": "a-pref", "email": "a@gmail.com", "family_group": "A", "solo_group": False, "logged_in": True,
             "health": "ready", "app_exists": True, "running": False, "flagged": False, "email_mismatch": False,
             "has_gemini4": True, "model_tier": "g4_neon", "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0},
        ]
        ranked = server.pick_best_candidates(accounts, "cur", preferred_group="A")
        self.assertEqual(ranked[0]["id"], "a-pref")
        self.assertIn("项目首选", ranked[0]["recommend_reason"])

    def test_audit_and_clean_safe_caches_skips_running_and_keeps_credentials(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multi = root / ".antigravity_multi_instances"
            for aid in ("5-idle", "7-run"):
                cdir = multi / aid / "data" / "Cache" / "Cache_Data"
                cdir.mkdir(parents=True)
                (cdir / "blob.bin").write_bytes(b"X" * (1024 * 1024 + 100))
                (multi / aid / "data" / "app_storage.json").write_text('{"ok":1}', encoding="utf-8")
            with mock.patch.object(server, "HOME", root), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "detect_running_instance", return_value=("7-run", 123)):
                audit = server.audit_cache_volumes()
                self.assertGreaterEqual(audit["cleanable_mb"], 2.0)
                cleaned = server.clean_safe_caches()
                self.assertEqual(cleaned["skipped_running"], "7-run")
                self.assertGreaterEqual(cleaned["freed_mb"], 1.0)
                self.assertFalse((multi / "5-idle" / "data" / "Cache" / "Cache_Data" / "blob.bin").exists())
                self.assertTrue((multi / "5-idle" / "data" / "app_storage.json").is_file())
                self.assertTrue((multi / "7-run" / "data" / "Cache" / "Cache_Data" / "blob.bin").is_file())

    def test_sync_agy_cli_scope(self):
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            with mock.patch.object(server, "STATE_DIR", sdir):
                res = server.sync_agy_cli_scope("5-acct05")
                self.assertTrue(res["ok"])
                txt = (sdir / "agy_cli_env.sh").read_text(encoding="utf-8")
                self.assertIn('ANTIGRAVITY_CREDENTIAL_SCOPE="5-acct05"', txt)

    def test_antigravity_plugin_mcp_and_session_hook(self):
        import subprocess
        plugin_dir = Path(__file__).resolve().parent.parent / "antigravity-plugin"
        mcp_py = plugin_dir / "mcp_server.py"
        hook_py = plugin_dir / "session_start_hook.py"

        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "ui://agy-switch/cockpit.html"}}),
        ]) + "\n"
        out = subprocess.check_output(["/usr/bin/python3", str(mcp_py)], input=reqs, text=True, timeout=10)
        lines = [json.loads(l) for l in out.strip().splitlines() if l.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "agy-switch-cockpit")
        self.assertIn("open_cockpit", [t["name"] for t in lines[1]["result"]["tools"]])
        self.assertEqual(lines[2]["result"]["contents"][0]["mimeType"], "text/html;profile=mcp-app")

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "HANDOFF_AUTO.md").write_text("# handoff\n", encoding="utf-8")
            hout = subprocess.check_output(
                ["/usr/bin/python3", str(hook_py)],
                input=json.dumps({"cwd": str(ws)}),
                text=True,
                timeout=10,
            )
            hobj = json.loads(hout)
            self.assertIn("injectSteps", hobj)

    def test_audit_antigravity_risk_posture_detects_velocity_and_dormant_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".antigravity_tools").mkdir()
            now_ts = int(time.time())
            state = {
                "switch_history": [
                    {"ts": now_ts - 30, "from_id": "a", "to_id": "b"},
                    {"ts": now_ts - 60, "from_id": "b", "to_id": "c"},
                    {"ts": now_ts - 90, "from_id": "c", "to_id": "d"},
                    {"ts": now_ts - 120, "from_id": "d", "to_id": "e"},
                ]
            }
            with mock.patch.object(server, "HOME", root):
                rp = server.audit_antigravity_risk_posture(state)
                self.assertEqual(rp["switches_10m"], 4)
                self.assertEqual(rp["switches_1h"], 4)
                self.assertTrue(len(rp["dormant_proxy_dirs"]) >= 1)
                self.assertIn(rp["level"], ("warn", "risk"))

    def test_cockpit_updated_age_min_present(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cdir = home / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
            cdir.mkdir(parents=True)
            (cdir / "a.json").write_text(json.dumps({
                "email": "age@gmail.com",
                "updatedAt": int((time.time() - 300) * 1000),
                "payload": {"models": {"gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 0.9}}}},
            }), encoding="utf-8")
            with mock.patch.object(server, "HOME", home):
                cmap = server._load_cockpit_quota_cache()
                self.assertGreaterEqual(cmap["age@gmail.com"]["updated_age_min"], 4)

    def test_agy_who_and_agy_use_cli_scripts(self):
        import subprocess
        bin_dir = Path(__file__).resolve().parent.parent / "bin"
        who_out = subprocess.check_output(["/usr/bin/python3", str(bin_dir / "agy-who")], text=True, timeout=10)
        self.assertIn("终端 agy 作用域", who_out)
        use_out = subprocess.check_output(["/usr/bin/python3", str(bin_dir / "agy-use")], text=True, timeout=10)
        self.assertIn("可用账号池", use_out)

    def test_compute_family_group_pools_deduplicates_shared_quota(self):
        accounts = [
            {"id": "main", "family_group": "A", "has_gemini4": True, "logged_in": True, "email_mismatch": False,
             "health": "ready", "running": False, "cockpit_quota": {"g4_neon_pct": 54, "updated_ts": 100}},
            {"id": "2-dj", "family_group": "A", "has_gemini4": True, "logged_in": True, "email_mismatch": False,
             "health": "ready", "running": False, "cockpit_quota": {"g4_neon_pct": 54, "updated_ts": 100}},
            {"id": "5-tomyi", "family_group": "E", "has_gemini4": True, "logged_in": True, "email_mismatch": False,
             "health": "ready", "running": True, "cockpit_quota": {"g4_neon_pct": 100, "updated_ts": 100}},
        ]
        pools = server.compute_family_group_pools(accounts)
        self.assertEqual(len(pools), 2)
        self.assertEqual(pools[0]["group"], "E")
        self.assertFalse(pools[0]["is_shared_pool"])
        self.assertEqual(pools[1]["group"], "A")
        self.assertTrue(pools[1]["is_shared_pool"])
        self.assertEqual(pools[1]["member_count"], 2)

    def test_pick_primary_clash_group_skips_chatgpt_and_info_rows(self):
        proxies = {
            "GLOBAL": {"type": "Selector", "all": ["DIRECT", "🤖 ChatGPT"]},
            "🤖 ChatGPT": {"type": "Selector", "all": ["美国 B05"]},
            "🚀 节点选择": {"type": "Selector", "all": ["剩余流量：10GB", "美国 B17 IPv6双栈 Gemini"]},
        }
        self.assertEqual(server._pick_primary_clash_group(proxies), "🚀 节点选择")

    def test_should_auto_cooldown_ignores_quick_switch_and_stale_cockpit(self):
        now_ts = int(time.time())
        state_quick = {"switch_history": [{"ts": now_ts - 60, "to_id": "2-primary"}]}
        acc_low = {"id": "2-primary", "turns_5h": 0, "cockpit_quota": {"g4_neon_pct": 5, "updated_age_min": 1}}
        self.assertFalse(server._should_auto_cooldown(acc_low, state_quick))

        state_old = {"switch_history": [{"ts": now_ts - 3600, "to_id": "2-primary"}]}
        acc_stale = {"id": "2-primary", "turns_5h": 0, "cockpit_quota": {"g4_neon_pct": 5, "updated_age_min": 500}}
        self.assertFalse(server._should_auto_cooldown(acc_stale, state_old))

        acc_real_empty = {"id": "2-primary", "turns_5h": 0, "cockpit_quota": {"g4_neon_pct": 5, "updated_age_min": 10}}
        self.assertTrue(server._should_auto_cooldown(acc_real_empty, state_old))

    def test_is_blocked_node_name_filters_subscription_info_rows(self):
        self.assertTrue(server._is_blocked_node_name("剩余流量：345.41 MB"))
        self.assertTrue(server._is_blocked_node_name("套餐到期：2027-02-08"))
        self.assertFalse(server._is_blocked_node_name("美国 B17 IPv6双栈 Gemini"))

    def test_main_account_detects_cross_bound_email_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            main_app = root / "Library" / "Application Support" / "Antigravity"
            main_app.mkdir(parents=True)
            (main_app / "app_storage.json").write_text(
                json.dumps({"agy.onboarding.lastLoginUsername": "acct03@gmail.com"}),
                encoding="utf-8",
            )
            (root / ".gemini" / "antigravity").mkdir(parents=True)
            multi = root / ".antigravity_multi_instances"
            (multi / "3-acct03" / ".gemini").mkdir(parents=True)
            state = {"cooldowns": {}, "notes": {}, "calibrations": {}}
            with mock.patch.object(server, "HOME", root), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "APP_DIR", root / "apps"), \
                 mock.patch.object(server, "detect_running_instance", return_value=("", 0)):
                accounts, _, _, _ = server.list_accounts(state)
                main_acc = next(a for a in accounts if a["id"] == "main")
                self.assertTrue(main_acc["email_mismatch"])
                self.assertIn("需退出重登主号", main_acc["mismatch_hint"])

    def test_pick_best_candidates_prefers_g4_over_flash_only(self):
        accounts = [
            {"id": "cur", "email": "cur@gmail.com", "family_group": "F", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": True, "flagged": False, "email_mismatch": False,
             "has_gemini4": True, "model_tier": "g4_neon", "turns_5h": 1, "turns_7d": 1, "latest_mtime": 1.0},
            {"id": "6-acct06", "email": "acct06@gmail.com", "family_group": "D", "solo_group": True, "logged_in": True,
             "health": "ready", "app_exists": True, "running": False, "flagged": False, "email_mismatch": False,
             "has_gemini4": False, "model_tier": "g38", "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0,
             "cockpit_quota": {"g4_flash_pct": 100}},
            {"id": "2-primary", "email": "primary@gmail.com", "family_group": "A", "solo_group": False, "logged_in": True,
             "health": "ready", "app_exists": True, "running": False, "flagged": False, "email_mismatch": False,
             "has_gemini4": True, "model_tier": "g4_neon", "turns_5h": 0, "turns_7d": 0, "latest_mtime": 0.0,
             "cockpit_quota": {"g4_neon_pct": 100}},
        ]
        ranked = server.pick_best_candidates(accounts, "cur")
        self.assertEqual([a["id"] for a in ranked], ["2-primary", "6-acct06"])

    def test_auto_clear_stale_cooldown_when_cockpit_recovered(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multi = root / ".antigravity_multi_instances"
            acc_dir = multi / "5-acct05"
            (acc_dir / ".gemini").mkdir(parents=True)
            (acc_dir / "data").mkdir(parents=True)
            (acc_dir / "data" / "app_storage.json").write_text(
                json.dumps({"agy.onboarding.lastLoginUsername": "acct05@gmail.com"}),
                encoding="utf-8",
            )
            cdir = root / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
            cdir.mkdir(parents=True)
            now_ts = time.time()
            (cdir / "5.json").write_text(json.dumps({
                "email": "acct05@gmail.com",
                "updatedAt": int(now_ts * 1000),
                "payload": {"models": {"gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 1.0}}}},
            }), encoding="utf-8")
            state = {"cooldowns": {"5-acct05": now_ts + 3600}, "notes": {}, "calibrations": {}}
            with mock.patch.object(server, "HOME", root), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "APP_DIR", root / "apps"), \
                 mock.patch.object(server, "detect_running_instance", return_value=("", 0)):
                accounts, _, _, _ = server.list_accounts(state)
                acc5 = next(a for a in accounts if a["id"] == "5-acct05")
                self.assertEqual(acc5["health"], "ready")
                self.assertEqual(acc5["cooldown_remaining_min"], 0)
                self.assertNotIn("5-acct05", state["cooldowns"])

                # Older Cockpit snapshot should NOT clear cooldown
                (cdir / "5.json").write_text(json.dumps({
                    "email": "acct05@gmail.com",
                    "updatedAt": int((now_ts - 5 * 3600) * 1000),
                    "payload": {"models": {"gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 1.0}}}},
                }), encoding="utf-8")
                state2 = {"cooldowns": {"5-acct05": now_ts + 3600}, "notes": {}, "calibrations": {}}
                accounts2, _, _, _ = server.list_accounts(state2)
                acc5_old = next(a for a in accounts2 if a["id"] == "5-acct05")
                self.assertEqual(acc5_old["health"], "cooldown")
                self.assertIn("5-acct05", state2["cooldowns"])

    def test_pick_primary_clash_group_skips_direct_and_picks_proxy_selector(self):
        proxies = {
            "GLOBAL": {"type": "Selector", "all": ["DIRECT", "🚀 节点选择"]},
            "🎯 Direct": {"type": "Selector", "all": ["DIRECT"]},
            "🛑 Block": {"type": "Selector", "all": ["REJECT", "DIRECT"]},
            "🚀 节点选择": {"type": "Selector", "all": ["美国 B17 IPv6双栈 Gemini", "美国"]},
        }
        self.assertEqual(server._pick_primary_clash_group(proxies), "🚀 节点选择")

    def test_perform_switch_main_app_passes_cdp_port_args(self):
        with tempfile.TemporaryDirectory() as ws:
            with mock.patch.object(server, "detect_running_instance", return_value=("", 0)), \
                 mock.patch.object(server, "sync_dock_antigravity_icon"), \
                 mock.patch.object(server, "unify_shared_assets"), \
                 mock.patch.object(server, "sync_conversations"), \
                 mock.patch.object(server, "notify_macos"), \
                 mock.patch("time.sleep"), \
                 mock.patch("subprocess.Popen") as popen_mock:
                server.perform_switch("/Applications/Antigravity.app", "main", workspace=ws, is_login=False)
                popen_mock.assert_called_once_with([
                    "/usr/bin/open", "-n", "/Applications/Antigravity.app",
                    "--args", ws, "--remote-debugging-port=9229", "--remote-allow-origins=http://127.0.0.1:9229"
                ])

    def test_sync_orchestrator_model_settings_g4_vs_flash(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            multi = Path(td) / "multi"
            (home / ".gemini" / "antigravity").mkdir(parents=True)
            (home / ".gemini" / "antigravity" / "antigravity_state.pbtxt").write_text("last_selected_agent_model: MODEL_OLD\n", encoding="utf-8")
            (multi / "1-acct01" / ".gemini" / "antigravity").mkdir(parents=True)
            (multi / "1-acct01" / ".gemini" / "antigravity" / "antigravity_state.pbtxt").write_text("last_selected_agent_model: MODEL_OLD\n", encoding="utf-8")
            (multi / "2-primary" / ".gemini" / "antigravity").mkdir(parents=True)
            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server.Path, "home", return_value=home), \
                 mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.dict(os.environ, {"AGY_FLASH_ONLY_IDS": "1-acct01,4-acct04,6-acct06"}):
                res = server.sync_orchestrator_model_settings()
            self.assertTrue(res["ok"])
            self.assertEqual(res["synced_count"], 3)
            main_cfg = json.loads((home / ".gemini" / "config" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(main_cfg["userSettings"]["orchestratorModel"], "MODEL_PLACEHOLDER_M533")
            self.assertEqual(main_cfg["userSettings"]["orchestratorExecutorModel"], "MODEL_PLACEHOLDER_M527")
            self.assertIs(main_cfg["userSettings"]["useAiCredits"], False)
            self.assertIs(main_cfg["userSettings"]["contextUsageIndicatorEnabled"], True)
            self.assertIs(main_cfg["userSettings"]["screenReaderMode"], True)
            flash_cfg = json.loads((multi / "1-acct01" / ".gemini" / "config" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(flash_cfg["userSettings"]["orchestratorModel"], "MODEL_PLACEHOLDER_M533")
            self.assertNotIn("orchestratorExecutorModel", flash_cfg["userSettings"])
            self.assertIs(flash_cfg["userSettings"]["contextUsageIndicatorEnabled"], True)
            self.assertIs(flash_cfg["userSettings"]["screenReaderMode"], True)
            self.assertTrue(main_cfg["plugins"]["agy-switch-cockpit"]["enabled"])
            self.assertFalse(main_cfg["plugins"]["oh-my-antigravity"]["enabled"])
            self.assertIn("last_selected_agent_model: MODEL_PLACEHOLDER_M537", (home / ".gemini" / "antigravity" / "antigravity_state.pbtxt").read_text(encoding="utf-8"))
            self.assertIn("last_selected_agent_model: MODEL_PLACEHOLDER_M533", (multi / "1-acct01" / ".gemini" / "antigravity" / "antigravity_state.pbtxt").read_text(encoding="utf-8"))

    def test_probe_network_quality_blocks_dirty_exit_ip(self):
        fake_ip = {"status": "success", "country": "United States", "countryCode": "US", "regionName": "California", "city": "Los Angeles", "isp": "EASY LINK LLC", "org": "AS46783 EASY LINK LLC", "hosting": False, "proxy": False, "query": "38.114.92.97"}
        class _Resp:
            def __init__(self, status, body=b""):
                self.status = status
                self._body = body
            def read(self):
                return self._body
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        def _fake_urlopen(req, timeout=2.0):
            url = getattr(req, "full_url", str(req))
            if "antigravity.google" in url:
                return _Resp(200)
            if "accounts.google.com" in url:
                return _Resp(204)
            return _Resp(200, json.dumps(fake_ip).encode("utf-8"))
        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = server.probe_network_quality(save_cache=False)
        self.assertFalse(res["clean_for_antigravity"])
        self.assertEqual(res["ip_type"], "dirty")
        self.assertIn("38.114.92.97", res["error_message"])

    def test_audit_risk_posture_detects_cockpit_running_and_auto_refresh(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".cockpit_tools").mkdir()
            (home / ".cockpit_tools" / "config.json").write_text(json.dumps({"auto_refresh_minutes": 60}), encoding="utf-8")
            fake_codesign = mock.Mock(stderr="TeamIdentifier=EQHXZ8M8AV", stdout="")
            fake_ps = "52044 /Applications/Cockpit Tools.app/Contents/MacOS/cockpit-tools\n"
            with mock.patch.object(server, "HOME", home), \
                 mock.patch("subprocess.run", return_value=fake_codesign), \
                 mock.patch("subprocess.check_output", return_value=fake_ps):
                res = server.audit_antigravity_risk_posture({"switch_history": []})
        self.assertTrue(res["cockpit_running"])
        self.assertTrue(res["cockpit_auto_refresh_on"])
        self.assertEqual(res["level"], "warn")

    def test_compute_family_group_pools_keeps_standalone_accounts_separate(self):
        accounts = [
            {"id": "main", "family_group": "", "has_gemini4": True, "logged_in": True, "email_mismatch": False,
             "health": "ready", "running": False, "cockpit_quota": {"g4_neon_pct": 20, "updated_ts": 100}},
            {"id": "8-acct08", "family_group": "", "has_gemini4": True, "logged_in": True, "email_mismatch": False,
             "health": "ready", "running": True, "cockpit_quota": {"g4_neon_pct": 25, "updated_ts": 100}},
        ]
        pools = server.compute_family_group_pools(accounts)
        self.assertEqual(len(pools), 2)
        self.assertTrue(all(not p["is_shared_pool"] for p in pools))
        self.assertEqual({p["group"] for p in pools}, {"main", "8-acct08"})

    def test_sync_dock_antigravity_icon_replaces_wrapper_and_deduplicates(self):
        import plistlib
        sample_dock = {
            "persistent-apps": [
                {
                    "tile-type": "file-tile",
                    "tile-data": {
                        "file-label": "AGY Switch",
                        "bundle-identifier": "io.agyswitch.app",
                        "file-data": {"_CFURLString": "file:///Applications/AGY%20Switch.app/", "_CFURLStringType": 15},
                    },
                },
                {
                    "tile-type": "file-tile",
                    "tile-data": {
                        "book": b"fake-bookmark",
                        "file-label": "Antigravity-3-acct03",
                        "bundle-identifier": "com.google.antigravity.instance.3-acct03",
                        "file-data": {"_CFURLString": "file://~/Desktop/Antigravity-3-acct03.app/", "_CFURLStringType": 15},
                    },
                },
                {
                    "tile-type": "file-tile",
                    "tile-data": {
                        "file-label": "Antigravity-6-acct06",
                        "bundle-identifier": "com.google.antigravity.instance.6-acct06",
                        "file-data": {"_CFURLString": "file://~/Desktop/Antigravity-6-acct06.app/", "_CFURLStringType": 15},
                    },
                },
            ],
            "recent-apps": [
                {
                    "tile-type": "file-tile",
                    "tile-data": {
                        "file-label": "Antigravity-8-acct08",
                        "bundle-identifier": "com.google.antigravity.instance.8-acct08",
                        "file-data": {"_CFURLString": "file://~/Desktop/Antigravity-8-acct08.app/", "_CFURLStringType": 15},
                    },
                },
            ],
        }
        raw_plist = plistlib.dumps(sample_dock, fmt=plistlib.FMT_BINARY)
        with tempfile.TemporaryDirectory() as td:
            empty_state = Path(td) / "state.json"
            with mock.patch.object(server, "STATE_FILE", empty_state), \
                 mock.patch("subprocess.check_output", return_value=raw_plist), \
                 mock.patch("subprocess.run") as run_mock:
                res = server.sync_dock_antigravity_icon()

            self.assertTrue(res["ok"])
            self.assertTrue(res["changed"])
            self.assertEqual(run_mock.call_count, 2)
            imported = plistlib.loads(run_mock.call_args_list[0].kwargs["input"])
            self.assertEqual(len(imported["persistent-apps"]), 2)
            self.assertEqual(imported["persistent-apps"][0]["tile-data"]["file-label"], "AGY Switch")
            agy_td = imported["persistent-apps"][1]["tile-data"]
            self.assertEqual(agy_td["bundle-identifier"], "com.google.antigravity")
            self.assertEqual(agy_td["file-label"], "Antigravity")
            self.assertEqual(agy_td["file-data"]["_CFURLString"], "file:///Applications/Antigravity.app/")
            self.assertNotIn("book", agy_td)
            self.assertEqual(imported["recent-apps"], [])

            # Already normalized -> no-op, no defaults import or killall Dock
            clean_raw = plistlib.dumps(imported, fmt=plistlib.FMT_BINARY)
            with mock.patch.object(server, "STATE_FILE", empty_state), \
                 mock.patch("subprocess.check_output", return_value=clean_raw), \
                 mock.patch("subprocess.run") as run_mock2:
                res2 = server.sync_dock_antigravity_icon()
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["changed"])
            run_mock2.assert_not_called()

    def test_sync_dock_antigravity_icon_removes_all_when_main_disabled(self):
        import plistlib
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            state_file.write_text(
                json.dumps({"account_assignments": {"main": "已禁用 · 0702勿在本机启动"}}),
                encoding="utf-8",
            )
            sample_dock = {
                "persistent-apps": [
                    {
                        "tile-type": "file-tile",
                        "tile-data": {
                            "file-label": "AGY Switch",
                            "bundle-identifier": "io.agyswitch.app",
                            "file-data": {"_CFURLString": "file:///Applications/AGY%20Switch.app/", "_CFURLStringType": 15},
                        },
                    },
                    {
                        "tile-type": "file-tile",
                        "tile-data": {
                            "file-label": "Antigravity",
                            "bundle-identifier": "com.google.antigravity",
                            "file-data": {"_CFURLString": "file:///Applications/Antigravity.app/", "_CFURLStringType": 15},
                        },
                    },
                    {
                        "tile-type": "file-tile",
                        "tile-data": {
                            "file-label": "Antigravity-3-acct03",
                            "bundle-identifier": "com.google.antigravity.instance.3-acct03",
                            "file-data": {"_CFURLString": "file://~/Desktop/Antigravity-3-acct03.app/", "_CFURLStringType": 15},
                        },
                    },
                ],
                "recent-apps": [
                    {
                        "tile-type": "file-tile",
                        "tile-data": {
                            "file-label": "Antigravity",
                            "bundle-identifier": "com.google.antigravity",
                            "file-data": {"_CFURLString": "file:///Applications/Antigravity.app/", "_CFURLStringType": 15},
                        },
                    },
                ],
            }
            raw_plist = plistlib.dumps(sample_dock, fmt=plistlib.FMT_BINARY)
            with mock.patch.object(server, "STATE_FILE", state_file), \
                 mock.patch("subprocess.check_output", return_value=raw_plist), \
                 mock.patch("subprocess.run") as run_mock:
                res = server.sync_dock_antigravity_icon()

            self.assertTrue(res["ok"])
            self.assertTrue(res["changed"])
            self.assertTrue(res["main_disabled"])
            self.assertEqual(run_mock.call_count, 2)
            imported = plistlib.loads(run_mock.call_args_list[0].kwargs["input"])
            self.assertEqual(len(imported["persistent-apps"]), 1)
            self.assertEqual(imported["persistent-apps"][0]["tile-data"]["file-label"], "AGY Switch")
            self.assertEqual(imported["recent-apps"], [])

            clean_raw = plistlib.dumps(imported, fmt=plistlib.FMT_BINARY)
            with mock.patch.object(server, "STATE_FILE", state_file), \
                 mock.patch("subprocess.check_output", return_value=clean_raw), \
                 mock.patch("subprocess.run") as run_mock2:
                res2 = server.sync_dock_antigravity_icon()
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["changed"])
            self.assertTrue(res2["main_disabled"])
            run_mock2.assert_not_called()

    def test_perform_switch_isolated_app_runs_launcher_directly(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td) / "Antigravity-6-acct06.app"
            launcher = app_dir / "Contents" / "MacOS" / "launcher"
            launcher.parent.mkdir(parents=True)
            launcher.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            os.chmod(launcher, 0o755)
            ws = str(Path(td) / "ws")
            os.makedirs(ws)
            with mock.patch.object(server, "detect_running_instance", return_value=("", 0)), \
                 mock.patch.object(server, "sync_dock_antigravity_icon"), \
                 mock.patch.object(server, "unify_shared_assets"), \
                 mock.patch.object(server, "sync_conversations"), \
                 mock.patch.object(server, "notify_macos"), \
                 mock.patch("time.sleep"), \
                 mock.patch("subprocess.Popen") as popen_mock:
                server.perform_switch(str(app_dir), "6-acct06", workspace=ws, is_login=False)
                popen_mock.assert_called_once_with(
                    [str(launcher), ws],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

    def test_check_browser_doh_guard_ok_and_leaking(self):
        ok_proc = mock.Mock(returncode=0, stdout="off\n")
        with mock.patch("subprocess.run", return_value=ok_proc):
            res = server.check_browser_doh_guard()
        self.assertTrue(res["ok"])
        self.assertEqual(res["leaking"], [])

        side_effects = [
            mock.Mock(returncode=0, stdout="off\n"),
            mock.Mock(returncode=0, stdout="automatic\n"),
            mock.Mock(returncode=1, stdout=""),
        ]
        with mock.patch("subprocess.run", side_effect=side_effects):
            res2 = server.check_browser_doh_guard()
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["leaking"], ["Tabbit", "ego lite"])

    def test_check_dock_single_antigravity_detects_wrappers(self):
        import plistlib
        clean_dock = {
            "persistent-apps": [
                {"tile-data": {"bundle-identifier": "com.google.antigravity", "file-label": "Antigravity", "file-data": {"_CFURLString": "file:///Applications/Antigravity.app/"}}},
            ],
            "recent-apps": [],
        }
        with mock.patch("subprocess.check_output", return_value=plistlib.dumps(clean_dock, fmt=plistlib.FMT_BINARY)):
            res = server.check_dock_single_antigravity()
        self.assertTrue(res["ok"])
        self.assertEqual(res["persistent_count"], 1)
        self.assertEqual(res["wrapper_count"], 0)

        dirty_dock = {
            "persistent-apps": [
                {"tile-data": {"bundle-identifier": "com.google.antigravity.instance.3-acct03", "file-label": "Antigravity-3-acct03", "file-data": {"_CFURLString": "file://~/Desktop/Antigravity-3-acct03.app/"}}},
            ],
            "recent-apps": [],
        }
        with mock.patch("subprocess.check_output", return_value=plistlib.dumps(dirty_dock, fmt=plistlib.FMT_BINARY)):
            res2 = server.check_dock_single_antigravity()
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["wrapper_count"], 1)

    def test_detect_exit_ip_collisions(self):
        now = int(time.time())
        st = {
            "account_exit_ips": {
                "3-acct03": {"ip": "142.252.100.108", "updated_ts": now - 60},
                "6-acct06": {"ip": "142.252.100.108", "updated_ts": now - 120},
                "8-acct08": {"ip": "198.51.100.1", "updated_ts": now - 120},
                "2-primary": {"ip": "198.51.100.1", "updated_ts": now - 48 * 3600},  # expired
            }
        }
        res = server.detect_exit_ip_collisions(st, window_hours=24)
        self.assertTrue(res["has_collision"])
        self.assertEqual(res["collisions"], {"142.252.100.108": ["3-acct03", "6-acct06"]})

    def test_compute_account_session_spans(self):
        now = int(time.time())
        st = {
            "switch_history": [
                {"ts": now - 300, "from_id": "6-acct06", "to_id": "3-acct03"},
                {"ts": now - 3900, "from_id": "8-acct08", "to_id": "6-acct06"},
            ]
        }
        spans = server.compute_account_session_spans(st, running_id="3-acct03", now_ts=now)
        self.assertEqual(spans["3-acct03"]["last_switch_out"], "进行中")
        self.assertEqual(spans["3-acct03"]["last_session_min"], 5)
        self.assertEqual(spans["6-acct06"]["last_session_min"], 60)
        self.assertTrue(bool(spans["6-acct06"]["last_switch_in"]))
        self.assertTrue(bool(spans["6-acct06"]["last_switch_out"]))

    def test_perform_switch_detaches_legacy_brain_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multi = root / "multi"
            main_brain = root / "main_brain"
            main_brain.mkdir()
            src_ag = multi / "3-acct03" / ".gemini" / "antigravity"
            src_ag.mkdir(parents=True)
            src_brain = src_ag / "brain"
            src_brain.symlink_to(main_brain)
            with mock.patch.object(server, "MULTI_DIR", multi), \
                 mock.patch.object(server, "detect_running_instance", return_value=("", 0)), \
                 mock.patch.object(server, "sync_dock_antigravity_icon"), \
                 mock.patch.object(server, "unify_shared_assets"), \
                 mock.patch.object(server, "sync_conversations"), \
                 mock.patch.object(server, "notify_macos"), \
                 mock.patch("time.sleep"), \
                 mock.patch("subprocess.Popen"):
                server.perform_switch("/tmp/fake.app", "fake", source_id="3-acct03", target_id="8-acct08")
            self.assertFalse(src_brain.is_symlink())
            self.assertTrue(src_brain.is_dir())
            self.assertTrue(main_brain.is_dir())

    def test_sync_projects_copies_workspaces_and_skips_sidecars(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            multi = root / "multi"
            src_proj = home / ".gemini" / "config" / "projects"
            dst_proj = multi / "10-acct10" / ".gemini" / "config" / "projects"
            src_proj.mkdir(parents=True)
            dst_proj.mkdir(parents=True)

            (src_proj / "ws.json").write_text(json.dumps({"id": "ws", "name": "workspace"}), encoding="utf-8")
            (src_proj / "sidecar_src.json").write_text(json.dumps({"id": "sc1", "sidecar": {"x": 1}}), encoding="utf-8")
            (dst_proj / "sidecar_dst.json").write_text(json.dumps({"id": "sc2", "sidecar": {"y": 2}}), encoding="utf-8")

            with mock.patch.object(server, "HOME", home), mock.patch.object(server, "MULTI_DIR", multi):
                cnt = server.sync_projects("main", "10-acct10")

            self.assertEqual(cnt, 1)
            self.assertTrue((dst_proj / "ws.json").is_file())
            self.assertFalse((dst_proj / "sidecar_src.json").exists())
            self.assertTrue((dst_proj / "sidecar_dst.json").is_file())

    def test_sync_projects_syncs_project_group_by_and_preserves_login(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            multi = root / "multi"
            src_proj = home / ".gemini" / "config" / "projects"
            dst_proj = multi / "10-acct10" / ".gemini" / "config" / "projects"
            src_proj.mkdir(parents=True)
            dst_proj.mkdir(parents=True)

            src_app = home / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
            dst_app = multi / "10-acct10" / "data" / "app_storage.json"
            src_app.parent.mkdir(parents=True)
            dst_app.parent.mkdir(parents=True)

            src_app.write_text(json.dumps({
                "projectsGroupBy": "project",
                "projectsOrder": json.dumps(["proj-a", "proj-b"]),
                "agy.onboarding.lastLoginUsername": "main@gmail.com",
            }), encoding="utf-8")
            dst_app.write_text(json.dumps({
                "projectsGroupBy": "status",
                "projectsOrder": json.dumps(["proj-b", "proj-c"]),
                "agy.onboarding.lastLoginUsername": "sut@gmail.com",
            }), encoding="utf-8")

            with mock.patch.object(server, "HOME", home), mock.patch.object(server, "MULTI_DIR", multi):
                server.sync_projects("main", "10-acct10")

            updated = json.loads(dst_app.read_text(encoding="utf-8"))
            self.assertEqual(updated["projectsGroupBy"], "project")
            self.assertEqual(json.loads(updated["projectsOrder"]), ["proj-a", "proj-b", "proj-c"])
            self.assertEqual(updated["agy.onboarding.lastLoginUsername"], "sut@gmail.com")

    def test_sync_gemini_shared_assets_links_keychains(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            g_multi = root / "g_multi"
            (home / "Library" / "Keychains").mkdir(parents=True)
            (home / "Desktop").mkdir(parents=True)
            (g_multi / "10-acct10").mkdir(parents=True)

            with mock.patch.object(server, "HOME", home), mock.patch.object(server, "GEMINI_MULTI_DIR", g_multi):
                res = server.sync_gemini_shared_assets("10-acct10")

            self.assertTrue(res["ok"])
            kc = g_multi / "10-acct10" / "Library" / "Keychains"
            self.assertTrue(kc.is_symlink())

    def test_auto_backup_state_creates_daily_snapshot_and_prunes_old(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / ".agy-switch"
            state_file = state_dir / "state.json"
            bdir = state_dir / "backups"
            bdir.mkdir(parents=True)
            old_file = bdir / "state_2020-01-01.json"
            old_file.write_text("{}", encoding="utf-8")
            os.utime(old_file, (1577836800, 1577836800))

            with mock.patch.object(server, "STATE_DIR", state_dir), mock.patch.object(server, "STATE_FILE", state_file):
                server.save_state({"notes": {"main": "ok"}})
                today_name = f"state_{server.datetime.now().strftime('%Y-%m-%d')}.json"
                self.assertTrue((bdir / today_name).is_file())
                self.assertFalse(old_file.exists())

    def test_audit_risk_posture_detects_cockpit_risky_flags_and_any_auto_refresh(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            ct = home / ".cockpit_tools"
            ct.mkdir(parents=True)
            (ct / "config.json").write_text(json.dumps({
                "auto_refresh_minutes": -1,
                "gemini_desktop_auto_refresh_minutes": 10,
                "antigravity_dual_switch_no_restart_enabled": True,
            }), encoding="utf-8")

            with mock.patch.object(server, "HOME", home):
                rp = server.audit_antigravity_risk_posture({"switch_history": []})

            self.assertTrue(rp["cockpit_auto_refresh_on"])
            self.assertIn("antigravity_dual_switch_no_restart_enabled", rp["cockpit_risky_flags"])
            self.assertEqual(rp["level"], "warn")

    def test_account_nodes_persisted_in_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / ".agy-switch"
            state_file = state_dir / "state.json"
            with mock.patch.object(server, "STATE_DIR", state_dir), mock.patch.object(server, "STATE_FILE", state_file):
                server.save_state({"account_nodes": {"7-acct00": "美国 B09 IPv6双栈 Gemini"}})
                loaded = server.load_state()
            self.assertEqual(loaded["account_nodes"].get("7-acct00"), "美国 B09 IPv6双栈 Gemini")

    def test_inspect_workspace_git_detects_branch_dirty_and_worktrees(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
            (repo / "a.txt").write_text("hi", encoding="utf-8")
            subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (repo / "dirty.txt").write_text("x", encoding="utf-8")

            res = server.inspect_workspace_git(str(repo))
            self.assertTrue(res["is_repo"])
            self.assertEqual(len(res["repos"]), 1)
            self.assertEqual(res["repos"][0]["dirty"], 1)
            self.assertGreaterEqual(res["repos"][0]["worktrees"], 1)

    def test_inspect_workspace_git_includes_nested_subrepos_when_root_is_repo(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root_ws"
            root.mkdir()
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True)
            (root / "root.txt").write_text("hi", encoding="utf-8")
            subprocess.run(["git", "add", "root.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            sub = root / "sub_repo"
            sub.mkdir()
            subprocess.run(["git", "init"], cwd=sub, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=sub, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=sub, check=True)
            (sub / "s.txt").write_text("sub", encoding="utf-8")
            subprocess.run(["git", "add", "s.txt"], cwd=sub, check=True)
            subprocess.run(["git", "commit", "-m", "init sub"], cwd=sub, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (sub / "dirty_sub.txt").write_text("x", encoding="utf-8")

            res = server.inspect_workspace_git(str(root))
            self.assertTrue(res["is_repo"])
            self.assertEqual(len(res["repos"]), 2)
            by_name = {r["name"]: r for r in res["repos"]}
            self.assertIn("root_ws", by_name)
            self.assertIn("sub_repo", by_name)
            self.assertEqual(by_name["sub_repo"]["dirty"], 1)
            self.assertTrue(by_name["sub_repo"]["branch"])

    def test_gemini_slot_change_auto_triggers_handoff_and_notify(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / ".agy-switch"
            state_file = state_dir / "state.json"
            ws = root / "ws"
            ws.mkdir()
            with mock.patch.object(server, "STATE_DIR", state_dir), \
                 mock.patch.object(server, "STATE_FILE", state_file), \
                 mock.patch.object(server, "generate_gemini_handoff") as m_hf, \
                 mock.patch.object(server, "notify_macos") as m_nt:
                r1 = server.check_and_handle_gemini_slot_change(str(ws), "user5")
                self.assertFalse(r1["changed"])
                m_hf.assert_not_called()

                r2 = server.check_and_handle_gemini_slot_change(str(ws), "user2")
                self.assertTrue(r2["changed"])
                self.assertEqual(r2["from"], "user5")
                self.assertEqual(r2["to"], "user2")
                m_hf.assert_called_once()
                m_nt.assert_called_once()

    def test_scan_instance_risk_signals_and_vps_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp)
            clean_log = log_dir / "main.log"
            clean_log.write_text("2026-12-06 INFO started ok\n", encoding="utf-8")
            r_clean = server.scan_instance_risk_signals("3-acct03", base_dirs=[log_dir])
            self.assertFalse(r_clean["has_risk"])
            self.assertEqual(r_clean["scanned_files"], 1)

            bad_log = log_dir / "auth.log"
            bad_log.write_text("2026-12-06 ERROR oauth failed: invalid_grant for user\n", encoding="utf-8")
            r_bad = server.scan_instance_risk_signals("3-acct03", base_dirs=[log_dir])
            self.assertTrue(r_bad["has_risk"])
            self.assertEqual(r_bad["signals"][0]["signal"], "invalid_grant")

        now_ts = int(time.time())
        state = {
            "account_exit_ips": {
                "3-acct03": {"ip": "203.0.113.20", "updated_ts": now_ts},
                "4-acct04": {"ip": "203.0.113.20", "updated_ts": now_ts},
            }
        }
        with mock.patch.object(server, "DEDICATED_VPS_IPS", {"203.0.113.20"}):
            self.assertTrue(server.check_vps_shared_ip_cap(state, "203.0.113.20", "5-acct05")["blocked"])
        self.assertFalse(server.check_vps_shared_ip_cap(state, "203.0.113.20", "3-acct03")["blocked"])
        self.assertFalse(server.check_vps_shared_ip_cap(state, "1.2.3.4", "5-acct05")["blocked"])

    def test_probe_network_quality_detects_google_429_challenge(self):
        import io
        def fake_urlopen(req, timeout=8.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "generate_204" in url:
                raise server.urllib.error.HTTPError(url, 429, "Too Many Requests", {}, io.BytesIO(b""))
            if "ip-api.com" in url:
                m = mock.MagicMock()
                m.__enter__.return_value = m
                m.read.return_value = json.dumps({
                    "status": "success",
                    "countryCode": "US",
                    "city": "Los Angeles",
                    "regionName": "California",
                    "org": "RackNerd",
                    "isp": "RackNerd",
                    "hosting": True,
                    "proxy": False,
                    "query": "203.0.113.20",
                }).encode()
                return m
            m = mock.MagicMock()
            m.__enter__.return_value = m
            m.status = 200
            m.geturl.return_value = url
            return m

        with mock.patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen):
            res = server.probe_network_quality(save_cache=False)
        self.assertTrue(res["google_challenge"])
        self.assertEqual(res["challenge_reason"], "HTTP 429")
        self.assertFalse(res["clean_for_antigravity"])
        self.assertIn("429", res["error_message"])

    def test_classify_account_recency_tiers(self):
        now_ts = 1796572800.0
        self.assertEqual(server.classify_account_recency(False, False, "ok", 0, 0, 0, 0, now_ts)["recency_tier"], "unlogged")
        self.assertEqual(server.classify_account_recency(True, True, "ok", 0, 0, now_ts, now_ts, now_ts)["recency_tier"], "running")
        self.assertEqual(server.classify_account_recency(True, False, "cooldown", 90, 0, now_ts, now_ts, now_ts)["recency_tier"], "cooldown")
        r_30m = server.classify_account_recency(True, False, "ok", 0, 0, now_ts - 1800, 0, now_ts)
        self.assertEqual(r_30m["recency_tier"], "recent_5h")
        self.assertIn("刚用过", r_30m["recency_label"])
        r_3h = server.classify_account_recency(True, False, "ok", 0, 0, 0, now_ts - 3 * 3600, now_ts)
        self.assertEqual(r_3h["recency_tier"], "recent_5h")
        self.assertIn("5h内用过", r_3h["recency_label"])
        r_12h = server.classify_account_recency(True, False, "ok", 0, 0, now_ts - 12 * 3600, 0, now_ts)
        self.assertEqual(r_12h["recency_tier"], "today_24h")
        r_3d = server.classify_account_recency(True, False, "ok", 0, 0, now_ts - 3 * 86400, 0, now_ts)
        self.assertEqual(r_3d["recency_tier"], "idle_ready")
        self.assertEqual(r_3d["recency_label"], "满血 · 3天前")
        self.assertEqual(server.classify_account_recency(True, False, "ok", 0, 0, 0, 0, now_ts)["recency_label"], "全新满血")

    def test_detect_3tb_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGY_ENABLE_3TB", None)
            with mock.patch("os.listdir", side_effect=AssertionError("should not probe /Volumes")):
                self.assertIsNone(server.detect_3tb_brain_dir())

    def test_resolve_macos_system_proxy_info_pac_and_http(self):
        pac_raw = "<dictionary> {\n  ProxyAutoConfigEnable : 1\n  ProxyAutoConfigURLString : http://127.0.0.1:7897/pac\n  ExceptionsList : <array> {\n    0 : localhost\n    1 : 127.0.0.1\n  }\n}\n"
        res_pac = server.resolve_macos_system_proxy_info(raw_output=pac_raw)
        self.assertEqual(res_pac["mode"], "pac")
        self.assertEqual(res_pac["pac_url"], "http://127.0.0.1:7897/pac")
        self.assertEqual(res_pac["exceptions_count"], 2)

        http_raw = "<dictionary> {\n  HTTPEnable : 1\n  HTTPProxy : 127.0.0.1\n  HTTPPort : 7897\n}\n"
        res_http = server.resolve_macos_system_proxy_info(raw_output=http_raw)
        self.assertEqual(res_http["mode"], "http")
        self.assertEqual(res_http["endpoint"], "http://127.0.0.1:7897")

    def test_check_account_country_guard(self):
        st = {"account_expected_countries": {"7-acct00": "US"}}
        self.assertFalse(server.check_account_country_guard(st, "US", "7-acct00")["blocked"])
        mismatch = server.check_account_country_guard(st, "JP", "7-acct00")
        self.assertTrue(mismatch["blocked"])
        self.assertEqual(mismatch["expected_country"], "US")
        self.assertEqual(mismatch["actual_country"], "JP")
        self.assertFalse(server.check_account_country_guard(st, "JP", "8-acct08")["blocked"])

    def test_format_statusline_output(self):
        out = server.format_statusline_output({
            "running_id": "7-acct00",
            "accounts": [
                {"id": "7-acct00", "running": True, "logged_in": True, "health": "ok"},
                {"id": "8-acct08", "running": False, "logged_in": True, "health": "ok"},
                {"id": "1-acct01", "running": False, "logged_in": True, "health": "cooldown"},
            ],
        })
        self.assertEqual(out, "AGY: 7-acct00 · 余1")

    def test_cli_statusline_exits_cleanly(self):
        import subprocess
        proc = subprocess.run(
            [sys.executable, str(Path(server.__file__).resolve()), "--cli-statusline"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.strip().startswith("AGY:"), proc.stdout)
        self.assertNotIn("error", proc.stdout.lower())

    def test_scan_instance_risk_signals_falls_back_to_latest_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp)
            old_log = log_dir / "main.log"
            old_log.write_text("normal startup\n", encoding="utf-8")
            old_ts = time.time() - 86400
            os.utime(old_log, (old_ts, old_ts))
            res = server.scan_instance_risk_signals("main", window_minutes=30, base_dirs=[log_dir])
            self.assertEqual(res["scanned_files"], 1)
            self.assertFalse(res["has_risk"])

    def test_check_long_session_guard_triggers_and_generates_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tr = ws / "transcript.jsonl"
            tr.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")
            sessions = [{"account_id": "8-acct08", "path": str(tr)}]
            with mock.patch.object(
                server,
                "_parse_transcript_usage",
                return_value={"turns": 16, "latest_context_tokens": 160000, "conv_id": "conv-123"},
            ):
                with mock.patch.object(server, "generate_handoff") as m_hf:
                    res = server.check_long_session_guard("8-acct08", str(ws), sessions)
            self.assertTrue(res["should_warn"])
            self.assertTrue(res["handoff_refreshed"])
            self.assertEqual(res["conv_id"], "conv-123")
            m_hf.assert_called_once()

    def test_load_cockpit_quota_cache_prefers_newer_sqlite_observations(self):
        import hashlib
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            auth_dir = home / ".cockpit_tools" / "cache" / "quota_api_v1_desktop" / "authorized"
            auth_dir.mkdir(parents=True)
            pro_email = "pro_user@example.com"
            free_email = "free_user@example.com"
            (auth_dir / "old.json").write_text(
                json.dumps({
                    "email": pro_email,
                    "updatedAt": 1700000000000,
                    "payload": {"models": {"gemini-4-neon-high": {"quotaInfo": {"remainingFraction": 0.12}}}},
                }),
                encoding="utf-8",
            )
            db_path = home / ".cockpit_tools" / "platform-quota-history-v1.sqlite"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE quota_observations ("
                "platform TEXT NOT NULL, account_id TEXT NOT NULL, account_created_at INTEGER NOT NULL, "
                "metric TEXT NOT NULL, label TEXT NOT NULL, observed_at INTEGER NOT NULL, "
                "remaining INTEGER NOT NULL, reset_at INTEGER)"
            )
            pro_aid = f"antigravity_{hashlib.md5(pro_email.encode('utf-8')).hexdigest()}"
            free_aid = f"antigravity_{hashlib.md5(free_email.encode('utf-8')).hexdigest()}"
            new_ts = int(time.time() * 1000)
            reset_ts = int((time.time() + 3600) * 1000)
            conn.executemany(
                "INSERT INTO quota_observations VALUES (?, ?, 0, ?, ?, ?, ?, ?)",
                [
                    ("antigravity", pro_aid, "gemini-4-neon-high", "G4 Neon", new_ts, 87, reset_ts),
                    ("antigravity", pro_aid, "claude-sonnet-5-5-high", "Claude", new_ts, 100, reset_ts),
                    ("antigravity", free_aid, "gemini-4-hydrogen-high", "G4 Flash", new_ts, 100, reset_ts),
                ],
            )
            conn.commit()
            conn.close()

            with mock.patch.object(server, "HOME", home):
                res = server._load_cockpit_quota_cache(known_emails=[pro_email, free_email])
            self.assertEqual(res[pro_email]["g4_neon_pct"], 87)
            self.assertEqual(res[pro_email]["claude_pct"], 100)
            self.assertEqual(res[free_email]["g4_flash_pct"], 100)
            self.assertIsNone(res[free_email]["g4_neon_pct"])

    def test_sync_gemini_shared_assets_updates_existing_mcp_store_and_preserves_auth(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            g_multi = root / "g_multi"
            main_data = home / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
            main_data.mkdir(parents=True)
            main_mcp = main_data / "custom-local-mcp-servers.store"
            conn = sqlite3.connect(str(main_mcp))
            conn.execute("CREATE TABLE mcp (id TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO mcp VALUES ('desktop-commander')")
            conn.commit()
            conn.close()

            inst_data = g_multi / "2-backup" / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
            (inst_data / "user1").mkdir(parents=True)
            auth_file = inst_data / "user1" / "auth"
            auth_file.write_text("KEEP-AUTH-SECRET", encoding="utf-8")
            dst_mcp = inst_data / "custom-local-mcp-servers.store"
            dst_mcp.write_text("old-mcp-store", encoding="utf-8")

            with mock.patch.object(server, "HOME", home), mock.patch.object(server, "GEMINI_MULTI_DIR", g_multi):
                res = server.sync_gemini_shared_assets("2-backup")

            self.assertTrue(res["ok"])
            self.assertEqual(res["mcp_synced"], 1)
            self.assertTrue((inst_data / "custom-local-mcp-servers.store.bak").is_file())
            self.assertEqual(auth_file.read_text(encoding="utf-8"), "KEEP-AUTH-SECRET")
            c2 = sqlite3.connect(str(dst_mcp))
            rows = [r[0] for r in c2.execute("SELECT id FROM mcp").fetchall()]
            c2.close()
            self.assertEqual(rows, ["desktop-commander"])

    def test_sync_gemini_shared_assets_merges_folder_bookmarks_across_native_slots(self):
        import plistlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            g_multi = root / "g_multi"
            main_data = home / "Library" / "Application Support" / "com.google.GeminiMacOS" / "Data"
            (main_data / "user1").mkdir(parents=True)
            (main_data / "user2").mkdir(parents=True)
            (main_data / "user5").mkdir(parents=True)
            prefs = home / "Library" / "Preferences"
            prefs.mkdir(parents=True)
            plist_path = prefs / "com.google.GeminiMacOS.plist"

            bm_ws = b"book\x00~/Desktop/workspace\x00end"
            bm_3tb = b"book\x00/Volumes/100.124.49.41\x00end"
            bm_wb = b"book\x00~/WorkBuddy\x00end"
            initial_pl = {
                "user1_connected_folders_bookmarks": {"U1-WS": bm_ws},
                "user2_connected_folders_bookmarks": {"U2-WS": bm_ws, "U2-3TB": bm_3tb, "U2-WB": bm_wb},
                "user2_other_flag": True,
            }
            plist_path.write_bytes(plistlib.dumps(initial_pl, fmt=plistlib.FMT_BINARY))

            with mock.patch.object(server, "HOME", home), mock.patch.object(server, "GEMINI_MULTI_DIR", g_multi):
                res = server.sync_gemini_shared_assets()

            self.assertTrue(res["ok"])
            self.assertEqual(res["bookmarks_total"], 3)
            self.assertIn("user1", res["bookmarks_synced_slots"])
            self.assertIn("user5", res["bookmarks_synced_slots"])
            self.assertTrue((prefs / "com.google.GeminiMacOS.plist.bak-bookmarks").is_file())

            updated = plistlib.loads(plist_path.read_bytes())
            self.assertTrue(updated["user2_other_flag"])
            self.assertEqual(len(updated["user1_connected_folders_bookmarks"]), 3)
            self.assertEqual(len(updated["user2_connected_folders_bookmarks"]), 3)
            self.assertEqual(len(updated["user5_connected_folders_bookmarks"]), 3)

    def test_pick_best_candidates_skips_duplicate_slot(self):
        accounts = [
            {
                "id": "6-acct06", "email": "acct06@gmail.com", "family_group": "A",
                "solo_group": True, "logged_in": True, "health": "ok", "app_exists": True,
                "running": True, "flagged": False, "turns_5h": 1, "turns_7d": 5, "latest_mtime": 100,
                "duplicate_of": "",
            },
            {
                "id": "main", "email": "acct00@gmail.com", "family_group": "B",
                "solo_group": True, "logged_in": True, "health": "ok", "app_exists": True,
                "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 2, "latest_mtime": 50,
                "duplicate_of": "",
            },
            {
                "id": "7-acct00", "email": "acct00@gmail.com", "family_group": "C",
                "solo_group": True, "logged_in": True, "health": "ok", "app_exists": True,
                "running": False, "flagged": False, "turns_5h": 0, "turns_7d": 0, "latest_mtime": 10,
                "duplicate_of": "main",
            },
        ]
        ranked = server.pick_best_candidates(accounts, "6-acct06")
        self.assertEqual([a["id"] for a in ranked], ["main"])

    def test_handoff_isolates_projects_and_backups_previous_gemini_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "HANDOFF_GEMINI.md").write_text("# Old Project A Handoff\n", encoding="utf-8")
            with mock.patch.object(server, "inspect_gemini_native_state", return_value={"native_slots": ["user1"], "active_slot": "user1", "recent_tasks": []}), \
                 mock.patch.object(server.subprocess, "run"):
                res_a = server.generate_gemini_handoff(str(ws), note="项目 A 进度", project="agy-switch")
                res_b = server.generate_gemini_handoff(str(ws), note="项目 B 进度", project="OpenCreator")

            self.assertEqual(res_a["project_slug"], "agy-switch")
            self.assertEqual(res_b["project_slug"], "opencreator")
            proj_a = ws / ".handoff_projects" / "agy-switch_gemini.md"
            proj_b = ws / ".handoff_projects" / "opencreator_gemini.md"
            self.assertTrue(proj_a.is_file())
            self.assertTrue(proj_b.is_file())
            self.assertIn("项目 A 进度", proj_a.read_text(encoding="utf-8"))
            self.assertIn("项目 B 进度", proj_b.read_text(encoding="utf-8"))
            backups = list((ws / ".handoff_history").glob("HANDOFF_GEMINI_*.md"))
            self.assertGreaterEqual(len(backups), 2)
            self.assertTrue(any("Old Project A Handoff" in b.read_text(encoding="utf-8") for b in backups))

    def test_gemini_native_account_config_filtering_and_unlinked_map(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            app_sup = home / "Library" / "Application Support" / "com.google.GeminiMacOS"
            data_dir = app_sup / "Data"
            for u in ("user1", "user2", "user3", "user4", "user5"):
                (data_dir / u).mkdir(parents=True)
            # 模拟真实 account_config：active=user5，在册仅 user1/user2/user5（过滤残留 user3/user4）
            (app_sup / "account_config").write_bytes(
                b'"\x05user52\t\n\x05user1\x10\x022\t\n\x05user2\x10\x022\t\n\x05user5\x10\x02'
            )
            with mock.patch.object(server, "HOME", home):
                info = server.inspect_gemini_native_state()
            self.assertEqual(info["active_slot"], "user5")
            self.assertEqual(info["native_slots"], ["user1", "user2", "user5"])

            fake_agy = [
                {"id": "4-acct04", "label": "4-acct04", "email": "acct04@gmail.com", "note": "FREE 免费号", "duplicate_of": ""},
                {"id": "9-acct09", "label": "9-acct09", "email": "acct09@gmail.com", "note": "独享AI Pro", "duplicate_of": ""},
                {"id": "6-acct06", "label": "6-acct06", "email": "acct06@gmail.com", "note": "独享AI Pro", "duplicate_of": ""},
                {"id": "main", "label": "0-acct00", "email": "acct00@gmail.com", "note": "独享AI Pro", "duplicate_of": ""},
                {"id": "7-acct00", "label": "7-acct00", "email": "acct00@gmail.com", "note": "独享AI Pro", "duplicate_of": "main"},
            ]
            st = {"gemini_native_emails": {"user1": "acct04@gmail.com", "user5": "acct09@gmail.com"}}
            with mock.patch.object(server, "list_accounts", return_value=(fake_agy, [], "", [])):
                details, unlinked = server.build_gemini_native_account_map(st, ["user1", "user5"], "user5")

            self.assertEqual([d["slot"] for d in details], ["user1", "user5"])
            self.assertEqual(details[0]["tier"], "FREE")
            self.assertTrue(details[1]["active"])
            self.assertEqual(details[1]["tier"], "PRO")
            # acct00 去重后只出现一次，且不包含已接入的 acct04 / acct09
            self.assertEqual([u["email"] for u in unlinked], ["acct00@gmail.com", "acct06@gmail.com"])

    def test_gemini_native_bind_email_and_local_cooldown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / ".agy-switch"
            state_file = state_dir / "state.json"
            with mock.patch.object(server, "STATE_DIR", state_dir), mock.patch.object(server, "STATE_FILE", state_file):
                st = server.load_state()
                r_bind = server.bind_gemini_native_email("user6", "acct06@gmail.com", st)
                self.assertTrue(r_bind["ok"])
                self.assertEqual(server.load_state()["gemini_native_emails"]["user6"], "acct06@gmail.com")

                r_cd = server.set_gemini_native_cooldown("user6", 5.0, st)
                self.assertTrue(r_cd["cooling"])
                loaded = server.load_state()
                with mock.patch.object(server, "list_accounts", return_value=([], [], "", [])):
                    details, _ = server.build_gemini_native_account_map(loaded, ["user6"], "user6")
                self.assertTrue(details[0]["cooling"])
                self.assertGreater(details[0]["cooldown_remaining_min"], 250)

                r_clr = server.set_gemini_native_cooldown("user6", 0, loaded)
                self.assertFalse(r_clr["cooling"])
                r_unbind = server.bind_gemini_native_email("user6", "", server.load_state())
                self.assertEqual(r_unbind["email"], "")
                self.assertNotIn("user6", server.load_state()["gemini_native_emails"])

    def test_sync_gemini_shared_assets_links_curated_skills_without_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            curated = home / ".gemini" / "gemini_app_skills"
            skills = home / ".gemini" / "skills"
            (curated / "official-gemini-api-cli").mkdir(parents=True)
            (curated / "deep-research").mkdir(parents=True)
            (skills / "deep-research").mkdir(parents=True)
            (skills / "deep-research" / "KEEP.txt").write_text("keep", encoding="utf-8")

            with mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "GEMINI_MULTI_DIR", home / ".gemini_multi"):
                res = server.sync_gemini_shared_assets()

            self.assertTrue(res["ok"])
            self.assertEqual(res["skills_linked"], 1)
            self.assertTrue((skills / "official-gemini-api-cli").is_symlink())
            self.assertFalse((skills / "deep-research").is_symlink())
            self.assertTrue((skills / "deep-research" / "KEEP.txt").exists())

    def test_load_state_preserves_exit_ips_and_model_tiers(self):
        with tempfile.TemporaryDirectory() as td:
            st_dir = Path(td)
            st_file = st_dir / "state.json"
            with mock.patch.object(server, "STATE_DIR", st_dir), \
                 mock.patch.object(server, "STATE_FILE", st_file):
                st = server.load_state()
                st["account_exit_ips"]["6-acct06"] = {
                    "ip": "203.0.113.10",
                    "country": "United States",
                    "updated_ts": 1796800000,
                }
                st["model_tiers"]["6-acct06"] = "g4"
                server.save_state(st)

                reloaded = server.load_state()
                self.assertEqual(reloaded["account_exit_ips"]["6-acct06"]["ip"], "203.0.113.10")
                self.assertEqual(reloaded["model_tiers"]["6-acct06"], "g4")

    def test_run_doctor_persists_exit_ip_without_clobbering_concurrent_state(self):
        with tempfile.TemporaryDirectory() as td:
            st_dir = Path(td)
            st_file = st_dir / "state.json"
            lock_file = st_dir / "state.lock"
            with mock.patch.object(server, "STATE_DIR", st_dir), \
                 mock.patch.object(server, "STATE_FILE", st_file), \
                 mock.patch.object(server, "LOCK_FILE", lock_file):
                stale_state = server.load_state()
                server.save_state(stale_state)

                def fake_probe(save_cache=True):
                    # 模拟网络探测期间并发进程更新了 notes 与 cooldowns
                    with server.state_lock(shared=False):
                        cur = server.load_state()
                        cur["notes"]["6-acct06"] = "concurrent-note"
                        server.save_state(cur)
                    return {"clean_for_antigravity": True, "exit_ip": "198.51.100.42", "country": "United States", "latency_ms": 50}

                with mock.patch.object(server, "probe_network_quality", side_effect=fake_probe), \
                     mock.patch.object(server, "detect_running_instance", return_value=("6-acct06", 1234)), \
                     mock.patch.object(server, "audit_antigravity_risk_posture", return_value={
                         "official_signed": True, "active_proxy_procs": [], "dormant_proxy_dirs": [],
                         "cockpit_running": False, "cockpit_recently_active": False,
                         "cockpit_auto_refresh_on": [], "cockpit_risky_flags": [],
                         "switches_1h": 0, "switches_24h": 0, "switches_10m": 0,
                         "exit_ip_collisions": [], "vps_shared_ip_warnings": [],
                         "instance_risk_signals": [], "isolated_instances_ok": True,
                     }):
                    server.run_doctor(stale_state)

                final_state = server.load_state()
                self.assertEqual(final_state["notes"].get("6-acct06"), "concurrent-note")
                self.assertEqual(final_state["account_exit_ips"]["6-acct06"]["ip"], "198.51.100.42")

    def test_compute_active_minutes_and_weekly_load(self):
        # 两个连续对话段：0..600s (11m) + 间隔 3600s 后孤立 1 轮 (2m) = 13m
        ts = [1000.0, 1200.0, 1600.0, 5200.0]
        self.assertEqual(server._compute_active_minutes(ts), 13)
        self.assertEqual(server._compute_active_minutes([]), 0)
        self.assertEqual(server.classify_weekly_load(50), "light")
        self.assertEqual(server.classify_weekly_load(150), "medium")
        self.assertEqual(server.classify_weekly_load(260), "heavy")

    def test_pick_best_candidates_pure_local_fair_rotation_ignores_stale_cockpit(self):
        stale_ts = time.time() - 8 * 3600
        accounts = [
            {
                "id": "cur", "email": "cur@gmail.com", "family_group": "A", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": True,
                "flagged": False, "turns_5h": 20, "turns_7d": 100, "latest_mtime": 500, "has_gemini4": True,
            },
            {
                # 5h 已用过，即使旧 Cockpit 缓存显示 100% 也应排在满血轻载号之后
                "id": "used-5h", "email": "u1@gmail.com", "family_group": "B", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False,
                "flagged": False, "turns_5h": 12, "turns_7d": 20, "latest_mtime": 400, "has_gemini4": True,
                "cockpit_quota": {"g4_neon_pct": 100, "updated_ts": stale_ts},
            },
            {
                # 5h 满血但 7d 重载 (280 轮)
                "id": "heavy-7d", "email": "u2@gmail.com", "family_group": "C", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False,
                "flagged": False, "turns_5h": 0, "turns_7d": 280, "latest_mtime": 200, "has_gemini4": True,
            },
            {
                # 5h 满血 + 7d 轻载 (40 轮)，即使旧 Cockpit 缓存过期显示 5%，也应稳居第 1
                "id": "fresh-light", "email": "u3@gmail.com", "family_group": "D", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False,
                "flagged": False, "turns_5h": 0, "turns_7d": 40, "latest_mtime": 300, "has_gemini4": True,
                "cockpit_quota": {"g4_neon_pct": 5, "updated_ts": stale_ts},
            },
        ]
        ranked = server.pick_best_candidates(accounts, "cur")
        self.assertEqual([a["id"] for a in ranked], ["fresh-light", "heavy-7d", "used-5h"])

    def test_pick_best_candidates_skips_watch_locked_accounts(self):
        accounts = [
            {
                "id": "cur", "email": "cur@gmail.com", "family_group": "A", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": True,
                "flagged": False, "turns_5h": 5, "turns_7d": 50, "latest_mtime": 500, "has_gemini4": True,
            },
            {
                "id": "8-acct08", "email": "acct08@gmail.com", "family_group": "B", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False,
                "flagged": False, "watch_locked": True, "turns_5h": 0, "turns_7d": 10, "latest_mtime": 100, "has_gemini4": True,
            },
            {
                "id": "main", "email": "acct00@gmail.com", "family_group": "C", "solo_group": True,
                "logged_in": True, "health": "ready", "app_exists": True, "running": False,
                "flagged": False, "watch_locked": False, "turns_5h": 0, "turns_7d": 160, "latest_mtime": 200, "has_gemini4": True,
            },
        ]
        ranked = server.pick_best_candidates(accounts, "cur")
        self.assertEqual([a["id"] for a in ranked], ["main"])

    def test_egress_preflight_guard_allows_single_exit_node(self):
        proxies = {"🚀 代理出口": {"now": "🏡 美国-洛杉矶原生ISP"}}
        conns = [
            {"metadata": {"host": "accounts.google.com"}, "chains": ["🏡 美国-洛杉矶原生ISP", "🚀 代理出口"]},
            {"metadata": {"host": "aicode.googleapis.com"}, "chains": ["🚀 代理出口"]},
            {"metadata": {"host": "www.baidu.com"}, "chains": ["DIRECT"]},
        ]
        res = server.check_egress_preflight_guard(connections=conns, proxies=proxies)
        self.assertFalse(res["blocked"])
        self.assertEqual(res["nodes"], ["🏡 美国-洛杉矶原生ISP"])

    def test_egress_preflight_guard_blocks_direct_leak(self):
        conns = [
            {"metadata": {"host": "aicode.googleapis.com"}, "chains": ["DIRECT"]},
        ]
        res = server.check_egress_preflight_guard(connections=conns, proxies={})
        self.assertTrue(res["blocked"])
        self.assertEqual(res["code"], "EGRESS_LEAK_BLOCKED")
        self.assertIn("aicode.googleapis.com", res["leaks"])

    def test_egress_preflight_guard_blocks_split_egress(self):
        conns = [
            {"metadata": {"host": "accounts.google.com"}, "chains": ["🏡 美国-洛杉矶原生ISP"]},
            {"metadata": {"host": "policies.google.com"}, "chains": ["🇺🇸 美国-个人专线"]},
        ]
        res = server.check_egress_preflight_guard(connections=conns, proxies={})
        self.assertTrue(res["blocked"])
        self.assertEqual(res["code"], "EGRESS_SPLIT_BLOCKED")
        self.assertEqual(len(res["nodes"]), 2)

    def test_detect_account_model_tier_ai_pro_and_free_notes(self):
        pro_info = server._detect_account_model_tier("1-acct01", note="独享AI Pro")
        self.assertTrue(pro_info["has_gemini4"])
        self.assertEqual(pro_info["model_tier_source"], "note")
        free_info = server._detect_account_model_tier("4-acct04", note="FREE 免费号")
        self.assertFalse(free_info["has_gemini4"])
        self.assertEqual(free_info["model_tier_source"], "note")

    def test_create_and_bind_clean_ego_profile_allocates_next_number(self):
        import browser_guard
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Profile 2").mkdir()
            (root / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Profile 5": {"name": "old"}}}}), encoding="utf-8")
            state = {}
            res = browser_guard.create_and_bind_clean_ego_profile(state, "8-acct08", ego_root=root)
            self.assertTrue(res["ok"])
            self.assertEqual(res["ego_profile_id"], "Profile 6")
            self.assertEqual(state["account_ego_profiles"]["8-acct08"], "Profile 6")
            self.assertTrue((root / "Profile 6" / "Preferences").is_file())

    def test_check_rapid_switch_guard_blocks_within_10m_and_allows_after(self):
        now = 2_000_000.0
        snap_recent = {"switch_history": [{"ts": now - 120, "to_id": "1-acct01"}]}
        blocked = server.check_rapid_switch_guard(snap_recent, "8-acct08", min_interval_sec=600, now_ts=now)
        self.assertTrue(blocked["blocked"])
        self.assertEqual(blocked["code"], "SWITCH_VELOCITY_BLOCKED")
        self.assertIn("不足 10 分钟", blocked["reason"])

        snap_cooled = {"switch_history": [{"ts": now - 700, "to_id": "1-acct01"}]}
        ok = server.check_rapid_switch_guard(snap_cooled, "8-acct08", min_interval_sec=600, now_ts=now)
        self.assertFalse(ok["blocked"])

    def test_scan_account_metrics_weights_tokens_and_splits_model_pools(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as td:
            gdir = Path(td)
            log_path = gdir / "antigravity" / "brain" / "conv1" / ".system_generated" / "logs" / "transcript.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            lines = [
                json.dumps({"type": "USER_INPUT", "created_at": now_iso, "content": "hi"}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": now_iso, "model": "gemini-4-neon-medium", "input_tokens": 120000, "cache_read_tokens": 20000, "output_tokens": 5000}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": now_iso, "model": "claude-sonnet-4-5", "input_tokens": 30000, "cache_read_tokens": 0, "output_tokens": 2000}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": now_iso, "model": "gemini-3-flash", "input_tokens": 8000, "cache_read_tokens": 4000, "output_tokens": 500}),
            ]
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            m = server.scan_account_metrics(gdir)
            self.assertEqual(m["turns_5h"], 1)
            self.assertEqual(m["pool_turns_5h"]["gemini"], 1)
            self.assertEqual(m["pool_turns_5h"]["claude"], 1)
            self.assertEqual(m["pool_turns_5h"]["flash"], 1)
            self.assertGreater(m["weighted_turns_5h"], 2.0)

    def test_scan_quota_exhausted_signal_and_ema_self_calibration(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "daemon.log").write_text("2026-12-16 error: RESOURCE_EXHAUSTED quota exceeded for model\n", encoding="utf-8")
            sig = server.scan_quota_exhausted_signal("1-acct01", window_minutes=30, base_dirs=[d])
            self.assertTrue(sig["exhausted"])
            self.assertFalse(sig["tos_suspended"])
            self.assertIn("RESOURCE_EXHAUSTED", sig["snippet"])
            (d / "tos.log").write_text("2026-12-16 error: TOS_VIOLATION account_suspended\n", encoding="utf-8")
            sig2 = server.scan_quota_exhausted_signal("1-acct01", window_minutes=30, base_dirs=[d])
            self.assertTrue(sig2["tos_suspended"])

        state = {"quota_limit_5h": 200}
        res = server.apply_exhausted_calibration(state, "1-acct01", weighted_5h=120.0, turns_5h=80, turns_7d=150, reset_5h_min=180, now_ts=1_000_000.0)
        self.assertTrue(res["ok"])
        self.assertEqual(state["calibrations"]["1-acct01"]["pct_5h"], 0)
        # EMA: 200 * 0.6 + 120 * 0.4 = 168.0
        self.assertEqual(res["calibrated_limit_5h"], 168)
        self.assertEqual(state["calibrated_limits"]["1-acct01"], 168.0)
        self.assertGreater(state["cooldowns"]["1-acct01"], 1_000_000.0)

    def test_assigned_external_accounts_excluded_from_relay_candidates(self):
        import relay_strategy
        accs = [
            {"id": "cur", "label": "cur", "logged_in": True, "health": "ready", "app_exists": True, "running": True, "flagged": False, "family_group": "A", "solo_group": False, "turns_5h": 5, "turns_7d": 10, "remain_5h_pct": 80, "remain_7d_pct": 80, "latest_mtime": 0, "email": "cur@x.com"},
            {"id": "8-tomyi0701", "label": "8-tomyi0701", "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False, "family_group": "B", "solo_group": True, "turns_5h": 0, "turns_7d": 0, "remain_5h_pct": 100, "remain_7d_pct": 100, "latest_mtime": 0, "email": "0701@x.com", "assigned_to": "黑苹果专用", "excluded_from_relay": True},
            {"id": "9-busmusbrw", "label": "9-busmusbrw", "logged_in": True, "health": "ready", "app_exists": True, "running": False, "flagged": False, "family_group": "C", "solo_group": True, "turns_5h": 0, "turns_7d": 0, "remain_5h_pct": 100, "remain_7d_pct": 100, "latest_mtime": 0, "email": "09@x.com", "assigned_to": "", "excluded_from_relay": False},
        ]
        picked = server.pick_best_candidates(accs, "cur")
        self.assertEqual([a["id"] for a in picked], ["9-busmusbrw"])
        reason = relay_strategy.exclusion_reason(accs[1], "cur")
        self.assertIn("黑苹果专用", reason)

    def test_classify_antigravity_cmdline_exe_path_iron_rule(self):
        # 命令行参数含 Antigravity-xxx 的终端/脚本绝不可误判为 Antigravity 主进程
        self.assertIsNone(server._classify_antigravity_cmdline("1234 /bin/zsh -c ls /Desktop/Antigravity-1-foo.app", self_pid=9999))
        self.assertIsNone(server._classify_antigravity_cmdline("1235 /usr/bin/python3 server.py Antigravity-2-bar", self_pid=9999))
        # 排除自身 PID 与渲染子进程
        self.assertIsNone(server._classify_antigravity_cmdline("9999 /Applications/Antigravity.app/Contents/MacOS/Antigravity", self_pid=9999))
        self.assertIsNone(server._classify_antigravity_cmdline("1236 /Applications/Antigravity.app/Contents/MacOS/Antigravity --type=renderer", self_pid=9999))
        # 真实隔离启动器与主应用可精准识别
        self.assertEqual(
            server._classify_antigravity_cmdline("2001 /Users/tom/Desktop/Antigravity多开管理/Antigravity-6-tomyi0705.app/Contents/MacOS/launcher", self_pid=9999),
            ("6-tomyi0705", 2001, False),
        )
        self.assertEqual(
            server._classify_antigravity_cmdline("2002 /Applications/Antigravity.app/Contents/MacOS/Antigravity --remote-debugging-port=9229", self_pid=9999),
            ("main", 2002, True),
        )

    def test_auto_backup_state_preserves_healthy_backups_against_corrupt_files(self):
        with tempfile.TemporaryDirectory() as td:
            st_dir = Path(td)
            st_file = st_dir / "state.json"
            bdir = st_dir / "backups"
            bdir.mkdir(parents=True)
            st_file.write_text(json.dumps({"notes": {"main": "ok"}}), encoding="utf-8")
            old_ts = time.time() - 30 * 86400
            for idx, name in enumerate(["state_2025-01-01.json", "state_2025-01-02.json", "state_2025-01-03.json"]):
                p = bdir / name
                p.write_text(json.dumps({"notes": {"k": idx}}), encoding="utf-8")
                os.utime(p, (old_ts + idx * 10, old_ts + idx * 10))
            corrupt = bdir / "state_2025-01-04.json"
            corrupt.write_text("{corrupt", encoding="utf-8")
            os.utime(corrupt, (old_ts + 40, old_ts + 40))

            with mock.patch.object(server, "STATE_DIR", st_dir), mock.patch.object(server, "STATE_FILE", st_file):
                today = server.auto_backup_state(retention_days=15, min_healthy_keep=3)
                self.assertIsNotNone(today)
                self.assertTrue(today.is_file())
                # 损坏的旧备份被清理，而保留了至少 3 份健康备份（today + 最近 2 份历史健康备份）
                self.assertFalse(corrupt.exists())
                healthy_left = [p for p in bdir.glob("state_*.json") if server._is_valid_json_dict_file(p)]
                self.assertGreaterEqual(len(healthy_left), 3)

    def test_parse_transcript_cached_nanosecond_stamp_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "transcript.jsonl"
            now_iso = server.datetime.now(server.timezone.utc).isoformat()
            p.write_text(json.dumps({"type": "USER_INPUT", "created_at": now_iso}) + "\n", encoding="utf-8")
            server._TRANSCRIPT_PARSE_CACHE.clear()
            u1, _ = server._parse_transcript_cached(str(p), time.time())
            self.assertEqual(len(u1), 1)
            self.assertIn(str(p), server._TRANSCRIPT_PARSE_CACHE)
            # 追加一行后文件尺寸与 mtime 变化，缓存自动失效并重读
            with p.open("a", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "USER_INPUT", "created_at": now_iso}) + "\n")
            u2, _ = server._parse_transcript_cached(str(p), time.time())
            self.assertEqual(len(u2), 2)

    def test_stash_uncollected_login_writes_atomic_and_preserves_corrupt(self):
        with tempfile.TemporaryDirectory() as td:
            home_dir = Path(td) / "home"
            st_dir = Path(td) / "state"
            app_st = home_dir / "Library" / "Application Support" / "Antigravity" / "app_storage.json"
            app_st.parent.mkdir(parents=True)
            app_st.write_text(json.dumps({"agy.onboarding.lastLoginUsername": "uncollected@example.com"}), encoding="utf-8")
            st_dir.mkdir(parents=True)
            (st_dir / "uncollected_stash.json").write_text("{broken", encoding="utf-8")

            with mock.patch.object(server, "HOME", home_dir), \
                 mock.patch.object(server, "MULTI_DIR", Path(td) / "multi"), \
                 mock.patch.object(server, "STATE_DIR", st_dir), \
                 mock.patch.object(server, "_read_state_snapshot", return_value={"notes": {}}):
                out = server.stash_uncollected_login_if_needed("main", target_id="1-foo")
                self.assertIsNotNone(out)
                saved = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(saved[0]["email"], "uncollected@example.com")
                self.assertTrue(any(st_dir.glob("uncollected_stash.corrupt.*.json")))


if __name__ == "__main__":
    unittest.main()
