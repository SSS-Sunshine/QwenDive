"""Simulated UIA providers only. No Windows input, foreground inspection or COM calls."""
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from client import uia_inspector as ui
from client.grounding import has_keypad


def control(runtime=1, label="Next", kind=50000, left=101, **props):
    data = dict(
        CachedControlType=kind, CachedName=label, CachedProcessId=17,
        CachedAutomationId="navNext", CachedIsEnabled=True,
        CachedBoundingRectangle=SimpleNamespace(left=left, top=53, right=left+20, bottom=83),
        CachedIsPassword=False, CachedIsOffscreen=False, GetRuntimeId=lambda: [4, runtime],
    )
    return SimpleNamespace(**{**data, **props})


class KeypadTests(unittest.TestCase):
    @staticmethod
    def context(names):
        return {"foreground_id": "12", "uia": [{"t": "Btn", "n": n} for n in names]}

    def test_arithmetic_controls_across_languages(self):
        for names in (
            list("0123456789+=C"),
            list("零一二三四五六七八九") + ["加", "等于", "清除"],
            [f"数字 {i} 按钮" for i in "０１２３４５６７８９"] + ["＋", "＝", "清除输入"],
            "Zero One Two Three Four Five Six Seven Eight Nine Plus Equals Clear".split(),
        ):
            with self.subTest(names=names):
                self.assertTrue(has_keypad(self.context(names)))

    def test_accessibility_identifiers_can_resolve_localized_buttons(self):
        ids = [f"num{i}Button" for i in range(10)] + ["plusButton", "equalButton", "clearButton"]
        ctx = {"foreground_id": "44", "uia": [{"t": "Btn", "aid": aid} for aid in ids]}
        self.assertTrue(has_keypad(ctx))
        ctx["uia"][0]["n"] = "9"
        self.assertFalse(has_keypad(ctx))

    def test_incomplete_or_unrelated_controls_are_not_a_keypad(self):
        ctx = self.context("0123456789+=C")
        for i in range(13):
            with self.subTest(missing=i):
                self.assertFalse(has_keypad({**ctx, "uia": ctx["uia"][:i] + ctx["uia"][i+1:]}))
        self.assertFalse(has_keypad({"uia": ctx["uia"]}))
        self.assertFalse(has_keypad(self.context(
            list("0123456789") + ["Add contact", "equals", "Clear history"],
        )))
        ctx["uia"][3]["t"] = "Input"
        self.assertFalse(has_keypad(ctx))


class GroundingTests(unittest.TestCase):
    def setUp(self):
        self.win = Mock()
        self.win.GetSystemMetrics.side_effect = (3840, 2160).__getitem__
        self.win.GetForegroundWindow.return_value = 5
        self.win.WindowFromPoint.return_value = 55
        self.win.GetAncestor.return_value = 5
        self.cursor = (0, 0)

        def get_pos(ref):
            ref._obj.x, ref._obj.y = self.cursor
            return True

        self.win.GetCursorPos.side_effect = get_pos
        self.ui = ui._Inspector.__new__(ui._Inspector)
        self.ui.visible = {}
        self.ui.uia, self.ui.documents = Mock(), Mock()
        self.ui.condition, self.ui.cache = object(), object()
        self.hit = self.ui.uia.ElementFromPointBuildCache
        self.hit.return_value = control()
        self.button = Mock()
        self.check = Mock()
        self.move = Mock(side_effect=lambda x, y: setattr(self, 'cursor', (x, y)))
        fake_worker = Mock()
        fake_worker.query.side_effect = lambda op, **kw: op(self.ui)
        patcher = patch.multiple(ui, user32=self.win, _UIA_WORKER=fake_worker)
        patcher.start()
        self.addCleanup(patcher.stop)

    def scan(self, *elements):
        root = self.ui.uia.ElementFromHandle.return_value
        root.FindAllBuildCache.return_value = SimpleNamespace(
            Length=len(elements), GetElement=elements.__getitem__,
        )
        return ui.extract_foreground_uia(expected_hwnd=5)

    def click(self, uid):
        return ui.click_uia_target(uid, self.move, self.button, self.check)

    def test_reordered_duplicate_labels_keep_distinct_ids_and_pixel_centers(self):
        first, second = control(), control(2, left=123)
        a, b = self.scan(first, second)
        self.assertNotEqual(a['id'], b['id'])
        self.assertEqual([b, a], self.scan(second, first))
        self.assertEqual('Btn', a['t'])
        self.assertEqual((29, 31), (a['x'], a['y']))
        self.assertEqual((111, 68), self.click(a['id']))
        self.move.assert_called_once_with(111, 68)
        self.assertEqual(self.button.call_args_list, [call(False), call(True)])

    def test_input_ancestry_and_sanitization(self):
        self.ui.documents.GetParentElement.side_effect = [None, object(), OSError()]
        address, search, unknown = self.scan(
            control(1, 'Search', 50003), control(2, '', 50004, CachedAutomationId='searchBox'),
            control(3, 'Location', 50004, CachedAutomationId='x\nuntrusted'),
        )
        self.assertIs(address['doc'], False)
        self.assertIs(search['doc'], True)
        self.assertEqual((search['n'], search['t'], search['aid']), ('Input', 'Input', 'searchBox'))
        self.assertNotIn('doc', unknown)
        self.assertEqual(unknown['aid'], '')

    def test_search_field_is_preserved_when_many_controls_precede_it(self):
        many = [control(i, 'Page', 50019) for i in range(72)]
        rows = self.scan(*many, control(100, 'Search', 50004))
        self.assertEqual(60, len(rows))
        self.assertTrue(any(row['t'] == 'Input' for row in rows))

    def test_focus_matches_exact_edit_not_address_field_or_password(self):
        query = control(11, 'Search', 50004)
        uid = self.scan(query)[0]['id']
        focus = self.ui.uia.GetFocusedElementBuildCache
        focus.return_value = query
        self.assertIsNone(ui.verify_uia_focus(uid))
        for other in (control(12, 'Search', 50004), control(11, 'Search', 50004, CachedIsPassword=True),
                      None, control(11, 'Search', 50004, CachedIsEnabled=False)):
            focus.return_value = other
            with self.subTest(other=other), self.assertRaises(RuntimeError):
                ui.verify_uia_focus(uid)
        self.hit.assert_not_called()
        self.move.assert_not_called()
        self.button.assert_not_called()

    def test_focus_rejects_changed_window_or_non_edit(self):
        focus = self.ui.uia.GetFocusedElementBuildCache
        focus.return_value = control()
        with self.assertRaises(RuntimeError):
            ui.verify_uia_focus(self.scan(control())[0]['id'])
        query = control(11, 'Search', 50004)
        uid = self.scan(query)[0]['id']
        focus.return_value = query
        self.win.GetForegroundWindow.side_effect = [5, 29]
        with self.assertRaises(RuntimeError):
            ui.verify_uia_focus(uid)

    def test_hidden_password_disabled_and_ambiguous_controls_not_returned(self):
        self.assertEqual([], self.scan(
            control(), control(), control(2, CachedIsOffscreen=True),
            control(3, kind=50004, CachedIsPassword=True), control(4, CachedIsEnabled=False),
            control(5, left=4100), control(6, GetRuntimeId=lambda: []),
        ))

    def test_no_frame_on_foreground_change_during_scan(self):
        self.win.GetForegroundWindow.side_effect = [5, 6]
        self.assertEqual([], self.scan(control()))
        self.assertFalse(self.ui.visible)

    def test_stale_malformed_or_invented_ids_cannot_click(self):
        uid = self.scan(control())[0]['id']
        self.ui.scanned_at -= 60.0
        for value in (uid, "u0123456789ab", "1", 1, None, "", "waive"):
            with self.subTest(value=value), self.assertRaises((RuntimeError, ValueError)):
                self.click(value)
        self.move.assert_not_called()
        self.button.assert_not_called()

    def test_dynamic_web_label_or_hover_changes_do_not_falsely_block_click(self):
        uid = self.scan(control())[0]['id']
        for replacement in (None, control(2), control(label="Change"), control(left=120)):
            self.hit.return_value = replacement
            with self.subTest(replacement=replacement):
                self.assertEqual((111, 68), self.click(uid))
        self.assertGreaterEqual(self.button.call_count, 2)

    def test_presentation_label_hit_inside_button_is_supported(self):
        uid = self.scan(control())[0]['id']
        self.hit.return_value = control(2, kind=50020)
        self.ui.uia.RawViewWalker.GetParentElementBuildCache.return_value = control()
        self.assertEqual((111, 68), self.click(uid))

    def test_abort_during_resolution_blocks_click(self):
        uid = self.scan(control())[0]['id']
        self.check.side_effect = [None, None, TimeoutError()]
        with self.assertRaises(TimeoutError):
            self.click(uid)
        self.button.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows executor")
    def test_executor_falls_back_to_coordinates_after_stale_target_id(self):
        from client import qwendive_app as app

        uid = self.scan(control())[0]['id']
        self.ui.scanned_at -= 60.0
        self.win.SendInput.return_value = 1
        actions = [{"act": "click", "target_id": uid, "x": 200, "y": 600},
                   {"act": "type", "click_first": False, "text": "heziqiao"}]
        text = Mock()
        with patch.multiple(app, user32=self.win, get_screen_size=lambda: (3840, 2160),
                            get_window_context=lambda **kw: {}, is_failsafe_corner=lambda: False,
                            move_cursor_smooth=self.move, click_uia_target=ui.click_uia_target,
                            type_unicode_direct=text):
            result = app.execute_action_batch(actions, threading.Event())
        self.assertTrue(result["ok"])
        self.move.assert_called_once()
        text.assert_called_once()


if __name__ == "__main__":
    unittest.main()
