"""Tests for Windows UIPI privilege-boundary detection and frame-safe physical clicks."""
from __future__ import annotations

import sys
import threading
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows input executor")
class UIPIInputTests(unittest.TestCase):
    def test_uipi_blocked_window_reports_clear_error_instead_of_silent_drop(self):
        from client import qwendive_app as app

        move = Mock()
        send_mouse = Mock()
        with patch.multiple(
            app,
            get_screen_size=lambda: (1920, 1080),
            get_window_context=lambda **kw: {},
            is_failsafe_corner=lambda: False,
            _target_hwnd_for_point=lambda px, py: 99999,
            is_uipi_blocked=lambda hwnd: hwnd == 99999,
            move_cursor_smooth=move,
            _send_mouse=send_mouse,
        ):
            res = app.execute_action_batch(
                [{"act": "click", "x": 500, "y": 500}],
                threading.Event(),
            )
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("uipi_blocked"))
        self.assertIn("高完整性级别", res.get("error", ""))
        move.assert_not_called()
        send_mouse.assert_not_called()

    def test_non_blocked_click_uses_hover_settle_and_frame_safe_hold(self):
        from client import qwendive_app as app

        sleeps: list[float] = []
        buttons: list[tuple[str, bool]] = []
        with patch.multiple(
            app,
            get_screen_size=lambda: (1920, 1080),
            get_window_context=lambda **kw: {},
            is_failsafe_corner=lambda: False,
            _target_hwnd_for_point=lambda px, py: 12345,
            is_uipi_blocked=lambda hwnd: False,
            move_cursor_smooth=Mock(),
            _button=lambda btn, up: buttons.append((btn, up)),
        ), patch.object(app.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            res = app.execute_action_batch(
                [{"act": "click", "x": 500, "y": 500}],
                threading.Event(),
            )
        self.assertTrue(res["ok"])
        self.assertEqual(buttons, [("left", False), ("left", True)])
        # Verify hover settle + >16.6ms (60Hz frame) press hold
        self.assertTrue(any(s >= 0.04 for s in sleeps), f"Expected >=40ms hold, got {sleeps}")

    def test_uac_relaunch_prefers_packaged_launcher_and_sets_64bit_handle_types(self):
        import ctypes.wintypes as wt
        import tempfile
        from pathlib import Path
        from client import qwendive_app as app

        # 64-bit Win32 handle prototypes must NOT default to 32-bit c_int
        self.assertEqual(app._k32_err.OpenProcess.restype, wt.HANDLE)
        self.assertEqual(app._k32_err.CloseHandle.argtypes, [wt.HANDLE])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            client_dir = root / "client"
            client_dir.mkdir()
            script = client_dir / "qwendive_app.py"
            script.write_text("# stub\n", encoding="utf-8")

            # Source checkout (no QwenDive.exe) -> uses -s isolation + app_root workdir
            exe_src, args_src, cwd_src = app.build_admin_relaunch_command(
                script_path=script,
                py_executable=r"C:\Python311\python.exe",
                server_wss="wss://example.com:8151/ws/skydive-native",
                token="tok",
                max_lanes=8,
            )
            self.assertEqual(args_src[0], "-s")
            self.assertEqual(Path(cwd_src), root.resolve())
            self.assertIn("--wake", args_src)

            # Packaged beta install (QwenDive.exe present) -> elevates QwenDive.exe directly
            launcher = root / "QwenDive.exe"
            launcher.write_bytes(b"MZ")
            exe_pkg, args_pkg, cwd_pkg = app.build_admin_relaunch_command(
                script_path=script,
                py_executable=root / "runtime" / "pythonw.exe",
                server_wss="wss://example.com:8151/ws/skydive-native",
                token="tok",
                max_lanes=8,
            )
            self.assertEqual(Path(exe_pkg), launcher.resolve())
            self.assertNotIn("-s", args_pkg)
            self.assertEqual(Path(cwd_pkg), root.resolve())

    def test_uipi_uses_kernel_integrity_level_not_uac_elevation_flag(self):
        import ctypes.wintypes as wt
        import os
        from client import qwendive_app as app

        # Live self process must resolve a valid Windows Mandatory Integrity Level RID (>= Low 0x1000)
        my_il = app._get_process_integrity_level(os.getpid())
        self.assertIsNotNone(my_il)
        self.assertGreaterEqual(my_il, 0x1000)

        def _fake_get_pid(_hwnd, pid_ptr):
            pid_ptr._obj.value = 424242
            return 1

        with patch.object(app.user32, "GetWindowThreadProcessId", side_effect=_fake_get_pid), \
             patch.object(app, "is_client_admin", return_value=False):
            # Same Medium integrity (e.g. TIM/Notepad even with UAC off / TokenElevation=1) -> NOT blocked!
            with patch.object(app, "_get_self_integrity_level", return_value=0x2000), \
                 patch.object(app, "_get_process_integrity_level", return_value=0x2000):
                self.assertFalse(app.is_uipi_blocked(12345))

            # Genuine High/Admin target (0x3000) vs Medium client (0x2000) -> blocked!
            with patch.object(app, "_get_self_integrity_level", return_value=0x2000), \
                 patch.object(app, "_get_process_integrity_level", return_value=0x3000):
                self.assertTrue(app.is_uipi_blocked(12345))

            # Elevated High client (0x3000) vs High target (0x3000) -> NOT blocked!
            with patch.object(app, "_get_self_integrity_level", return_value=0x3000), \
                 patch.object(app, "_get_process_integrity_level", return_value=0x3000):
                self.assertFalse(app.is_uipi_blocked(12345))

            # Unreadable/hardened Medium process (None) -> do NOT falsely lock out!
            with patch.object(app, "_get_self_integrity_level", return_value=0x2000), \
                 patch.object(app, "_get_process_integrity_level", return_value=None):
                self.assertFalse(app.is_uipi_blocked(12345))


if __name__ == "__main__":
    unittest.main()
