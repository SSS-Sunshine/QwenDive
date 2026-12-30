"""Use the original Qt UI with either the configured WSS gateway or a local model."""
from __future__ import annotations

import os
from pathlib import Path
import ssl
import sys
import tempfile
import threading
from urllib.parse import urlsplit


def run(check: bool, model: bool) -> None:
    from PyQt5 import QtCore, QtGui, QtWidgets
    from client import qwendive_app as qt

    parser = qt.client_parser()
    parser.add_argument("--local", action="store_true", help="运行仓库内置网关与本地 llama.cpp")
    parser.add_argument("--self-test", action="store_true", help="用模拟画面、语音和键鼠验证 WSS")
    parser.add_argument("--model-test", action="store_true", help="自测并加载本机视觉模型")
    args = parser.parse_args()
    # Anyone who named a gateway, or has no local model, uses the upstream client as it is.
    named = "QWENDIVE_SERVER" in os.environ or any(a.startswith("--server") for a in sys.argv)
    has_local_backend = bool(os.environ.get("QWENDIVE_LLAMA") or os.environ.get("QWENDIVE_LOCAL_OPENAI_URL"))
    external = not (args.local or check) and (named or not has_local_backend)
    if args.models_dir:
        os.environ["QWENDIVE_MODELS_DIR"] = args.models_dir
    if args.max_lanes > 0:
        os.environ["QWENDIVE_MAX_LANES"] = str(args.max_lanes)
    if external:
        url = urlsplit(args.server)
        if (url.scheme != "wss" or not url.hostname or url.path.rstrip("/") != "/ws/skydive-native"
                or url.username or url.query or url.fragment):
            parser.error("请指定 wss://HOST:PORT/ws/skydive-native，令牌通过 QWENDIVE_TOKEN 指定")

    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("QwenDive")
    app.setQuitOnLastWindowClosed(False)
    QtGui.QFont.insertSubstitution("Microsoft YaHei UI", "PingFang SC")
    QtGui.QFont.insertSubstitution("Consolas", "Menlo")
    from client.ui_theme import apply_app_font
    apply_app_font(app)
    app.setWindowIcon(qt.make_qwendive_tray_icon())

    if external and not check:
        from client.env_config import needs_invite_onboarding
        if needs_invite_onboarding(args.server, args.token):
            from client.beta_onboarding import BetaInviteDialog
            ob = BetaInviteDialog(args.server)
            if ob.exec_() != QtWidgets.QDialog.Accepted or not ob.activated_token:
                return
            args.server = ob.activated_server or args.server
            args.token = ob.activated_token
            url = urlsplit(args.server)
            ob.deleteLater()

    overlay = qt.QwenDiveOverlay()
    gateway = None
    if external:
        worker = qt.QwenDiveWorker(args.server, args.token, overlay)
        if cert := os.environ.get("QWENDIVE_CA_CERT"):
            # The certificate that start_gateway.sh generates names no host, so trust that exact file instead.
            worker.local_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            worker.local_ssl.check_hostname = False
            worker.local_ssl.load_verify_locations(cert)
    else:
        from macos.qt.local import LocalGateway
        gateway = LocalGateway()
        worker = qt.QwenDiveWorker(gateway.url, gateway.token, overlay)
        worker.local_ssl = gateway.ssl
        gateway.start()
    try:
        worker.speaker.error.connect(worker.sig_log)
        head = qt.QwenDiveHeadUnit(worker, overlay)
        if external:
            head.console.append_log(f"唤醒后向网关 {url.hostname} 发送屏幕、转写、控件和近期记忆摘要。")
            if worker.local_ssl is None:
                head.console.append_log("未校验网关证书，与 Windows 版相同。请只在可信网络使用，或设置 QWENDIVE_CA_CERT。")
        head.console.show()
        if check:
            from macos.qt.check import verify
            verify(app, head, model)
            return
        if os.environ.get("QWENDIVE_AUTO_REQUEST_PERMS", "").strip().lower() in ("1", "true", "yes"):
            def _auto_request_permissions() -> None:
                try:
                    perms = qt.mac.native("permissions") or {}
                    head.console.append_log(
                        f"权限自检：屏幕录制={'已授权' if perms.get('screen') else '未授权'} | "
                        f"辅助功能={'已授权' if perms.get('ax') else '未授权'} | 麦克风={perms.get('mic')}"
                    )
                    if not perms.get("screen"):
                        qt.mac.native("requestScreen")
                    if not perms.get("ax"):
                        qt.mac.native("requestAX")
                    if perms.get("mic") == "notDetermined":
                        qt.mac.native("requestMic")
                except Exception as exc:
                    head.console.append_log(f"自动申请权限异常：{exc}")
            QtCore.QTimer.singleShot(600, _auto_request_permissions)
        threading.Thread(target=qt.WIN_OCR._ensure_started, daemon=True).start()
        worker.start()
        app.aboutToQuit.connect(worker.shutdown)
        if args.wake:
            head.set_session_active(True)
        app.exec_()
    finally:
        if gateway:
            gateway.close()


def main() -> None:
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"
    root = Path(__file__).resolve().parents[2]
    if (root / "qt-deps/libQwenDiveNative.dylib").is_file():
        os.environ["QWENDIVE_NATIVE"] = str(root / "qt-deps/libQwenDiveNative.dylib")
    if (root / "runtime/llama-server").is_file():
        os.environ.setdefault("QWENDIVE_LLAMA", str(root / "runtime/llama-server"))
    # Build-time paths are private to the local .app. Never glob a user's model cache.
    paths = root / "runtime/model.paths"
    if paths.is_file():
        for name, value in zip(("QWENDIVE_MODEL", "QWENDIVE_MMPROJ"), paths.read_text().splitlines()):
            os.environ.setdefault(name, value)
    openai_conf = root / "runtime/openai.conf"
    if openai_conf.is_file():
        for line in openai_conf.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() and v.strip():
                    os.environ.setdefault(k.strip(), v.strip())
    if "--self-test" in sys.argv or "--model-test" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="qd-test-") as home:
            os.environ["HOME"] = home
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            run(True, "--model-test" in sys.argv)
    else:
        run(False, False)


def _reexec_as_module_if_direct_macos_script(module_name: str = "macos.qt.launch") -> bool:
    """Guard against macOS 15+ Cocoa `_doOpenFile` -> PyQt5 `std::bad_alloc` SIGABRT (Issue #16).

    When invoked directly as `python macos/qt/launch.py`, Cocoa sees a `.py` file path in raw argv
    during `NSApplication.finishLaunching()` and crashes inside PyQt5. Re-executing via `-m` removes
    the script path from argv so Cocoa launches cleanly while preserving all macOS flags & native hooks.
    """
    if sys.platform != "darwin" or __spec__ is not None or os.environ.get("QWENDIVE_MACOS_REEXEC") == "1":
        return False
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["QWENDIVE_MACOS_REEXEC"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(root), env.get("PYTHONPATH", "")) if p)
    os.execvpe(sys.executable, [sys.executable, "-m", module_name, *sys.argv[1:]], env)
    return True


if __name__ == "__main__":
    _reexec_as_module_if_direct_macos_script("macos.qt.launch")
    main()
