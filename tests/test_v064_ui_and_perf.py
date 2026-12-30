"""Tests for v0.6.4 UX & concurrency polish:
  1. ZH / EN i18n toggle on Page 1 (Console, Onboarding, Settings) persisted via QWENDIVE_LANG
  2. Non-blocking UpdateReadyBanner launching state (prevents UI freeze when clicking Update)
  3. 16-thread parallel unpacker default in scripts/build_beta_client.py
  4. Default max 8 concurrent lanes & 8 sessions in AccessController & env_config
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from client.env_config import DEFAULT_VALUES, MANAGED_KEYS, load_effective_settings
from client.i18n import get_lang, reset_lang_cache, set_lang, subscribe_lang, toggle_lang, tr, unsubscribe_lang
from server.access_control import AccessController


class BilingualI18nTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = os.environ.pop("QWENDIVE_LANG", None)
        reset_lang_cache()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("QWENDIVE_LANG", None)
        else:
            os.environ["QWENDIVE_LANG"] = self._old_env
        reset_lang_cache()

    def test_lang_key_managed_and_persists_to_env(self) -> None:
        self.assertIn("QWENDIVE_LANG", MANAGED_KEYS)
        self.assertEqual(DEFAULT_VALUES["QWENDIVE_LANG"], "en")
        with tempfile.TemporaryDirectory() as td:
            env_p = Path(td) / ".env"
            seen: list[str] = []
            subscribe_lang(seen.append)
            try:
                # Default is English; button offers one-click switch to Chinese
                self.assertEqual(get_lang(env_p), "en")
                self.assertIn("Wake", tr("console.btn_wake"))
                self.assertEqual(tr("lang.toggle"), "🌐 中文")

                nxt = toggle_lang(persist=True, env_path=env_p)
                self.assertEqual(nxt, "zh")
                self.assertEqual(seen, ["zh"])
                self.assertIn("唤醒", tr("console.btn_wake"))
                self.assertEqual(tr("lang.toggle"), "🌐 EN")

                # Re-read from fresh cache backed by .env
                os.environ.pop("QWENDIVE_LANG", None)
                reset_lang_cache()
                self.assertEqual(load_effective_settings(env_p)["QWENDIVE_LANG"], "zh")
                self.assertEqual(get_lang(env_p), "zh")

                set_lang("en", persist=True, env_path=env_p)
                self.assertEqual(get_lang(env_p), "en")
            finally:
                unsubscribe_lang(seen.append)


class ConcurrencyAndUnpackerDefaultsTests(unittest.TestCase):
    def test_access_controller_defaults_to_8_lanes_and_8_sessions(self) -> None:
        old_lanes = os.environ.pop("QWENDIVE_USER_MAX_LANES", None)
        try:
            with tempfile.TemporaryDirectory() as td:
                ac = AccessController(master_token="adm", invite_file=Path(td) / "invites.json")
                self.assertEqual(ac.default_user_max_lanes, 8)
                rec = ac.create_invite(label="tester-1")
                self.assertEqual(rec["max_lanes"], 8)
                self.assertEqual(rec["max_sessions"], 8)
        finally:
            if old_lanes is not None:
                os.environ["QWENDIVE_USER_MAX_LANES"] = old_lanes

    def test_build_script_defaults_to_16_install_threads(self) -> None:
        import inspect
        import scripts.build_beta_client as bbc

        sig_pkg = inspect.signature(bbc.build_beta_package)
        sig_inno = inspect.signature(bbc._build_inno_setup_exe)
        self.assertEqual(sig_pkg.parameters["install_threads"].default, 16)
        self.assertEqual(sig_inno.parameters["install_threads"].default, 16)
        src = Path(bbc.__file__).read_text(encoding="utf-8")
        self.assertIn("int threads = 16;", src)
        self.assertIn("new Thread(", src)


if __name__ == "__main__":
    unittest.main()
