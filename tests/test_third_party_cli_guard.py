import os
import tempfile
import unittest
from pathlib import Path

import third_party_cli_guard as guard


class TestThirdPartyCliGuard(unittest.TestCase):
    def test_opt_in_sync_backup_migration_and_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_home = root / "real_home"
            multi_dir = root / "multi"
            inst1 = multi_dir / "1-alpha"
            inst2 = multi_dir / "2-beta"
            (real_home / "Library/Application Support").mkdir(parents=True)
            (inst1 / "data").mkdir(parents=True)
            (inst2 / "data").mkdir(parents=True)

            # 真实 HOME 无 gh 配置，但 inst1 有旧配置 -> 开启共享时应自动迁移到真实 HOME 再软链
            (inst1 / ".config/gh").mkdir(parents=True)
            (inst1 / ".config/gh/hosts.yml").write_text("github.com:\n  user: tom\n", encoding="utf-8")

            # 真实 HOME 和 inst2 同时有 vercel 配置 -> 开启共享时应备份 inst2 旧配置不丢失
            (real_home / "Library/Application Support/com.vercel.cli").mkdir(parents=True)
            (real_home / "Library/Application Support/com.vercel.cli/auth.json").write_text('{"token":"main"}', encoding="utf-8")
            (inst2 / "Library/Application Support/com.vercel.cli").mkdir(parents=True)
            (inst2 / "Library/Application Support/com.vercel.cli/auth.json").write_text('{"token":"old"}', encoding="utf-8")

            res = guard.sync_third_party_cli(real_home, multi_dir, enable=True, keys=["gh", "vercel"])
            self.assertTrue(res["ok"])
            self.assertTrue((real_home / ".config/gh/hosts.yml").is_file())
            self.assertTrue((inst1 / ".config/gh").is_symlink())
            self.assertTrue((inst2 / ".config/gh").is_symlink())
            self.assertTrue((inst2 / "Library/Application Support/com.vercel.cli").is_symlink())
            self.assertEqual(len(res["backed_up"]), 1)

            # 体检哨兵应全部绿灯通过
            chk = guard.audit_third_party_cli_whitelist(real_home, multi_dir)
            self.assertEqual(chk["status"], "ok")

            # 若有人违规建黑名单 .ssh 软链 -> 体检必须红灯拦截
            (real_home / ".ssh").mkdir(parents=True)
            os.symlink(str(real_home / ".ssh"), str(inst1 / ".ssh"))
            chk_bad = guard.audit_third_party_cli_whitelist(real_home, multi_dir)
            self.assertEqual(chk_bad["status"], "error")
            os.unlink(inst1 / ".ssh")

            # 关闭共享 + 保留副本：应解除软链且保留独立副本，不动 real_home
            off = guard.sync_third_party_cli(real_home, multi_dir, enable=False, keys=["gh"], copy_back_on_disable=True)
            self.assertTrue(off["ok"])
            self.assertFalse((inst1 / ".config/gh").is_symlink())
            self.assertTrue((inst1 / ".config/gh/hosts.yml").is_file())
            self.assertTrue((real_home / ".config/gh/hosts.yml").is_file())

    def test_redacted_diagnostic_markdown_hides_pii(self):
        doc = {
            "checked_at": "2026-12-17 00:15:00",
            "checks": [
                {"name": "示例项", "status": "ok", "detail": "路径 /Users/tom/secret 账号 tomyi0702@gmail.com 正常"}
            ],
        }
        md = guard.build_redacted_diagnostic_markdown("9.0.0", doc)
        self.assertIn("AGY Switch v9.0.0", md)
        self.assertNotIn("/Users/tom", md)
        self.assertNotIn("tomyi0702@gmail.com", md)
        self.assertIn("<redacted-email>", md)
        self.assertIn("/Users/<user>", md)


if __name__ == "__main__":
    unittest.main()
