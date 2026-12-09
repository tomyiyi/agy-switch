#!/usr/bin/env python3
"""scripts/agy_gemini_bridge.py 纯离线单元测试（零 UI / 剪贴板 / 网络副作用，兼容 Python 3.9+）。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_gemini_bridge as bridge


class TestAgyGeminiBridge(unittest.TestCase):
    def test_is_generating_markers(self):
        self.assertTrue(bridge._is_generating('[12] AXButton (停止回答) [id=stop_button]'))
        self.assertTrue(bridge._is_generating('[14] AXButton (停止回答)'))
        self.assertTrue(bridge._is_generating('[20] AXHeading (正在深入思考)'))
        self.assertFalse(bridge._is_generating('[99] AXButton (Copy response) [id=copy-button]'))
        self.assertFalse(bridge._is_generating(""))

    def test_is_waiting_approval_and_readonly_whitelist(self):
        readonly_tree = "\n".join([
            '[10] AXStaticText = "Gemini 要运行 desktop-commander 工具 read_file"',
            '[11] AXStaticText = "path: /Users/tom/Desktop/workspace/agy-switch/AGENTS.md"',
            '[12] AXButton (拒绝) [id=tab_stop_拒绝]',
            '[13] AXButton (允许) [id=tab_stop_允许]',
        ])
        self.assertTrue(bridge._is_waiting_approval(readonly_tree))
        self.assertTrue(bridge._is_readonly_approval_safe(readonly_tree))

        agy_fast_tree = "\n".join([
            '[10] AXStaticText = "要运行 agy-fast 查询目录"',
            '[11] AXButton (拒绝)',
            '[12] AXButton (允许)',
        ])
        self.assertTrue(bridge._is_waiting_approval(agy_fast_tree))
        self.assertTrue(bridge._is_readonly_approval_safe(agy_fast_tree))

        write_tree = "\n".join([
            '[10] AXStaticText = "Gemini 要运行 desktop-commander 工具 write_file"',
            '[11] AXButton (拒绝) [id=tab_stop_拒绝]',
            '[12] AXButton (允许) [id=tab_stop_允许]',
        ])
        self.assertTrue(bridge._is_waiting_approval(write_tree))
        self.assertFalse(bridge._is_readonly_approval_safe(write_tree))

        shell_tree = "\n".join([
            '[10] AXStaticText = "要运行 start_process read_file && rm -rf /tmp/x"',
            '[11] AXButton (允许) [id=tab_stop_允许]',
        ])
        self.assertTrue(bridge._is_waiting_approval(shell_tree))
        self.assertFalse(bridge._is_readonly_approval_safe(shell_tree))

        normal_tree = '[88] AXButton (Copy response) [id=copy-button]'
        self.assertFalse(bridge._is_waiting_approval(normal_tree))
        self.assertFalse(bridge._is_readonly_approval_safe(normal_tree))

    def test_extract_last_reply_merges_contiguous_blocks_and_isolates_prev_turn(self):
        tree = "\n".join([
            '[1] AXButton (旧对话) [id=sidebar.conversation.c_old]',
            '[10] AXStaticText = "这是上一轮的历史回答，绝对不能被混入本轮结果中。"',
            '[11] AXButton (Good response) [id=thumb-up-unselected]',
            '[12] AXButton (Copy response) [id=copy-button]',
            '[20] AXStaticText = "Running MCP tool read_file"',
            '[21] AXStaticText = "第一段结论：load_state 遗漏了 account_exit_ips 字段。"',
            '[22] AXStaticText = "第二段方案：在白名单中补齐并补充跨进程回归测试。"',
            '[23] AXStaticText = "Gemini 是一款 AI 工具，可能会出错。"',
            '[24] AXButton (Good response) [id=thumb-up-unselected]',
            '[25] AXButton (Copy response) [id=copy-button]',
        ])
        reply = bridge._extract_last_reply(tree)
        self.assertIn("第一段结论：load_state 遗漏了 account_exit_ips 字段。", reply)
        self.assertIn("第二段方案：在白名单中补齐并补充跨进程回归测试。", reply)
        self.assertNotIn("这是上一轮的历史回答", reply)
        self.assertNotIn("Running MCP tool", reply)
        self.assertNotIn("Gemini 是一款 AI 工具", reply)

    def test_extract_last_reply_short_fallback(self):
        tree = "\n".join([
            '[5] AXStaticText = "OK"',
            '[6] AXButton (Copy response) [id=copy-button]',
        ])
        self.assertEqual(bridge._extract_last_reply(tree), "OK")

    def test_parse_notebooks_and_chats(self):
        tree = "\n".join([
            '[5] AXButton (01-云端运维与雷达) [id=notebooks/nb-001]',
            '[6] AXButton (06-AGY-Switch迭代优化) [id=notebooks/nb-006]',
            '[20] AXButton (远程服务器资源与指令管理 · 准备就绪) [id=sidebar.conversation.c_aaa]',
            '[21] AXButton (06-AGY-Switch迭代优化 · 进行中) [id=sidebar.conversation.c_bbb]',
        ])
        nbs = bridge._parse_notebooks(tree)
        self.assertEqual(len(nbs), 2)
        self.assertEqual(nbs[0], {"row": "5", "name": "01-云端运维与雷达", "id": "notebooks/nb-001"})
        self.assertEqual(nbs[1]["id"], "notebooks/nb-006")

        chats = bridge._parse_chats(tree)
        self.assertEqual(len(chats), 2)
        self.assertEqual(chats[0]["id"], "sidebar.conversation.c_aaa")
        self.assertEqual(chats[1]["row"], "21")

    def test_cua_call_retries_transient_timeout_with_backoff(self):
        ok_proc = mock.Mock(returncode=0, stdout='{"ok": true, "snapshot_id": "s1"}', stderr="")
        timeout_err = subprocess.TimeoutExpired(cmd=["cua-driver"], timeout=5)
        with mock.patch.object(bridge.subprocess, "run", side_effect=[timeout_err, timeout_err, ok_proc]) as m_run, \
             mock.patch.object(bridge.time, "sleep") as m_sleep:
            res = bridge._cua_call("get_window_state", {"pid": 1}, timeout=5.0, retries=2)
            self.assertEqual(res, {"ok": True, "snapshot_id": "s1"})
            self.assertEqual(m_run.call_count, 3)
            self.assertEqual([c.args[0] for c in m_sleep.call_args_list], [0.5, 1.2])

    def test_cua_call_raises_after_exhausting_retries(self):
        fail_proc = mock.Mock(returncode=1, stdout="", stderr="daemon connection reset by peer")
        with mock.patch.object(bridge.subprocess, "run", side_effect=[fail_proc, fail_proc, fail_proc]) as m_run, \
             mock.patch.object(bridge.time, "sleep") as m_sleep:
            with self.assertRaises(RuntimeError):
                bridge._cua_call("list_windows", {}, timeout=5.0, retries=2)
            self.assertEqual(m_run.call_count, 3)
            self.assertEqual([c.args[0] for c in m_sleep.call_args_list], [0.5, 1.2])

    def test_copy_last_reply_via_button_polls_and_restores_clipboard(self):
        tree = '[77] AXButton (Copy response) [id=copy-button]'
        # 顺序：读取原剪贴板 -> 清空 -> 第一次轮询为空 -> 第二次轮询拿到内容 -> 还原原剪贴板
        pb_calls = [
            mock.Mock(stdout=b"original-clip"),
            mock.Mock(stdout=b""),
            mock.Mock(stdout=b""),
            mock.Mock(stdout="完整 Markdown 回复内容".encode("utf-8")),
            mock.Mock(stdout=b""),
        ]
        with mock.patch.object(bridge.subprocess, "run", side_effect=pb_calls) as m_sub, \
             mock.patch.object(bridge, "_cua_call", return_value={"ok": True}), \
             mock.patch.object(bridge.time, "sleep"):
            got = bridge._copy_last_reply_via_button(123, 456, "snap9", tree)
            self.assertEqual(got, "完整 Markdown 回复内容")
            # 最后一次调用必须是 pbcopy 还原原剪贴板
            last_call = m_sub.call_args_list[-1]
            self.assertEqual(last_call.args[0], ["pbcopy"])
            self.assertEqual(last_call.kwargs.get("input"), b"original-clip")

    def test_wait_reply_lightweight_poll_then_full_fetch(self):
        tree_gen = 'AXWindow "测试窗口"\n[10] AXButton (停止回答) [id=stop_button]'
        tree_done_light = 'AXWindow "测试窗口"\n[99] AXButton (Copy response) [id=copy-button]'
        tree_done_full = (
            'AXWindow "测试窗口"\n'
            '[50] AXStaticText = "轻量轮询结束后拉取的完整正文内容。"\n'
            '[99] AXButton (Copy response) [id=copy-button]'
        )
        get_tree_calls = [
            ("s1", tree_gen, {}),
            ("s2", tree_done_light, {}),
            ("s3", tree_done_full, {}),
        ]
        with mock.patch.object(bridge, "_find_gemini_window", return_value={"pid": 11, "window_id": 22}), \
             mock.patch.object(bridge, "_get_tree", side_effect=get_tree_calls) as m_tree, \
             mock.patch.object(bridge, "_copy_last_reply_via_button", return_value=""), \
             mock.patch.object(bridge.time, "sleep"):
            res = bridge.gemini_wait_reply(timeout_sec=30)
            self.assertTrue(res["ok"])
            self.assertTrue(res["completed"])
            self.assertFalse(res["waiting_approval"])
            self.assertIn("轻量轮询结束后拉取的完整正文内容", res["reply"])
            # 前两次轮询必须是轻量参数，第三次完成后拉全量
            self.assertEqual(m_tree.call_args_list[0].kwargs["max_elements"], bridge.POLL_MAX_ELEMENTS)
            self.assertEqual(m_tree.call_args_list[0].kwargs["timeout_ms"], bridge.POLL_TIMEOUT_MS)
            self.assertEqual(m_tree.call_args_list[1].kwargs["max_elements"], bridge.POLL_MAX_ELEMENTS)
            self.assertEqual(m_tree.call_args_list[2].kwargs["max_elements"], bridge.FULL_MAX_ELEMENTS)
            self.assertEqual(m_tree.call_args_list[2].kwargs["timeout_ms"], bridge.FULL_TIMEOUT_MS)

    def test_collect_returns_waiting_approval_without_auto_approve(self):
        tree_approval = 'AXWindow "06-AGY-Switch"\n[10] AXStaticText = "要运行 read_file"\n[11] AXButton (允许) [id=tab_stop_允许]'
        fake_lanes = {"lanes": {"agy-switch-dev": {"conversation_id": "sidebar.conversation.c_1", "outbox_dir": "/tmp"}}}
        with mock.patch.object(bridge, "_load_lanes", return_value=fake_lanes), \
             mock.patch.object(bridge, "_ui_lock"), \
             mock.patch.object(bridge, "_find_gemini_window", return_value={"pid": 11, "window_id": 22}), \
             mock.patch.object(bridge, "gemini_switch_chat", return_value={"ok": True}), \
             mock.patch.object(bridge, "_get_tree", return_value=("s1", tree_approval, {})):
            res = bridge.gemini_collect("agy-switch-dev", wait=True, auto_approve_readonly=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["waiting_approval"])
            self.assertFalse(res["completed"])

    def test_save_and_load_lanes_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = root / "lanes.json"
            with mock.patch.object(bridge, "LANES_ROOT", root), \
                 mock.patch.object(bridge, "LANES_REGISTRY", reg):
                self.assertEqual(bridge._load_lanes(), {"lanes": {}})
                sample = {"lanes": {"dev": {"slug": "dev", "name": "测试通道"}}}
                bridge._save_lanes(sample)
                self.assertTrue(reg.exists())
                self.assertFalse(reg.with_suffix(".json.tmp").exists())
                self.assertEqual(bridge._load_lanes(), sample)
                # 损坏 JSON 安全兜底
                reg.write_text("{broken json", encoding="utf-8")
                self.assertEqual(bridge._load_lanes(), {"lanes": {}})

    def test_mcp_rpc_routing_and_ten_tools_compat(self):
        self.assertIsNone(bridge._handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        init_resp = bridge._handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agy-gemini-bridge")

        ping_resp = bridge._handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping_resp["result"], {})

        tools_resp = bridge._handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(len(tool_names), 10)
        for expected in (
            "gemini_status",
            "gemini_new_chat",
            "gemini_read_last_reply",
            "gemini_delegate",
            "gemini_collect",
            "gemini_lanes_status",
            "gemini_init_lane",
            "gemini_list_notebooks",
            "gemini_list_chats",
            "gemini_switch_chat",
        ):
            self.assertIn(expected, tool_names)

        with mock.patch.object(bridge, "gemini_status", return_value={"ok": True, "running": True, "waiting_approval": False}):
            call_resp = bridge._handle_rpc({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "gemini_status", "arguments": {}},
            })
            self.assertFalse(call_resp["result"]["isError"])
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["waiting_approval"])

        err_resp = bridge._handle_rpc({"jsonrpc": "2.0", "id": 5, "method": "unknown/method"})
        self.assertEqual(err_resp["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
