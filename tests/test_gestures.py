"""No desktop input is emitted, even in the Windows integration tests."""
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from client.gestures import Gestures


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.abort = threading.Event()
        self.focus = Mock(return_value=1)
        self.events = []
        self.g = Gestures(
            self.abort, lambda: False, self.focus, {"w": 87},
            lambda *args: self.events.append(("key", *args)),
            lambda *args: self.events.append(("mouse", *args)),
            lambda *args: self.events.append(("move", *args)),
            lambda *args: self.events.append(("absolute", *args)),
        )

    def test_move_while_holding_key(self):
        self.g.run("key_down", {"key": "W"})
        self.g.run("mouse_move_relative", {"dx": -13, "dy": 2, "duration_ms": 35})
        self.g.run("key_up", {"key": "w"})
        self.assertEqual(self.events[0], ("key", 87, False))
        self.assertEqual(self.events[-1], ("key", 87, True))
        moves = self.events[1:-1]
        self.assertEqual(sum(x for _, x, y in moves), -13)
        self.assertEqual(sum(y for _, x, y in moves), 2)

    def test_drag(self):
        self.g.run("drag", dict(x=100, y=800, x2=200, y2=75, duration_ms=10))
        self.assertEqual(self.events, [
            ("absolute", 100, 800), ("mouse", "left", False),
            ("absolute", 200, 75), ("mouse", "left", True),
        ])

    def test_timed_holds(self):
        self.g.run("key_hold", dict(key="w", duration_ms=5))
        self.g.run("mouse_hold", dict(button="right", duration_ms=5))
        self.assertEqual(self.events, [
            ("key", 87, False), ("key", 87, True),
            ("mouse", "right", False), ("mouse", "right", True),
        ])

    def test_invalid_before_press(self):
        for ms in (0, -1, 5001, True, "100", None):
            with self.assertRaises(ValueError):
                self.g.run("key_hold", dict(key="w", duration_ms=ms))
        with self.assertRaises(ValueError):
            self.g.run("mouse_down", {"button": "invalid"})
        with self.assertRaises(ValueError):
            self.g.run("drag", {"x": 1, "y": 1})
        self.assertFalse(self.events)

    def test_deadline_and_reverse_cleanup(self):
        self.g.run("key_down", {"key": "w"})
        self.g.run("mouse_down", {})
        self.g.deadline = 0
        with self.assertRaises(TimeoutError):
            self.g.pause(1)
        self.g.run("release_all", {})
        self.assertEqual(self.events[-2:], [("mouse", "left", True), ("key", 87, True)])

    def test_failed_release_does_not_skip_other_keys(self):
        self.g.run("key_down", {"key": "w"})
        self.g.mouse = Mock(side_effect=[None, OSError("blocked")])
        self.g.run("mouse_down", {})
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            self.g.release_all()
        self.assertEqual(self.events[-1], ("key", 87, True))


@unittest.skipUnless(sys.platform == "win32", "Windows executor")
class BatchTests(unittest.TestCase):
    def setUp(self):
        from client import qwendive_app as app
        self.app = app
        self.abort = threading.Event()
        self.win = Mock()
        self.win.GetForegroundWindow.return_value = 1
        self.win.SendInput.return_value = 1
        mocks = patch.multiple(
            app, user32=self.win, get_screen_size=lambda: (1920, 1080),
            get_window_context=lambda **kw: {}, is_failsafe_corner=lambda: False,
        )
        mocks.start()
        self.addCleanup(mocks.stop)

    def batch(self, *actions):
        return self.app.execute_action_batch(list(actions), self.abort)

    def test_focus_loss_releases(self):
        self.win.GetForegroundWindow.side_effect = [1, 1, 1, 2]
        result = self.batch(dict(act="key_hold", key="w", duration_ms=5000))
        self.assertFalse(result["ok"])
        self.assertEqual(self.win.SendInput.call_count, 2)

    def test_abort_releases(self):
        def stop(*args):
            self.abort.set()
            return 1
        self.win.SendInput.side_effect = stop
        result = self.batch(dict(act="mouse_hold", duration_ms=5000))
        self.assertFalse(result["ok"])
        self.assertEqual(self.win.SendInput.call_count, 2)

    def test_sendinput_failure(self):
        self.win.SendInput.return_value = 0
        result = self.batch(dict(act="key_down", key="w"))
        self.assertFalse(result["ok"])
        self.assertIn("SendInput 0/1", result["error"])

    def test_relative_flags_and_implicit_release(self):
        result = self.batch(dict(act="key_down", key="w"),
                            dict(act="mouse_move_relative", dx=-10, dy=1, duration_ms=5))
        self.assertTrue(result["ok"], result)
        down, move, up = [c.args[1]._obj.union for c in self.win.SendInput.call_args_list]
        self.assertEqual((down.ki.wVk, up.ki.dwFlags), (87, self.app.KEYEVENTF_KEYUP))
        self.assertEqual((move.mi.dwFlags, move.mi.dx, move.mi.dy), (1, -10, 1))

    def test_partial_hotkey_failure_releases_modifier(self):
        self.win.SendInput.side_effect = [1, 0, 1]
        result = self.batch(dict(act="hotkey", keys=["ctrl", "a"]))
        self.assertFalse(result["ok"])
        up = self.win.SendInput.call_args.args[1]._obj.union.ki
        self.assertEqual((up.wVk, up.dwFlags), (0x11, self.app.KEYEVENTF_KEYUP))
