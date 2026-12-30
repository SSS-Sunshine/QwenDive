"""Tests for Skydive-style general vector screen drawing & Settings Restore Defaults (v0.6.5)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from client import env_config
from server import gateway


class VectorDrawingProtocolTests(unittest.TestCase):
    def test_arrow_preserves_right_to_left_and_bottom_to_top_direction(self) -> None:
        msg = gateway._build_annotate_message({
            "act": "draw",
            "shape": "arrow",
            "x1": 720,
            "y1": 620,
            "x2": 380,
            "y2": 310,
            "color": "#38BDF8",
            "label": "Target",
            "duration_ms": 12000,
        })
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg["shape"], "arrow")
        self.assertEqual((msg["x1"], msg["y1"]), (720, 620))
        self.assertEqual((msg["x2"], msg["y2"]), (380, 310))
        self.assertEqual(msg["color"], "#38BDF8")
        self.assertEqual(msg["label"], "Target")
        self.assertEqual(msg["duration_ms"], 12000)

    def test_star_heart_polyline_polygon_and_clear_messages(self) -> None:
        star = gateway._build_annotate_message({
            "act": "draw",
            "shape": "star",
            "x1": 420,
            "y1": 360,
            "x2": 465,
            "y2": 405,
            "color": "#FACC15",
            "fill": True,
        })
        self.assertIsNotNone(star)
        assert star is not None
        self.assertEqual(star["shape"], "star")
        self.assertEqual(star["bbox"], [420, 360, 465, 405])
        self.assertTrue(star["fill"])

        poly = gateway._build_annotate_message({
            "act": "draw",
            "shape": "polyline",
            "points": [[100, 200], [180, 140], [260, 200]],
            "color": "#4ADE80",
            "stroke_width": 5,
        })
        self.assertIsNotNone(poly)
        assert poly is not None
        self.assertEqual(poly["shape"], "polyline")
        self.assertEqual(len(poly["points"]), 3)
        self.assertEqual(poly["stroke_width"], 5)

        clr = gateway._build_annotate_message({"act": "draw", "shape": "clear"})
        self.assertIsNotNone(clr)
        assert clr is not None
        self.assertEqual(clr["shape"], "clear")

    def test_annotate_request_classifier_covers_general_drawing_verbs(self) -> None:
        for s in ("在我脸上画两颗星星", "画个箭头指着这里", "框出这个按钮", "draw a star here", "sketch an arrow"):
            self.assertTrue(gateway._is_annotate_request(s), f"Expected annotate request: {s!r}")


@unittest.skipUnless(sys.platform == "win32", "Windows PyQt5 GUI & Overlay tests")
class OverlayAndRestoreDefaultsGuiTests(unittest.TestCase):
    def test_screen_overlay_renders_all_vector_shapes_without_error(self) -> None:
        import time
        from PyQt5 import QtGui, QtWidgets
        from client import qwendive_app as app

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        ov = app.QwenDiveOverlay()
        ov.resize(960, 540)
        now = time.perf_counter() - 0.35  # past reveal animation
        ov.add_annotation(450, 350, "你", "arrow", 12000, None, {"shape": "arrow", "x1": 280, "y1": 310, "x2": 480, "y2": 390, "color": "#38BDF8", "stroke_width": 4})
        ov.add_annotation(520, 370, "", "star", 12000, [500, 350, 545, 395], {"shape": "star", "color": "#FACC15", "fill": True})
        ov.add_annotation(580, 370, "", "star", 12000, [560, 350, 605, 395], {"shape": "star", "color": "#FACC15", "fill": True})
        ov.add_annotation(700, 260, "Heart", "heart", 12000, [675, 235, 725, 285], {"shape": "heart", "color": "#F472B6", "fill": True})
        ov.add_annotation(760, 420, "", "check", 12000, [735, 395, 785, 445], {"shape": "check", "color": "#4ADE80"})
        ov.add_annotation(220, 420, "", "polyline", 12000, None, {"shape": "polyline", "points": [[120, 440], [180, 380], [250, 440], [320, 390]], "color": "#A855F7", "stroke_width": 4})
        for it in ov._items:
            it["born"] = now
        self.assertEqual(len(ov._items), 6)
        pix = QtGui.QPixmap(ov.size())
        pix.fill(QtGui.QColor(18, 24, 38))
        ov.render(pix)
        self.assertFalse(pix.isNull())

        # Clear shape removes all drawings cleanly
        ov.add_annotation(500, 500, "", "clear", 500, None, {"shape": "clear"})
        self.assertEqual(len(ov._items), 0)
        ov.close()
        qapp.processEvents()

    def test_settings_restore_defaults_preserves_remote_beta_and_resets_parameters(self) -> None:
        from PyQt5 import QtWidgets
        from client.settings_ui import SettingsDialog

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ef = Path(td) / ".env"
            ef.write_text(
                "QWENDIVE_SERVER=wss://203.0.113.55:8151/ws/skydive-native\n"
                "QWENDIVE_TOKEN=qd-beta-test999\n"
                "QWENDIVE_REASONING_EFFORT=high\n"
                "QWENDIVE_MAX_LANES=2\n"
                "QWENDIVE_ASR_BACKEND=cloud\n"
                "QWENDIVE_COALESCE_MS=2000\n"
                "QWENDIVE_SHOW_SCREEN_INTRO=1\n",
                encoding="utf-8",
            )
            dlg = SettingsDialog(env_path=ef)
            self.assertEqual(dlg.sp_max_lanes.value(), 2)
            self.assertEqual(dlg.cb_asr_backend.currentData(), "cloud")

            # Click Restore Defaults -> preserves remote beta server+token, resets all other settings!
            dlg.restore_defaults()
            vals = dlg.collect_values()
            self.assertEqual(vals["QWENDIVE_SERVER"], "wss://203.0.113.55:8151/ws/skydive-native")
            self.assertEqual(vals["QWENDIVE_TOKEN"], "qd-beta-test999")
            self.assertEqual(vals["QWENDIVE_REASONING_EFFORT"], env_config.DEFAULT_VALUES["QWENDIVE_REASONING_EFFORT"])
            self.assertEqual(vals["QWENDIVE_MAX_LANES"], "8")
            self.assertEqual(vals["QWENDIVE_ASR_BACKEND"], "sherpa")
            self.assertEqual(vals["QWENDIVE_COALESCE_MS"], "850")
            self.assertEqual(vals["QWENDIVE_SHOW_SCREEN_INTRO"], "0")
            dlg.close()
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
