"""Windows capture preferences without touching the desktop or real user settings."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows display affinity")
class CaptureVisibilityTests(unittest.TestCase):
    def setUp(self):
        from client import qwendive_app as app

        self.app = app
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = app.QtCore.QSettings
        path = str(Path(tmp.name) / "preferences.ini")
        cfg = patch.object(app.QtCore, "QSettings", side_effect=lambda *_: settings(path, settings.IniFormat))
        cfg.start()
        self.addCleanup(cfg.stop)
        self.head = Mock()
        self.head._capture_action = app.QtCore.QObject()
        self.head._capture_action.setChecked = Mock()
        for i, w in enumerate((self.head, self.head.overlay, self.head.console, self.head.update_banner), 1):
            w.winId.return_value = i

    def test_default_enable_and_restore(self):
        app = self.app
        box = app.QtWidgets.QMessageBox
        with patch.object(app, "user32") as api, patch.object(box, "question", return_value=box.Yes) as ask:
            app.exclude_hwnd_from_capture(1)
            self.assertEqual(api.SetWindowDisplayAffinity.call_args.args[1].value, 0x11)
            for enabled, flag in ((True, 0), (False, 0x11)):
                api.reset_mock()
                app.QwenDiveHeadUnit._toggle_capture_ui(self.head, enabled)
                self.assertEqual(app._capture_ui_enabled(), enabled)
                calls = api.SetWindowDisplayAffinity.call_args_list
                self.assertEqual([(h.value, f.value) for (h, f), _ in calls], [(i, flag) for i in range(1, 5)])
            ask.assert_called_once()

    def test_cancel_keeps_exclusion(self):
        app = self.app
        box = app.QtWidgets.QMessageBox
        with patch.object(app, "user32") as api, patch.object(box, "question", return_value=box.No):
            app.QwenDiveHeadUnit._toggle_capture_ui(self.head, True)
            self.head._capture_action.setChecked.assert_called_once_with(False)
            self.assertFalse(app._capture_ui_enabled())
            api.SetWindowDisplayAffinity.assert_not_called()
