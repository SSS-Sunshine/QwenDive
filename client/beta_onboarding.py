"""First-run Beta Invite Code Onboarding Dialog for distributable QwenDive packages.

Shown automatically when a shared beta client package points to a hosted QwenDive
server (`wss://...`) but has not yet been activated with a tester's personal invite code.
"""
from __future__ import annotations

import ctypes
import datetime
import sys
from pathlib import Path
from typing import Any

from PyQt5 import QtCore, QtGui, QtWidgets

if __package__:
    from .env_config import (
        DEFAULT_ENV_PATH,
        load_effective_settings,
        probe_gateway,
        sanitize_env_value,
        save_env_file,
        verify_invite_code,
    )
    from .settings_ui import SettingsDialog
    from .i18n import subscribe_lang, toggle_lang, tr, unsubscribe_lang
    from .ui_theme import (
        FONT_BODY,
        FONT_CAPTION,
        FONT_TITLE,
        FONT_UI,
        UI_FONT_FAMILY,
        apply_capture_exclusion,
        apply_win11_dark_frame,
        detach_qthread,
    )
else:
    from env_config import (
        DEFAULT_ENV_PATH,
        load_effective_settings,
        probe_gateway,
        sanitize_env_value,
        save_env_file,
        verify_invite_code,
    )
    from settings_ui import SettingsDialog
    from i18n import subscribe_lang, toggle_lang, tr, unsubscribe_lang
    from ui_theme import (
        FONT_BODY,
        FONT_CAPTION,
        FONT_TITLE,
        FONT_UI,
        UI_FONT_FAMILY,
        apply_capture_exclusion,
        apply_win11_dark_frame,
        detach_qthread,
    )

_FONT_FAMILY = UI_FONT_FAMILY

_ONBOARD_QSS = f"""
QDialog, QWidget {{
    font-family: "{_FONT_FAMILY}";
    font-size: {FONT_UI}px;
}}
QDialog {{
    background: #141414;
    color: #ECECEC;
}}
QLabel#HeroTitle {{
    font-size: {FONT_TITLE}px;
    font-weight: 700;
    color: #F5F5F5;
}}
QLabel#SubText {{
    font-size: {FONT_CAPTION}px;
    color: #8E8E93;
}}
QLineEdit {{
    background: #141414;
    color: #F5F5F5;
    border: 1.5px solid #303036;
    border-radius: 10px;
    padding: 9px 12px;
    font-size: {FONT_BODY}px;
}}
QLineEdit:focus {{
    border-color: #6B6B73;
}}
QPushButton {{
    background: #222225;
    color: #ECECEC;
    border: 1px solid #303035;
    border-radius: 8px;
    padding: 8px 14px;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: #2C2C30;
}}
QPushButton#StartBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3B82F6, stop:1 #6366F1);
    border: 1px solid rgba(255, 255, 255, 34);
    color: #FFFFFF;
    padding: 9px 20px;
    font-size: {FONT_BODY}px;
    font-weight: 700;
}}
QPushButton#StartBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4E8FF8, stop:1 #7579F5);
}}
QPushButton#StartBtn:disabled {{
    background: #2A2A2F;
    color: #7A7A82;
}}
QFrame#Card {{
    background: #1C1C1E;
    border: 1px solid #2A2A2F;
    border-radius: 12px;
}}
"""


class _HealthCheckThread(QtCore.QThread):
    done = QtCore.pyqtSignal(object)

    def __init__(self, server_url: str, parent=None):
        super().__init__(parent)
        self._url = server_url

    def run(self) -> None:
        self.done.emit(probe_gateway(self._url, timeout_s=3.5))


class _VerifyThread(QtCore.QThread):
    done = QtCore.pyqtSignal(dict)

    def __init__(self, server_url: str, code: str, parent=None):
        super().__init__(parent)
        self._url = server_url
        self._code = code

    def run(self) -> None:
        self.done.emit(verify_invite_code(self._url, self._code, timeout_s=5.0))


class BetaInviteDialog(QtWidgets.QDialog):
    """One-step activation window: paste invite code -> live verify -> save `.env` -> start."""

    def __init__(
        self,
        server_url: str,
        *,
        env_path: Path | None = None,
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self.env_path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
        self.server_url = sanitize_env_value(server_url)
        self.activated_token: str = ""
        self.activated_server: str = self.server_url
        self.verify_payload: dict[str, Any] = {}
        self._health_thread: _HealthCheckThread | None = None
        self._verify_thread: _VerifyThread | None = None
        self._cleaned_up: bool = False

        self.setWindowTitle(tr("onboard.win_title"))
        _logo = Path(__file__).resolve().parent.parent / "assets" / "qwendive_logo.png"
        if not _logo.is_file():
            _logo = Path(__file__).resolve().parent.parent / "assets" / "qwendive.ico"
        if _logo.is_file():
            self.setWindowIcon(QtGui.QIcon(str(_logo)))
        self.setSizeGripEnabled(True)
        self.setStyleSheet(_ONBOARD_QSS)
        self._build_ui()
        subscribe_lang(self._on_lang_changed)
        self.apply_language()
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            tw = min(520, max(420, int(avail.width() * 0.86)))
            th = min(350, max(280, int(avail.height() * 0.82)))
            self.setMinimumSize(min(420, tw), min(280, th))
            self.resize(tw, th)
            self.move(avail.x() + max(0, (avail.width() - tw) // 2), avail.y() + max(0, (avail.height() - th) // 2))
        else:
            self.setMinimumSize(420, 290)
            self.resize(520, 350)
        self._check_server_health()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                apply_capture_exclusion(hwnd)
                apply_win11_dark_frame(hwnd, rounded=False)
            except Exception:
                pass

    def _cleanup_runtime_resources(self) -> None:
        if self._cleaned_up:
            return
        self._cleaned_up = True
        unsubscribe_lang(self._on_lang_changed)
        if self._health_thread is not None:
            detach_qthread(self._health_thread, self._health_thread.done)
            self._health_thread = None
        if self._verify_thread is not None:
            detach_qthread(self._verify_thread, self._verify_thread.done)
            self._verify_thread = None

    def done(self, result: int) -> None:
        self._cleanup_runtime_resources()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._cleanup_runtime_resources()
        super().closeEvent(event)

    def _on_lang_changed(self, _lang: str) -> None:
        if self._cleaned_up:
            return
        self.apply_language()

    def apply_language(self) -> None:
        self.setWindowTitle(tr("onboard.win_title"))
        self.title_lbl.setText(tr("onboard.title"))
        self.sub_lbl.setText(tr("onboard.sub"))
        self.btn_lang.setText(tr("lang.toggle"))
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.code_lbl.setText(tr("onboard.code_lbl"))
        self.ed_code.setPlaceholderText(tr("onboard.code_ph"))
        self.tips_lbl.setText(tr("onboard.tips"))
        self.btn_adv.setText(tr("onboard.btn_adv"))
        self.btn_adv.setToolTip(tr("onboard.btn_adv_tip"))
        self.btn_cancel.setText(tr("onboard.btn_cancel"))
        self.btn_start.setText(tr("onboard.btn_start"))

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.setSpacing(8)
        self.title_lbl = QtWidgets.QLabel(tr("onboard.title"))
        self.title_lbl.setObjectName("HeroTitle")
        self.btn_lang = QtWidgets.QPushButton(tr("lang.toggle"))
        self.btn_lang.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.btn_lang.setStyleSheet(f"padding: 4px 10px; font-size: {FONT_CAPTION}px; border-radius: 7px;")
        self.btn_lang.clicked.connect(lambda: toggle_lang(persist=True, env_path=self.env_path))
        hdr_row.addWidget(self.title_lbl, 1)
        hdr_row.addWidget(self.btn_lang, 0)
        root.addLayout(hdr_row)

        self.sub_lbl = QtWidgets.QLabel(tr("onboard.sub"))
        self.sub_lbl.setObjectName("SubText")
        self.sub_lbl.setWordWrap(True)
        root.addWidget(self.sub_lbl)

        card = QtWidgets.QFrame()
        card.setObjectName("Card")
        c_lay = QtWidgets.QVBoxLayout(card)
        c_lay.setContentsMargins(14, 14, 14, 14)
        c_lay.setSpacing(10)

        self.srv_badge = QtWidgets.QLabel(tr("onboard.checking"))
        self.srv_badge.setStyleSheet("font-size: 12px; color: #94A3B8;")
        self.srv_badge.setWordWrap(True)
        c_lay.addWidget(self.srv_badge)

        self.code_lbl = QtWidgets.QLabel(tr("onboard.code_lbl"))
        self.code_lbl.setStyleSheet("font-weight: 700; color: #E2E8F0;")
        c_lay.addWidget(self.code_lbl)

        self.ed_code = QtWidgets.QLineEdit()
        self.ed_code.setPlaceholderText(tr("onboard.code_ph"))
        self.ed_code.returnPressed.connect(self._on_activate)
        c_lay.addWidget(self.ed_code)

        self.tips_lbl = QtWidgets.QLabel(tr("onboard.tips"))
        self.tips_lbl.setObjectName("SubText")
        self.tips_lbl.setWordWrap(True)
        c_lay.addWidget(self.tips_lbl)
        root.addWidget(card)

        self.status_lbl = QtWidgets.QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("font-size: 12px; color: #94A3B8; padding: 2px 4px;")
        root.addWidget(self.status_lbl)

        root.addStretch(1)

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        self.btn_adv = QtWidgets.QPushButton(tr("onboard.btn_adv"))
        self.btn_adv.setToolTip(tr("onboard.btn_adv_tip"))
        self.btn_adv.clicked.connect(self._open_advanced)
        self.btn_cancel = QtWidgets.QPushButton(tr("onboard.btn_cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_start = QtWidgets.QPushButton(tr("onboard.btn_start"))
        self.btn_start.setObjectName("StartBtn")
        self.btn_start.clicked.connect(self._on_activate)

        footer.addWidget(self.btn_adv)
        footer.addStretch(1)
        footer.addWidget(self.btn_cancel)
        footer.addWidget(self.btn_start)
        root.addLayout(footer)

    def _check_server_health(self) -> None:
        self._health_thread = _HealthCheckThread(self.server_url, self)
        self._health_thread.done.connect(self._on_health_done)
        self._health_thread.start()

    def _on_health_done(self, status: Any) -> None:
        if self._cleaned_up:
            return
        if getattr(status, "ok", False):
            self.srv_badge.setText(f"🟢 {status.title} · {status.detail}")
            self.srv_badge.setStyleSheet("font-size: 12px; color: #34D399; font-weight: 600;")
        else:
            self.srv_badge.setText(f"🟡 {getattr(status, 'title', '服务器检测中')} · {getattr(status, 'detail', '')}")
            self.srv_badge.setStyleSheet("font-size: 12px; color: #FBBF24;")

    def _open_advanced(self) -> None:
        dlg = SettingsDialog(env_path=self.env_path, parent=self)
        dlg.exec_()
        if dlg.saved_values:
            self.activated_server = dlg.saved_values.get("QWENDIVE_SERVER", self.server_url)
            self.activated_token = dlg.saved_values.get("QWENDIVE_TOKEN", "")
            dlg.deleteLater()
            if self.activated_token:
                self.accept()
                return
        dlg.deleteLater()

    def _on_activate(self) -> None:
        code = sanitize_env_value(self.ed_code.text())
        if not code:
            self.status_lbl.setStyleSheet(f"font-size: {FONT_UI}px; color: #FCA5A5; font-weight: 600;")
            self.status_lbl.setText("❌ 请先粘贴管理员发给你的体验码。")
            return
        if self._verify_thread is not None and self._verify_thread.isRunning():
            return
        self.btn_start.setEnabled(False)
        self.status_lbl.setStyleSheet(f"font-size: {FONT_UI}px; color: #ECECEC;")
        self.status_lbl.setText("⏳ 正在核验体验码，请稍候…")
        self._verify_thread = _VerifyThread(self.server_url, code, self)
        self._verify_thread.done.connect(lambda res, c=code: self._on_verify_done(c, res))
        self._verify_thread.start()

    def _on_verify_done(self, code: str, res: dict[str, Any]) -> None:
        if self._cleaned_up:
            return
        self.btn_start.setEnabled(True)
        if not res.get("ok"):
            self.status_lbl.setStyleSheet(f"font-size: {FONT_UI}px; color: #FCA5A5; font-weight: 600;")
            self.status_lbl.setText(f"❌ {res.get('message') or '体验码验证失败，请核对后重试。'}")
            return

        vals = load_effective_settings(self.env_path)
        vals["QWENDIVE_SERVER"] = self.server_url
        vals["QWENDIVE_TOKEN"] = code
        quota = res.get("quota") or {}
        if isinstance(quota, dict) and quota.get("max_lanes"):
            vals["QWENDIVE_MAX_LANES"] = str(max(1, min(8, int(quota["max_lanes"]))))
        try:
            save_env_file(vals, env_path=self.env_path)
        except OSError as exc:
            self.status_lbl.setStyleSheet(f"font-size: {FONT_UI}px; color: #FCA5A5; font-weight: 600;")
            self.status_lbl.setText(f"❌ 验证通过但写入 .env 失败：{exc}")
            return

        self.activated_token = code
        self.activated_server = self.server_url
        self.verify_payload = res

        extra = ""
        exp = float(quota.get("expires_at") or 0) if isinstance(quota, dict) else 0.0
        rem = quota.get("daily_remaining") if isinstance(quota, dict) else None
        if exp > 0:
            extra += f" · 有效期至 {datetime.datetime.fromtimestamp(exp).strftime('%m-%d %H:%M')}"
        elif isinstance(rem, int) and rem < 0:
            extra += " · 永久不限量"
        if isinstance(rem, int) and rem >= 0:
            extra += f" · 今日剩余 {rem} 次"
        elif exp > 0 and isinstance(rem, int) and rem < 0:
            extra += " · 不限量"
        self.status_lbl.setStyleSheet(f"font-size: {FONT_UI}px; color: #6EE7B7; font-weight: 700;")
        self.status_lbl.setText(f"✅ {res.get('message', '激活成功！')}{extra}")
        QtCore.QTimer.singleShot(450, self.accept)
