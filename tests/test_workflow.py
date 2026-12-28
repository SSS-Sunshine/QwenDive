"""Regression tests for desktop configuration, dispatch and approvals."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from client.config import ROOT, resolve_models_dir, resolve_profile_dir
from client.subtask_runner import _build_subtask_argv
from server.approval import contains_sensitive_command, voice_decision


class ApprovalTests(unittest.TestCase):
    def test_only_standalone_replies_grant_approval(self):
        for reply in ("确认执行。", "好！", " YES "):
            self.assertIs(voice_decision(reply), True)
        for reply in ("不要执行", "不可以", "不行", "不同意", "取消"):
            self.assertIs(voice_decision(reply), False)
        for reply in ("执行什么？", "好像有问题", "yesterday", "可以吗？"):
            self.assertIsNone(voice_decision(reply))

    def test_mixed_batch_checks_every_command(self):
        actions = [{"act": "click"}, {"act": "bg_subtask", "cmd": "Get-Date"}]
        self.assertFalse(contains_sensitive_command(actions))
        actions.append({"act": "bg_subtask", "cmd": "Restart-Computer"})
        self.assertTrue(contains_sensitive_command(actions))

    def test_linux_destructive_commands_require_approval(self):
        self.assertFalse(contains_sensitive_command([{"act": "bg_subtask", "cmd": "git status && ls -la"}]))
        for dangerous in ("sudo apt remove x", "rm -rf /tmp/foo", "pkill -9 python", "systemctl stop ssh"):
            self.assertTrue(contains_sensitive_command([{"act": "bg_subtask", "cmd": dangerous}]), dangerous)


class ConfigTests(unittest.TestCase):
    def test_relative_paths_are_checkout_relative(self):
        for value, expected in (("", "client/models"), ("custom", "custom")):
            with patch.dict(os.environ, QWENDIVE_MODELS_DIR=value):
                self.assertEqual(resolve_models_dir(), ROOT / expected)

    def test_absolute_path_is_preserved(self):
        path = Path.home() / "models"
        with patch.dict(os.environ, QWENDIVE_MODELS_DIR=str(path)):
            self.assertEqual(resolve_models_dir(), path)

    def test_profile_dir_defaults_and_overrides(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QWENDIVE_PROFILE_DIR", None)
            self.assertEqual(resolve_profile_dir(), Path.home() / ".qwendive")
        custom = Path.home() / "Data" / "qwendive_client" / "profile"
        with patch.dict(os.environ, QWENDIVE_PROFILE_DIR=str(custom)):
            self.assertEqual(resolve_profile_dir(), custom)


@unittest.skipIf(sys.platform == "win32", "Linux bwrap & shortcut APIs")
class LinuxIsolationTests(unittest.TestCase):
    def test_subtask_uses_bwrap_sandbox_when_available(self):
        with patch("shutil.which", return_value="/usr/bin/bwrap"), patch("client.subtask_runner._can_use_bwrap", return_value=True):
            argv = _build_subtask_argv("ls -la", "/tmp")
            self.assertEqual(argv[0], "/usr/bin/bwrap")
            self.assertIn("--unshare-pid", argv)
            self.assertIn("--tmpfs", argv)
            self.assertEqual(argv[-3:], ["bash", "-lc", "ls -la"])

    def test_linux_meta_key_mapped_to_super(self):
        from client.linux_x11 import KEYSYM_NAME_MAP

        self.assertEqual(KEYSYM_NAME_MAP["meta"], "Super_L")
        self.assertEqual(KEYSYM_NAME_MAP["super"], "Super_L")

    def test_linux_unicode_uses_clipboard_without_keymap_mutation(self):
        from client import linux_x11

        pasted = []
        hotkeys = []
        linux_x11.register_clipboard_setter(pasted.append)
        try:
            with patch.object(linux_x11, "_is_terminal_focused", return_value=False), \
                 patch.object(linux_x11, "press_hotkey", side_effect=hotkeys.append):
                linux_x11.type_unicode_direct("UMI电机")
            self.assertEqual(pasted, ["UMI电机"])
            self.assertEqual(hotkeys, [["ctrl", "v"]])
        finally:
            linux_x11.register_clipboard_setter(None)

    def test_linux_known_app_and_url_launcher(self):
        from client.local_shortcuts import launch_known_app

        with patch("subprocess.Popen") as spawn, patch("shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b in ("xdg-open", "gnome-calculator") else None):
            self.assertTrue(launch_known_app("计算器"))
            self.assertEqual(spawn.call_args.args[0], ["gnome-calculator"])
            self.assertTrue(launch_known_app("https://github.com"))
            self.assertEqual(spawn.call_args.args[0], ["/usr/bin/xdg-open", "https://github.com"])
            self.assertFalse(launch_known_app("nonexistent_app"))


@unittest.skipUnless(sys.platform == "win32", "Windows shortcut APIs")
class LauncherTests(unittest.TestCase):
    def test_known_apps_and_focus_fallback(self):
        from client.local_shortcuts import launch_known_app

        with patch("subprocess.Popen") as spawn, patch("os.startfile") as start:
            self.assertTrue(launch_known_app("计算器"))
            self.assertEqual(spawn.call_args.args[0], ["calc.exe"])
            self.assertTrue(launch_known_app("settings"))
            start.assert_called_once_with("ms-settings:")
            self.assertFalse(launch_known_app("unknown window"))
            spawn.assert_called_once()
