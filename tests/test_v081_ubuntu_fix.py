"""Regression tests for Ubuntu 20.04/22.04/24.04+ .deb startup & packaging root causes."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import client.env_config as env_config

ROOT = Path(__file__).resolve().parent.parent


class TestUbuntuStartupAndPackagingFix(unittest.TestCase):
    def test_qwendive_app_guards_win_ocr_and_sounddevice_on_linux(self):
        src = (ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertIn("class _NullScreenOCR", src)
        self.assertIn("if IS_WIN:\n    from win_ocr import WIN_OCR", src)
        self.assertIn("_SD_IMPORT_ERR", src)
        self.assertIn("if IS_WIN:\n        threading.Thread(target=WIN_OCR._ensure_started", src)

    def test_readonly_install_inherits_bundled_env_under_user_env(self):
        with tempfile.TemporaryDirectory() as td:
            root_dir = Path(td) / "opt_qwendive"
            user_dir = Path(td) / "home_qwendive"
            root_dir.mkdir()
            user_dir.mkdir()
            (root_dir / ".env").write_text(
                "QWENDIVE_SERVER=wss://example.com:8151/ws/skydive-native\n"
                "QWENDIVE_TOKEN=ENTER_YOUR_INVITE_CODE\n"
                "QWENDIVE_MAX_LANES=8\n",
                encoding="utf-8",
            )
            (root_dir / ".env.example").write_text(
                "QWENDIVE_SERVER=wss://YOUR_SERVER_HOST:8151/ws/skydive-native\n"
                "QWENDIVE_TOKEN=change-me-to-a-strong-token\n",
                encoding="utf-8",
            )
            user_env = user_dir / ".env"
            with (
                patch.object(env_config, "ROOT", root_dir),
                patch.object(env_config, "DEFAULT_ENV_PATH", user_env),
                patch.object(env_config, "DEFAULT_TEMPLATE_PATH", root_dir / ".env.example"),
            ):
                # First run (user ~/.qwendive/.env does not exist yet): must inherit bundled /opt/qwendive/.env!
                cfg1 = env_config.load_effective_settings()
                self.assertEqual(cfg1["QWENDIVE_SERVER"], "wss://example.com:8151/ws/skydive-native")
                self.assertEqual(cfg1["QWENDIVE_TOKEN"], "ENTER_YOUR_INVITE_CODE")

                # First-run save_env_file (e.g. invite activation or language toggle) MUST seed from bundled .env,
                # NOT overwrite QWENDIVE_SERVER with YOUR_SERVER_HOST from .env.example!
                saved_path, changed = env_config.save_env_file({"QWENDIVE_TOKEN": "qd-user-activated"})
                self.assertEqual(saved_path, user_env)
                self.assertIn("QWENDIVE_TOKEN", changed)
                cfg2 = env_config.load_effective_settings()
                self.assertEqual(cfg2["QWENDIVE_SERVER"], "wss://example.com:8151/ws/skydive-native")
                self.assertEqual(cfg2["QWENDIVE_TOKEN"], "qd-user-activated")

    def test_ubuntu_deb_script_has_complete_qt5_xcb_deps_and_wayland_guard(self):
        sh = (ROOT / "scripts" / "build_beta_ubuntu.sh").read_text(encoding="utf-8")
        # Must include all libqxcb.so runtime deps for Ubuntu 20.04/22.04/24.04
        for pkg in (
            "libportaudio2",
            "libgl1",
            "libdbus-1-3",
            "libxcb-xinerama0",
            "libxcb-icccm4",
            "libxcb-image0",
            "libxcb-keysyms1",
            "libxcb-randr0",
            "libxcb-render-util0",
            "libxcb-shape0",
            "libxcb-xfixes0",
            "libxcb-xkb1",
            "libxcb-util1",
            "libxkbcommon-x11-0",
        ):
            self.assertIn(pkg, sh, f"Missing Ubuntu Qt5/xcb package dependency: {pkg}")
        self.assertIn("QT_QPA_PLATFORM=xcb", sh)
        self.assertIn("unset PYTHONHOME QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH", sh)
        self.assertIn("DEBIAN/postinst", sh)
        self.assertIn("launch.log", sh)
        self.assertIn("zenity --error", sh)


if __name__ == "__main__":
    unittest.main()
