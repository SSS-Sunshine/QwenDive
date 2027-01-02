"""Class-level regression tests for QwenDive v0.8.4 / Gateway v5.8.4 upgrades (ZERO overfitting):
  1. English compound launch splitting ("open <app> and <verb> ..." / "open <app> to <verb> ...")
  2. Polite indirect request classification (CN/EN questions with concrete imperative targets -> action/self-control, pure capability questions -> qa)
  3. Incomplete-carry 1-hop snowball breaker + micro-noise L2 screen + English meta-monologue guard
  4. Locale-independent UWP PackageFamilyName / AppID app launch matching across all Windows display languages
  5. Desktop window_op shell-window protection (never silently no-op on Program Manager)
  6. Hung (Not Responding / 未响应) window detection & honest handoff self-verify bypass
  7. macOS CI workflow runner fallback resilience & version alignment (0.8.4 / 5.8.4)
"""
from __future__ import annotations

import asyncio
import pathlib
import unittest
from unittest.mock import AsyncMock, patch

from client.app_catalog import AppCatalog, AppEntry, _uwp_package_tokens
from client.launch_intent import parse_launch_goal, parse_open_request
from client.version import APP_VERSION
from client.win_os_interface import execute_window_op
from server import gateway
from server.android_skills import _SKYDIVE_ANDROID_SYSTEM_BASE, build_android_skill_hint
from server.duplex_lanes import classify_duplex_intent
from server.utterance import parse_request, parse_self_control_intent
from server.voice_pipeline import fast_addressee_screen

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class EnglishCompoundLaunchTests(unittest.TestCase):
    def test_english_and_verb_splits_app_from_followup(self) -> None:
        cases = [
            ("open notepad and type hello", ("notepad", "type hello")),
            ("Open ChatApp and send message to Alex Hi there!", ("ChatApp", "send message to Alex Hi there")),
            ("launch Studio and search recent projects", ("Studio", "search recent projects")),
            ("open Browser to check the docs", ("Browser", "check the docs")),
            ("open Editor and then save file", ("Editor", "save file")),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_launch_goal(text), expected)
                self.assertEqual(parse_open_request(text), "")

    def test_compound_app_name_with_non_verb_stays_intact(self) -> None:
        self.assertEqual(parse_launch_goal("open Mines and Magic"), ("Mines and Magic", ""))
        self.assertEqual(parse_open_request("open Mines and Magic"), "Mines and Magic")


class PoliteImperativeAndSelfControlTests(unittest.TestCase):
    def test_polite_imperatives_route_to_action_not_qa(self) -> None:
        for text in (
            "你可以打开我的聊天软件吗？",
            "你能最小化吗？",
            "你可以帮我关闭这个窗口吗？",
            "Can you open Notes?",
            "Could you close this tab?",
            "Would you minimize the window?",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_request(text).kind, "action")
                self.assertNotEqual(classify_duplex_intent(text, actuator_busy=False), "parallel_qa")

    def test_pure_capability_questions_stay_on_qa(self) -> None:
        for text in (
            "你会干什么？",
            "你能干什么？",
            "你有什么功能？",
            "你可以语音回复我吗？",
            "What can you do?",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_request(text).kind, "question")

    def test_polite_tts_self_control_unmute_matches(self) -> None:
        self.assertEqual(parse_self_control_intent("那我现在取消静音模式可以吗？"), "tts_on")
        self.assertEqual(parse_self_control_intent("我现在关闭语音播报行吗？"), "tts_off")


class NoiseSnowballAndMetaGuardTests(unittest.IsolatedAsyncioTestCase):
    def test_isolated_english_micro_noise_rejected_at_l2(self) -> None:
        for frag in ("The.", "My.", "Me.", "I.", "It.", "B.", "O.", "U."):
            with self.subTest(frag=frag):
                dec, _ = fast_addressee_screen(frag, rms_peak=0.04, voiceprint_zone="owner")
                self.assertEqual(dec, "ignore")
        # Pending approval & numeric/real commands must still pass!
        dec_appr, _ = fast_addressee_screen("Yes", pending_approval=True)
        self.assertEqual(dec_appr, "pass")
        dec_cmd, _ = fast_addressee_screen("Open Settings", rms_peak=0.04, voiceprint_zone="owner")
        self.assertEqual(dec_cmd, "pass")

    def test_plausible_carry_filter_blocks_noise_and_mixed_script_garble(self) -> None:
        self.assertFalse(gateway._is_plausible_carry_fragment("The."))
        self.assertFalse(gateway._is_plausible_carry_fragment("My."))
        self.assertFalse(gateway._is_plausible_carry_fragment("B."))
        self.assertFalse(gateway._is_plausible_carry_fragment("我。"))
        self.assertFalse(gateway._is_plausible_carry_fragment("My Oh我 actually gonna先嗯我我我是就是消费人啊べ"))
        self.assertTrue(gateway._is_plausible_carry_fragment("帮我打开"))
        self.assertTrue(gateway._is_plausible_carry_fragment("文本内容为"))

    async def test_incomplete_carry_capped_at_single_hop(self) -> None:
        sess = gateway.NativeSkydiveSession(AsyncMock(), asr=None, tts=None)
        dispatched: list[str] = []

        async def fake_dispatch(text: str, **kwargs):
            dispatched.append(text)
            # Simulate L3 ignoring the stitched utterance as still incomplete
            if sess._incomplete_carry_hops == 0 and gateway._is_plausible_carry_fragment(text):
                sess._incomplete_carry_text = text
                sess._incomplete_carry_ts = gateway.time.perf_counter()
            else:
                sess._incomplete_carry_text = ""
                sess._incomplete_carry_hops = 0

        sess.dispatch_utterance = fake_dispatch  # type: ignore[assignment]
        sess._incomplete_carry_text = "请帮我"
        sess._incomplete_carry_ts = gateway.time.perf_counter()
        sess._incomplete_carry_vp = "owner"
        sess._incomplete_carry_hops = 0

        await sess.ingest_local_transcript({"text": "调整一下", "voiceprint_zone": "owner", "coalesced": True})
        await sess.ingest_local_transcript({"text": "然后看看", "voiceprint_zone": "owner", "coalesced": True})
        self.assertEqual(dispatched[0], "请帮我调整一下")
        # Second fragment MUST NOT snowball onto the already-carried first stitch!
        self.assertEqual(dispatched[1], "然后看看")

    def test_english_meta_monologue_and_hung_handoff_detected(self) -> None:
        self.assertTrue(gateway._is_meta_monologue("The user's utterance is unclear and doesn't contain a specific request."))
        self.assertFalse(gateway._is_meta_monologue("I didn't catch that. Could you repeat?"))
        self.assertTrue(gateway._HUNG_WINDOW_TITLE_RE.search("AppStudio (Not Responding)"))
        self.assertTrue(gateway._HUNG_WINDOW_TITLE_RE.search("剪辑工具 (未响应)"))
        self.assertTrue(gateway._is_user_handoff_reply("当前无法继续操作，应用显示未响应，建议先等待恢复或手动重启。"))
        self.assertTrue(gateway._is_user_handoff_reply("The app is not responding, unable to proceed right now."))


class LocaleIndependentUwpAndWindowOpTests(unittest.TestCase):
    def test_uwp_package_token_matches_across_all_display_locales(self) -> None:
        self.assertIn("calculator", _uwp_package_tokens(r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"))
        self.assertIn("notepad", _uwp_package_tokens(r"shell:AppsFolder\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"))

        cat = AppCatalog()
        basque_calc = AppEntry("Kalkulagailua", r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App")
        arabic_note = AppEntry("المفكرة", r"shell:AppsFolder\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App")
        with patch("client.app_catalog._read_apps", return_value=(basque_calc, arabic_note)):
            cat._refresh()
        with patch("os.startfile", create=True) as start_mock:
            r1 = cat.launch("calc")
            self.assertEqual(r1.status, "launched")
            self.assertEqual(r1.name, "Kalkulagailua")
            r2 = cat.launch("notepad")
            self.assertEqual(r2.status, "launched")
            self.assertEqual(r2.name, "المفكرة")
            self.assertEqual(start_mock.call_count, 2)

    def test_window_op_blocks_maximize_on_desktop_shell(self) -> None:
        class FakeUser32:
            def GetForegroundWindow(self):
                return 42

            def GetClassNameW(self, hwnd, buf, n):
                buf.value = "Progman"
                return len(buf.value)

            def GetWindowTextW(self, hwnd, buf, n):
                buf.value = "Program Manager"
                return len(buf.value)

            def ShowWindow(self, hwnd, cmd):
                raise AssertionError("Must never ShowWindow on desktop shell")

        ok, msg = execute_window_op("maximize", hotkey_fn=lambda _: None, user32=FakeUser32())
        self.assertFalse(ok)
        self.assertIn("桌面", msg)


class AndroidHintsAndMacosWorkflowTests(unittest.TestCase):
    def test_android_prompt_preserves_localized_app_names_and_100_cap(self) -> None:
        self.assertIn("NEVER translate a localized installed app label", _SKYDIVE_ANDROID_SYSTEM_BASE)
        hint = build_android_skill_hint(
            {"screen_w": 1080, "screen_h": 2400, "installed_apps": [f"App{i}" for i in range(85)]},
            "open app",
        )
        self.assertIn("App84", hint)

    def test_macos_workflow_has_arm64_fallback_and_version_aligned(self) -> None:
        wf = (REPO_ROOT / ".github" / "workflows" / "build-macos-release.yml").read_text(encoding="utf-8")
        self.assertIn("macos-26", wf)
        self.assertIn("macos-15", wf)
        self.assertIn("fallback-macos-arm64", wf)
        self.assertIn("needs.build-macos-arm64.result != 'success'", wf)
        self.assertGreaterEqual(tuple(int(x) for x in APP_VERSION.split(".")[:3]), (0, 8, 4))
        self.assertGreaterEqual(tuple(int(x) for x in gateway.app.version.split(".")[:3]), (5, 8, 4))


if __name__ == "__main__":
    unittest.main()
