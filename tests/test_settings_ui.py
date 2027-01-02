"""Unit and GUI tests for the Visual Settings Center (GitHub Issue #5):
  1. Lossless comment-preserving `.env` parsing, seeding from `.env.example`, and atomic writing
  2. Strict user-friendly validation catching URL/token/API-key/numeric mistakes before saving
  3. Preset detection & live connection probe handling (healthy gateway, 401 key error, remote loopback delegation)
  4. Real PyQt5 SettingsDialog render, preset toggle, invalid-save guard, and valid save round-trip
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from client import env_config


class _FakeHttpResponse:
    def __init__(self, body: dict, status: int = 200):
        self._raw = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class EnvConfigManagerTests(unittest.TestCase):
    def test_lossless_save_preserves_comments_unknown_keys_and_uncomments_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text(
                "# User header comment\n"
                "QWENDIVE_SERVER=wss://old.example.com:8151/ws/skydive-native\n"
                "QWENDIVE_TOKEN=old-token\n"
                "# QWENDIVE_API_KEY=sk-your-dashscope-api-key\n"
                "MY_CUSTOM_FLAG=keep-me-intact\n"
                "QWENDIVE_MODELS_DIR=./client/models\n",
                encoding="utf-8",
            )
            vals = env_config.load_effective_settings(env_file)
            self.assertEqual(vals["QWENDIVE_SERVER"], "wss://old.example.com:8151/ws/skydive-native")
            self.assertEqual(vals["QWENDIVE_TOKEN"], "old-token")

            vals.update({
                "QWENDIVE_SERVER": "ws://127.0.0.1:8151",  # Should auto-normalize to /ws/skydive-native
                "QWENDIVE_TOKEN": "new-secret-token",
                "QWENDIVE_VLLM_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "QWENDIVE_VLLM_MODEL": "qwen3.8-flash",
                "QWENDIVE_API_KEY": "sk-live-key-123456",
                "QWENDIVE_API_STYLE": "dashscope",
                "QWENDIVE_REASONING_EFFORT": "auto",
                "QWENDIVE_MODELS_DIR": r"C:\My Models\QwenDive",  # Contains space -> safely quoted
            })
            saved_path, changed = env_config.save_env_file(vals, env_path=env_file)
            self.assertEqual(saved_path, env_file)
            self.assertIn("QWENDIVE_SERVER", changed)
            self.assertIn("QWENDIVE_API_KEY", changed)

            raw_after = env_file.read_text(encoding="utf-8")
            self.assertIn("# User header comment", raw_after)
            self.assertIn("MY_CUSTOM_FLAG=keep-me-intact", raw_after)
            self.assertIn("QWENDIVE_SERVER=ws://127.0.0.1:8151/ws/skydive-native", raw_after)
            self.assertIn("QWENDIVE_API_KEY=sk-live-key-123456", raw_after)
            self.assertIn('QWENDIVE_MODELS_DIR="C:\\\\My Models\\\\QwenDive"', raw_after)

            reloaded = env_config.read_env_file(env_file)
            self.assertEqual(reloaded["QWENDIVE_SERVER"], "ws://127.0.0.1:8151/ws/skydive-native")
            self.assertEqual(reloaded["QWENDIVE_API_KEY"], "sk-live-key-123456")
            self.assertEqual(reloaded["QWENDIVE_REASONING_EFFORT"], "auto")
            self.assertEqual(reloaded["MY_CUSTOM_FLAG"], "keep-me-intact")

    def test_seeds_new_env_from_template_without_modifying_template(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpl = Path(td) / ".env.example"
            tpl_text = "# Template banner\nQWENDIVE_SERVER=wss://YOUR_SERVER_HOST:8151/ws/skydive-native\n# QWENDIVE_API_KEY=sk-placeholder\n"
            tpl.write_text(tpl_text, encoding="utf-8")
            target = Path(td) / ".env"

            vals = dict(env_config.DEFAULT_VALUES)
            vals.update({
                "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
                "QWENDIVE_TOKEN": "tok-123",
                "QWENDIVE_VLLM_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "QWENDIVE_VLLM_MODEL": "qwen3.8-flash",
                "QWENDIVE_API_KEY": "sk-real-999",
            })
            env_config.save_env_file(vals, env_path=target, template_path=tpl)
            self.assertEqual(tpl.read_text(encoding="utf-8"), tpl_text)
            self.assertTrue(target.is_file())
            self.assertIn("# Template banner", target.read_text(encoding="utf-8"))
            self.assertEqual(env_config.read_env_file(target)["QWENDIVE_API_KEY"], "sk-real-999")

    def test_validation_catches_typos_placeholders_and_bad_ranges(self) -> None:
        bad = dict(env_config.DEFAULT_VALUES)
        bad.update({
            "QWENDIVE_SERVER": "http://YOUR_SERVER_HOST:8151",
            "QWENDIVE_TOKEN": "has space",
            "QWENDIVE_VLLM_URL": "ftp://bad-host",
            "QWENDIVE_VLLM_MODEL": "",
            "QWENDIVE_API_STYLE": "dashscope",
            "QWENDIVE_API_KEY": "",
            "QWENDIVE_THINKING_MAX_TOKENS": "100",
            "QWENDIVE_MAX_LANES": "99",
        })
        errors, _warnings = env_config.validate_settings(bad)
        joined = "\n".join(errors)
        self.assertIn("ws://", joined)
        self.assertIn("不能包含空格", joined)
        self.assertIn("http://", joined)
        self.assertIn("模型名称", joined)
        self.assertIn("API Key", joined)
        self.assertIn("600 到 4096", joined)
        self.assertIn("1 到 8", joined)

        good = dict(env_config.DEFAULT_VALUES)
        good.update({
            "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
            "QWENDIVE_TOKEN": "strong-token-abc",
            "QWENDIVE_VLLM_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "QWENDIVE_VLLM_MODEL": "qwen3.8-flash",
            "QWENDIVE_API_KEY": "sk-valid-key-xyz",
            "QWENDIVE_API_STYLE": "dashscope",
        })
        ok_errors, ok_warnings = env_config.validate_settings(good)
        self.assertEqual(ok_errors, [])
        self.assertEqual(ok_warnings, [])

    def test_preset_detection_and_connection_probes(self) -> None:
        self.assertEqual(
            env_config.detect_preset({"QWENDIVE_VLLM_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1"}),
            "dashscope",
        )
        self.assertEqual(
            env_config.detect_preset({"QWENDIVE_VLLM_URL": "https://api.openai.com/v1"}),
            "openai",
        )
        self.assertEqual(
            env_config.detect_preset({
                "QWENDIVE_SERVER": "wss://203.0.113.10:8151/ws/skydive-native",
                "QWENDIVE_VLLM_URL": "http://127.0.0.1:8145/v1",
            }),
            "remote_gpu",
        )

        # Remote GPU server delegates loopback vLLM check cleanly to gateway `/api/health`
        healthy_resp = _FakeHttpResponse({"version": "5.3.0", "vlm_model": "Qwen4-35B-A3B-FP8", "vlm_ok": True, "reasoning_effort": "none"})
        with patch("urllib.request.urlopen", return_value=healthy_resp):
            gw, llm = env_config.probe_connections({
                "QWENDIVE_SERVER": "wss://203.0.113.10:8151/ws/skydive-native",
                "QWENDIVE_VLLM_URL": "http://127.0.0.1:8145/v1",
            })
            self.assertTrue(gw.ok)
            self.assertTrue(llm.ok)
            self.assertIn("5.3.0", gw.detail)

        # 401 Unauthorized on cloud endpoint gives clear API Key error
        err401 = urllib.error.HTTPError("https://dashscope.aliyuncs.com/compatible-mode/v1/models", 401, "Unauthorized", {}, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err401):
            st = env_config.probe_model_endpoint("https://dashscope.aliyuncs.com/compatible-mode/v1", "sk-bad")
            self.assertFalse(st.ok)
            self.assertIn("401", st.title)
            self.assertIn("API Key", st.detail)


@unittest.skipUnless(sys.platform == "win32", "Windows PyQt5 GUI render & interaction test")
class SettingsDialogGuiTests(unittest.TestCase):
    def test_dialog_renders_presets_blocks_invalid_and_saves_valid_env(self) -> None:
        from PyQt5 import QtGui, QtWidgets
        from client.settings_ui import SettingsDialog

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            callback_calls: list[tuple[dict, set]] = []
            dlg = SettingsDialog(
                env_path=env_file,
                on_saved=lambda v, c: callback_calls.append((dict(v), set(c))),
            )

            # Switch to DashScope preset without API key -> save MUST be blocked cleanly
            dlg.apply_preset("dashscope")
            dlg.ed_api_key.setText("")
            dlg._on_save_clicked()
            self.assertFalse(env_file.exists())
            self.assertIn("阻止写入", dlg.banner_title.text())

            # Fill valid API key and change reasoning effort to auto -> save MUST succeed
            dlg.ed_api_key.setText("sk-gui-verified-key")
            dlg._set_combo_by_data(dlg.cb_effort, "auto")
            dlg.sp_max_lanes.setValue(6)
            dlg._on_save_clicked()

            self.assertTrue(env_file.is_file())
            self.assertEqual(len(callback_calls), 1)
            reloaded = env_config.read_env_file(env_file)
            self.assertEqual(reloaded["QWENDIVE_API_KEY"], "sk-gui-verified-key")
            self.assertEqual(reloaded["QWENDIVE_REASONING_EFFORT"], "auto")
            self.assertEqual(reloaded["QWENDIVE_MAX_LANES"], "6")
            self.assertEqual(reloaded["QWENDIVE_VLLM_MODEL"], "qwen3.8-flash")

            # Offscreen render both tabs to verify 0 paint/layout runtime errors
            for tab_i in range(dlg.tabs.count()):
                dlg.tabs.setCurrentIndex(tab_i)
                pix = QtGui.QPixmap(dlg.size())
                dlg.render(pix)
                self.assertFalse(pix.isNull())

            # Mouse wheel over ComboBox / editable ComboBox / SpinBox MUST NOT mutate value and MUST scroll QScrollArea
            from PyQt5 import QtCore
            dlg.tabs.setCurrentIndex(1)
            dlg.show()
            qapp.processEvents()
            sc = dlg.tabs.currentWidget()
            sb = sc.verticalScrollBar()
            sb.setValue(0)
            effort_before = dlg.cb_effort.currentIndex()
            asr_before = dlg.cb_asr_backend.currentIndex()
            model_before = dlg.cb_asr_model.currentText()
            lanes_before = dlg.sp_max_lanes.value()
            for target in (dlg.cb_effort, dlg.cb_asr_backend, dlg.cb_asr_model, dlg.sp_max_lanes):
                we = QtGui.QWheelEvent(
                    QtCore.QPointF(10, 10),
                    target.mapToGlobal(QtCore.QPoint(10, 10)),
                    QtCore.QPoint(0, 0),
                    QtCore.QPoint(0, -120),
                    0,
                    QtCore.Qt.Vertical,
                    QtCore.Qt.NoButton,
                    QtCore.Qt.NoModifier,
                )
                QtWidgets.QApplication.sendEvent(target, we)
                qapp.processEvents()
            self.assertEqual(dlg.cb_effort.currentIndex(), effort_before)
            self.assertEqual(dlg.cb_asr_backend.currentIndex(), asr_before)
            self.assertEqual(dlg.cb_asr_model.currentText(), model_before)
            self.assertEqual(dlg.sp_max_lanes.value(), lanes_before)
            self.assertGreater(sb.value(), 0)

            dlg.close()
            qapp.processEvents()

    def test_reject_detaches_running_probe_thread_and_unsubscribes_lang(self) -> None:
        import threading
        import time
        from PyQt5 import QtWidgets
        from client import i18n, settings_ui, ui_theme

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        gate = threading.Event()

        def slow_probe(_vals):
            gate.wait(timeout=2.0)
            return (
                env_config.ProbeStatus(True, "ok", "ok"),
                env_config.ProbeStatus(True, "ok", "ok"),
            )

        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            with patch.object(settings_ui, "probe_connections", side_effect=slow_probe):
                dlg = settings_ui.SettingsDialog(env_path=env_file)
                dlg.apply_preset("remote_gpu")
                dlg.ed_server.setText("wss://203.0.113.10:8151/ws/skydive-native")
                dlg.ed_token.setText("qd-test-tok")
                self.assertIn(dlg._on_lang_changed, i18n._LISTENERS)

                dlg._run_probe()
                th = dlg._probe_thread
                self.assertIsNotNone(th)
                self.assertTrue(th.isRunning())

                # Closing via reject() (Cancel button / Esc) must NOT block UI, must unsubscribe
                # language listener, and must detach in-flight QThread so deleteLater never aborts Qt.
                t0 = time.perf_counter()
                dlg.reject()
                dlg.deleteLater()
                qapp.processEvents()
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(elapsed_ms, 250.0)
                self.assertNotIn(dlg._on_lang_changed, i18n._LISTENERS)

                gate.set()
                self.assertTrue(th.wait(2000))
                qapp.processEvents()
                self.assertNotIn(th, ui_theme._DETACHED_QTHREADS)

    def test_dialog_capture_exclusion_honors_show_ui_preference(self) -> None:
        from PyQt5 import QtCore, QtWidgets
        from client import settings_ui, ui_theme

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ini = str(Path(td) / "prefs.ini")
            orig_qs = QtCore.QSettings
            env_file = Path(td) / ".env"
            with (
                patch.object(ui_theme.QtCore, "QSettings", side_effect=lambda *_: orig_qs(ini, orig_qs.IniFormat)),
                patch("ctypes.windll.user32.SetWindowDisplayAffinity") as mock_affinity,
            ):
                # Default: capture/showUi=False -> WDA_EXCLUDEFROMCAPTURE (0x11)
                dlg1 = settings_ui.SettingsDialog(env_path=env_file)
                dlg1.show()
                qapp.processEvents()
                self.assertEqual(mock_affinity.call_args.args[1].value, 0x11)
                dlg1.close()
                qapp.processEvents()

                # User enabled "Show QwenDive in screenshots/recordings" -> affinity 0 (NEVER invisible!)
                mock_affinity.reset_mock()
                s = orig_qs(ini, orig_qs.IniFormat)
                s.setValue("capture/showUi", True)
                s.sync()
                dlg2 = settings_ui.SettingsDialog(env_path=env_file)
                dlg2.show()
                qapp.processEvents()
                self.assertEqual(mock_affinity.call_args.args[1].value, 0)
                dlg2.close()
                qapp.processEvents()

    def test_head_unit_show_settings_is_non_modal_single_instance_and_unowned_by_hidden_orb(self) -> None:
        import ctypes
        from PyQt5 import QtCore, QtWidgets
        from client import qwendive_app as app_mod

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        # Build a lightweight stand-in with real QWidget console + QwenDiveHeadUnit._show_settings bound
        class _DummyHead:
            _dialog_parent = app_mod.QwenDiveHeadUnit._dialog_parent
            _show_settings = app_mod.QwenDiveHeadUnit._show_settings

            def __init__(self) -> None:
                self._settings_dialog = None
                self.console = QtWidgets.QWidget()
                self.console.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.Window)
                self.console.resize(420, 300)
                self.console.show()

            def _on_settings_saved(self, _vals, _changed) -> None:
                pass

        dummy = _DummyHead()
        try:
            qapp.processEvents()
            dummy._show_settings()
            qapp.processEvents()
            dlg = dummy._settings_dialog
            self.assertIsNotNone(dlg)
            self.assertIsNone(dlg.parentWidget())
            self.assertEqual(dlg.windowModality(), QtCore.Qt.NonModal)
            self.assertIsNone(qapp.activeModalWidget())
            self.assertTrue(dlg.isVisible())
            # Console window MUST remain enabled (never locked by ApplicationModal!)
            u32 = ctypes.windll.user32
            self.assertTrue(bool(u32.IsWindowEnabled(int(dummy.console.winId()))))
            self.assertEqual(int(u32.GetWindow(int(dlg.winId()), 4)), 0)  # GW_OWNER == 0 (own taskbar entry)

            # Re-clicking Settings MUST reuse existing window instead of spawning a second/nested dialog
            dummy._show_settings()
            qapp.processEvents()
            self.assertIs(dummy._settings_dialog, dlg)

            # Closing via reject() clears reference cleanly
            dlg.reject()
            qapp.processEvents()
            self.assertIsNone(dummy._settings_dialog)
        finally:
            if dummy._settings_dialog is not None:
                dummy._settings_dialog.close()
            dummy.console.close()
            qapp.processEvents()
