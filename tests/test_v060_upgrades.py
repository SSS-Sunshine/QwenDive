"""Tests for v0.6.0 upgrades:
  1. Desktop Alt+F4 / Shutdown dialog hard safety guard & close_all
  2. Smooth drag supporting both (x,y,x2,y2) and (x1,y1,x2,y2)
  3. Utterance & local_step fixes (game action not misrouted to QA; status complaint not hijacked by LOCAL)
  4. Developer raw screenshot & raw audio telemetry capture + admin-only media endpoint
  5. 1-minute Auto-Updater (version compare, gateway manifest, download + sha256, callback)
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from client.auto_updater import (
    AutoUpdateMonitor,
    derive_gateway_http_base,
    download_update_asset,
    select_platform_asset,
)
from client.gestures import Gestures
from client.version import APP_VERSION, is_newer_version, parse_version
from client.win_os_interface import execute_window_op, is_desktop_or_shell_hwnd, is_shutdown_dialog_hwnd
from server.approval import contains_sensitive_command
from server.desktop_policy import local_step, search_term
from server.telemetry import TelemetryStore
from server.utterance import parse_request


def _make_fake_wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class SafetyAndDragTests(unittest.TestCase):
    def test_desktop_alt_f4_blocked_in_window_op(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows HWND safety check")

        fake_u32 = Mock()
        fake_u32.GetForegroundWindow.return_value = 12345

        def _fake_cls(hwnd, buf, n):
            buf.value = "Progman"
            return len(buf.value)

        def _fake_txt(hwnd, buf, n):
            buf.value = "Program Manager"
            return len(buf.value)

        fake_u32.GetClassNameW.side_effect = _fake_cls
        fake_u32.GetWindowTextW.side_effect = _fake_txt

        blocked, why = is_desktop_or_shell_hwnd(12345, fake_u32)
        self.assertTrue(blocked)
        self.assertIn("Progman", why)

        hk = Mock()
        ok, msg = execute_window_op("close", hotkey_fn=hk, user32=fake_u32)
        self.assertFalse(ok)
        self.assertIn("关机", msg)
        hk.assert_not_called()

    def test_shutdown_dialog_detected(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows HWND safety check")
        fake_u32 = Mock()

        def _fake_cls(hwnd, buf, n):
            buf.value = "#32770"
            return len(buf.value)

        def _fake_txt(hwnd, buf, n):
            buf.value = "关闭 Windows"
            return len(buf.value)

        fake_u32.GetClassNameW.side_effect = _fake_cls
        fake_u32.GetWindowTextW.side_effect = _fake_txt
        self.assertTrue(is_shutdown_dialog_hwnd(999, fake_u32))

    def test_power_ui_action_marked_sensitive(self) -> None:
        self.assertTrue(contains_sensitive_command([{"act": "click", "x": 500, "y": 500, "label": "点击关机按钮"}]))
        self.assertFalse(contains_sensitive_command([{"act": "click", "x": 500, "y": 500, "label": "点击开始游戏"}]))

    def test_drag_accepts_x1_y1_and_interpolates_smoothly(self) -> None:
        events: list[tuple] = []
        g = Gestures(
            threading.Event(),
            lambda: False,
            lambda: 1,
            {},
            lambda *a: None,
            lambda *a: events.append(("mouse", *a)),
            lambda *a: None,
            lambda *a: events.append(("abs", *a)),
        )
        g.run("drag", {"x1": 100, "y1": 800, "x2": 500, "y2": 300, "duration_ms": 80})
        self.assertEqual(events[0], ("abs", 100, 800))
        self.assertEqual(events[1], ("mouse", "left", False))
        self.assertEqual(events[-1], ("mouse", "left", True))
        self.assertEqual(events[-2], ("abs", 500, 300))
        # Must emit intermediate interpolated positions for smooth game dragging
        self.assertGreater(len(events), 6)


class RoutingAndLocalMisfireTests(unittest.TestCase):
    def test_game_play_utterance_is_action_not_question(self) -> None:
        for phrase in (
            "你自己开一把玩一下，随便怎么玩都行",
            "随便玩几关没关系",
            "拖动这个卡片去打怪物",
            "结束回合",
        ):
            req = parse_request(phrase)
            self.assertEqual(req.kind, "action", f"Expected action for {phrase!r}, got {req}")

    def test_search_box_status_complaint_never_hijacked_by_local(self) -> None:
        page = {
            "foreground_title": "chrome.exe | Gmail",
            "uia": [{"id": "u000000000002", "n": "在邮件中搜索", "doc": True, "t": "Input", "x": 450, "y": 80}],
        }
        self.assertEqual(search_term("现在搜索框还是空的。"), "")
        self.assertIsNone(local_step("现在搜索框还是空的。", page, False, True))
        self.assertIsNone(local_step("搜索结果不对啊", page, False, True))
        self.assertIsNone(local_step("你打开了吗？", page, False, True))


class DeveloperMediaAndAutoUpdaterTests(unittest.TestCase):
    def test_telemetry_persists_raw_media_when_allowed_and_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TelemetryStore(enabled=True, base_dir=td)
            try:
                fake_jpg = base64.b64encode(b"\xff\xd8\xff\xe0FAKEJPEGDATA\xff\xd9").decode("ascii")
                fake_wav = _make_fake_wav_b64()

                ev_on = store.record(
                    "asr",
                    user_label="tester-1",
                    session_id="sess-media",
                    asr_text="打开设置",
                    screenshot_b64=fake_jpg,
                    raw_audio_wav_b64=fake_wav,
                    allow_media=True,
                )
                assert ev_on is not None
                self.assertTrue(ev_on["screenshot_rel"].endswith(".jpg"))
                self.assertTrue(ev_on["audio_rel"].endswith(".wav"))
                self.assertIsNotNone(store.resolve_media_path(ev_on["screenshot_rel"]))
                self.assertIsNotNone(store.resolve_media_path(ev_on["audio_rel"]))
                self.assertIsNone(store.resolve_media_path("../../etc/passwd"))

                # When client disables developer media capture, nothing is written to media/
                ev_off = store.record(
                    "asr",
                    user_label="tester-1",
                    session_id="sess-media",
                    asr_text="关闭窗口",
                    screenshot_b64=fake_jpg,
                    raw_audio_wav_b64=fake_wav,
                    allow_media=False,
                )
                assert ev_off is not None
                self.assertEqual(ev_off["screenshot_rel"], "")
                self.assertEqual(ev_off["audio_rel"], "")

                summary = store.summary(hours=24)
                self.assertEqual(summary["media_screenshots"], 1)
                self.assertEqual(summary["media_audios"], 1)
            finally:
                store.close()

    def test_version_compare_and_updater_flow(self) -> None:
        self.assertEqual(parse_version("v0.6.0"), (0, 6, 0))
        self.assertTrue(is_newer_version("0.6.1", "0.6.0"))
        self.assertTrue(is_newer_version("v1.0.0", "0.9.9"))
        self.assertFalse(is_newer_version("0.6.0", "0.6.0"))
        self.assertFalse(is_newer_version("0.5.9", "0.6.0"))
        self.assertEqual(derive_gateway_http_base("wss://example.com:8151/ws/skydive-native"), "https://example.com:8151")

        manifest = {
            "version": "9.9.9",
            "release_notes": "New release",
            "source": "gateway",
            "platforms": {
                "windows_setup": {"filename": "QwenDive-Setup.exe", "url": "https://example/setup.exe", "sha256": ""},
                "ubuntu_deb": {"filename": "qwendive.deb", "url": "https://example/qd.deb", "sha256": ""},
                "macos_dmg": {"filename": "QwenDive.dmg", "url": "https://example/qd.dmg", "sha256": ""},
            },
        }
        self.assertIsNotNone(select_platform_asset(manifest, "windows_zip"))

        with tempfile.TemporaryDirectory() as td:
            payload = b"MZ-FAKE-INSTALLER-PAYLOAD"
            digest = hashlib.sha256(payload).hexdigest()
            dest = Path(td) / "updates" / "9.9.9"
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "QwenDive-Setup.exe").write_bytes(payload)

            # Reuse already-downloaded verified file without touching network
            reused = download_update_asset(
                "https://127.0.0.1:1/never-called",
                dest_dir=dest,
                filename="QwenDive-Setup.exe",
                expected_sha256=digest,
            )
            self.assertEqual(reused.read_bytes(), payload)

            notified: list[tuple[str, str, Path]] = []
            mon = AutoUpdateMonitor(
                get_server_wss=lambda: "wss://127.0.0.1:8151/ws/skydive-native",
                on_update_ready=lambda v, n, p: notified.append((v, n, p)),
                current_version=APP_VERSION,
                updates_dir=Path(td) / "updates",
            )
            with (
                patch("client.auto_updater.fetch_latest_manifest", return_value=manifest),
                patch("client.auto_updater.download_update_asset", return_value=reused),
            ):
                self.assertTrue(mon.check_once())
                self.assertEqual(len(notified), 1)
                self.assertEqual(notified[0][0], "9.9.9")

    def test_download_rejects_size_mismatch_without_sha256(self) -> None:
        class _FakeResponse(io.BytesIO):
            def __enter__(self) -> "_FakeResponse":
                return self

            def __exit__(self, *args: object) -> None:
                self.close()

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "updates" / "9.9.9"
            final_path = dest / "QwenDive-Setup.exe"
            part_path = final_path.with_suffix(final_path.suffix + ".part")

            for body, expected_size in (
                (b"MZ-PART", 24),
                (b"MZ-WRONG-OVERSIZED-BODY", 10),
            ):
                with (
                    self.subTest(got=len(body), expected=expected_size),
                    patch("client.auto_updater.urlopen_pinned", return_value=_FakeResponse(body)),
                    self.assertRaisesRegex(RuntimeError, "size mismatch"),
                ):
                    download_update_asset(
                        "https://example.com/QwenDive-Setup.exe",
                        dest_dir=dest,
                        filename="QwenDive-Setup.exe",
                        expected_sha256="",
                        expected_size=expected_size,
                    )
                self.assertFalse(final_path.exists())
                self.assertFalse(part_path.exists())

            full = b"MZ-FULL-INSTALLER-BYTES!"
            with patch("client.auto_updater.urlopen_pinned", return_value=_FakeResponse(full)):
                saved = download_update_asset(
                    "https://example.com/QwenDive-Setup.exe",
                    dest_dir=dest,
                    filename="QwenDive-Setup.exe",
                    expected_sha256="",
                    expected_size=len(full),
                )
            self.assertEqual(saved.read_bytes(), full)

            verified = b"MZ-HASH-VERIFIED"
            verified_dest = Path(td) / "updates" / "9.9.10"
            with patch("client.auto_updater.urlopen_pinned", return_value=_FakeResponse(verified)):
                saved_sha = download_update_asset(
                    "https://example.com/QwenDive-Setup.exe",
                    dest_dir=verified_dest,
                    filename="QwenDive-Setup.exe",
                    expected_sha256=hashlib.sha256(verified).hexdigest(),
                    expected_size=len(verified) + 99,
                )
            self.assertEqual(saved_sha.read_bytes(), verified)

    def test_gateway_release_and_media_endpoints(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory() as td:
            rel_dir = Path(td) / "releases"
            rel_dir.mkdir(parents=True, exist_ok=True)
            (rel_dir / "QwenDive-Beta-Setup-Win64.exe").write_bytes(b"FAKEEXE")
            (rel_dir / "latest.json").write_text(
                json.dumps(
                    {
                        "version": "0.6.0",
                        "tag": "v0.6.0",
                        "release_notes": "Auto update test",
                        "platforms": {"windows_setup": {"filename": "QwenDive-Beta-Setup-Win64.exe", "size": 7}},
                    }
                ),
                encoding="utf-8",
            )

            gw = importlib.import_module("server.gateway")
            old_rel = gw._RELEASES_DIR
            old_tok = gw.LAPTOP_AGENT_TOKEN
            old_en = gw._telemetry.enabled
            old_base = gw._telemetry.base_dir
            old_media = gw._telemetry.media_dir
            old_db = gw._telemetry.db_path
            old_conn = gw._telemetry._conn
            try:
                gw._RELEASES_DIR = rel_dir
                gw.LAPTOP_AGENT_TOKEN = "master-secret"
                gw._access.master_token = "master-secret"
                gw._access.admin_token = "master-secret"
                gw._telemetry.close()
                gw._telemetry.enabled = True
                gw._telemetry.base_dir = Path(td) / "telemetry"
                gw._telemetry.media_dir = gw._telemetry.base_dir / "media"
                gw._telemetry.db_path = gw._telemetry.base_dir / "telemetry.db"
                ev = gw._telemetry.record(
                    "asr",
                    user_label="u1",
                    session_id="s1",
                    asr_text="测试",
                    raw_audio_wav_b64=_make_fake_wav_b64(),
                    allow_media=True,
                )
                assert ev is not None
                client = TestClient(gw.app)
                r_lat = client.get("/api/client/latest")
                self.assertEqual(r_lat.status_code, 200)
                self.assertEqual(r_lat.json()["version"], "0.6.0")
                self.assertIn("/api/client/download/QwenDive-Beta-Setup-Win64.exe", r_lat.json()["platforms"]["windows_setup"]["url"])

                r_dl = client.get("/api/client/download/QwenDive-Beta-Setup-Win64.exe")
                self.assertEqual(r_dl.status_code, 200)
                self.assertEqual(r_dl.content, b"FAKEEXE")

                # Media endpoint strictly admin-only
                r_unauth = client.get(f"/api/admin/telemetry/media/{ev['audio_rel']}")
                self.assertEqual(r_unauth.status_code, 403)
                r_auth = client.get(
                    f"/api/admin/telemetry/media/{ev['audio_rel']}",
                    headers={"Authorization": "Bearer master-secret"},
                )
                self.assertEqual(r_auth.status_code, 200)
                self.assertTrue(r_auth.content.startswith(b"RIFF"))
            finally:
                gw._telemetry.close()
                gw._RELEASES_DIR = old_rel
                gw.LAPTOP_AGENT_TOKEN = old_tok
                gw._telemetry.enabled = old_en
                gw._telemetry.base_dir = old_base
                gw._telemetry.media_dir = old_media
                gw._telemetry.db_path = old_db
                gw._telemetry._conn = old_conn


class ContinuousLongHorizonTests(unittest.IsolatedAsyncioTestCase):
    async def test_continuous_gameplay_runs_past_10_steps_without_stopping(self) -> None:
        from unittest.mock import AsyncMock

        gw = importlib.import_module("server.gateway")
        self.assertTrue(gw.is_continuous_goal("你自己开一把玩一下，随便怎么玩都行"))
        self.assertTrue(gw.is_continuous_goal("一直玩下去不用停"))
        self.assertEqual(gw.resolve_turn_max_steps("一直玩下去不用停"), 0)
        self.assertGreaterEqual(gw.resolve_turn_max_steps("打开记事本写一段话"), 40)

        sess = gw.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 1
        step_counter = {"n": 0}

        async def _fake_frame(**kw):
            return f"frame-{step_counter['n']}", {"foreground_title": "SlayTheSpire2.exe", "uia": []}

        sess.request_fresh_frame = _fake_frame
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": {"foreground_title": "SlayTheSpire2.exe", "uia": []}})
        sess.speak = AsyncMock()

        async def _fake_plan(**kwargs):
            step_counter["n"] += 1
            n = step_counter["n"]
            # Verify prompt no longer cramps model with `/10`
            self.assertEqual(kwargs["addressee_ctx"]["max_steps"], 0)
            self.assertTrue(kwargs["addressee_ctx"]["continuous_mode"])
            return (
                {
                    "addressed": True,
                    "done": n >= 15,
                    "sensitive": False,
                    "speak": "这一局打完了" if n >= 15 else "",
                    "actions": [{"act": "drag", "x": 300 + n, "y": 850, "x2": 700, "y2": 500, "duration_ms": 380}],
                },
                5.0,
                "plan",
            )

        with patch.object(gw, "_plan_skydive_windows_batch", side_effect=_fake_plan):
            await sess.run_turn(1, "一直玩下去不用停", force_addressed=True)

        self.assertEqual(step_counter["n"], 15)
        self.assertEqual(sess.execute_batch_on_client.await_count, 15)
        sess.speak.assert_awaited_once_with(1, "这一局打完了")


if __name__ == "__main__":
    unittest.main()
