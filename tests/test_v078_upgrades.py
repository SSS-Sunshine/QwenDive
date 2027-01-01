"""Comprehensive regression tests for QwenDive v0.7.8 / Gateway v5.7.8 (6 class-level upgrades + Android lean/echo)."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from client.launch_intent import parse_open_request, resolve_web_search
from client.version import APP_VERSION
from client.win_os_interface import get_standard_user_dirs, resolve_artifact_path
from server import gateway
from server.desktop_policy import bind_actions
from server.utterance import parse_request, parse_self_control_intent, parse_self_control_intents
from server.voice_pipeline import adaptive_rms_floor, fast_addressee_screen


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, obj: dict) -> None:
        self.sent.append(obj)


class Class1AndClass2Tests(unittest.TestCase):
    def test_truncated_actions_rescue_and_spam_collapse(self):
        """Class 1: Truncated JSON mid-actions array recovers valid leading actions and collapses identical spam."""
        trunc = (
            '{"addressed": true, "speak": "正在画太阳", "actions": ['
            '{"act": "drag", "x": 400, "y": 400, "x2": 500, "y2": 400, "label": "线1"}, '
            '{"act": "drag", "x": 500, "y": 400, "x2": 500, "y2": 500, "label": "线2"}, '
            '{"act": "drag", "x": 500, "y":'
        )
        plan = gateway._rescue_truncated_actions_plan(trunc)
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan["actions"]), 2)
        self.assertFalse(plan["done"])
        self.assertEqual(plan["speak"], "正在画太阳")

        # Runaway identical ctrl+z spam truncated mid-stream collapses to <=2 copies
        spam = '{"addressed":true,"done":false,"actions":[' + ",".join(
            '{"act":"hotkey","keys":["ctrl","z"],"label":"撤销"}' for _ in range(10)
        ) + ',{"act":"hotkey","keys":["ctr'
        plan_spam = gateway._rescue_truncated_actions_plan(spam)
        self.assertIsNotNone(plan_spam)
        self.assertLessEqual(len(plan_spam["actions"]), 2)

    def test_bind_actions_filters_malformed_drag_missing_coord(self):
        """Class 1: Missing `y` on a single drag action is dropped cleanly instead of crashing client batch."""
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        raw = [
            {"act": "drag", "x": 200, "y": 700, "x2": 220, "y2": 700, "label": "ok1"},
            {"act": "drag", "x": 140, "label": "missing_y_and_x2"},
            {"act": "drag", "x": 200, "y": 540, "x2": 260, "y2": 600, "label": "ok2"},
        ]
        bound = bind_actions(raw, ctx, scoped=False)
        self.assertEqual(len(bound), 2)
        self.assertEqual([a["label"] for a in bound], ["ok1", "ok2"])

    def test_standard_user_dirs_and_administrator_path_remap(self):
        """Class 2: Real OS standard user dirs & symbolic aliases resolve cleanly; fake Administrator profile remaps."""
        dirs = get_standard_user_dirs()
        for k in ("home", "desktop", "downloads", "documents", "appdata"):
            self.assertIn(k, dirs)
            self.assertTrue(dirs[k])
        self.assertEqual(resolve_artifact_path("downloads"), dirs["downloads"])
        self.assertEqual(resolve_artifact_path("appdata"), dirs["appdata"])
        if os.path.exists(dirs["downloads"]) and not os.path.exists(r"C:\Users\Administrator\Downloads"):
            self.assertEqual(resolve_artifact_path(r"C:\Users\Administrator\Downloads"), dirs["downloads"])


class Class4UtteranceAndVoiceGateTests(unittest.TestCase):
    def test_self_control_homophone_and_compound_intents(self):
        """Class 4: ASR homophone '打开语言播报' and compound '同时开启...' trigger 0ms self-control."""
        self.assertEqual(parse_self_control_intent("打开语言播报。"), "tts_on")
        self.assertEqual(parse_self_control_intent("开启语言回复"), "tts_on")
        self.assertEqual(parse_self_control_intent("关闭语言播报"), "tts_off")
        self.assertEqual(
            parse_self_control_intents("想持续对话可说“开启连续对话”，想听语音可说“打开语音播报”。 同时开启"),
            ["tts_on", "continuous_on"],
        )
        self.assertEqual(
            parse_self_control_intents("同时开启语音播报和持续模式"),
            ["tts_on", "continuous_on"],
        )

    def test_launch_and_search_intent_guards_and_rhetorical_action(self):
        """Class 4: Negated engine complaint isn't a literal search query; non-app containers aren't open_app; rhetorical actions stay actions."""
        # Engine complaint must NOT open Google search for literal "不要用币"
        self.assertIsNone(resolve_web_search("在谷歌搜索不要用币。"))
        self.assertIsNone(resolve_web_search("用谷歌搜别用必应"))
        # Normal web search still works in 0ms
        hit = resolve_web_search("打开B站搜索何子桥")
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], "何子桥")

        # Non-app OS containers & audio terms must NOT route to local open_app
        for non_app in ("打开配置文件。", "打开agent workspace工作空间。", "打开声音。", "打开语言播报。"):
            self.assertEqual(parse_open_request(non_app), "", non_app)

        # Imperative + rhetorical frustration routes to action (NOT read-only qa_lane)
        self.assertEqual(parse_request("画个房子你听不懂吗？").kind, "action")
        self.assertEqual(parse_request("为什么画不出来？").kind, "question")

        # Fresh learning user saying soft "hello hello." at rms=0.014 goes to llm_judge (not dropped!)
        self.assertEqual(adaptive_rms_floor("learning", has_direct_intent=False), 0.010)
        dec, _ = fast_addressee_screen("hello hello.", rms_peak=0.014, voiceprint_zone="learning", listen_mode="smart")
        self.assertEqual(dec, "llm_judge")


class Class2To5GatewayRuntimeTests(unittest.TestCase):
    def _make_session(self) -> tuple[gateway.NativeSkydiveSession, DummyWS]:
        ws = DummyWS()
        sess = gateway.NativeSkydiveSession(ws, None, None)
        sess.turn_id = 1
        sess.win_ctx = {
            "screen_w": 1920,
            "screen_h": 1080,
            "foreground_title": "explorer.exe | lvgl.zip",
            "open_windows": ["explorer.exe | lvgl.zip"],
            "os_dirs": {"home": r"C:\Users\Demo", "downloads": r"D:\Downloads"},
            "uia": [],
        }
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", sess.win_ctx))
        sess.speak = AsyncMock()
        sess.send_json = AsyncMock(side_effect=ws.send_json)
        return sess, ws

    def test_path_not_found_recovers_with_real_os_dirs(self):
        """Class 2: explorer_path miss returns recoverable path_not_found and feeds real os_dirs to planner."""
        sess, _ws = self._make_session()
        seen_hints: list[str] = []

        async def fake_plan(**kwargs):
            actx = kwargs["addressee_ctx"]
            seen_hints.append(actx["stuck_hint"])
            if actx["step"] == 1:
                return (
                    {"addressed": True, "done": False, "speak": "", "actions": [{"act": "system_op", "op": "explorer_path", "value": r"C:\Users\Administrator\Downloads"}]},
                    10.0,
                    "fast",
                )
            return (
                {"addressed": True, "done": True, "speak": "已打开下载目录。", "actions": [{"act": "system_op", "op": "explorer_path", "value": "downloads"}]},
                10.0,
                "fast",
            )

        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(side_effect=[
            {"ok": False, "error": "路径不存在", "recoverable": True, "miss_kind": "path_not_found", "os_dirs": {"downloads": r"D:\Downloads"}},
            {"ok": True, "win_ctx": sess.win_ctx},
        ])
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "打开下载目录", force_addressed=True))

        self.assertEqual(len(seen_hints), 2)
        self.assertIn("PATH_NOT_FOUND", seen_hints[1])
        self.assertIn("D:\\\\Downloads", seen_hints[1])

    def test_wait_compression_and_post_wait_repeat_trigger_warning(self):
        """Class 3: Consecutive wait steps compress into 1 HIST line and repeating the same trigger after wait warns."""
        sess, _ws = self._make_session()
        seen_hints: list[str] = []

        async def fake_plan(**kwargs):
            actx = kwargs["addressee_ctx"]
            seen_hints.append(actx["stuck_hint"])
            step = actx["step"]
            if step == 1:
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "click", "x": 465, "y": 161, "label": "全部解压缩"}]}, 5.0, "plan")
            if step in (2, 3, 4):
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "wait", "ms": 500, "label": "等待解压"}]}, 5.0, "plan")
            if step == 5:
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "click", "x": 465, "y": 161, "label": "全部解压缩"}]}, 5.0, "plan")
            return ({"addressed": True, "done": True, "speak": "解压完成了。", "actions": []}, 5.0, "plan")

        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx})
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "解压文件", force_addressed=True))

        # Wait steps 2..4 compressed into ONE line, preserving Step 1 trigger in history!
        self.assertTrue(any("Wait Steps 2..4 (3x wait" in h for h in sess.history))
        self.assertTrue(any("全部解压缩" in h for h in sess.history))
        # Step 6 received REPEAT_TRIGGER_WARNING right after Step 5 tried re-triggering Step 1!
        self.assertIn("REPEAT_TRIGGER_WARNING", seen_hints[5])

    def test_interleaved_scroll_thrashing_breaks_before_step_limit(self):
        """Class 3: Interleaved scroll thrashing on the same window trips loop_breaker around 12 scrolls instead of 40."""
        sess, _ws = self._make_session()
        sess.win_ctx["foreground_title"] = "ApplicationFrameHost.exe | 设置"

        async def fake_plan(**kwargs):
            step = kwargs["addressee_ctx"]["step"]
            # Interleave 1 hotkey every 5 scrolls so naive consec_scrolls would reset!
            if step % 6 == 0:
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "hotkey", "keys": ["ctrl", "f"]}]}, 5.0, "plan")
            dy = -400 if step % 2 else 400
            return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "scroll", "dy": dy}]}, 5.0, "plan")

        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx})
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "找一下麦克风权限设置", force_addressed=True))

        # Must terminate well before 40-step limit (around 14 steps = 12 scrolls + 2 hotkeys)
        self.assertLessEqual(sess.plan_batch.await_count, 16)
        self.assertIn("滚动", sess.speak.call_args[0][1])

    def test_toggle_media_play_skips_destructive_double_toggle_on_same_window(self):
        """Class 5: Clicking Play once on the target video page does NOT trigger destructive self-verify double-toggle."""
        self.assertTrue(gateway._is_toggle_or_media_play_goal("点击播放。"))
        self.assertTrue(gateway._is_toggle_or_media_play_goal("点一下提示"))
        self.assertFalse(gateway._is_toggle_or_media_play_goal("播放然后关闭浏览器"))

        sess, _ws = self._make_session()
        sess.win_ctx["foreground_title"] = "msedge.exe | Video Page"
        sess.plan_batch = AsyncMock(return_value=(
            {"addressed": True, "done": True, "speak": "已点击播放。", "actions": [{"act": "click", "x": 500, "y": 500}]},
            10.0,
            "fast",
        ))
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx})
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", True), \
             patch.object(gateway, "_verify_screen", new=AsyncMock(return_value=(False, "suspicious"))) as mock_sv:
            asyncio.run(sess.run_turn(1, "点击播放。", force_addressed=True))
        mock_sv.assert_not_awaited()


class AndroidUltraLeanAndEchoGateTests(unittest.TestCase):
    def test_android_echo_gate_eight_thread_updater_lean_apk_and_versions(self):
        vc_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "VoiceController.kt").read_text(encoding="utf-8")
        self.assertIn("UtteranceProgressListener", vc_src)
        self.assertIn("isEchoSuppressed", vc_src)
        self.assertIn("TTS_ECHO_TAIL_COOLDOWN_MS", vc_src)

        upd_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "AppUpdater.kt").read_text(encoding="utf-8")
        self.assertIn("DOWNLOAD_THREADS = 8", upd_src)
        self.assertIn("commitPackageInstallerSession", upd_src)

        main_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "MainActivity.kt").read_text(encoding="utf-8")
        self.assertIn("class MainActivity : Activity()", main_src)
        self.assertNotIn("AppCompatActivity", main_src)

        gradle_src = (REPO_ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        self.assertIn("isMinifyEnabled = true", gradle_src)
        self.assertIn("isShrinkResources = true", gradle_src)
        self.assertIn("profileinstaller", gradle_src)
        self.assertRegex(gradle_src, r"0\.(?:7\.[8-9]|[89]\.\d+)-android")

        self.assertRegex(APP_VERSION, r"^0\.(?:7\.[8-9]|[89]\.\d+)$")
        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version": "5\.(?:7\.[8-9]\d*|[89]\.\d+)"')


if __name__ == "__main__":
    unittest.main()
