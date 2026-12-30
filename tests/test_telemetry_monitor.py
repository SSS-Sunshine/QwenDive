"""Tests for server-side conversation telemetry, real-time pain-point detection, log import, and Admin Monitor APIs."""
from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.telemetry import TelemetryStore, detect_pain_points
from server.pain_miner import mine_pain_points


class PainPointDetectionTests(unittest.TestCase):
    def test_detects_real_world_user_pain_patterns(self) -> None:
        # 1. User anger / profanity
        tags, score, reason = detect_pain_points({"event_type": "asr", "asr_text": "太难用了啊，这破玩意儿怎么又点错了。"})
        self.assertIn("anger_profanity", tags)
        self.assertEqual(score, 100)
        self.assertTrue(reason)

        # 2. Local shortcut misfiring on a complaint / state statement
        tags2, score2, _ = detect_pain_points({
            "event_type": "turn_step",
            "track": "local",
            "asr_text": "现在搜索框还是空的。",
            "step": 1,
            "done": True,
        })
        self.assertIn("local_shortcut_misfire", tags2)
        self.assertGreaterEqual(score2, 85)

        # 3. Multi-step spin loop on zero-UIA game/canvas window
        tags3, score3, _ = detect_pain_points({
            "event_type": "turn_step",
            "track": "plan",
            "asr_text": "帮我继续操作当前关卡。",
            "step": 6,
            "done": False,
            "uia_count": 0,
        })
        self.assertIn("step_spin_loop", tags3)
        self.assertGreaterEqual(score3, 80)

        # 4. Self-verify failure
        tags4, score4, _ = detect_pain_points({
            "event_type": "self_verify",
            "self_verify_ok": False,
            "self_verify_msg": "页面显示旧内容，目标输入未生效",
        })
        self.assertIn("self_verify_fail", tags4)
        self.assertGreaterEqual(score4, 70)

        # 5. Clean normal turn produces zero pain
        tags5, score5, _ = detect_pain_points({
            "event_type": "turn_step",
            "track": "fast",
            "asr_text": "打开记事本",
            "step": 1,
            "done": True,
            "exec_ok": True,
            "llm_ms": 600,
            "exec_ms": 200,
            "uia_count": 15,
        })
        self.assertEqual(tags5, [])
        self.assertEqual(score5, 0)


class TelemetryStoreAndLogImportTests(unittest.TestCase):
    def test_record_query_summary_and_log_backfill(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TelemetryStore(enabled=True, base_dir=td)
            try:
                store.record("session_open", user_label="demo-01", session_id="s1")
                store.record("asr", user_label="demo-01", session_id="s1", asr_text="这玩意真难用。", asr_ms=30.0, vp_zone="owner", vp_score=0.8)
                store.record("turn_step", user_label="demo-01", session_id="s1", turn_id=1, step=1, track="local", asr_text="现在搜索框还是空的。", done=True, exec_ok=True, llm_ms=0, exec_ms=700, uia_count=60)
                store.record("self_verify", user_label="demo-01", session_id="s1", turn_id=1, step=1, self_verify_ok=False, self_verify_msg="未生效")

                s = store.summary(hours=24)
                self.assertEqual(s["unique_users"], 1)
                self.assertEqual(s["utterances"], 1)
                self.assertEqual(s["anger_events"], 1)
                self.assertGreaterEqual(s["pain_events"], 3)
                self.assertEqual(s["self_verify_pass_rate_pct"], 0.0)

                # Test idempotent legacy log import
                log_file = Path(td) / "legacy.log"
                log_file.write_text(
                    "[SESSION-OPEN] user=demo-02(beta) sid=s-log active=1/32\n"
                    "[EDGE-ASR] 40.0ms vp=owner(0.75) aed=['Speech'] ink=False text='太难使了，这破玩意儿。'\n"
                    "[TURN 5.6 PLAN] frame=10ms llm=1200ms exec=900ms uia=0 done=False h264_rx=50 err=0 req='继续帮我操作一下。'\n"
                    "[SELF-VERIFY 5.6] ok=False msg='未触发'\n"
                    "[SESSION-CLOSE] user=demo-02 sid=s-log active=0/32\n",
                    encoding="utf-8",
                )
                n1 = store.import_gateway_log(log_file)
                self.assertEqual(n1, 5)
                # Importing a second time deduplicates cleanly
                store.import_gateway_log(log_file)
                s2 = store.summary(hours=24)
                self.assertEqual(s2["total_events"], 9)

                # Rule-based fallback pain miner when LLM is unreachable
                rep = mine_pain_points(store, hours=24, vlm_url="http://127.0.0.1:1/v1", timeout_s=0.5)
                self.assertIn("痛点", rep["report_md"])
                self.assertEqual(len(store.list_reports()), 1)
            finally:
                store.close()


class GatewayTelemetryAdminEndpointsTests(unittest.TestCase):
    def test_admin_monitor_and_telemetry_apis_require_auth(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"QWENDIVE_TOKEN": "master-secret", "QWENDIVE_CPU_GATEWAY": "1"}):
                gw = importlib.import_module("server.gateway")
                old_tok = gw.LAPTOP_AGENT_TOKEN
                old_adm = gw.ADMIN_TOKEN
                old_en = gw._telemetry.enabled
                old_dir = gw._telemetry.base_dir
                old_db = gw._telemetry.db_path
                try:
                    gw.LAPTOP_AGENT_TOKEN = "master-secret"
                    gw.ADMIN_TOKEN = "master-secret"
                    gw._telemetry.close()
                    gw._telemetry.enabled = True
                    gw._telemetry.base_dir = Path(td)
                    gw._telemetry.db_path = Path(td) / "telemetry.db"
                    gw._telemetry.record("asr", user_label="pub-01", session_id="s-api", asr_text="太笨了点错了")

                    client = TestClient(gw.app)
                    # HTML dashboard serves cleanly (data APIs still locked behind Bearer auth)
                    r_html = client.get("/admin/monitor")
                    self.assertEqual(r_html.status_code, 200)
                    self.assertIn("QwenDive", r_html.text)

                    # Unauthenticated API call blocked
                    self.assertEqual(client.get("/api/admin/telemetry/summary").status_code, 403)

                    # Authenticated admin call succeeds
                    hdr = {"Authorization": "Bearer master-secret"}
                    r_sum = client.get("/api/admin/telemetry/summary?hours=24", headers=hdr)
                    self.assertEqual(r_sum.status_code, 200)
                    self.assertEqual(r_sum.json()["anger_events"], 1)

                    r_evs = client.get("/api/admin/telemetry/events?pain_only=1", headers=hdr)
                    self.assertEqual(r_evs.status_code, 200)
                    self.assertEqual(len(r_evs.json()["events"]), 1)
                finally:
                    gw._telemetry.close()
                    gw._telemetry.enabled = old_en
                    gw._telemetry.base_dir = old_dir
                    gw._telemetry.db_path = old_db
                    gw.LAPTOP_AGENT_TOKEN = old_tok
                    gw.ADMIN_TOKEN = old_adm
