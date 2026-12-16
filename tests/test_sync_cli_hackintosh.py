import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import sync_cli_hackintosh as sync_cli


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestSyncCliHackintosh(unittest.TestCase):
    def _write_bundle(self, mdir: Path, status: str = "approved", snap_id: str = "snap-test-1", tamper: bool = False) -> str:
        inv = {"snapshot_id": snap_id, "items": []}
        man = {
            "snapshot_id": snap_id,
            "status": status,
            "brew_common": [
                {"formula": "ripgrep", "binary": "rg", "verified_version": "15.2.0"},
                {"formula": "jq", "binary": "jq", "verified_version": "1.7.1"},
            ],
            "npm_global": [
                {"package": "repomix", "version": "1.19.0"},
                {"package": "@openai/codex", "version": "0.1.0"},  # 必须被拦截
            ],
            "uv_tools": [
                {"package": "agent-reach", "version": "1.6.1"},
            ],
            "standalone_clis": [
                {"name": "agy", "verified_version": "1.5.31", "source": "official-installer"},
                {"name": "codex", "verified_version": "0.1.0", "source": "forbidden"},  # 必须被拦截
            ],
        }
        inv_b = json.dumps(inv).encode("utf-8")
        man_b = json.dumps(man).encode("utf-8")
        man_sha = _sha256_bytes(man_b)
        (mdir / "cli-inventory.json").write_bytes(inv_b)
        (mdir / "cli-manifest.approved.json").write_bytes(man_b)
        marker = {
            "snapshot_id": snap_id,
            "status": status,
            "files": {
                "cli-inventory.json": {"sha256": _sha256_bytes(inv_b)},
                "cli-manifest.approved.json": {"sha256": "deadbeef" if tamper else man_sha},
            },
        }
        (mdir / "latest-snapshot.json").write_text(json.dumps(marker), encoding="utf-8")
        return man_sha

    def test_validate_approved_bundle_rejects_draft_tamper_and_untrusted_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            # 1. 草案拒绝
            self._write_bundle(mdir, status="draft")
            r1 = sync_cli.validate_approved_bundle(mdir)
            self.assertFalse(r1["ok"])
            self.assertEqual(r1["status"], "rejected(draft_not_approved)")

            # 2. 篡改哈希拒绝
            self._write_bundle(mdir, status="approved", tamper=True)
            r2 = sync_cli.validate_approved_bundle(mdir)
            self.assertFalse(r2["ok"])
            self.assertEqual(r2["status"], "rejected(sha256_mismatch)")

            # 3. 来源摘要不符拒绝
            man_sha = self._write_bundle(mdir, status="approved", tamper=False)
            r_untrusted = sync_cli.validate_approved_bundle(mdir, expected_manifest_sha256="0" * 64)
            self.assertFalse(r_untrusted["ok"])
            self.assertEqual(r_untrusted["status"], "rejected(untrusted_manifest_sha256)")

            # 4. 合法来源绑定验签通过
            r3 = sync_cli.validate_approved_bundle(mdir, expected_manifest_sha256=man_sha)
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["status"], "verified")
            self.assertTrue(r3["trust_pinned"])

    def test_apply_requires_expected_manifest_sha_and_post_verifies_native_arch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            man_sha = self._write_bundle(mdir, status="approved")
            # 缺 --expected-manifest-sha256 时 main(--apply) 必须拒绝
            rc_missing = sync_cli.main(["--manifest-dir", str(mdir), "--apply", "--json"])
            self.assertEqual(rc_missing, 2)

            bundle = sync_cli.validate_approved_bundle(mdir, expected_manifest_sha256=man_sha)
            env = {
                "arch": "x86_64",
                "expected_brew_prefix": "/usr/local",
                "brew_bin": "/usr/local/bin/brew",
                "npm_bin": "/usr/local/bin/npm",
                "uv_bin": "/usr/local/bin/uv",
                "_skip_binary_fallback": True,
            }
            installed = {"brew": {"jq": "1.7.1"}, "npm": {"repomix": "1.18.0"}, "uv": {}}
            plan = sync_cli.build_sync_plan(bundle["manifest"], env, installed, include_upgrade=True)

            # brew 标注最新原生未锁版本
            brew_act = next(a for a in plan["actions"] if a["category"] == "brew")
            self.assertEqual(brew_act["version_policy"], "brew_latest_native_unpinned")

            # 安装返回 0 但 post-verify 发现架构不匹配 -> 必须判失败！
            def _fake_run(cmd, timeout):
                return (0, "ok", "")
            def _fake_verify_mismatch(act, e):
                if act["name"] == "ripgrep":
                    return {"verified": False, "arch_state": "arch_mismatch_arm64_on_intel"}
                return {"verified": True, "arch_state": "native_x86_64"}

            ex = sync_cli.execute_sync_plan(
                plan, env, dry_run=False, run_cmd_fn=_fake_run, verify_fn=_fake_verify_mismatch
            )
            self.assertEqual(ex["failed"], 1)
            self.assertEqual(ex["succeeded"], 2)


if __name__ == "__main__":
    unittest.main()
