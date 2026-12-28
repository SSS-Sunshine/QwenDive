"""Unit tests for v0.3.1 long-horizon reliability fixes (GitHub Issue #7):
  1. UIA-first standard dialog grounding (`TreeItem`/`SplitBtn`, priority retention, accelerator normalization)
  2. Forced post-high-risk re-observe barrier (`Ctrl+S` / `Ctrl+Shift+S` / `Alt+F4` / `Delete` / `window_op(close)`)
  3. Deterministic post-save file artifact verification (`system_op(check_file)` + gateway artifact gate)
  4. Save-As filename box environment-variable expansion (`%USERPROFILE%`, `%DESKTOP%`, `~/Desktop`)
  5. Configurable reasoning effort (`none | auto | low | medium | high`) + `<think>` JSON stripping
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from client import uia_inspector, win_os_interface
from server import desktop_policy, llm_backend, windows_skills


class TestUiaDialogMatchingAndPriority(unittest.TestCase):
    def test_accelerator_normalization_prefers_save_button_over_save_type_combo(self) -> None:
        dialog_uia = [
            {"id": "u000000000001", "t": "TreeItem", "n": "桌面", "x": 120, "y": 240, "bbox": [60, 225, 180, 255]},
            {"id": "u000000000002", "t": "Input", "n": "文件名(N):", "x": 460, "y": 780, "bbox": [260, 765, 680, 795]},
            {"id": "u000000000003", "t": "Combo", "n": "保存类型(T):", "x": 460, "y": 820, "bbox": [260, 805, 680, 835]},
            {"id": "u000000000004", "t": "Btn", "n": "保存(S)", "x": 760, "y": 870, "bbox": [720, 855, 800, 885]},
            {"id": "u000000000005", "t": "Btn", "n": "取消", "x": 850, "y": 870, "bbox": [810, 855, 890, 885]},
        ]
        # Matching "保存" or "保存(S)" or "保存(&S)" must pick Btn "保存(S)", NOT Combo "保存类型(T):"
        for query in ("保存", "保存(S)", "保存(&S)", "保存 (s)"):
            hits = uia_inspector.match_uia_by_text(dialog_uia, query)
            self.assertTrue(hits, f"Expected UIA match for {query!r}")
            self.assertEqual(hits[0]["id"], "u000000000004", f"Wrong control for {query!r}: {hits[0]}")

        desk_hits = uia_inspector.match_uia_by_text(dialog_uia, "桌面")
        self.assertEqual(desk_hits[0]["id"], "u000000000001")

        # desktop_policy unique-name snapping also handles 保存 -> 保存(S)
        snapped = desktop_policy.bind_actions(
            [{"act": "click", "label": "保存", "x": 740, "y": 860}],
            {"uia": dialog_uia},
            False,
        )
        self.assertEqual(snapped[0]["target_id"], "u000000000004")
        self.assertEqual((snapped[0]["x"], snapped[0]["y"]), (760, 870))

    def test_scan_priority_retains_save_button_and_desktop_treeitem_over_file_list(self) -> None:
        self.assertIn(50024, uia_inspector.CTYPE_SHORT)
        self.assertEqual(uia_inspector.CTYPE_SHORT[50024], "TreeItem")
        self.assertIn(50031, uia_inspector.CTYPE_SHORT)
        self.assertEqual(uia_inspector.CTYPE_SHORT[50031], "SplitBtn")

        item_t = uia_inspector._Target("u1", 1, "Item", "random_file_1.txt", (300, 300), (250, 290, 350, 310), "", None)
        save_t = uia_inspector._Target("u2", 1, "Btn", "保存(S)", (760, 870), (720, 855, 800, 885), "1", None)
        desk_t = uia_inspector._Target("u3", 1, "TreeItem", "桌面", (120, 240), (60, 225, 180, 255), "", None)
        input_t = uia_inspector._Target("u4", 1, "Input", "文件名(N):", (460, 780), (260, 765, 680, 795), "1001", None)

        ordered = sorted([item_t, desk_t, save_t, input_t], key=uia_inspector._scan_priority)
        self.assertEqual([t.uid for t in ordered], ["u4", "u2", "u3", "u1"])


class TestHighRiskReobserveBarrier(unittest.TestCase):
    def test_bind_actions_truncates_speculative_actions_after_ctrl_s_and_close(self) -> None:
        proposed = [
            {"act": "type", "text": "hello", "click_first": False},
            {"act": "hotkey", "keys": ["ctrl", "s"], "label": "保存"},
            {"act": "type", "text": "qd_complex_test.txt", "click_first": False},
            {"act": "hotkey", "keys": ["enter"]},
        ]
        bound = desktop_policy.bind_actions(proposed, {"uia": []}, False)
        self.assertEqual(len(bound), 2)
        self.assertEqual(bound[-1]["act"], "hotkey")
        self.assertEqual(bound[-1]["keys"], ["ctrl", "s"])

        # Ctrl+Shift+S and window_op(close) also act as barriers
        bound_sa = desktop_policy.bind_actions(
            [{"act": "hotkey", "keys": ["ctrl", "shift", "s"]}, {"act": "type", "text": "foo.txt", "click_first": False}],
            {"uia": []},
            False,
        )
        self.assertEqual(len(bound_sa), 1)

        bound_close = desktop_policy.bind_actions(
            [{"act": "window_op", "op": "close"}, {"act": "click", "x": 500, "y": 500}],
            {"uia": []},
            False,
        )
        self.assertEqual(len(bound_close), 1)

        # Normal non-high-risk batch (Ctrl+A then type) stays intact
        safe_batch = desktop_policy.bind_actions(
            [{"act": "hotkey", "keys": ["ctrl", "a"]}, {"act": "type", "text": "qd_complex_test.txt", "click_first": False}],
            {"uia": []},
            False,
        )
        self.assertEqual(len(safe_batch), 2)


class TestDialogPathExpansionAndArtifactCheck(unittest.TestCase):
    def test_expand_dialog_path_text_expands_env_vars_in_save_as_and_leaves_prose_alone(self) -> None:
        expanded = win_os_interface.expand_dialog_path_text(
            r"%USERPROFILE%\Desktop\qd_complex_test.txt",
            "notepad.exe | 另存为",
        )
        self.assertNotIn("%USERPROFILE%", expanded)
        self.assertTrue(expanded.lower().endswith("qd_complex_test.txt"))

        expanded_tilde = win_os_interface.expand_dialog_path_text(
            "~/Desktop/demo.md",
            "Save As",
        )
        self.assertFalse(expanded_tilde.startswith("~"))
        self.assertTrue(expanded_tilde.endswith("demo.md"))

        # Regular editor body text must never be mutated
        prose = "QwenDive 复杂任务测试成功"
        self.assertEqual(win_os_interface.expand_dialog_path_text(prose, "Notepad.exe | 无标题"), prose)

    def test_check_file_artifact_verifies_real_disk_file_and_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "qd_complex_test.txt"
            missing = win_os_interface.check_file_artifact(str(target))
            self.assertFalse(missing["exists"])

            t_before = time.time() - 2.0
            target.write_text("QwenDive 复杂任务测试成功", encoding="utf-8")
            found = win_os_interface.check_file_artifact(str(target), min_mtime=t_before)
            self.assertTrue(found["exists"])
            self.assertTrue(found["fresh"])
            self.assertGreater(found["size"], 0)

            ok, detail, note = win_os_interface.execute_system_op(
                "check_file", value=str(target), hotkey_fn=lambda _k: None
            )
            self.assertTrue(ok)
            self.assertIn("FOUND", detail)
            self.assertIn("qd_complex_test.txt", note)

    def test_windows_skill_hints_cover_file_dialog_and_text_editor(self) -> None:
        dialog_hint = windows_skills.build_windows_skill_hint(
            {"foreground_title": "notepad.exe | 另存为", "uia": []},
            "保存到桌面",
        )
        self.assertIn("[WIN_SKILL:FILE_DIALOG]", dialog_hint)
        self.assertIn("%USERPROFILE%", dialog_hint)

        editor_hint = windows_skills.build_windows_skill_hint(
            {"foreground_title": "Notepad.exe | old_notes.txt - 记事本", "uia": []},
            "把文件保存到桌面，文件名叫 qd_complex_test.txt",
        )
        self.assertIn("[WIN_SKILL:EDITOR]", editor_hint)
        self.assertIn('"ctrl","n"', editor_hint)


class TestReasoningEffortAndGatewayArtifactGate(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        llm_backend.reset_capabilities()
        self.env = patch.dict(
            os.environ,
            QWENDIVE_TEXT_ONLY_MODEL="0",
            QWENDIVE_SELF_VERIFY="1",
            NO_PROXY="*",
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(llm_backend.reset_capabilities)
        try:
            from server import gateway
            self.gateway = gateway
        except ModuleNotFoundError as exc:
            if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                self.skipTest("Install requirements-server.txt for gateway tests")
            raise

    def test_reasoning_effort_payload_and_auto_escalation(self) -> None:
        p_vllm = llm_backend.build_chat_payload(
            "http://127.0.0.1:8145/v1", "Qwen4", [{"role": "user", "content": "hi"}],
            reasoning_effort="low",
        )
        self.assertEqual(p_vllm["reasoning_effort"], "low")
        self.assertEqual(p_vllm["chat_template_kwargs"], {"enable_thinking": True})

        p_ds = llm_backend.build_chat_payload(
            "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3.8-flash",
            [{"role": "user", "content": "hi"}], reasoning_effort="high",
        )
        self.assertIs(p_ds["enable_thinking"], True)

        p_oai = llm_backend.build_chat_payload(
            "https://api.openai.com/v1", "gpt-4o", [{"role": "user", "content": "hi"}],
            reasoning_effort="medium",
        )
        self.assertEqual(p_oai["reasoning_effort"], "medium")
        self.assertTrue(llm_backend.downgrade_on_bad_request("https://api.openai.com/v1", p_oai, "unknown field reasoning_effort"))
        p_oai2 = llm_backend.build_chat_payload(
            "https://api.openai.com/v1", "gpt-4o", [{"role": "user", "content": "hi"}],
            reasoning_effort="medium",
        )
        self.assertNotIn("reasoning_effort", p_oai2)

        # Strip <think>...</think> wrapper cleanly
        parsed = self.gateway._extract_json_object('<think>step by step</think>{"addressed":true,"done":true,"sensitive":false,"speak":"ok","actions":[]}')
        self.assertIsNotNone(parsed)
        self.assertTrue(parsed["addressed"])

        # Auto-escalation policy
        with patch.object(self.gateway, "REASONING_EFFORT", "auto"), \
             patch.object(self.gateway, "COMPLEX_REASONING_EFFORT", "low"):
            self.assertEqual(self.gateway.resolve_step_reasoning_effort("打开计算器", step=1), "none")
            self.assertEqual(self.gateway.resolve_step_reasoning_effort("保存到桌面 test.txt", step=1, has_artifact_goal=True), "low")
            self.assertEqual(self.gateway.resolve_step_reasoning_effort("点一下", step=2, stuck_hint="SELF_VERIFY_FAILED"), "low")
            self.assertEqual(self.gateway.resolve_step_reasoning_effort("保存到桌面 test.txt", step=1, has_artifact_goal=True, is_qa=True), "none")

    def test_extract_expected_save_artifact(self) -> None:
        art = self.gateway.extract_expected_save_artifact(
            "打开记事本，输入一行字：QwenDive 复杂任务测试成功，然后按 Ctrl+S 把文件保存到桌面，文件名叫 qd_complex_test.txt"
        )
        self.assertEqual(art, {"filename": "qd_complex_test.txt", "location": "desktop", "spec": "desktop/qd_complex_test.txt"})

        art_abs = self.gateway.extract_expected_save_artifact(r"把内容另存为 C:\temp\report.md")
        self.assertEqual(art_abs["filename"], "report.md")
        self.assertEqual(art_abs["location"], "explicit")

        self.assertIsNone(self.gateway.extract_expected_save_artifact("打开 https://github.com/foo/readme.md"))
        self.assertIsNone(self.gateway.extract_expected_save_artifact("帮我点一下保存按钮"))

    async def test_gateway_blocks_false_done_until_file_artifact_exists_on_disk(self) -> None:
        ws = AsyncMock()
        s = self.gateway.NativeSkydiveSession(ws, None, None)
        s.win_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "notepad.exe | 另存为", "uia": []}
        s.request_fresh_frame = AsyncMock(return_value=("frame_b64", s.win_ctx))
        s.speak = AsyncMock()

        step1_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已保存",
             "actions": [{"act": "click", "x": 760, "y": 870, "label": "保存(S)"}]},
            10.0, "plan",
        )
        step2_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已重新点击保存",
             "actions": [{"act": "click", "x": 765, "y": 872, "label": "保存(S)"}]},
            10.0, "plan",
        )
        planner = AsyncMock(side_effect=[step1_plan, step2_plan])
        # Exec sequence: 1) step1 click -> 2) check_file MISSING -> 3) step2 click -> 4) check_file FOUND
        s.execute_batch_on_client = AsyncMock(side_effect=[
            {"ok": True, "win_ctx": s.win_ctx},
            {"ok": True, "win_ctx": s.win_ctx, "artifact_check": {"exists": False, "path": r"C:\Users\u\Desktop\qd_complex_test.txt", "size": 0, "fresh": False}},
            {"ok": True, "win_ctx": s.win_ctx},
            {"ok": True, "win_ctx": s.win_ctx, "artifact_check": {"exists": True, "path": r"C:\Users\u\Desktop\qd_complex_test.txt", "size": 36, "fresh": True}},
        ])
        with patch.object(self.gateway, "_plan_skydive_windows_batch", planner), \
             patch.object(self.gateway, "_verify_screen", AsyncMock(return_value=(True, "ok"))):
            s.turn_id = 1
            await s.run_turn(1, "把文件保存到桌面，文件名叫 qd_complex_test.txt", force_addressed=True)

        self.assertEqual(planner.await_count, 2)
        step2_hint = planner.await_args_list[1].kwargs["addressee_ctx"]["stuck_hint"]
        self.assertIn("ARTIFACT_VERIFY_FAILED", step2_hint)
        self.assertIn("qd_complex_test.txt", step2_hint)
        s.speak.assert_awaited_once_with(1, "已重新点击保存")

    async def test_ctrl_s_without_dialog_forces_reobserve_instead_of_claiming_done(self) -> None:
        ws = AsyncMock()
        s = self.gateway.NativeSkydiveSession(ws, None, None)
        editor_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "Notepad.exe | old_file.txt - 记事本", "uia": []}
        dialog_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "Notepad.exe | 另存为", "uia": []}
        s.win_ctx = editor_ctx
        s.request_fresh_frame = AsyncMock(side_effect=[("f1", editor_ctx), ("f2", editor_ctx), ("f3", dialog_ctx)])
        s.speak = AsyncMock()

        step1_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已保存",
             "actions": [{"act": "hotkey", "keys": ["ctrl", "s"], "label": "保存"}]},
            10.0, "plan",
        )
        step2_plan = (
            {"addressed": True, "done": False, "sensitive": False, "speak": "",
             "actions": [{"act": "hotkey", "keys": ["ctrl", "shift", "s"], "label": "另存为"}]},
            10.0, "plan",
        )
        step3_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已另存为到桌面",
             "actions": [{"act": "click", "x": 760, "y": 870, "label": "保存(S)"}]},
            10.0, "plan",
        )
        planner = AsyncMock(side_effect=[step1_plan, step2_plan, step3_plan])
        s.execute_batch_on_client = AsyncMock(side_effect=[
            {"ok": True, "win_ctx": editor_ctx},   # Ctrl+S stayed on old_file.txt (no Save-As dialog!)
            {"ok": True, "win_ctx": dialog_ctx},   # Ctrl+Shift+S opened 另存为 dialog
            {"ok": True, "win_ctx": editor_ctx},   # Clicked 保存(S)
            {"ok": True, "win_ctx": editor_ctx, "artifact_check": {"exists": True, "path": r"C:\Users\u\Desktop\qd_complex_test.txt", "size": 36, "fresh": True}},
        ])
        with patch.object(self.gateway, "_plan_skydive_windows_batch", planner):
            s.turn_id = 1
            await s.run_turn(1, "把文件保存到桌面，文件名叫 qd_complex_test.txt", force_addressed=True)

        self.assertEqual(planner.await_count, 3)
        step2_hint = planner.await_args_list[1].kwargs["addressee_ctx"]["stuck_hint"]
        self.assertIn("HIGH_RISK_REOBSERVE", step2_hint)
        s.speak.assert_awaited_once_with(1, "已另存为到桌面")

    async def test_recoverable_click_text_miss_retries_instead_of_aborting(self) -> None:
        ws = AsyncMock()
        s = self.gateway.NativeSkydiveSession(ws, None, None)
        dialog_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "notepad.exe | 另存为", "uia": []}
        s.win_ctx = dialog_ctx
        s.request_fresh_frame = AsyncMock(return_value=("frame_b64", dialog_ctx))
        s.speak = AsyncMock()

        step1_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已保存",
             "actions": [{"act": "click_text", "text": "保存(S)", "label": "保存(S)"}]},
            10.0, "plan",
        )
        step2_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已通过坐标点击保存",
             "actions": [{"act": "click", "x": 760, "y": 870, "label": "保存(S)"}]},
            10.0, "plan",
        )
        planner = AsyncMock(side_effect=[step1_plan, step2_plan])
        s.execute_batch_on_client = AsyncMock(side_effect=[
            {"ok": False, "recoverable": True, "miss_kind": "click_text_not_found",
             "error": "屏幕上未识别到文字「保存(S)」", "win_ctx": dialog_ctx},
            {"ok": True, "win_ctx": dialog_ctx},
            {"ok": True, "win_ctx": dialog_ctx, "artifact_check": {"exists": True, "path": r"C:\Users\u\Desktop\qd_complex_test.txt", "size": 36, "fresh": True}},
        ])
        with patch.object(self.gateway, "_plan_skydive_windows_batch", planner):
            s.turn_id = 1
            await s.run_turn(1, "把文件保存到桌面，文件名叫 qd_complex_test.txt", force_addressed=True)

        self.assertEqual(planner.await_count, 2)
        step2_hint = planner.await_args_list[1].kwargs["addressee_ctx"]["stuck_hint"]
        self.assertIn("CLICK_TEXT_MISS", step2_hint)
        s.speak.assert_awaited_once_with(1, "已通过坐标点击保存")

