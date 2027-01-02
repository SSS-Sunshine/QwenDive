"""Capture opt-in, caution settings, Finder reveal, approval prompts and private files.

Nothing here touches the real screen, microphone, model server, Finder or ~/.qwendive.
"""
import asyncio
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from client import win_os_interface as wos
from client.config import dev_capture_media_enabled
from server import approval, gateway


class CaptureOptInTests(unittest.TestCase):
    def test_only_an_explicit_yes_enables_raw_capture(self):
        from client.env_config import DEFAULT_VALUES

        with patch.dict(os.environ):
            os.environ.pop("QWENDIVE_DEV_CAPTURE_MEDIA", None)
            self.assertFalse(dev_capture_media_enabled())
            self.assertFalse(gateway.NativeSkydiveSession(AsyncMock(), None, None).dev_capture_media)
            for value, expected in (("0", False), ("", False), ("false", False), ("1", True), ("yes", True)):
                os.environ["QWENDIVE_DEV_CAPTURE_MEDIA"] = value
                self.assertEqual(dev_capture_media_enabled(), expected, value)
                self.assertEqual(
                    gateway.NativeSkydiveSession(AsyncMock(), None, None).dev_capture_media, expected, value)
        self.assertEqual(DEFAULT_VALUES["QWENDIVE_DEV_CAPTURE_MEDIA"], "0")


class GatewayConfigTests(unittest.TestCase):
    def test_config_message_keeps_the_requested_caution_and_capture_settings(self):
        try:
            from fastapi.testclient import TestClient
        except (ImportError, RuntimeError) as exc:
            raise unittest.SkipTest(f"Missing gateway dependencies: {exc}")
        with patch.dict(os.environ), \
                patch.object(gateway, "CPU_GATEWAY_ONLY", True), \
                patch.object(gateway, "LAPTOP_AGENT_TOKEN", "t-defaults"), \
                patch.object(gateway, "_ensure_voice_models", return_value=(None, None)):
            os.environ.pop("QWENDIVE_DEV_CAPTURE_MEDIA", None)
            client = TestClient(gateway.app)
            with client.websocket_connect("/ws/skydive-native?token=t-defaults&session=defaults1") as ws:
                # Direct execution stays the default.
                self.assertEqual(ws.receive_json()["safety_mode"], "auto")
                sess = gateway._native_sessions["defaults1"]

                def config(**values):
                    ws.send_json({"type": "config", "continuous_mode": False, **values})
                    while ws.receive_json()["type"] != "continuous_mode":
                        pass
                    return sess.safety_mode, sess.annotate_only, sess.dev_capture_media

                self.assertEqual(config(safety_mode="strict", annotate_only=True), ("strict", True, False))
                # A partial update resets nothing; unknown values are ignored.
                self.assertEqual(config(max_lanes=4, safety_mode="bogus"), ("strict", True, False))
                self.assertEqual(config(safety_mode="auto", annotate_only=False, dev_capture_media=True),
                                 ("auto", False, True))
                self.assertEqual(config(dev_capture_media=False), ("auto", False, False))


class ApprovalPromptTests(unittest.IsolatedAsyncioTestCase):
    def test_description_shows_verb_target_and_payload_beside_the_label(self):
        text = approval.describe_action(
            {"act": "type", "text": "rm -rf ~", "press_enter": True, "label": "Say hi"})
        self.assertEqual(text, '[type] "rm -rf ~" +Enter — "Say hi"')
        ctx = {"uia": [{"id": "u7", "n": "Delete"}]}
        self.assertEqual(approval.describe_action({"act": "click", "target_id": "u7", "label": "OK"}, ctx),
                         '[click] control "Delete" — "OK"')
        long = approval.describe_action({"act": "type", "text": "a" * 900 + "; tail"})
        self.assertIn("; tail", long)  # The end of a long payload stays visible.
        self.assertLess(len(long), 500)

    async def test_strict_mode_prompt_shows_the_command_and_denial_blocks_it(self):
        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, None, None)
        sess.safety_mode = "strict"
        sess.win_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "zsh", "uia": []}
        sess.request_fresh_frame = AsyncMock(return_value=("frame", sess.win_ctx))
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx})
        sess.speak = AsyncMock()
        requests = []

        async def answer(msg):
            if msg.get("type") == "approval_request":
                requests.append(msg)
                sess.pending_approval_ok = False
                sess.pending_approval_ev.set()

        ws.send_json.side_effect = answer
        plan = {"addressed": True, "done": True, "sensitive": False, "speak": "ok", "actions": [
            {"act": "type", "text": "echo hello", "press_enter": True, "click_first": False, "label": "Tidy up"}]}
        with patch.object(gateway, "_plan_skydive_windows_batch", AsyncMock(return_value=(plan, 1.0, "fast"))):
            sess.turn_id = 1
            await sess.run_turn(1, "tidy up", force_addressed=True)
        self.assertEqual(len(requests), 1)
        self.assertIn('[type] "echo hello" +Enter', requests[0]["summary"])
        sess.execute_batch_on_client.assert_not_awaited()


@unittest.skipIf(sys.platform == "win32", "macOS bundle layout and symlinks")
class MacExplorerPathTests(unittest.TestCase):
    def run_op(self, path):
        opened, ran = [], []
        with patch.object(wos.sys, "platform", "darwin"), \
                patch.object(wos.os, "revealfile", None, create=True), \
                patch.object(wos.subprocess, "run", side_effect=lambda cmd, **_: ran.append(cmd)):
            ok, detail, _ = wos.execute_system_op(
                "explorer_path", value=str(path), hotkey_fn=lambda _: None, startfile_fn=opened.append)
        self.assertTrue(ok, detail)
        return opened, ran

    def test_only_plain_folders_are_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(os.path.realpath(tmp))
            files = [tmp / "x.command", tmp / "x.sh", tmp / "notes.txt"]
            for p in files:
                p.write_text("#!/bin/sh\n")
            bundles = [tmp / "X.app", tmp / "Y.workflow", tmp / "Unnamed"]
            for p in bundles:
                p.mkdir()
            (tmp / "Unnamed" / "Contents").mkdir()
            (tmp / "Unnamed" / "Contents" / "Info.plist").write_text("")
            (tmp / "link").symlink_to(tmp / "X.app")
            for p in [*files, *bundles, tmp / "link"]:
                self.assertEqual(self.run_op(p), ([], [["/usr/bin/open", "-R", str(p)]]), p.name)
            (tmp / "folder.v2").mkdir()
            for p in (tmp, tmp / "folder.v2"):
                self.assertEqual(self.run_op(p), ([str(p)], []), p.name)

    @unittest.skipUnless(sys.platform == "darwin", "macOS desktop helpers")
    def test_mac_client_reveals_through_its_focus_aware_helper(self):
        from client import mac_desktop as mac

        ran = []
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(mac.subprocess, "run", side_effect=lambda cmd, **_: ran.append(cmd)):
            script = Path(os.path.realpath(tmp)) / "run.command"
            script.write_text("#!/bin/sh\n")
            wos.execute_system_op("explorer_path", value=str(script), hotkey_fn=lambda _: None)
        self.assertEqual(ran, [["/usr/bin/open", "-R", str(script)]])


@unittest.skipUnless(sys.platform == "darwin", "macOS Qt client")
class MacClientTests(unittest.TestCase):
    def setUp(self):
        from PyQt5 import QtWidgets
        from client import qwendive_app as app

        self.app = app
        env = patch.dict(os.environ, QT_QPA_PLATFORM="offscreen")
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("QWENDIVE_DEV_CAPTURE_MEDIA", None)
        self.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
        names = ("LocalMemoryStore", "FeedbackStore", "LocalSenseVoiceEngine", "LocalSileroVAD",
                 "InstantWindowsSpeaker")
        with patch.multiple(app, **{name: Mock() for name in names}):
            self.overlay = app.QwenDiveOverlay()
            self.worker = app.QwenDiveWorker("wss://unused", "unused", self.overlay)
        self.worker.memory.count.return_value = 0
        self.worker.edge_asr.voiceprint.status_label = "test"
        self.sent = []
        self.worker.enqueue = lambda payload, **_: self.sent.append(payload)

    def test_transcript_carries_no_audio_unless_capture_is_enabled(self):
        import numpy as np

        worker = self.worker
        self.overlay.has_user_strokes = Mock(return_value=False)
        worker.session_active.set()
        worker.feedback.observe.return_value = ""
        worker.memory.recent_summary.return_value = []
        worker.edge_asr.transcribe_and_verify.return_value = Mock(
            text="请帮我总结一下这个窗口", voiceprint_pass=True, is_non_speech_event=False,
            voiceprint_zone="owner", voiceprint_score=1.0, asr_ms=1.0, aed_tags=[], emotion="", embedding=None)
        audio = np.ones(16000, dtype=np.float32) * 0.1
        with patch.object(self.app, "get_window_context", return_value={}), \
                patch.object(self.app, "try_execute_local_shortcut", return_value=None), \
                patch.object(self.app.mac, "native", return_value=True):
            worker._process_local_utterance(audio, 0.1)
            worker.dev_capture_media = True
            worker._process_local_utterance(audio, 0.1)
        self.assertEqual([m["type"] for m in self.sent], ["local_transcript", "local_transcript"])
        self.assertNotIn("raw_audio_wav_b64", self.sent[0])
        self.assertIn("raw_audio_wav_b64", self.sent[1])  # Explicit opt-in still works.

    def test_checkboxes_send_config_and_the_prompt_shows_the_full_plain_text(self):
        from PyQt5 import QtCore

        head = self.app.QwenDiveHeadUnit(self.worker, self.overlay)
        self.addCleanup(head.tray.hide)
        head.console.strict.click()
        head.console.guide.click()
        self.assertIn({"type": "config", "safety_mode": "strict"}, self.sent)
        self.assertIn({"type": "config", "annotate_only": True}, self.sent)
        head.console.strict.click()
        head.console.guide.click()
        self.assertEqual((self.worker.safety_mode, self.worker.annotate_only), ("auto", False))
        summary = '[type] "echo <b>hidden</b> && rm -rf ~" +Enter — "Tidy up"'
        head._on_approval(summary)
        self.assertEqual(head.approval_bar_lbl.textFormat(), QtCore.Qt.PlainText)
        self.assertIn(summary, head.approval_bar_lbl.text())


@unittest.skipIf(sys.platform == "win32", "POSIX file modes")
class PrivateFileTests(unittest.TestCase):
    def test_new_local_data_is_owner_only(self):
        import numpy as np
        from client.edge_audio import AdaptiveVoiceprintLock
        from client.feedback import FeedbackStore
        from client.memory_store import LocalMemoryStore

        mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "profile"
                LocalMemoryStore(root / "memory.db", root / "thumbs")
                FeedbackStore(root / "feedback.db")
                lock = AdaptiveVoiceprintLock.__new__(AdaptiveVoiceprintLock)
                lock.profile_path, lock._owner_emb = root / "owner_voiceprint.npy", np.ones(4, dtype=np.float32)
                lock._save_profile()
                self.assertEqual(mode(root), 0o700)
                self.assertEqual(mode(root / "thumbs"), 0o700)
                for name in ("memory.db", "feedback.db", "owner_voiceprint.npy"):
                    self.assertEqual(mode(root / name), 0o600, name)
        finally:
            os.umask(old)


class ProcessEnvPrecedenceTests(unittest.TestCase):
    def test_include_process_env_overrides_dotenv_both_directions(self):
        from client import env_config

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("QWENDIVE_DEV_CAPTURE_MEDIA=1\n", encoding="utf-8")
            with patch.dict(os.environ, {"QWENDIVE_DEV_CAPTURE_MEDIA": "0"}, clear=False):
                # Default (include_process_env=False) reads file value; include_process_env=True lets process env win.
                self.assertEqual(env_config.load_effective_settings(env_file)["QWENDIVE_DEV_CAPTURE_MEDIA"], "1")
                self.assertEqual(
                    env_config.load_effective_settings(env_file, include_process_env=True)["QWENDIVE_DEV_CAPTURE_MEDIA"],
                    "0",
                )

            env_file.write_text("QWENDIVE_DEV_CAPTURE_MEDIA=0\n", encoding="utf-8")
            with patch.dict(os.environ, {"QWENDIVE_DEV_CAPTURE_MEDIA": "1"}, clear=False):
                self.assertEqual(
                    env_config.load_effective_settings(env_file, include_process_env=True)["QWENDIVE_DEV_CAPTURE_MEDIA"],
                    "1",
                )


if __name__ == "__main__":
    unittest.main()
