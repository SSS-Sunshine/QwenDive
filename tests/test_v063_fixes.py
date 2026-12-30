"""Regression tests for v0.6.3 real-user forensic fixes:
  1. Multi-monitor Windows gdigrab primary-monitor crop (fixes 2x horizontal click drift on dual-monitor setups)
  2. End-to-end client_version tracking (telemetry DB schema migration, session/user summary, monitor UI, pain radar)
  3. Close safety invariants: close_all downgrade for single-app close + modal-close browser-kill guard
  4. High-frequency fixes: shell:Desktop resolution, shell::: CLSID guard, volume_set percentage, "打开桌面" routing, mspaint/clome aliases
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from client.version import APP_VERSION
from client.win_os_interface import (
    SYSTEM_OPS,
    execute_system_op,
    parse_volume_percent,
    resolve_artifact_path,
)
from client.local_shortcuts import FAST_APP_MAP
from server.approval import sanitize_close_actions
from server.desktop_policy import local_step
from server.monitor_ui import MONITOR_HTML
from server.telemetry import TelemetryStore, detect_pain_points


class DualMonitorCaptureArgsTests(unittest.TestCase):
    def test_win_gdigrab_locks_to_primary_monitor_region(self) -> None:
        # Import helper cleanly without starting Qt
        from client.qwendive_app import build_win_gdigrab_args

        args = build_win_gdigrab_args(2560, 1440)
        self.assertIn("-offset_x", args)
        self.assertIn("-offset_y", args)
        self.assertIn("-video_size", args)
        self.assertEqual(args[args.index("-offset_x") + 1], "0")
        self.assertEqual(args[args.index("-offset_y") + 1], "0")
        self.assertEqual(args[args.index("-video_size") + 1], "2560x1440")
        self.assertEqual(args[-2:], ["-i", "desktop"])

    def test_win_gdigrab_fallback_disables_crop(self) -> None:
        from client.qwendive_app import build_win_gdigrab_args

        args = build_win_gdigrab_args(1920, 1080, use_primary_crop=False)
        self.assertNotIn("-video_size", args)
        self.assertEqual(args[-2:], ["-i", "desktop"])


class ClientVersionTelemetryTests(unittest.TestCase):
    def test_app_version_at_least_063(self) -> None:
        from client.version import parse_version
        self.assertGreaterEqual(parse_version(APP_VERSION), (0, 6, 3))

    def test_telemetry_persists_and_aggregates_client_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TelemetryStore(enabled=True, base_dir=td)
            store.record("session_open", user_id="pub-02", user_label="pub-02", session_id="s-new", client_version="0.6.3")
            store.record("asr", user_id="pub-02", user_label="pub-02", session_id="s-new", asr_text="打开WPS", client_version="0.6.3")
            store.record("asr", user_id="pub-05", user_label="pub-05", session_id="s-old", asr_text="打开画图")

            sessions = {s["session_id"]: s for s in store.list_sessions(hours=24)}
            self.assertEqual(sessions["s-new"]["client_version"], "0.6.3")
            self.assertEqual(sessions["s-old"]["client_version"], "")

            summ = store.summary(hours=24)
            users = {u["user"]: u for u in summ["users"]}
            self.assertEqual(users["pub-02"]["client_version"], "0.6.3")
            self.assertEqual(users["pub-05"]["client_version"], "")
            vb = {x["version"]: x["sessions"] for x in summ["version_breakdown"]}
            self.assertEqual(vb["0.6.3"], 1)
            self.assertEqual(vb["legacy"], 1)
            store.close()

    def test_telemetry_migrates_legacy_db_missing_client_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "telemetry.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, event_type TEXT NOT NULL, user_label TEXT DEFAULT '', session_id TEXT DEFAULT '', pain_score INTEGER DEFAULT 0, pain_tags TEXT DEFAULT '[]', dedup_key TEXT DEFAULT '')"
            )
            conn.commit()
            conn.close()

            store = TelemetryStore(enabled=True, base_dir=td)
            cols = {r[1] for r in store._ensure_db().execute("PRAGMA table_info(events)").fetchall()}
            self.assertIn("client_version", cols)
            store.close()

    def test_monitor_html_displays_version_column_and_badge(self) -> None:
        self.assertIn("客户端版本", MONITOR_HTML)
        self.assertIn("verBadge(", MONITOR_HTML)

    def test_pain_detector_catches_real_v062_complaints(self) -> None:
        for txt in ("你傻啊，你整个浏览器关了干嘛？", "兄弟，你这个神经病吧。"):
            tags, score, _ = detect_pain_points({"event_type": "asr", "asr_text": txt})
            self.assertIn("anger_profanity", tags)
            self.assertEqual(score, 100)
        for txt in ("定位有问题，你这个定位有问题啊。", "你这个点击的都不对。", "你都没点。"):
            tags, score, _ = detect_pain_points({"event_type": "asr", "asr_text": txt})
            self.assertIn("correction_reprompt", tags)
            self.assertGreaterEqual(score, 75)


class CloseSafetySanitizerTests(unittest.TestCase):
    def test_downgrades_close_all_for_single_app_request(self) -> None:
        acts, note = sanitize_close_actions(
            [{"act": "window_op", "op": "close_all", "label": "关闭所有窗口"}],
            "关闭关闭WPS关闭。",
        )
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["op"], "close")
        self.assertIn("CLOSE_ALL_GUARD", note)

    def test_allows_close_all_when_explicitly_requested(self) -> None:
        acts, note = sanitize_close_actions(
            [{"act": "window_op", "op": "close_all", "label": "关闭所有窗口"}],
            "帮我关闭所有窗口",
        )
        self.assertEqual(acts[0]["op"], "close_all")
        self.assertEqual(note, "")

    def test_blocks_browser_top_right_close_for_login_modal(self) -> None:
        acts, note = sanitize_close_actions(
            [{"act": "click", "x": 989, "y": 17, "label": "关闭登录框"}],
            "关闭登录框。",
        )
        self.assertEqual(acts, [])
        self.assertIn("MODAL_CLOSE_GUARD", note)

    def test_blocks_alt_f4_and_window_close_for_popup_modal(self) -> None:
        acts, note = sanitize_close_actions(
            [
                {"act": "hotkey", "keys": ["alt", "f4"], "label": "关闭弹窗"},
                {"act": "window_op", "op": "close", "label": "关闭窗口"},
            ],
            "我让你关闭B站里面的登录框",
        )
        self.assertEqual(acts, [])
        self.assertIn("MODAL_CLOSE_GUARD", note)

    def test_allows_inner_modal_click_and_explicit_browser_close(self) -> None:
        acts, note = sanitize_close_actions(
            [{"act": "click", "x": 640, "y": 355, "label": "点击登录弹窗关闭按钮"}],
            "关闭登录框。",
        )
        self.assertEqual(len(acts), 1)
        self.assertEqual(note, "")

        acts2, note2 = sanitize_close_actions(
            [{"act": "click", "x": 989, "y": 17, "label": "关闭浏览器"}],
            "关闭整个浏览器",
        )
        self.assertEqual(len(acts2), 1)
        self.assertEqual(note2, "")


class PathVolumeAndDesktopRoutingTests(unittest.TestCase):
    def test_shell_desktop_and_bare_desktop_resolve_to_real_dir(self) -> None:
        p1 = resolve_artifact_path("shell:Desktop")
        p2 = resolve_artifact_path("desktop")
        p3 = resolve_artifact_path("桌面")
        self.assertTrue(p1 and p1 == p2 == p3)
        self.assertFalse(p1.lower().startswith("shell:"))
        p_sub = resolve_artifact_path(r"shell:Desktop\测试")
        self.assertTrue(p_sub.endswith(os.path.join(os.path.basename(p1), "测试")))

    def test_shell_clsid_explorer_path_returns_helpful_error(self) -> None:
        ok, desc, _ = execute_system_op(
            "explorer_path",
            value="shell:::{4234d49b-0245-4df3-b780-09389394345e}",
            hotkey_fn=lambda _: None,
        )
        self.assertFalse(ok)
        self.assertIn("window_op", desc)

    def test_volume_set_parsing_and_dispatch(self) -> None:
        self.assertIn("volume_set", SYSTEM_OPS)
        self.assertEqual(parse_volume_percent("55"), 55)
        self.assertEqual(parse_volume_percent("55%"), 55)
        self.assertEqual(parse_volume_percent("55个百分点"), 55)
        self.assertEqual(parse_volume_percent("0.55"), 55)
        self.assertEqual(parse_volume_percent("150%"), 100)
        self.assertIsNone(parse_volume_percent("很大"))

        with mock.patch("client.win_os_interface.set_master_volume_percent", return_value=(True, "system:volume_set(55%)")) as m_vol:
            ok, desc, _ = execute_system_op("volume_set", value="55%", hotkey_fn=lambda _: None)
            self.assertTrue(ok)
            self.assertEqual(desc, "system:volume_set(55%)")
            m_vol.assert_called_once_with(55)

    def test_open_desktop_does_not_route_to_remote_desktop_open_app(self) -> None:
        p_gen = local_step("打开桌面。", {"foreground_title": "Chrome"}, launched=False, scoped=False)
        self.assertIsNotNone(p_gen)
        self.assertEqual(p_gen["actions"][0]["act"], "window_op")
        self.assertEqual(p_gen["actions"][0]["op"], "show_desktop")

        p_exp = local_step("打开桌面。", {"foreground_title": "文件资源管理器"}, launched=False, scoped=False)
        self.assertIsNotNone(p_exp)
        self.assertEqual(p_exp["actions"][0]["act"], "system_op")
        self.assertEqual(p_exp["actions"][0]["op"], "explorer_path")
        self.assertEqual(p_exp["actions"][0]["value"], "desktop")

    def test_fast_app_map_aliases(self) -> None:
        self.assertIn("mspaint", FAST_APP_MAP)
        self.assertIn("clome", FAST_APP_MAP)
        self.assertIn("画图软件", FAST_APP_MAP)


if __name__ == "__main__":
    unittest.main()
