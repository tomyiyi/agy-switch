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
    def _write_bundle(self, mdir: Path, status: str = "approved", snap_id: str = "snap-test-1", tamper: bool = False):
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
        (mdir / "cli-inventory.json").write_bytes(inv_b)
        (mdir / "cli-manifest.approved.json").write_bytes(man_b)
        marker = {
            "snapshot_id": snap_id,
            "status": status,
            "files": {
                "cli-inventory.json": {"sha256": _sha256_bytes(inv_b)},
                "cli-manifest.approved.json": {"sha256": "deadbeef" if tamper else _sha256_bytes(man_b)},
            },
        }
        (mdir / "latest-snapshot.json").write_text(json.dumps(marker), encoding="utf-8")

    def test_validate_approved_bundle_rejects_draft_and_tamper(self) -> None:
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

            # 3. 合法验签通过
            self._write_bundle(mdir, status="approved", tamper=False)
            r3 = sync_cli.validate_approved_bundle(mdir)
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["status"], "verified")

    def test_plan_filters_codex_and_computes_intel_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            self._write_bundle(mdir, status="approved")
            bundle = sync_cli.validate_approved_bundle(mdir)
            self.assertTrue(bundle["ok"])

            env = {
                "arch": "x86_64",
                "expected_brew_prefix": "/usr/local",
                "brew_bin": "/usr/local/bin/brew",
                "npm_bin": "/usr/local/bin/npm",
                "uv_bin": "/usr/local/bin/uv",
                "_skip_binary_fallback": True,
            }
            installed = {
                "brew": {"jq": "1.7.1"},
                "npm": {"repomix": "1.18.0"},
                "uv": {},
            }
            # 不含 upgrade：只装缺失的 ripgrep + agent-reach，跳过 jq & repomix，拦截 codex
            plan = sync_cli.build_sync_plan(bundle["manifest"], env, installed, include_upgrade=False)
            names = [a["name"] for a in plan["actions"]]
            self.assertEqual(names, ["ripgrep", "agent-reach"])
            self.assertIn("@openai/codex", plan["skipped_forbidden"])
            self.assertIn("codex", plan["skipped_forbidden"])

            # 开启 upgrade：repomix 进入 upgrade
            plan_up = sync_cli.build_sync_plan(bundle["manifest"], env, installed, include_upgrade=True)
            up_names = [(a["name"], a["action"]) for a in plan_up["actions"]]
            self.assertIn(("repomix", "upgrade"), up_names)

            # dry-run 零执行
            ex = sync_cli.execute_sync_plan(plan_up, dry_run=True)
            self.assertTrue(ex["dry_run"])
            self.assertEqual(ex["executed_count"], 0)


if __name__ == "__main__":
    unittest.main()
