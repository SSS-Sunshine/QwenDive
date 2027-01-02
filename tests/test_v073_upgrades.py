"""Regression tests for v0.7.3 / Gateway v5.7.3 foundational upgrades (6 layers + UI cleanup)."""
from __future__ import annotations

import base64
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from client.clause_coalescer import is_incomplete_clause
from client.launch_intent import parse_launch_goal
from client.version import APP_VERSION
from client.win_os_interface import execute_browser_op
from server import gateway
from server.voice_pipeline import PURE_FILLER_EXACT, fast_addressee_screen


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_img_b64(draw_patch: bool = False) -> str:
    im = Image.new("RGB", (960, 540), (240, 240, 240))
    if draw_patch:
        dr = ImageDraw.Draw(im)
        # Simulate typing dark dots/text inside a small 140x36 input box (~0.9% of screen area)
        dr.rectangle([620, 260, 760, 296], fill=(30, 30, 30))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class Layer1HeadUnitClickThroughAndScancodeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows Win32 input tests")
    def test_head_unit_click_through_sets_and_restores_ws_ex_transparent(self):
        from client import qwendive_app as app

        styles = {7777: 0x00080000}
        fake_u32 = Mock()
        fake_u32.IsWindow.return_value = 1
        fake_u32.GetWindowLongW.side_effect = lambda hwnd, idx: styles[hwnd.value]
        fake_u32.SetWindowLongW.side_effect = lambda hwnd, idx, val: styles.__setitem__(hwnd.value, val)

        with patch.object(app, "user32", fake_u32), patch.object(app, "_HEAD_UNIT_HWNDS", {7777}):
            with app._HeadUnitClickThrough():
                self.assertTrue(styles[7777] & app.WS_EX_TRANSPARENT)
                self.assertTrue(styles[7777] & app.WS_EX_NOACTIVATE)
            # Restored cleanly on exit
            self.assertEqual(styles[7777], 0x00080000)

    @unittest.skipUnless(sys.platform == "win32", "Windows hardware scancode test")
    def test_send_vk_populates_hardware_scancode_and_extended_flag(self):
        from client import qwendive_app as app

        sent = []
        fake_u32 = Mock()
        fake_u32.MapVirtualKeyW.return_value = 0x48  # Up arrow hardware scancode
        with (
            patch.object(app, "user32", fake_u32),
            patch.object(app, "_inject", side_effect=lambda n, ptr: sent.append(ptr._obj.union.ki)),
        ):
            app._send_vk(0x26, up=False)  # VK_UP (extended key)
            app._send_vk(0x26, up=True)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0].wScan, 0x48)
        self.assertEqual(sent[0].dwFlags, app.KEYEVENTF_EXTENDEDKEY)
        self.assertEqual(sent[1].wScan, 0x48)
        self.assertEqual(sent[1].dwFlags, app.KEYEVENTF_KEYUP | app.KEYEVENTF_EXTENDEDKEY)


class Layer4LocalPatchStagnationTests(unittest.TestCase):
    def test_small_input_box_typing_is_not_misclassified_as_stagnant(self):
        fp_empty = gateway._frame_fingerprint(_make_img_b64(draw_patch=False))
        fp_typed = gateway._frame_fingerprint(_make_img_b64(draw_patch=True))
        self.assertEqual(len(fp_empty), 48 * 27)
        # Identical frame -> stagnant
        self.assertTrue(gateway._frames_stagnant(fp_empty, fp_empty))
        # Small localized form edit -> NOT stagnant!
        self.assertFalse(gateway._frames_stagnant(fp_empty, fp_typed))


class Layer5VoiceGateAndDictationCoalesceTests(unittest.TestCase):
    def test_direct_short_commands_are_never_rejected_as_fillers(self):
        for cmd in ("关闭", "打开", "搜索", "点击"):
            self.assertNotIn(cmd, PURE_FILLER_EXACT)
        for spoken in ("关闭。", "最小化。", "最大化。", "刷新。", "给好友发消息。"):
            dec, reason = fast_addressee_screen(spoken, rms_peak=0.04, listen_mode="smart")
            self.assertEqual(dec, "pass", f"expected pass for {spoken!r}, got {dec} ({reason})")

    def test_sequential_dictation_pauses_coalesce_without_breaking_complete_cmds(self):
        for seg in ("先是大写的P", "然后再是A", "密码是大写的P", "然后再是下划线"):
            self.assertTrue(is_incomplete_clause(seg), seg)
        for done in ("保存", "最小化", "打开浏览器"):
            self.assertFalse(is_incomplete_clause(done), done)


class Layer6BrowserOpAndLaunchGrammarTests(unittest.TestCase):
    def test_browser_op_goto_normalizes_bare_domain_and_prefers_address_bar_when_fg(self):
        hks = []
        typed = []
        opened = []
        ok, desc = execute_browser_op(
            "goto",
            url="example.org",
            hotkey_fn=hks.append,
            type_fn=typed.append,
            open_url_fn=lambda u: opened.append(u) or True,
            prefer_address_bar=True,
        )
        self.assertTrue(ok, desc)
        self.assertEqual(opened, [], "Must navigate inside active foreground browser instead of spawning OS default")
        self.assertIn(["ctrl", "l"], hks)
        self.assertEqual(typed, ["https://example.org"])
        self.assertIn(["enter"], hks)

        # Bare IP auto-gets http://
        typed2 = []
        ok2, _ = execute_browser_op(
            "goto",
            url="192.168.1.10",
            hotkey_fn=lambda _: None,
            type_fn=typed2.append,
            prefer_address_bar=True,
        )
        self.assertTrue(ok2)
        self.assertEqual(typed2, ["http://192.168.1.10"])

    def test_launch_intent_strips_running_qualifier_and_rejects_credential_nouns(self):
        self.assertEqual(
            parse_launch_goal("打开已经启动的chrome浏览器，然后搜索新闻"),
            ("chrome浏览器", "搜索新闻"),
        )
        for non_app in ("打开我的邮箱", "打开明文的密码", "打开这个账号", "打开手机验证码"):
            self.assertEqual(parse_launch_goal(non_app), ("", ""), non_app)


class SettingsUiAndAndroidWiringTests(unittest.TestCase):
    def test_dev_toggles_removed_from_frontend_ui_and_capture_is_opt_in(self):
        ui_src = (REPO_ROOT / "client" / "settings_ui.py").read_text(encoding="utf-8")
        app_src = (REPO_ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertNotIn("chk_dev_mode", ui_src)
        self.assertNotIn("chk_dev_media", ui_src)
        self.assertIn('"QWENDIVE_DEV_MODE": "1"', ui_src)
        self.assertNotIn('"QWENDIVE_DEV_CAPTURE_MEDIA": "1"', ui_src)
        self.assertNotIn("_tray_dev_act", app_src)
        self.assertNotIn("_toggle_dev_media", app_src)

    def test_version_and_android_anr_protections_present(self):
        self.assertRegex(APP_VERSION, r"^0\.(?:7\.[3-9]\d*|[89]\.\d+)$")
        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version": "5\.(?:7\.[3-9]\d*|[89]\.\d+)"')
        vc_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "VoiceController.kt").read_text(encoding="utf-8")
        # VoiceController is ANR-proof via off-UI AudioRecord capture daemon (or legacy SpeechRecognizer circuit breaker)
        self.assertTrue("AudioRecord" in vc_src or "MAX_CONSECUTIVE_ERRORS" in vc_src)
        self.assertIn("hasMicPermission", vc_src)
        orb_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "FloatingOrbService.kt").read_text(encoding="utf-8")
        self.assertIn("FOREGROUND_SERVICE_TYPE_SPECIAL_USE", orb_src)
        self.assertIn("hasMicPermission()", orb_src)
        cat_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "AppCatalog.kt").read_text(encoding="utf-8")
        self.assertIn("MATCH_ALL", cat_src)
        self.assertIn("getInstalledApplications", cat_src)


if __name__ == "__main__":
    unittest.main()
