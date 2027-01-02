"""English fallbacks, menus, speech and the ASR language override. No microphone, screen, model or network."""
import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

from client import i18n
from client.asr_backends import asr_language
from server import gateway


class GatewayReplyLanguageTests(unittest.IsolatedAsyncioTestCase):
    def session(self, lang=None):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        if lang:
            sess.ui_lang, sess.ui_lang_explicit = lang, True
        return sess

    def test_built_in_lines_follow_the_reply_language(self):
        say = lambda lang, text="": self.session(lang)._say("聆听中", "Listening", text)
        self.assertEqual(say("en"), "Listening")
        self.assertEqual(say("zh"), "聆听中")
        self.assertEqual(say("en", "打开计算器"), "Listening")  # A chosen UI language wins.
        self.assertEqual(say(None, "打开计算器"), "聆听中")  # Without one, follow the utterance.
        self.assertEqual(say(None, "open the calculator"), "Listening")

    async def test_stop_caption_is_english_for_an_english_client(self):
        sess = self.session("en")
        await sess.trigger_barge_in("user_esc")
        captions = [c.args[0].get("caption") for c in sess.ws.send_json.await_args_list]
        self.assertIn("Stopped", captions)
        self.assertNotIn("已停止", captions)


class AsrLanguageTests(unittest.TestCase):
    def test_default_is_unchanged_and_can_be_overridden(self):
        with patch.dict(os.environ):
            os.environ.pop("QWENDIVE_ASR_LANG", None)
            self.assertEqual(asr_language(), "zh")
            for value, expected in (("en", "en"), (" AUTO ", "auto"), ("klingon", "zh")):
                os.environ["QWENDIVE_ASR_LANG"] = value
                self.assertEqual(asr_language(), expected, value)


class TrayStringTests(unittest.TestCase):
    def test_voiceprint_status_follows_the_ui_language(self):
        from client.edge_audio import AdaptiveVoiceprintLock

        lock = AdaptiveVoiceprintLock.__new__(AdaptiveVoiceprintLock)
        lock.enabled, lock._owner_emb, lock._seed_embs = True, None, []
        for lang, expected in (("zh", "自动学习中(0/2)"), ("en", "Learning (0/2)")):
            with patch.object(i18n, "_CURRENT_LANG", lang):
                self.assertEqual(lock.status_label, expected)

    def test_menu_strings_have_no_chinese_in_english(self):
        with patch.object(i18n, "_CURRENT_LANG", "en"):
            keys = [k for k in i18n.STRINGS if k.startswith(("ctx.", "tray.model", "vp."))]
            self.assertTrue(keys)
            for key in keys:
                text = i18n.tr(key, n=2, model="m", status="s", ver="1")
                self.assertNotRegex(text, r"[\u4e00-\u9fff]", key)


@unittest.skipUnless(sys.platform == "darwin", "macOS speech")
class MacSpeakerTests(unittest.TestCase):
    def test_english_uses_say_over_stdin_and_chinese_stays_native(self):
        from PyQt5 import QtWidgets
        from client import mac_desktop as mac

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            self.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
        states = []
        with patch.object(mac, "native") as native, patch.object(mac.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = None
            speaker = mac.MacSpeaker(states.append)
            speaker.speak("-v Hello there")
            self.assertEqual(popen.call_args.args[0], ["/usr/bin/say", "-f", "-"])
            popen.return_value.stdin.write.assert_called_once_with(b"-v Hello there")
            speaker.stop()
            popen.return_value.terminate.assert_called_once()
            speaker.speak("已停止")
            native.assert_called_with("speak", text="已停止")
            self.assertEqual(popen.call_count, 1)
            speaker.timer.stop()
        self.assertEqual(states, [True, False, True])


if __name__ == "__main__":
    unittest.main()
