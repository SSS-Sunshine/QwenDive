"""Regression tests for QwenDive v0.7.0 general class-level upgrades & Issue #16 fix."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import desktop_policy, gateway, utterance, windows_skills


class TestV070ClassLevelFixes(unittest.TestCase):
    # 1. General colloquial spoken attention openers before imperative search/action verbs
    def test_spoken_attention_openers_route_to_action_not_qa(self) -> None:
        samples = [
            ("来，帮我查一下上海天气怎么样", "search"),
            ("喂，帮我查下今天的日程安排", "search"),
            ("那个，帮我搜索一下高铁时刻表", "search"),
            ("对了，帮我打开浏览器查个资料", "action"),
            ("哎，帮我查查北京明天降温吗", "search"),
        ]
        for text, expected_kind in samples:
            with self.subTest(text=text):
                req = utterance.parse_request(text)
                self.assertEqual(req.kind, expected_kind, f"Expected {expected_kind!r} for {text!r}, got {req!r}")

    def test_pure_screen_questions_remain_qa(self) -> None:
        self.assertEqual(utterance.parse_request("这是什么软件？").kind, "question")
        self.assertEqual(utterance.parse_request("屏幕上这段代码报错什么意思").kind, "question")

    # 2. Malformed empty bg_subtask & stateful mouse_hold/mouse_up pairing sanitization
    def test_empty_bg_subtask_is_dropped(self) -> None:
        ctx = {"platform": "Windows", "screen_w": 1920, "screen_h": 1080, "uia": []}
        bound = desktop_policy.bind_actions(
            [{"act": "bg_subtask"}, {"act": "bg_subtask", "cmd": "   "}],
            ctx,
            scoped=False,
        )
        self.assertEqual(bound, [])

    def test_mouse_hold_followed_by_mouse_up_converts_to_mouse_down(self) -> None:
        ctx = {"platform": "Windows", "screen_w": 1920, "screen_h": 1080, "uia": []}
        actions = [
            {"act": "mouse_hold", "x": 400, "y": 400, "button": "left", "duration_ms": 500},
            {"act": "mouse_move_relative", "dx": 120, "dy": 0, "duration_ms": 300},
            {"act": "mouse_up", "button": "left"},
        ]
        bound = desktop_policy.bind_actions(actions, ctx, scoped=False)
        self.assertEqual([a["act"] for a in bound], ["mouse_down", "mouse_move_relative", "mouse_up"])
        self.assertNotIn("duration_ms", bound[0])
        self.assertEqual(bound[0]["button"], "left")

    def test_orphan_mouse_up_and_key_up_dropped(self) -> None:
        ctx = {"platform": "Windows", "screen_w": 1920, "screen_h": 1080, "uia": []}
        actions = [
            {"act": "mouse_move_relative", "dx": 50, "dy": 20},
            {"act": "mouse_up", "button": "left"},
            {"act": "key_up", "key": "shift"},
        ]
        bound = desktop_policy.bind_actions(actions, ctx, scoped=False)
        self.assertEqual([a["act"] for a in bound], ["mouse_move_relative"])

    # 3. General domain playbooks (canvas/paint & media player) activate cleanly
    def test_canvas_and_media_playbooks_match_generic_apps(self) -> None:
        paint_hint = windows_skills.build_windows_skill_hint(
            {"foreground_title": "无标题 - 画图 (mspaint.exe)"},
            "帮我画一个三角形",
        )
        self.assertIn("drag", paint_hint)
        self.assertIn("mouse_hold", paint_hint)

        media_hint = windows_skills.build_windows_skill_hint(
            {"foreground_title": "网易云音乐 (cloudmusic.exe)"},
            "帮我放一首周杰伦的晴天",
        )
        self.assertIn("原版", media_hint)
        self.assertIn("clear:true", media_hint)

    # 4. Gateway QA prompt never claims read-only annotate mode or inability to control apps
    def test_qa_prompt_has_no_false_readonly_identity(self) -> None:
        prompt = gateway.SKYDIVE_SYSTEM_PARALLEL_QA
        self.assertIn("NEVER falsely tell", prompt)
        self.assertIn("当前是标注模式", prompt)

    # 5. Gateway version & LockScreen ambient chatter guard presence
    def test_gateway_version_and_lockscreen_guard(self) -> None:
        src = (ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(src, r'"version":\s*"5\.(?:7\.\d+|[89]\.\d+)"')
        self.assertIn("lockapp|logonui", src)
        self.assertIn("effective_verify_goal", src)
        self.assertIn("INVALID_ACTION_DROPPED", src)
        self.assertIn("client_version", src)

    # 6. GitHub Issue #16: macOS direct script re-exec guard in macos/qt/launch.py
    def test_macos_issue16_direct_launch_reexec_guard(self) -> None:
        launch_path = ROOT / "macos" / "qt" / "launch.py"
        spec = importlib.util.spec_from_file_location("_test_macos_launch_mod", launch_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # On non-darwin or module invocation (__spec__ != None), guard is a no-op
        with mock.patch.object(sys, "platform", "linux"), mock.patch("os.execvpe") as m_exec:
            self.assertFalse(mod._reexec_as_module_if_direct_macos_script())
            m_exec.assert_not_called()

        # On darwin when run directly (__spec__ is None) without guard env, re-execs via -m macos.qt.launch
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(mod, "__spec__", None),
            mock.patch.dict("os.environ", {}, clear=False),
            mock.patch.object(sys, "argv", ["macos/qt/launch.py", "--local"]),
            mock.patch("os.execvpe") as m_exec,
        ):
            mod.os.environ.pop("QWENDIVE_MACOS_REEXEC", None)
            self.assertTrue(mod._reexec_as_module_if_direct_macos_script())
            m_exec.assert_called_once()
            exe, argv, env = m_exec.call_args.args
            self.assertEqual(exe, sys.executable)
            self.assertEqual(argv[1:3], ["-m", "macos.qt.launch"])
            self.assertIn("--local", argv)
            self.assertEqual(env.get("QWENDIVE_MACOS_REEXEC"), "1")

    # 7. Official QwenDive Logo assets exist and are valid across all 4 platforms
    def test_official_logo_assets_present(self) -> None:
        self.assertTrue((ROOT / "assets" / "qwendive_logo.png").is_file())
        self.assertTrue((ROOT / "assets" / "qwendive.ico").is_file())
        self.assertGreater((ROOT / "assets" / "qwendive_logo.png").stat().st_size, 10_000)
        self.assertGreater((ROOT / "assets" / "qwendive.ico").stat().st_size, 10_000)
        for dens in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
            self.assertTrue((ROOT / "android" / "app" / "src" / "main" / "res" / f"mipmap-{dens}" / "ic_launcher.png").is_file())
            self.assertTrue((ROOT / "android" / "app" / "src" / "main" / "res" / f"mipmap-{dens}" / "ic_launcher_round.png").is_file())
        self.assertTrue((ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-anydpi-v26" / "ic_launcher.xml").is_file())
        self.assertTrue((ROOT / "android" / "app" / "src" / "main" / "res" / "drawable-nodpi" / "ic_qwendive_logo.png").is_file())

    # 8. Android GatewayClient handles `exec_batch` (P0 protocol fix) and FloatingOrbService has close button
    def test_android_protocol_and_close_button_present(self) -> None:
        gc = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "GatewayClient.kt").read_text(encoding="utf-8")
        self.assertIn('"exec_batch"', gc)
        self.assertIn("pendingOutbound", gc)
        self.assertIn("client_version=", gc)
        a11y = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "QwenDiveAccessibilityService.kt").read_text(encoding="utf-8")
        self.assertIn("withTimeoutOrNull", a11y)
        self.assertIn("findBestAppRootNode", a11y)
        orb = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "FloatingOrbService.kt").read_text(encoding="utf-8")
        self.assertIn("stopSelf()", orb)
        self.assertIn("approvalRow", orb)
        self.assertNotIn("takeoverRow", orb)

    # 9. Direct-control simplicity: zero annotate-only / per-step confirmation / admin-relaunch UI bloat
    #    (targeted secondary confirmation bar is reserved strictly for financial/wallet/high-risk actions)
    def test_no_overdefensive_annotate_only_or_approval_ui(self) -> None:
        app_src = (ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertNotIn("_tray_ann_act", app_src)
        self.assertNotIn("_tray_admin_act", app_src)
        self.assertIn("approval_bar", app_src)
        self.assertNotIn("仅画圈指路", app_src)
        self.assertNotIn("切为每步确认", app_src)
        gw_src = (ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertIn('self.safety_mode: str = "auto"', gw_src)


if __name__ == "__main__":
    unittest.main()
