#!/usr/bin/env python3
"""
clash_ledger.py 纯离线单元测试（全用 tempfile.TemporaryDirectory，零接触真实 socket 与脚本）
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Tuple

import clash_ledger as cl


def _conn_item(
    cid: str,
    start: str,
    up: int,
    dn: int,
    host: str,
    process: str,
    chains: list,
) -> Dict[str, Any]:
    return {
        "id": cid,
        "start": start,
        "upload": up,
        "download": dn,
        "chains": chains,
        "metadata": {"host": host, "process": process},
    }


class TestClashLedger(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db_path = self.base / "traffic.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_initial_seed_suppresses_historical_bytes_but_tracks_subsequent_delta(self) -> None:
        ledger = cl.TrafficLedger(db_path=self.db_path)
        t0 = 1796900000.0
        # 首轮：已有 200MB 历史流量的老连接，仅播种基线，delta=0
        c1 = _conn_item("c1", "2026-12-10T01:00:00Z", 100_000_000, 100_000_000, "api.openai.com", "Codex", ["US04", cl.AI_GROUP_NAME])
        r1 = ledger.ingest_snapshot([c1], now_ts=t0)
        self.assertEqual(r1["ingested_rows"], 0)

        # 第二轮：同一连接新增 10MB 下载，精准入账 10MB（而非 210MB）
        c1_next = _conn_item("c1", "2026-12-10T01:00:00Z", 100_000_000, 110_000_000, "api.openai.com", "Codex", ["US04", cl.AI_GROUP_NAME])
        r2 = ledger.ingest_snapshot([c1_next], now_ts=t0 + 5)
        self.assertEqual(r2["ingested_rows"], 1)

        summary = cl.query_traffic_summary(db_path=self.db_path, hours=24, sock_path="", now_ts=t0 + 10)
        self.assertEqual(summary["total_bytes"], 10_000_000)
        self.assertEqual(summary["biubiu_top10"][0]["host"], "api.openai.com")
        self.assertEqual(summary["biubiu_top10"][0]["route_type"], "ai_expected")

    def test_session_key_prevents_id_reuse_collision(self) -> None:
        ledger = cl.TrafficLedger(db_path=self.db_path)
        t0 = 1796900000.0
        ledger.ingest_snapshot(
            [_conn_item("dup-id", "2026-12-10T01:00:00Z", 0, 5_000_000, "github.com", "curl", [cl.VPS_NODE_NAME, cl.DL_GROUP_NAME])],
            now_ts=t0,
        )
        # 相同 id 但新 start 时间戳 -> 视为新连接，3MB 全量入账
        ledger.ingest_snapshot(
            [_conn_item("dup-id", "2026-12-10T01:05:00Z", 0, 3_000_000, "github.com", "curl", [cl.VPS_NODE_NAME, cl.DL_GROUP_NAME])],
            now_ts=t0 + 10,
        )
        summary = cl.query_traffic_summary(db_path=self.db_path, hours=24, sock_path="", now_ts=t0 + 20)
        self.assertEqual(summary["total_bytes"], 3_000_000)

    def test_counter_reset_does_not_produce_negative_delta(self) -> None:
        ledger = cl.TrafficLedger(db_path=self.db_path)
        t0 = 1796900000.0
        ledger.ingest_snapshot(
            [_conn_item("c-reset", "s1", 10_000, 50_000, "pypi.org", "python3", [cl.VPS_NODE_NAME, cl.DL_GROUP_NAME])],
            now_ts=t0,
        )
        # 计数器回退到 2_000 / 4_000 -> 按新值入账，绝不出现负数
        ledger.ingest_snapshot(
            [_conn_item("c-reset", "s1", 2_000, 4_000, "pypi.org", "python3", [cl.VPS_NODE_NAME, cl.DL_GROUP_NAME])],
            now_ts=t0 + 5,
        )
        summary = cl.query_traffic_summary(db_path=self.db_path, hours=24, sock_path="", now_ts=t0 + 10)
        self.assertEqual(summary["total_bytes"], 6_000)

    def test_leak_alert_triggers_once_above_50mb_for_non_ai_host(self) -> None:
        ledger = cl.TrafficLedger(db_path=self.db_path)
        t0 = 1796900000.0
        ledger.ingest_snapshot([], now_ts=t0)  # 完成首轮播种

        mb = 1024 * 1024
        r1 = ledger.ingest_snapshot(
            [_conn_item("leak1", "s1", 0, 60 * mb, "crunchdao.com", "python3", ["US04", cl.AI_GROUP_NAME])],
            now_ts=t0 + 5,
        )
        self.assertEqual(r1["alerts"], 1)

        # 同一连接继续涨到 80MB 不再重复刷屏告警
        r2 = ledger.ingest_snapshot(
            [_conn_item("leak1", "s1", 0, 80 * mb, "crunchdao.com", "python3", ["US04", cl.AI_GROUP_NAME])],
            now_ts=t0 + 10,
        )
        self.assertEqual(r2["alerts"], 0)

        summary = cl.query_traffic_summary(db_path=self.db_path, hours=24, sock_path="", now_ts=t0 + 15)
        self.assertEqual(len(summary["recent_alerts"]), 1)
        self.assertEqual(summary["recent_alerts"][0]["host"], "crunchdao.com")
        self.assertEqual(summary["biubiu_top10"][0]["route_type"], "leak_suspect")

    def test_prune_enforces_retention_windows_and_500_alert_cap(self) -> None:
        ledger = cl.TrafficLedger(db_path=self.db_path)
        now = 1796900000
        with sqlite3.connect(str(self.db_path)) as conn:
            # 插入过期 hour (20 天前) 与有效 hour (2 天前)
            conn.execute(
                "INSERT INTO traffic_rollups VALUES ('hour', ?, 'p', 'old.com', 'direct', 'DIRECT', 'direct', 1, 1, 1)",
                (now - 20 * 86400,),
            )
            conn.execute(
                "INSERT INTO traffic_rollups VALUES ('hour', ?, 'p', 'new.com', 'direct', 'DIRECT', 'direct', 1, 1, 1)",
                (now - 2 * 86400,),
            )
            # 插入过期 day (200 天前)
            conn.execute(
                "INSERT INTO traffic_rollups VALUES ('day', ?, 'p', 'ancient.com', 'direct', 'DIRECT', 'direct', 1, 1, 1)",
                (now - 200 * 86400,),
            )
            # 插入 520 条有效期内告警
            conn.executemany(
                "INSERT INTO traffic_alerts (ts, process, host, outbound, bytes_total, reason) VALUES (?, 'p', 'h.com', 'ai_biubiu', 60000000, 'r')",
                [(now - i,) for i in range(520)],
            )

        res = ledger.prune(now_ts=float(now))
        self.assertEqual(res["deleted_hours"], 1)
        self.assertEqual(res["deleted_days"], 1)
        self.assertEqual(res["deleted_alerts"], 20)

        with sqlite3.connect(str(self.db_path)) as conn:
            alert_cnt = conn.execute("SELECT COUNT(*) FROM traffic_alerts").fetchone()[0]
            self.assertEqual(alert_cnt, 500)

    def test_audit_clash_dual_channel_health_detects_global_mode_and_missing_quic_reject(self) -> None:
        def fake_global_fetcher(_sock: str, path: str) -> Tuple[int, Dict[str, Any]]:
            if path == "/configs":
                return 200, {"mode": "global"}
            if path == "/rules":
                return 200, {"rules": [{"payload": "MATCH", "proxy": cl.DL_GROUP_NAME}]}
            return 200, {
                "proxies": {
                    cl.AI_GROUP_NAME: {"now": "US 美国04 ATT"},
                    cl.DL_GROUP_NAME: {"now": cl.VPS_NODE_NAME},
                }
            }

        res_err = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=fake_global_fetcher)
        self.assertEqual(res_err["status"], "error")
        self.assertIn("global", res_err["detail"])
        self.assertIn("QUIC", res_err["detail"])

        def fake_ok_fetcher(_sock: str, path: str) -> Tuple[int, Dict[str, Any]]:
            if path == "/configs":
                return 200, {"mode": "rule"}
            if path == "/rules":
                return 200, {"rules": [{"payload": "AND,((NETWORK,UDP),(DST-PORT,443))", "proxy": "REJECT"}]}
            return 200, {
                "proxies": {
                    cl.AI_GROUP_NAME: {"now": "US 美国04 ATT"},
                    cl.US_AUTO_GROUP_NAME: {"now": "US 美国04 ATT"},
                    cl.HK_AUTO_GROUP_NAME: {"now": "US 美国05 Frontier"},
                    cl.DL_GROUP_NAME: {"now": cl.VPS_NODE_NAME},
                }
            }

        res_ok = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=fake_ok_fetcher)
        self.assertEqual(res_ok["status"], "ok")

    def test_audit_hk_auto_group_tiering(self) -> None:
        """美港自动组四级容灾核查：美区 ok / 香港 warn / CNIX warn / VPS error。"""
        def make_fetcher(hk_now: str):
            def fetcher(_sock: str, path: str) -> Tuple[int, Dict[str, Any]]:
                if path == "/configs":
                    return 200, {"mode": "rule"}
                if path == "/rules":
                    return 200, {"rules": [{"payload": "AND,((NETWORK,UDP),(DST-PORT,443))", "proxy": "REJECT"}]}
                return 200, {
                    "proxies": {
                        cl.AI_GROUP_NAME: {"now": "US 美国07 COX"},
                        cl.US_AUTO_GROUP_NAME: {"now": "US 美国07 COX"},
                        cl.HK_AUTO_GROUP_NAME: {"now": hk_now},
                        cl.DL_GROUP_NAME: {"now": cl.VPS_NODE_NAME},
                    }
                }
            return fetcher

        r_us = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher("US 美国05 Frontier"))
        self.assertEqual(r_us["status"], "ok")

        r_hk = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher("HK 香港01 CN2"))
        self.assertEqual(r_hk["status"], "warn")
        self.assertIn("香港容灾", r_hk["detail"])
        self.assertIn("漂移", r_hk["detail"])

        r_cnix = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher("CNIX-美国E01-Gemini"))
        self.assertEqual(r_cnix["status"], "warn")
        self.assertIn("CNIX", r_cnix["detail"])

        # VPS 节点名含「美国」字样，必须判为 error 而非误判为美区在线
        r_vps = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher(cl.VPS_NODE_NAME))
        self.assertEqual(r_vps["status"], "error")
        self.assertIn("机房 IP", r_vps["detail"])

    def test_audit_us_auto_group_tiering(self) -> None:
        """美区自动组（ChatGPT 链）核查：美区 ok / CNIX warn / VPS error（OpenAI 敌意机房 IP）。"""
        def make_fetcher(us_now: str):
            def fetcher(_sock: str, path: str) -> Tuple[int, Dict[str, Any]]:
                if path == "/configs":
                    return 200, {"mode": "rule"}
                if path == "/rules":
                    return 200, {"rules": [{"payload": "AND,((NETWORK,UDP),(DST-PORT,443))", "proxy": "REJECT"}]}
                return 200, {
                    "proxies": {
                        cl.AI_GROUP_NAME: {"now": cl.US_AUTO_GROUP_NAME},
                        cl.US_AUTO_GROUP_NAME: {"now": us_now},
                        cl.HK_AUTO_GROUP_NAME: {"now": "US 美国05 Frontier"},
                        cl.DL_GROUP_NAME: {"now": cl.VPS_NODE_NAME},
                    }
                }
            return fetcher

        r_us = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher("US 美国05 Frontier"))
        self.assertEqual(r_us["status"], "ok")

        r_cnix = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher("CNIX-美国E06-备稳"))
        self.assertEqual(r_cnix["status"], "warn")
        self.assertIn("预期降级", r_cnix["detail"])

        r_vps = cl.audit_clash_dual_channel_health(sock_path="mock", db_path=self.db_path, fetcher=make_fetcher(cl.VPS_NODE_NAME))
        self.assertEqual(r_vps["status"], "error")
        self.assertIn("禁配 VPS", r_vps["detail"])

    def test_add_domain_to_biubiu_offload_dedup_backup_and_auth_guard(self) -> None:
        fake_script = self.base / "sG3asWH5EQOT.js"
        backup_dir = self.base / "backups"
        fake_script.write_text(
            'function main(config) {\n'
            '  const downloadDomains = [\n'
            '    "github.com",\n'
            '    "pypi.org"\n'
            '  ];\n'
            '  return config;\n'
            '}\n',
            encoding="utf-8",
        )

        # 1. 正常追加 + 原子备份
        r1 = cl.add_domain_to_biubiu_offload(
            "crunchdao.com",
            script_path=fake_script,
            backup_dir=backup_dir,
            run_node_check=False,
        )
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["added"])
        self.assertTrue(Path(r1["backup_path"]).is_file())
        self.assertIn('"crunchdao.com"', fake_script.read_text(encoding="utf-8"))

        # 2. 重复添加自动去重
        r2 = cl.add_domain_to_biubiu_offload(
            "crunchdao.com",
            script_path=fake_script,
            backup_dir=backup_dir,
            run_node_check=False,
        )
        self.assertTrue(r2["ok"])
        self.assertFalse(r2["added"])
        self.assertTrue(r2["already_exists"])

        # 3. 拦截核心鉴权域名防误伤
        with self.assertRaises(ValueError):
            cl.add_domain_to_biubiu_offload(
                "accounts.google.com",
                script_path=fake_script,
                backup_dir=backup_dir,
                run_node_check=False,
            )


if __name__ == "__main__":
    unittest.main()
