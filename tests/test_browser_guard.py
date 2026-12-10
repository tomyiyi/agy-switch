#!/usr/bin/env python3
"""
browser_guard.py 纯离线单元测试 (使用 tempfile.TemporaryDirectory，零接触真实用户数据)
"""

import base64
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional

import browser_guard as bg


def _make_gaia_b64(emails: List[str]) -> str:
    """构造模拟 Chromium Preferences.gaia_cookie.last_list_accounts_binary_data 的 Base64 载荷。"""
    chunks = []
    for idx, email in enumerate(emails):
        chunks.append(f"\x0a\x20account_{idx}\x1a{email}\x22https://lh3.googleusercontent.com/photo.jpg".encode("utf-8"))
    return base64.b64encode(b"".join(chunks)).decode("ascii")


def _write_browser_fixture(
    root: Path,
    profiles: Dict[str, Dict],
    last_used: str = "Profile 12",
) -> None:
    """在临时目录中构造 Local State 与各 Profile/Preferences。"""
    root.mkdir(parents=True, exist_ok=True)
    info_cache = {}
    for dir_name, cfg in profiles.items():
        info_cache[dir_name] = {
            "name": cfg.get("name", dir_name),
            "user_name": cfg.get("user_name", ""),
            "active_time": cfg.get("active_time", 1796800000.0),
        }
        pdir = root / dir_name
        pdir.mkdir(parents=True, exist_ok=True)
        pref: Dict = {}
        if "account_info" in cfg:
            pref["account_info"] = [{"email": e} for e in cfg["account_info"]]
        if "gaia_emails" in cfg:
            pref["gaia_cookie"] = {
                "last_list_accounts_binary_data": _make_gaia_b64(cfg["gaia_emails"]),
            }
        (pdir / "Preferences").write_text(json.dumps(pref, ensure_ascii=False), encoding="utf-8")

    local_state = {
        "profile": {
            "last_used": last_used,
            "info_cache": info_cache,
        }
    }
    (root / "Local State").write_text(json.dumps(local_state, ensure_ascii=False), encoding="utf-8")


def _write_fake_ego_app(app_dir: Path, executable_name: str = "ego lite") -> Path:
    macos_dir = app_dir / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    bin_path = macos_dir / executable_name
    bin_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    plist_path = app_dir / "Contents" / "Info.plist"
    with open(plist_path, "wb") as f:
        plistlib.dump({"CFBundleExecutable": executable_name}, f)
    return bin_path


class TestBrowserGuardAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ego_root = self.base / "Citro Labs" / "ego lite"
        self.chrome_root = self.base / "Google" / "Chrome"
        self.tabbit_root = self.base / "Tabbit Browser"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_detects_severe_ego_mixed_profile_via_gaia_cookie(self) -> None:
        ten_emails = [f"user{i}@gmail.com" for i in range(10)]
        _write_browser_fixture(
            self.ego_root,
            {
                "Profile 12": {"name": "榨男-主力", "gaia_emails": ten_emails},
                "Profile 3": {"name": "1-busmusbrw", "gaia_emails": ["busmusbrw@gmail.com"]},
            },
            last_used="Profile 12",
        )
        state = {"account_ego_profiles": {"1-busmusbrw": "Profile 3"}}
        res = bg.audit_browser_multi_account_risk(
            state,
            ["1-busmusbrw", "6-tomyi0705"],
            browser_roots={"ego": ("ego lite", self.ego_root)},
        )
        self.assertEqual(res["name"], "浏览器多号混登哨兵")
        self.assertEqual(res["status"], "error")
        self.assertEqual(len(res["mixed_profiles"]), 1)
        self.assertEqual(res["mixed_profiles"][0]["dir_name"], "Profile 12")
        self.assertEqual(res["mixed_profiles"][0]["email_count"], 10)
        self.assertTrue(res["mixed_profiles"][0]["is_last_used"])
        self.assertEqual(res["unbound_accounts"], ["6-tomyi0705"])

    def test_detects_chrome_account_info_mix_as_warn(self) -> None:
        _write_browser_fixture(
            self.ego_root,
            {"Profile 3": {"name": "1-busmusbrw", "gaia_emails": ["busmusbrw@gmail.com"]}},
            last_used="Profile 3",
        )
        _write_browser_fixture(
            self.chrome_root,
            {
                "Default": {
                    "name": "您的 Chrome",
                    "user_name": "a@gmail.com",
                    "account_info": ["a@gmail.com", "b@gmail.com"],
                }
            },
            last_used="Default",
        )
        state = {"account_ego_profiles": {"1-busmusbrw": "Profile 3"}}
        res = bg.audit_browser_multi_account_risk(
            state,
            [{"id": "1-busmusbrw"}],
            browser_roots={
                "ego": ("ego lite", self.ego_root),
                "chrome": ("Google Chrome", self.chrome_root),
            },
        )
        self.assertEqual(res["status"], "warn")
        self.assertEqual(len(res["mixed_profiles"]), 1)
        self.assertEqual(res["mixed_profiles"][0]["browser"], "chrome")
        self.assertEqual(res["unbound_accounts"], [])

    def test_all_clean_and_one_to_one_bound_is_ok(self) -> None:
        _write_browser_fixture(
            self.ego_root,
            {
                "Profile 3": {"name": "1-busmusbrw", "gaia_emails": ["busmusbrw@gmail.com"]},
                "Profile 4": {"name": "10-sutftdywy", "gaia_emails": ["sutftdywy@gmail.com"]},
            },
            last_used="Profile 3",
        )
        state = {
            "account_ego_profiles": {
                "1-busmusbrw": "Profile 3",
                "10-sutftdywy": "Profile 4",
            }
        }
        res = bg.audit_browser_multi_account_risk(
            state,
            ["1-busmusbrw", "10-sutftdywy"],
            browser_roots={"ego": ("ego lite", self.ego_root)},
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["mixed_profiles"], [])
        self.assertEqual(res["unbound_accounts"], [])
        self.assertEqual(res["duplicate_bindings"], {})

    def test_duplicate_binding_and_missing_profile_detection(self) -> None:
        _write_browser_fixture(
            self.ego_root,
            {"Profile 3": {"name": "1-busmusbrw", "gaia_emails": ["busmusbrw@gmail.com"]}},
            last_used="Profile 3",
        )
        state = {
            "account_ego_profiles": {
                "acc-a": "Profile 3",
                "acc-b": "Profile 3",
                "acc-c": "Profile 99",
            }
        }
        res = bg.audit_browser_multi_account_risk(
            state,
            ["acc-a", "acc-b", "acc-c"],
            browser_roots={"ego": ("ego lite", self.ego_root)},
        )
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["duplicate_bindings"], {"Profile 3": ["acc-a", "acc-b"]})
        self.assertEqual(len(res["bound_missing_profiles"]), 1)

    def test_malformed_json_gracefully_ignored(self) -> None:
        self.ego_root.mkdir(parents=True, exist_ok=True)
        (self.ego_root / "Local State").write_text("{broken json", encoding="utf-8")
        res = bg.audit_browser_multi_account_risk(
            {},
            [],
            browser_roots={"ego": ("ego lite", self.ego_root)},
        )
        self.assertEqual(res["status"], "ok")


class TestEgoBindingAndLaunch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ego_root = self.base / "ego lite"
        _write_browser_fixture(
            self.ego_root,
            {
                "Profile 3": {"name": "1-busmusbrw", "gaia_emails": ["busmusbrw@gmail.com"]},
                "Profile 12": {
                    "name": "榨男-主力",
                    "gaia_emails": ["a@gmail.com", "b@gmail.com", "c@gmail.com"],
                },
                "Profile 14": {"name": "tomyi-2", "gaia_emails": ["djgarbage77@gmail.com"]},
            },
            last_used="Profile 12",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_list_bind_reject_duplicate_and_mixed_and_unbind(self) -> None:
        state: Dict = {}
        profiles = bg.list_ego_profiles(state=state, ego_root=self.ego_root)
        self.assertEqual([p["dir_name"] for p in profiles], ["Profile 3", "Profile 12", "Profile 14"])

        # 拒绝混登 Profile
        with self.assertRaises(ValueError) as ctx:
            bg.bind_ego_profile(state, "6-tomyi0705", "Profile 12", ego_root=self.ego_root)
        self.assertIn("混登", str(ctx.exception))

        # 正常绑定干净单号 Profile
        res = bg.bind_ego_profile(state, "1-busmusbrw", "Profile 3", ego_root=self.ego_root)
        self.assertTrue(res["ok"])
        self.assertEqual(state["account_ego_profiles"]["1-busmusbrw"], "Profile 3")

        # 拒绝另一账号重复绑定同一 Profile
        with self.assertRaises(ValueError) as ctx2:
            bg.bind_ego_profile(state, "other-acc", "Profile 3", ego_root=self.ego_root)
        self.assertIn("已被账号", str(ctx2.exception))

        # list_ego_profiles 反映已绑定账号
        profiles_after = bg.list_ego_profiles(state=state, ego_root=self.ego_root)
        p3 = next(p for p in profiles_after if p["dir_name"] == "Profile 3")
        self.assertEqual(p3["bound_account_id"], "1-busmusbrw")

        # 解绑
        unbind_res = bg.bind_ego_profile(state, "1-busmusbrw", "", ego_root=self.ego_root)
        self.assertEqual(unbind_res["ego_profile_id"], "")
        self.assertNotIn("1-busmusbrw", state["account_ego_profiles"])

    def test_open_ego_profile_uses_verified_binary_and_profile_arg(self) -> None:
        app_bundle = self.base / "ego lite.app"
        bin_path = _write_fake_ego_app(app_bundle, executable_name="ego lite")
        state = {"account_ego_profiles": {"1-busmusbrw": "Profile 3"}}
        launched: List[List[str]] = []

        res = bg.open_ego_profile(
            state,
            "1-busmusbrw",
            ego_root=self.ego_root,
            app_path=app_bundle,
            launcher=lambda cmd: launched.append(cmd),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0], [str(bin_path), "--profile-directory=Profile 3"])

    def test_open_unbound_account_raises(self) -> None:
        with self.assertRaises(ValueError):
            bg.open_ego_profile({}, "unregistered", ego_root=self.ego_root)


class TestWatchLock(unittest.TestCase):
    def test_set_get_expire_and_clear_watch_lock(self) -> None:
        state: Dict = {}
        t0 = 1796900000.0

        res = bg.set_watch_lock(
            state,
            "6-tomyi0705",
            hours=48.0,
            reason="触发二次校验与新Mac登录",
            now_ts=t0,
        )
        self.assertTrue(res["active"])
        self.assertEqual(res["remaining_hours"], 48.0)
        self.assertIn("6-tomyi0705", state["account_watch_locks"])

        # 12 小时后剩余 36 小时
        active_12h = bg.get_active_watch_locks(state, now_ts=t0 + 12 * 3600)
        self.assertIn("6-tomyi0705", active_12h)
        self.assertEqual(active_12h["6-tomyi0705"]["remaining_hours"], 36.0)
        self.assertIsNotNone(bg.check_watch_lock(state, "6-tomyi0705", now_ts=t0 + 12 * 3600))

        # 49 小时后自动过期
        active_49h = bg.get_active_watch_locks(state, now_ts=t0 + 49 * 3600)
        self.assertEqual(active_49h, {})
        self.assertIsNone(bg.check_watch_lock(state, "6-tomyi0705", now_ts=t0 + 49 * 3600))

        # hours=0 手动解除
        clr = bg.set_watch_lock(state, "6-tomyi0705", hours=0, now_ts=t0 + 100)
        self.assertFalse(clr["active"])
        self.assertNotIn("6-tomyi0705", state["account_watch_locks"])


if __name__ == "__main__":
    unittest.main()
