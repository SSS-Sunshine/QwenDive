"""Regression tests for v0.7.4 / Gateway v5.7.4 multi-model support (Muse-Glimmer-1.5-30B-FP8 default + selectable)."""
from __future__ import annotations

import unittest
from pathlib import Path

from client.env_config import DEFAULT_VALUES, PRESETS
from client.version import APP_VERSION
from server import gateway
from server.llm_backend import (
    build_chat_payload,
    is_muse_glimmer_model,
    parse_model_registry,
    reset_capabilities,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


class MultiModelBackendTests(unittest.TestCase):
    def setUp(self):
        reset_capabilities()

    def test_muse_glimmer_payload_maps_none_to_low_and_preserves_qwen4(self):
        self.assertTrue(is_muse_glimmer_model("Muse-Glimmer-1.5-30B-FP8"))
        self.assertTrue(is_muse_glimmer_model("muse_glimmer-1.5"))
        self.assertFalse(is_muse_glimmer_model("Qwen4-35B-A3B-FP8"))

        # Muse-Glimmer MUST map effort="none" -> "low" (never "none", which fails Jinja template)
        p_muse = build_chat_payload(
            "http://127.0.0.1:8148/v1",
            "Muse-Glimmer-1.5-30B-FP8",
            [{"role": "user", "content": "hi"}],
            max_tokens=460,
            stream=True,
            schema_name="qwendive_step",
            schema={"type": "object"},
            api_style="vllm",
            reasoning_effort="none",
        )
        self.assertEqual(p_muse["reasoning_effort"], "low")
        self.assertEqual(p_muse["chat_template_kwargs"], {"reasoning_effort": "low"})
        self.assertGreaterEqual(p_muse["max_tokens"], 1024)

        # Qwen4 keeps existing fast no-thinking payload unchanged
        p_q4 = build_chat_payload(
            "http://127.0.0.1:8145/v1",
            "Qwen4-35B-A3B-FP8",
            [{"role": "user", "content": "hi"}],
            max_tokens=460,
            stream=True,
            api_style="vllm",
            reasoning_effort="none",
        )
        self.assertEqual(p_q4["reasoning_effort"], "none")
        self.assertEqual(p_q4["chat_template_kwargs"], {"enable_thinking": False})

    def test_parse_model_registry_keeps_default_first_and_parses_multi_urls(self):
        raw = "Muse-Glimmer-1.5-30B-FP8=http://127.0.0.1:8148/v1,http://127.0.0.1:8149/v1;Qwen4-35B-A3B-FP8=http://127.0.0.1:8145/v1"
        models, mapping = parse_model_registry(raw, "Muse-Glimmer-1.5-30B-FP8", ["http://127.0.0.1:8148/v1"])
        self.assertEqual(models, ["Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8"])
        self.assertEqual(mapping["Muse-Glimmer-1.5-30B-FP8"], ["http://127.0.0.1:8148/v1", "http://127.0.0.1:8149/v1"])
        self.assertEqual(mapping["Qwen4-35B-A3B-FP8"], ["http://127.0.0.1:8145/v1"])

        # Empty registry falls back cleanly to single default model
        m2, map2 = parse_model_registry("", "Muse-Glimmer-1.5-30B-FP8", ["http://127.0.0.1:8148/v1"])
        self.assertEqual(m2, ["Muse-Glimmer-1.5-30B-FP8"])
        self.assertEqual(map2["Muse-Glimmer-1.5-30B-FP8"], ["http://127.0.0.1:8148/v1"])

    def test_defaults_and_ui_expose_muse_glimmer_as_default_and_selectable(self):
        self.assertGreaterEqual(tuple(int(x) for x in APP_VERSION.split(".")[:3]), (0, 7, 4))
        self.assertEqual(DEFAULT_VALUES["QWENDIVE_VLLM_MODEL"], "Muse-Glimmer-1.5-30B-FP8")
        self.assertEqual(PRESETS["remote_gpu"]["values"]["QWENDIVE_VLLM_MODEL"], "Muse-Glimmer-1.5-30B-FP8")
        self.assertIn("Muse-Glimmer-1.5-30B-FP8", PRESETS["remote_gpu"]["suggested_models"])
        self.assertIn("Qwen4-35B-A3B-FP8", PRESETS["remote_gpu"]["suggested_models"])

        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version":\s*"5\.(?:7\.[4-9]\d*|[89]\.\d+)"')
        self.assertIn('"available_models"', gw_src)
        self.assertIn('"model_changed"', gw_src)

        app_src = (REPO_ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertIn("btn_comp_model", app_src)
        self.assertIn("_select_model", app_src)
        self.assertIn("Muse-Glimmer-1.5-30B-FP8", app_src)

        and_cfg = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "AppConfig.kt").read_text(encoding="utf-8")
        self.assertIn('DEFAULT_MODEL = "Muse-Glimmer-1.5-30B-FP8"', and_cfg)
        self.assertIn("Qwen4-35B-A3B-FP8", and_cfg)

    def test_gateway_resolve_model_pool_case_insensitive_and_fallback(self):
        m, pool = gateway._resolve_model_pool(None)
        self.assertEqual(m, gateway.SYSTEM2_MODEL)
        self.assertIs(pool, gateway._vllm_pool)
        m2, pool2 = gateway._resolve_model_pool(gateway.SYSTEM2_MODEL.lower())
        self.assertEqual(m2, gateway.SYSTEM2_MODEL)
        self.assertIs(pool2, gateway._vllm_pool)

    def test_settings_manual_check_updates_and_stale_manifest_github_fallback(self):
        from unittest.mock import patch
        from client import auto_updater

        ui_src = (REPO_ROOT / "client" / "settings_ui.py").read_text(encoding="utf-8")
        self.assertIn("btn_check_upd", ui_src)
        self.assertIn("_ManualUpdateWorker", ui_src)
        and_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "MainActivity.kt").read_text(encoding="utf-8")
        self.assertIn("btnCheckUpd", and_src)
        self.assertIn("manualCheckUpdate", and_src)

        # If gateway returns stale version == current_version, fetch_latest_manifest MUST check GitHub Releases too!
        gw_stale = {"version": "0.7.2", "platforms": {"windows_setup": {"url": "https://x/072.exe", "filename": "072.exe"}}}
        gh_newer = {
            "tag_name": "v0.7.4",
            "body": "New release",
            "assets": [{"name": "QwenDive-Beta-Setup-v0.7.4-Win64.exe", "browser_download_url": "https://gh/074.exe", "size": 1234}],
        }
        with patch.object(auto_updater, "_http_get_json", side_effect=[gw_stale, gh_newer]):
            res = auto_updater.fetch_latest_manifest("wss://example.com:8151/ws/skydive-native", current_version="0.7.2")
        self.assertIsNotNone(res)
        self.assertEqual(res["version"], "0.7.4")
        self.assertEqual(res["source"], "github")

    def test_vllm_pool_failover_skips_unhealthy_replica_and_recovers(self):
        from server.duplex_lanes import VllmBackendPool

        pool = VllmBackendPool(["http://127.0.0.1:8148/v1", "http://127.0.0.1:8149/v1"])
        u1 = pool.acquire()
        self.assertEqual(u1, "http://127.0.0.1:8148/v1")
        pool.mark_unhealthy(u1, cooldown_s=30.0)
        pool.release(u1)

        # Subsequent acquires MUST avoid cooling-down 8148 and pick healthy 8149!
        for _ in range(4):
            chosen = pool.acquire()
            self.assertEqual(chosen, "http://127.0.0.1:8149/v1")
            pool.release(chosen)

        # Once marked healthy again, 8148 re-enters round-robin rotation
        pool.mark_healthy(u1)
        picked = set()
        for _ in range(4):
            c = pool.acquire()
            picked.add(c)
            pool.release(c)
        self.assertEqual(picked, {"http://127.0.0.1:8148/v1", "http://127.0.0.1:8149/v1"})

    def test_windows_installer_disables_cancel_during_install(self):
        src = (REPO_ROOT / "scripts" / "build_beta_client.py").read_text(encoding="utf-8")
        self.assertIn("AllowCancelDuringInstall=no", src)
        self.assertIn("WizardForm.CancelButton.Enabled := False;", src)


class MultiReplicaFailoverAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_post_chat_with_fallback_fails_over_on_connect_error(self):
        import httpx
        from unittest.mock import AsyncMock, MagicMock, patch
        from server.duplex_lanes import VllmBackendPool

        pool = VllmBackendPool(["http://127.0.0.1:8148/v1", "http://127.0.0.1:8149/v1"])
        ok_resp = MagicMock(spec=httpx.Response)
        ok_resp.status_code = 200
        ok_resp.raise_for_status = MagicMock()

        called_urls: list[str] = []

        async def _fake_post(url, **kwargs):
            called_urls.append(url)
            if "8148" in url:
                raise httpx.ConnectError("All connection attempts failed")
            return ok_resp

        with patch.object(gateway._http, "post", side_effect=_fake_post):
            first = pool.acquire()
            try:
                res = await gateway._post_chat_with_fallback(
                    first,
                    [{"role": "user", "content": "ping"}],
                    temperature=0.0,
                    max_tokens=32,
                    timeout=5.0,
                    model_name="Muse-Glimmer-1.5-30B-FP8",
                    pool=pool,
                )
            finally:
                pool.release(first)
        self.assertIs(res, ok_resp)
        self.assertEqual(called_urls, ["http://127.0.0.1:8148/v1/chat/completions", "http://127.0.0.1:8149/v1/chat/completions"])
        self.assertFalse(pool.is_healthy("http://127.0.0.1:8148/v1"))
        self.assertTrue(pool.is_healthy("http://127.0.0.1:8149/v1"))


if __name__ == "__main__":
    unittest.main()
