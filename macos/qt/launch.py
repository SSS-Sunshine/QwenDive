"""Use the original Qt UI on macOS with the configured WSS gateway."""
from __future__ import annotations

import os
from pathlib import Path
import ssl
import sys
import threading
from urllib.parse import urlsplit


def run() -> None:
    from PyQt5 import QtCore, QtGui, QtWidgets
    from client import qwendive_app as qt

    parser = qt.client_parser()
    args = parser.parse_args()
    if args.models_dir:
        os.environ["QWENDIVE_MODELS_DIR"] = args.models_dir
    if args.max_lanes > 0:
        os.environ["QWENDIVE_MAX_LANES"] = str(args.max_lanes)
    url = urlsplit(args.server)
    if (url.scheme != "wss" or not url.hostname or url.path.rstrip("/") != "/ws/skydive-native"
            or url.username or url.query or url.fragment):
        parser.error("请指定 wss://HOST:PORT/ws/skydive-native，令牌通过 QWENDIVE_TOKEN 指定")

    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("QwenDiveQt")
    app.setQuitOnLastWindowClosed(False)
    QtGui.QFont.insertSubstitution("Microsoft YaHei UI", "PingFang SC")
    QtGui.QFont.insertSubstitution("Consolas", "Menlo")
    app.setWindowIcon(qt.make_qwendive_tray_icon())
    overlay = qt.QwenDiveOverlay()
    worker = qt.QwenDiveWorker(args.server, args.token, overlay)
    if cert := os.environ.get("QWENDIVE_CA_CERT"):
        # The certificate that start_gateway.sh generates names no host, so trust that exact file instead.
        worker.local_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        worker.local_ssl.check_hostname = False
        worker.local_ssl.load_verify_locations(cert)
    worker.speaker.error.connect(worker.sig_log)
    head = qt.QwenDiveHeadUnit(worker, overlay)
    head.console.append_log(f"唤醒后向网关 {url.hostname} 发送屏幕、转写、控件和近期记忆摘要。")
    if worker.local_ssl is None:
        head.console.append_log("未校验网关证书，与 Windows 版相同。请只在可信网络使用，或设置 QWENDIVE_CA_CERT。")
    head.console.show()
    threading.Thread(target=qt.WIN_OCR._ensure_started, daemon=True).start()
    worker.start()
    app.aboutToQuit.connect(worker.shutdown)
    if args.wake:
        head.set_session_active(True)
    app.exec_()


def main() -> None:
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"
    root = Path(__file__).resolve().parents[2]
    if (root / "qt-deps/libQwenDiveNative.dylib").is_file():
        os.environ["QWENDIVE_NATIVE"] = str(root / "qt-deps/libQwenDiveNative.dylib")
    run()


if __name__ == "__main__":
    main()
