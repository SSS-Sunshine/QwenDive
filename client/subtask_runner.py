"""QwenDive P2 — Async Background Sub-Task & Safe Local Shell/CLI Executor (Planning Mode).

Allows QwenDive to handle complex engineering / file / diagnostic tasks in the background
WITHOUT stealing the user's mouse or blocking ongoing voice conversation:
  - Read-only / safe diagnostic PowerShell & Python tasks run immediately asynchronously
  - The gateway checks batches for sensitive commands before dispatch
  - Streams concise summary back to QwenDive console + optional voice notification when finished!
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

MAC_DIAGNOSTICS = {
    "sw_vers": ["/usr/bin/sw_vers"],
    "uname -m": ["/usr/bin/uname", "-m"],
    "df -h": ["/bin/df", "-h"],
    "uptime": ["/usr/bin/uptime"],
}


_BWRAP_OK: bool | None = None


def _can_use_bwrap(bwrap_bin: str) -> bool:
    global _BWRAP_OK
    if _BWRAP_OK is None:
        try:
            r = subprocess.run(
                [bwrap_bin, "--ro-bind", "/", "/", "--", "true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            _BWRAP_OK = r.returncode == 0
        except Exception:
            _BWRAP_OK = False
    return _BWRAP_OK


def _build_subtask_argv(command: str, cwd: str, *, force_bwrap_check: bool = True) -> list[str]:
    if sys.platform == "darwin":
        return MAC_DIAGNOSTICS[command]
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-Command", command]

    bwrap = shutil.which("bwrap")
    if bwrap and os.environ.get("QWENDIVE_UNSANDBOXED_SUBTASKS", "0") != "1":
        if (not force_bwrap_check) or _can_use_bwrap(bwrap):
            home = str(Path.home())
            real_cwd = os.path.realpath(cwd)
            return [
                bwrap,
                "--ro-bind", "/usr", "/usr",
                "--ro-bind", "/bin", "/bin",
                "--ro-bind", "/lib", "/lib",
                "--ro-bind-try", "/lib64", "/lib64",
                "--ro-bind-try", "/etc/alternatives", "/etc/alternatives",
                "--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf",
                "--ro-bind-try", "/etc/ssl", "/etc/ssl",
                "--ro-bind-try", "/etc/localtime", "/etc/localtime",
                "--proc", "/proc",
                "--dev", "/dev",
                "--tmpfs", "/tmp",
                "--tmpfs", home,
                "--ro-bind", real_cwd, real_cwd,
                "--chdir", real_cwd,
                "--unshare-pid",
                "--die-with-parent",
                "bash", "-lc", command,
            ]
    return ["bash", "-lc", command]

class BackgroundSubtaskRunner:
    def __init__(self, on_done_cb: Callable[[str, str, bool, str], None]):
        """`on_done_cb(task_id, title, ok, summary_text)` called when background task finishes."""
        self._on_done = on_done_cb
        self._lock = threading.Lock()
        self._active: dict[str, subprocess.Popen] = {}

    def submit_shell(self, title: str, command: str, cwd: str | None = None, timeout_s: int = 35) -> str:
        if sys.platform == "darwin" and command not in MAC_DIAGNOSTICS:
            raise ValueError("Mac 后台任务只支持 sw_vers、uname -m、df -h 和 uptime")
        task_id = uuid.uuid4().hex[:8]
        t = threading.Thread(
            target=self._run_worker,
            args=(task_id, title, command, cwd or os.getcwd(), timeout_s),
            daemon=True,
        )
        t.start()
        return task_id

    def _run_worker(self, task_id: str, title: str, command: str, cwd: str, timeout_s: int) -> None:
        if os.environ.get("QWENDIVE_DISABLE_SUBTASKS", "0") == "1":
            self._on_done(task_id, title, False, "后台Shell子任务已被策略禁用(QWENDIVE_DISABLE_SUBTASKS=1)")
            return
        t0 = time.perf_counter()
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            allowed_cwd = os.environ.get("QWENDIVE_SUBTASK_DIR") or cwd
            argv = _build_subtask_argv(command, allowed_cwd)
            env = os.environ.copy()
            if sys.platform.startswith("linux") and argv and os.path.basename(argv[0]) != "bwrap":
                profile_base = os.environ.get("QWENDIVE_PROFILE_DIR") or str(Path.home() / ".qwendive")
                iso_home = os.path.join(profile_base, "subtask_home")
                os.makedirs(iso_home, mode=0o700, exist_ok=True)
                env["HOME"] = iso_home
                env.pop("SSH_AUTH_SOCK", None)
            proc = subprocess.Popen(
                argv,
                cwd=allowed_cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            with self._lock:
                self._active[task_id] = proc
            try:
                out, err = proc.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                self._on_done(task_id, title, False, f"后台任务超时({timeout_s}s)")
                return
            finally:
                with self._lock:
                    self._active.pop(task_id, None)

            dt_ms = (time.perf_counter() - t0) * 1000.0
            combined = (out.strip() or err.strip() or "(无输出)")
            lines = [ln for ln in combined.splitlines() if ln.strip()]
            preview = "\n".join(lines[:10])[:600]
            ok = proc.returncode == 0
            self._on_done(task_id, title, ok, f"[{dt_ms:.0f}ms rc={proc.returncode}]\n{preview}")
        except Exception as e:
            self._on_done(task_id, title, False, f"后台任务异常: {e}")

    def cancel_all(self) -> None:
        with self._lock:
            procs = list(self._active.values())
            self._active.clear()
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
