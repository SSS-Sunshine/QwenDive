"""Unit, API, isolation, and GUI tests for Multi-User Hosted Beta & Portable Client:
  1. AccessController: invite creation, hot-reload, revocation, expiry, RPM/daily quotas, session caps
  2. Gateway multi-user WebSocket/HTTP APIs: /api/beta/verify, /api/admin/*, /api/health capacity,
     cross-user session ownership isolation on /ws/skydive-video
  3. Client beta onboarding helpers & PyQt5 BetaInviteDialog render + activation round-trip
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from client import env_config
from server.access_control import AccessController


class AccessControllerTests(unittest.TestCase):
    def test_invite_lifecycle_hot_reload_revocation_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            inv_path = Path(td) / "invites.json"
            ac1 = AccessController(master_token="master-secret", invite_file=inv_path, max_concurrent_sessions=4)
            ac2 = AccessController(master_token="master-secret", invite_file=inv_path, max_concurrent_sessions=4)

            rec = ac1.create_invite(label="alice", days=7, max_sessions=2, max_lanes=4, rpm_limit=2, daily_quota=3)
            code = rec["code"]

            # ac2 hot-reloads invites.json automatically without restart!
            auth_ok = ac2.authenticate(code)
            self.assertTrue(auth_ok.ok)
            self.assertEqual(auth_ok.principal.label, "alice")
            self.assertEqual(auth_ok.principal.role, "beta")
            self.assertEqual(auth_ok.principal.max_lanes, 4)

            # Master token authenticates as unlimited admin
            auth_admin = ac2.authenticate("master-secret")
            self.assertTrue(auth_admin.ok)
            self.assertEqual(auth_admin.principal.role, "admin")
            self.assertEqual(auth_admin.principal.max_lanes, 8)

            # Invalid token rejected with 4401
            bad = ac2.authenticate("wrong-code")
            self.assertFalse(bad.ok)
            self.assertEqual(bad.reason_code, "invalid")
            self.assertEqual(bad.ws_close_code, 4401)

            # Expired invite rejected with 4403
            future_check = ac2.authenticate(code, now=rec["expires_at"] + 10.0)
            self.assertFalse(future_check.ok)
            self.assertEqual(future_check.reason_code, "expired")
            self.assertEqual(future_check.ws_close_code, 4403)

            # Revoke via ac1 -> ac2 immediately rejects on next auth
            self.assertEqual(ac1.revoke_invite("alice"), 1)
            revoked = ac2.authenticate(code)
            self.assertFalse(revoked.ok)
            self.assertEqual(revoked.reason_code, "revoked")
            self.assertEqual(revoked.ws_close_code, 4403)

    def test_session_admission_rpm_and_daily_quota_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ac = AccessController(master_token="owner", invite_file=Path(td) / "invites.json", max_concurrent_sessions=3)
            r_a = ac.create_invite(label="u1", max_sessions=2, rpm_limit=2, daily_quota=3)
            r_b = ac.create_invite(label="u2", max_sessions=2, rpm_limit=5, daily_quota=10)
            pa = ac.authenticate(r_a["code"]).principal
            pb = ac.authenticate(r_b["code"]).principal

            # Per-user max_sessions=2 enforced
            self.assertTrue(ac.try_open_session(pa, "s1")[0])
            self.assertTrue(ac.try_open_session(pa, "s2")[0])
            self.assertFalse(ac.try_open_session(pa, "s3")[0])

            # Global max_concurrent_sessions=3 enforced
            self.assertTrue(ac.try_open_session(pb, "s4")[0])
            self.assertFalse(ac.try_open_session(pb, "s5")[0])
            ac.close_session("s1")
            self.assertTrue(ac.try_open_session(pb, "s5")[0])

            # RPM sliding window (2/min) & daily quota (3/day)
            t0 = 1_700_000_000.0
            self.assertTrue(ac.check_and_consume_vlm_quota(pa, now=t0)[0])
            self.assertTrue(ac.check_and_consume_vlm_quota(pa, now=t0 + 5)[0])
            ok_rpm, msg_rpm = ac.check_and_consume_vlm_quota(pa, now=t0 + 10)
            self.assertFalse(ok_rpm)
            self.assertIn("频率", msg_rpm)

            # After 61 seconds RPM resets, 3rd call succeeds, 4th hits daily_quota=3
            self.assertTrue(ac.check_and_consume_vlm_quota(pa, now=t0 + 65)[0])
            ok_day, msg_day = ac.check_and_consume_vlm_quota(pa, now=t0 + 70)
            self.assertFalse(ok_day)
            self.assertIn("今日体验额度", msg_day)


    def test_damaged_invite_file_fails_closed_not_local_dev_admin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            inv_path = Path(td) / "invites.json"
            # One valid invite, one with a damaged expiry, one revoked with a
            # string "false" (hand-edited JSON): the valid one still loads,
            # the damaged one is skipped, the revoked one stays revoked.
            inv_path.write_text(json.dumps({"invites": [
                {"code": "good-code", "user_id": "alice", "label": "alice", "enabled": True},
                {"code": "bad-expiry", "user_id": "bob", "label": "bob", "expires_at": "next-week"},
                {"code": "nan-expiry", "user_id": "nan", "label": "nan", "expires_at": float("nan")},
                {"code": "bool-expiry", "user_id": "bf", "label": "bf", "expires_at": False},
                {"code": "neg-expiry", "user_id": "neg", "label": "neg", "expires_at": -100},
                {"code": "bool-limits", "user_id": "bl", "label": "bl", "rpm_limit": False, "daily_quota": False},
                {"code": "revoked-code", "user_id": "carol", "label": "carol", "enabled": "false"},
            ]}), encoding="utf-8")
            ac = AccessController(master_token="", invite_file=inv_path)
            self.assertTrue(ac.authenticate("good-code").ok)
            self.assertFalse(ac.authenticate("bad-expiry").ok)
            self.assertFalse(ac.authenticate("nan-expiry").ok)
            self.assertFalse(ac.authenticate("bool-expiry").ok)
            self.assertFalse(ac.authenticate("neg-expiry").ok)
            bool_lim = ac.authenticate("bool-limits")
            self.assertTrue(bool_lim.ok)
            self.assertEqual(bool_lim.principal.rpm_limit, 30)
            self.assertEqual(bool_lim.principal.daily_quota, 300)
            revoked = ac.authenticate("revoked-code")
            self.assertFalse(revoked.ok)
            self.assertEqual(revoked.reason_code, "revoked")

            # A wholly damaged invite file with no master token must deny
            # everyone, not fall back to the local-dev admin principal.
            inv_path.write_text("{not json", encoding="utf-8")
            ac_broken = AccessController(master_token="", invite_file=inv_path)
            denied = ac_broken.authenticate("anything")
            self.assertFalse(denied.ok)
            self.assertIsNone(denied.principal)

            # An existing but empty invite file is still multi-user mode.
            inv_path.write_text(json.dumps({"invites": []}), encoding="utf-8")
            ac_empty = AccessController(master_token="", invite_file=inv_path)
            self.assertFalse(ac_empty.authenticate("anything").ok)

            # No invite file at all keeps the local-dev fallback.
            ac_local = AccessController(master_token="", invite_file=Path(td) / "missing.json")
            local = ac_local.authenticate("")
            self.assertTrue(local.ok)
            self.assertEqual(local.principal.role, "admin")


class GatewayMultiUserApiTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from fastapi.testclient import TestClient
            from server import gateway
        except ModuleNotFoundError as exc:
            self.skipTest(f"Missing server test dependencies: {exc}")
        self.TestClient = TestClient
        self.gateway = gateway
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self._orig_access = gateway._access
        self._orig_token = gateway.LAPTOP_AGENT_TOKEN
        self._orig_admin = gateway.ADMIN_TOKEN
        gateway.LAPTOP_AGENT_TOKEN = "master-beta-admin"
        gateway.ADMIN_TOKEN = "master-beta-admin"
        gateway._access = AccessController(
            master_token="master-beta-admin",
            admin_token="master-beta-admin",
            invite_file=Path(self._td.name) / "invites.json",
            max_concurrent_sessions=4,
        )
        self.addCleanup(self._restore_gateway)

    def _restore_gateway(self) -> None:
        self.gateway._access = self._orig_access
        self.gateway.LAPTOP_AGENT_TOKEN = self._orig_token
        self.gateway.ADMIN_TOKEN = self._orig_admin

    def test_admin_and_beta_verify_endpoints_and_video_ownership_isolation(self) -> None:
        client = self.TestClient(self.gateway.app)

        # Admin endpoint rejects unauthenticated or beta tokens
        r_deny = client.get("/api/admin/status")
        self.assertEqual(r_deny.status_code, 403)

        # Create two testers via admin HTTP API
        admin_hdr = {"Authorization": "Bearer master-beta-admin"}
        r_c1 = client.post("/api/admin/invites", headers=admin_hdr, json={"label": "testerA", "max_lanes": 3, "daily_quota": 50})
        self.assertEqual(r_c1.status_code, 200)
        code_a = r_c1.json()["invite"]["code"]

        r_c2 = client.post("/api/admin/invites", headers=admin_hdr, json={"label": "testerB", "max_lanes": 3, "daily_quota": 50})
        code_b = r_c2.json()["invite"]["code"]

        # Beta tester verifies invite code cleanly via /api/beta/verify
        r_v = client.post("/api/beta/verify", json={"token": code_a})
        self.assertEqual(r_v.status_code, 200)
        vdata = r_v.json()
        self.assertTrue(vdata["ok"])
        self.assertEqual(vdata["user_label"], "testerA")
        self.assertEqual(vdata["quota"]["daily_remaining"], 50)
        self.assertEqual(vdata["quota"]["max_lanes"], 3)

        # Bad code rejected cleanly
        r_bad = client.post("/api/beta/verify", json={"token": "not-a-valid-code"})
        self.assertEqual(r_bad.status_code, 401)
        self.assertFalse(r_bad.json()["ok"])

        # Cross-user /ws/skydive-video isolation: Tester B CANNOT inject win_ctx into Tester A's session!
        with client.websocket_connect(f"/ws/skydive-native?token={code_a}&session=shared-sid") as ws_a:
            ready_a = ws_a.receive_json()
            self.assertEqual(ready_a["type"], "ready")
            self.assertEqual(ready_a["user_label"], "testerA")
            self.assertEqual(ready_a["max_lanes"], 3)
            sid_a = ready_a["session"]

            # Tester A sets own win_ctx via video socket
            with client.websocket_connect(f"/ws/skydive-video?token={code_a}&session={sid_a}") as v_a:
                v_a.send_text(json.dumps({"type": "win_ctx", "win_ctx": {"foreground_title": "A_PRIVATE"}}))
                time.sleep(0.05)

            # Tester B tries to overwrite Tester A's session over /ws/skydive-video -> MUST be ignored!
            with client.websocket_connect(f"/ws/skydive-video?token={code_b}&session={sid_a}") as v_b:
                v_b.send_text(json.dumps({"type": "win_ctx", "win_ctx": {"foreground_title": "B_HIJACKED"}}))
                time.sleep(0.05)

            sess_a = self.gateway._native_sessions.get(sid_a)
            self.assertIsNotNone(sess_a)
            self.assertEqual(sess_a.win_ctx.get("foreground_title"), "A_PRIVATE")

            # Tester B connecting to /ws/skydive-native with same session param gets a DIFFERENT isolated sid!
            with client.websocket_connect(f"/ws/skydive-native?token={code_b}&session={sid_a}") as ws_b:
                ready_b = ws_b.receive_json()
                self.assertNotEqual(ready_b["session"], sid_a)
                self.assertEqual(ready_b["user_label"], "testerB")

        # Revoke testerA and confirm /api/beta/verify returns 403
        r_rev = client.post("/api/admin/invites/revoke", headers=admin_hdr, json={"target": "testerA"})
        self.assertEqual(r_rev.json()["revoked"], 1)
        r_v2 = client.post("/api/beta/verify", json={"token": code_a})
        self.assertEqual(r_v2.status_code, 403)


class BetaOnboardingTests(unittest.TestCase):
    def test_needs_invite_onboarding_detection(self) -> None:
        self.assertTrue(env_config.needs_invite_onboarding("wss://203.0.113.10:8151/ws/skydive-native", "ENTER_YOUR_INVITE_CODE"))
        self.assertTrue(env_config.needs_invite_onboarding("wss://203.0.113.10:8151/ws/skydive-native", ""))
        self.assertFalse(env_config.needs_invite_onboarding("wss://203.0.113.10:8151/ws/skydive-native", "qd-beta-real123"))
        self.assertFalse(env_config.needs_invite_onboarding("ws://127.0.0.1:8151/ws/skydive-native", "ENTER_YOUR_INVITE_CODE"))
        self.assertFalse(env_config.needs_invite_onboarding("wss://YOUR_SERVER_HOST:8151/ws/skydive-native", "ENTER_YOUR_INVITE_CODE"))


@unittest.skipUnless(sys.platform == "win32", "Windows PyQt5 BetaInviteDialog GUI test")
class BetaOnboardingGuiTests(unittest.TestCase):
    def test_onboarding_dialog_verifies_saves_env_and_renders(self) -> None:
        from PyQt5 import QtGui, QtWidgets
        from client.beta_onboarding import BetaInviteDialog

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            with patch("client.beta_onboarding.probe_gateway", return_value=env_config.ProbeStatus(True, "网关已连通", "v5.4.0 · 在线 1/32")):
                dlg = BetaInviteDialog("wss://203.0.113.10:8151/ws/skydive-native", env_path=env_file)
                dlg.ed_code.setText("qd-beta-alice-999")
                dlg._on_verify_done(
                    "qd-beta-alice-999",
                    {
                        "ok": True,
                        "message": "验证通过，欢迎体验「alice」！",
                        "user_label": "alice",
                        "quota": {"max_lanes": 4, "daily_remaining": 300, "expires_at": 0},
                    },
                )
                self.assertEqual(dlg.activated_token, "qd-beta-alice-999")
                saved = env_config.read_env_file(env_file)
                self.assertEqual(saved["QWENDIVE_TOKEN"], "qd-beta-alice-999")
                self.assertEqual(saved["QWENDIVE_MAX_LANES"], "4")
                pix = QtGui.QPixmap(dlg.size())
                dlg.render(pix)
                self.assertFalse(pix.isNull())
                dlg.close()
                qapp.processEvents()
