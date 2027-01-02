"""PyQt5 Visual Settings Center for QwenDive (no manual `.env` editing required).

Launch directly via `python -m client.settings_ui` or from QwenDive's tray menu,
floating orb menu, or background console toolbar.
"""
from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt5 import QtCore, QtGui, QtWidgets

if __package__:
    from .auto_updater import (
        apply_downloaded_update,
        detect_platform_asset_key,
        download_update_asset,
        fetch_latest_manifest,
        select_platform_asset,
    )
    from .config import PROFILE_DIR, ROOT
    from .env_config import (
        DEFAULT_ENV_PATH,
        DEFAULT_VALUES,
        GATEWAY_ONLY_KEYS,
        PRESETS,
        ProbeStatus,
        detect_preset,
        generate_random_token,
        is_local_host,
        load_effective_settings,
        normalize_server_url,
        probe_connections,
        save_env_file,
        validate_settings,
    )
    from .i18n import get_lang, subscribe_lang, toggle_lang, tr, unsubscribe_lang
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
    from .version import APP_VERSION, is_newer_version
else:
    from auto_updater import (
        apply_downloaded_update,
        detect_platform_asset_key,
        download_update_asset,
        fetch_latest_manifest,
        select_platform_asset,
    )
    from config import PROFILE_DIR, ROOT
    from env_config import (
        DEFAULT_ENV_PATH,
        DEFAULT_VALUES,
        GATEWAY_ONLY_KEYS,
        PRESETS,
        ProbeStatus,
        detect_preset,
        generate_random_token,
        is_local_host,
        load_effective_settings,
        normalize_server_url,
        probe_connections,
        save_env_file,
        validate_settings,
    )
    from i18n import get_lang, subscribe_lang, toggle_lang, tr, unsubscribe_lang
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
    from version import APP_VERSION, is_newer_version

_FONT_FAMILY = UI_FONT_FAMILY

_DIALOG_QSS = f"""
QDialog, QWidget {{
    font-family: "{_FONT_FAMILY}";
    font-size: {FONT_UI}px;
}}
QDialog {{
    background: #141414;
    color: #ECECEC;
}}
QScrollArea {{
    background: #181818;
    border: none;
}}
QWidget#ScrollTabBody {{
    background: #181818;
}}
QScrollBar:vertical {{
    background: #141414;
    width: 7px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical {{
    background: #2E2E32;
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #44444A;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QLabel {{
    color: #ECECEC;
    font-size: {FONT_UI}px;
}}
QLabel#TitleLbl {{
    font-size: {FONT_TITLE}px;
    font-weight: 700;
    color: #F5F5F5;
}}
QLabel#SubLbl {{
    font-size: {FONT_CAPTION}px;
    color: #8E8E93;
}}
QLabel#HintLbl {{
    font-size: {FONT_CAPTION}px;
    color: #7A7A82;
}}
QTabWidget::pane {{
    border: 1px solid #262626;
    border-radius: 10px;
    background: #181818;
    top: -1px;
}}
QTabBar::tab {{
    background: #141414;
    color: #8E8E93;
    border: 1px solid #262626;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 6px 20px;
    min-width: 168px;
    margin-right: 4px;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    background: #181818;
    color: #F5F5F5;
    border-color: #343438;
}}
QGroupBox {{
    border: 1px solid #262626;
    border-radius: 10px;
    margin-top: 8px;
    padding: 10px 11px 9px 11px;
    font-size: {FONT_UI}px;
    font-weight: 700;
    color: #D4D4D8;
    background: #1C1C1E;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
}}
QLineEdit, QComboBox, QSpinBox {{
    background: #141414;
    color: #F5F5F5;
    border: 1px solid #2E2E33;
    border-radius: 7px;
    padding: 4px 8px;
    min-height: 19px;
    font-size: {FONT_UI}px;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border-color: #6B6B73;
}}
QComboBox QAbstractItemView {{
    background: #1C1C1E;
    color: #F5F5F5;
    selection-background-color: #263B70;
    border: 1px solid #303036;
    font-size: {FONT_UI}px;
}}
QCheckBox {{
    spacing: 7px;
    color: #ECECEC;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #44444A;
    background: #141414;
}}
QCheckBox::indicator:checked {{
    background: #F5F5F5;
    border-color: #F5F5F5;
}}
QPushButton {{
    background: #222225;
    color: #ECECEC;
    border: 1px solid #303035;
    border-radius: 8px;
    padding: 5px 11px;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: #2C2C30;
    border-color: #3E3E45;
}}
QPushButton:disabled {{
    color: #6E6E73;
    background: #18181A;
}}
QPushButton#PrimaryBtn {{
    background: #F5F5F5;
    border: none;
    color: #141414;
    padding: 5px 16px;
    font-size: {FONT_UI}px;
    font-weight: 700;
}}
QPushButton#PrimaryBtn:hover {{
    background: #FFFFFF;
}}
QPushButton#PresetBtn {{
    background: #18181A;
    border: 1px solid #2C2C30;
    border-radius: 9px;
    padding: 6px 8px;
    text-align: left;
    color: #D4D4D8;
    font-size: {FONT_UI}px;
}}
QPushButton#PresetBtn:checked {{
    background: #24262E;
    border: 1.5px solid #ECECEC;
    color: #FFFFFF;
}}
QFrame#BannerBox {{
    background: #1C1C1E;
    border: 1px solid #2A2A2F;
    border-radius: 9px;
}}
"""


class _NoWheelValueChangeFilter(QtCore.QObject):
    """Block accidental mouse-wheel value changes on closed ComboBox/SpinBox/Slider controls
    and forward wheel events cleanly to the enclosing QScrollArea so page scrolling works smoothly."""

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Wheel:
            event.ignore()
            parent = obj.parentWidget() if isinstance(obj, QtWidgets.QWidget) else None
            while parent is not None:
                if isinstance(parent, QtWidgets.QAbstractScrollArea):
                    QtWidgets.QApplication.sendEvent(parent.viewport(), event)
                    break
                parent = parent.parentWidget()
            return True
        return False


def install_no_wheel_selection_guard(root: QtWidgets.QWidget) -> _NoWheelValueChangeFilter:
    """Apply wheel-scroll guard to every QComboBox / QAbstractSpinBox / QSlider under `root`."""
    guard = _NoWheelValueChangeFilter(root)
    targets: list[QtWidgets.QWidget] = []
    targets.extend(root.findChildren(QtWidgets.QComboBox))
    targets.extend(root.findChildren(QtWidgets.QAbstractSpinBox))
    for slider in root.findChildren(QtWidgets.QAbstractSlider):
        if not isinstance(slider, QtWidgets.QScrollBar):
            targets.append(slider)
    for w in targets:
        w.setFocusPolicy(QtCore.Qt.StrongFocus)
        w.installEventFilter(guard)
    return guard


class _ProbeWorker(QtCore.QThread):
    finished_probe = QtCore.pyqtSignal(object, object)

    def __init__(self, values: dict[str, str], parent=None):
        super().__init__(parent)
        self._values = dict(values)

    def run(self) -> None:
        gw, llm = probe_connections(self._values)
        self.finished_probe.emit(gw, llm)


class _ManualUpdateWorker(QtCore.QThread):
    """Non-blocking manual check-for-updates & download thread invoked from Settings."""

    status_changed = QtCore.pyqtSignal(str, str)  # kind ('checking'|'downloading'|'latest'|'ready'|'error'), detail
    download_ready = QtCore.pyqtSignal(str, str)  # version, local_path

    def __init__(self, server_wss: str, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self._server_wss = server_wss

    def run(self) -> None:
        try:
            self.status_changed.emit("checking", APP_VERSION)
            manifest = fetch_latest_manifest(self._server_wss, current_version=APP_VERSION)
            if not manifest:
                self.status_changed.emit("error", "无法获取版本信息，请检查网络")
                return
            remote_ver = str(manifest.get("version") or "").strip()
            if not is_newer_version(remote_ver, APP_VERSION):
                self.status_changed.emit("latest", APP_VERSION)
                return
            asset = select_platform_asset(manifest, detect_platform_asset_key(ROOT))
            if not asset or not asset.get("url") or not asset.get("filename"):
                self.status_changed.emit("error", f"v{remote_ver} 暂无当前平台安装包")
                return
            self.status_changed.emit("downloading", remote_ver)
            local_path = download_update_asset(
                str(asset["url"]),
                dest_dir=PROFILE_DIR / "updates" / remote_ver,
                filename=str(asset["filename"]),
                expected_sha256=str(asset.get("sha256") or ""),
                expected_size=int(asset.get("size") or 0),
                allow_self_signed=(manifest.get("source") == "gateway"),
            )
            self.download_ready.emit(remote_ver, str(local_path))
            self.status_changed.emit("ready", remote_ver)
        except Exception as exc:
            self.status_changed.emit("error", str(exc)[:120])


class SettingsDialog(QtWidgets.QDialog):
    """User-friendly Visual Settings Center managing `.env` safely without manual text editing."""

    def __init__(
        self,
        env_path: Path | None = None,
        *,
        on_saved: Callable[[dict[str, str], set[str]], None] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self.env_path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
        self._on_saved = on_saved
        self._probe_thread: _ProbeWorker | None = None
        self._upd_thread: _ManualUpdateWorker | None = None
        self._ready_upd_ver: str = ""
        self._ready_upd_path: str = ""
        self._last_remote_server: str = ""
        self._preset_buttons: dict[str, QtWidgets.QPushButton] = {}
        self._cleaned_up: bool = False
        self.saved_values: dict[str, str] | None = None
        self.changed_keys: set[str] = set()

        self.setWindowTitle("QwenDive (千跃) · 可视化配置中心")
        _logo = Path(__file__).resolve().parent.parent / "assets" / "qwendive_logo.png"
        if not _logo.is_file():
            _logo = Path(__file__).resolve().parent.parent / "assets" / "qwendive.ico"
        if _logo.is_file():
            self.setWindowIcon(QtGui.QIcon(str(_logo)))
        flags = (
            self.windowFlags()
            | QtCore.Qt.WindowMinimizeButtonHint
            | QtCore.Qt.WindowMaximizeButtonHint
            | QtCore.Qt.WindowCloseButtonHint
        ) & ~QtCore.Qt.WindowContextHelpButtonHint
        self.setWindowFlags(flags)
        self.setSizeGripEnabled(True)
        self.setStyleSheet(_DIALOG_QSS)

        self._build_ui()
        subscribe_lang(self._on_lang_changed)
        self.apply_language()
        self._fit_to_screen()
        self.load_from_disk()

    def _fit_to_screen(self, anchor: QtWidgets.QWidget | None = None) -> None:
        """Clamp initial & minimum size to screen availableGeometry so footer buttons NEVER hide below taskbar."""
        screen = None
        ref = anchor if anchor is not None else self.parentWidget()
        if ref is not None:
            try:
                if ref.isVisible():
                    screen = QtWidgets.QApplication.screenAt(ref.frameGeometry().center())
            except Exception:
                screen = None
        if screen is None:
            screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(730, max(500, int(avail.width() * 0.88)))
            target_h = min(610, max(380, int(avail.height() * 0.86)))
            self.setMinimumSize(min(500, target_w), min(360, target_h))
            self.resize(target_w, target_h)
            x = avail.x() + max(0, (avail.width() - target_w) // 2)
            y = avail.y() + max(0, (avail.height() - target_h) // 2)
            self.move(x, y)
        else:
            self.setMinimumSize(500, 380)
            self.resize(720, 600)

    def _wrap_scroll(self, content: QtWidgets.QWidget) -> QtWidgets.QScrollArea:
        content.setObjectName("ScrollTabBody")
        sc = QtWidgets.QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        sc.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        sc.viewport().setStyleSheet("background: #181818;")
        sc.setWidget(content)
        return sc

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
        if self._probe_thread is not None:
            detach_qthread(self._probe_thread, self._probe_thread.finished_probe)
            self._probe_thread = None
        if self._upd_thread is not None:
            detach_qthread(self._upd_thread, self._upd_thread.status_changed, self._upd_thread.download_ready)
            self._upd_thread = None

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
        self.setWindowTitle(tr("set.win_title"))
        self._title_lbl.setText(tr("set.title"))
        self._sub_lbl.setText(tr("set.sub", path=self.env_path))
        self.btn_lang.setText(tr("lang.toggle"))
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.tabs.setTabText(0, tr("set.tab_conn"))
        self.tabs.setTabText(1, tr("set.tab_adv"))
        self.btn_probe.setText(tr("set.btn_probe"))
        self.btn_reload.setText(tr("set.btn_reload"))
        self.btn_reset.setText(tr("set.btn_reset"))
        self.btn_cancel.setText(tr("set.btn_cancel"))
        self.btn_save.setText(tr("set.btn_save"))
        self._preset_box.setTitle(tr("set.grp_preset"))
        self._preset_buttons["dashscope"].setText(tr("set.preset_dash"))
        self._preset_buttons["openai"].setText(tr("set.preset_openai"))
        self._preset_buttons["remote_gpu"].setText(tr("set.preset_remote"))
        self._gw_box.setTitle(tr("set.grp_gw"))
        self._lbl_server.setText(tr("set.lbl_server"))
        self._lbl_token.setText(tr("set.lbl_token"))
        self._btn_gen_tok.setText(tr("set.btn_gen_tok"))
        self._llm_box.setTitle(tr("set.grp_llm"))
        self._lbl_vlm_url.setText(tr("set.lbl_vlm_url"))
        self._lbl_model.setText(tr("set.lbl_model"))
        self._lbl_api_key.setText(tr("set.lbl_api_key"))
        self._lbl_api_style.setText(tr("set.lbl_api_style"))
        self._think_box.setTitle(tr("set.grp_think"))
        self._lbl_effort.setText(tr("set.lbl_effort"))
        self._lbl_complex.setText(tr("set.lbl_complex"))
        self._lbl_think_tok.setText(tr("set.lbl_think_tok"))
        self.chk_self_verify.setText(tr("set.chk_sv"))
        self._perf_box.setTitle(tr("set.grp_perf"))
        self._lbl_lanes.setText(tr("set.lbl_lanes"))
        self.sp_max_lanes.setSuffix(tr("set.lanes_suffix"))
        self.chk_cpu_gateway.setText(tr("set.chk_cpu_gw"))
        self._lbl_mdir.setText(tr("set.lbl_mdir"))
        self._btn_browse.setText(tr("set.btn_browse"))
        self._btn_clear_mdir.setText(tr("set.btn_default"))
        self._asr_box.setTitle(tr("set.grp_asr"))
        self._lbl_asr_engine.setText(tr("set.lbl_asr_engine"))
        self._lbl_asr_url.setText(tr("set.lbl_asr_url"))
        self._lbl_asr_model.setText(tr("set.lbl_asr_model"))
        self._lbl_asr_key.setText(tr("set.lbl_asr_key"))
        self.ed_asr_key.setPlaceholderText(tr("set.asr_key_ph"))
        self._lbl_whisper_model.setText(tr("set.lbl_whisper_model"))
        self._lbl_coalesce.setText(tr("set.lbl_coalesce"))
        self.sp_coalesce_ms.setSuffix(tr("set.coalesce_suffix"))
        self._asr_hint.setText(tr("set.asr_hint"))
        self._dev_box.setTitle(tr("set.grp_dev"))
        self.chk_show_intro.setText(tr("set.chk_intro"))
        self.chk_auto_update.setText(tr("set.chk_upd"))
        if self._ready_upd_ver and self._ready_upd_path:
            self.btn_check_upd.setText(tr("set.btn_install_upd", ver=self._ready_upd_ver))
            self.lbl_upd_status.setText(tr("set.upd_ready", ver=self._ready_upd_ver))
        else:
            self.btn_check_upd.setText(tr("set.btn_check_upd"))
            self.lbl_upd_status.setText(tr("set.upd_cur", ver=APP_VERSION))

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(2)
        self._title_lbl = QtWidgets.QLabel(tr("set.title"))
        self._title_lbl.setObjectName("TitleLbl")
        self._sub_lbl = QtWidgets.QLabel(tr("set.sub", path=self.env_path))
        self._sub_lbl.setObjectName("SubLbl")
        self._sub_lbl.setWordWrap(True)
        title_col.addWidget(self._title_lbl)
        title_col.addWidget(self._sub_lbl)
        hdr.addLayout(title_col, 1)
        self.btn_lang = QtWidgets.QPushButton(tr("lang.toggle"))
        self.btn_lang.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.btn_lang.clicked.connect(lambda: toggle_lang(persist=True, env_path=self.env_path))
        hdr.addWidget(self.btn_lang, 0, QtCore.Qt.AlignTop)
        root.addLayout(hdr)

        # Tabs (each wrapped in QScrollArea so dialog freely resizes on 125%/150%/175%/200% Windows scaling!)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._wrap_scroll(self._build_connection_tab()), "🔌 连接与模型（常用）")
        self.tabs.addTab(self._wrap_scroll(self._build_behavior_tab()), "⚡ 推理与高级参数")
        root.addWidget(self.tabs, 1)

        # Diagnostic / validation / probe banner
        self.banner_frame = QtWidgets.QFrame()
        self.banner_frame.setObjectName("BannerBox")
        bf_lay = QtWidgets.QVBoxLayout(self.banner_frame)
        bf_lay.setContentsMargins(12, 8, 12, 8)
        bf_lay.setSpacing(2)
        self.banner_title = QtWidgets.QLabel("就绪：选择上方模式并填写参数后，可先点「测试连接」再保存。")
        self.banner_title.setStyleSheet("font-weight: 700; color: #CBD5E1;")
        self.banner_detail = QtWidgets.QLabel("提示：修改网关/模型配置保存后，若本机网关正在运行请重启网关使其加载新参数。")
        self.banner_detail.setObjectName("SubLbl")
        self.banner_detail.setWordWrap(True)
        bf_lay.addWidget(self.banner_title)
        bf_lay.addWidget(self.banner_detail)
        root.addWidget(self.banner_frame)

        # Footer buttons
        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        self.btn_probe = QtWidgets.QPushButton("🔍 测试连接")
        self.btn_probe.clicked.connect(self._run_probe)
        self.btn_reload = QtWidgets.QPushButton("↺ 重新读取 .env")
        self.btn_reload.clicked.connect(self.load_from_disk)
        self.btn_reset = QtWidgets.QPushButton(tr("set.btn_reset"))
        self.btn_reset.clicked.connect(self.restore_defaults)
        self.btn_cancel = QtWidgets.QPushButton("关闭")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QtWidgets.QPushButton("💾 校验并保存")
        self.btn_save.setObjectName("PrimaryBtn")
        self.btn_save.clicked.connect(self._on_save_clicked)

        footer.addWidget(self.btn_probe)
        footer.addWidget(self.btn_reload)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)
        footer.addWidget(self.btn_cancel)
        footer.addWidget(self.btn_save)
        root.addLayout(footer)

        for btn in self.findChildren(QtWidgets.QPushButton):
            btn.setAutoDefault(False)
        self._wheel_guard = install_no_wheel_selection_guard(self)

    def _build_connection_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Preset switcher
        self._preset_box = QtWidgets.QGroupBox("1. 一键选择使用模式（自动填充推荐模板）")
        p_lay = QtWidgets.QHBoxLayout(self._preset_box)
        p_lay.setSpacing(8)
        self._preset_group = QtWidgets.QButtonGroup(self)
        self._preset_group.setExclusive(True)
        short_titles = {
            "dashscope": "☁️ 阿里百炼（零显卡）\nqwen3.8-flash / vl-plus",
            "openai": "🌐 OpenAI 兼容 API\n自定义云端视觉接口",
            "remote_gpu": "🖥️ 远端 GPU 服务器\n自建 vLLM · Qwen4",
        }
        for key in ("dashscope", "openai", "remote_gpu"):
            btn = QtWidgets.QPushButton(short_titles[key])
            btn.setObjectName("PresetBtn")
            btn.setCheckable(True)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setToolTip(PRESETS[key]["subtitle"])
            btn.clicked.connect(lambda _checked=False, k=key: self.apply_preset(k))
            self._preset_group.addButton(btn)
            self._preset_buttons[key] = btn
            p_lay.addWidget(btn, 1)
        lay.addWidget(self._preset_box)

        # Gateway settings
        self._gw_box = QtWidgets.QGroupBox("2. 客户端与网关连接")
        gw_form = QtWidgets.QFormLayout(self._gw_box)
        gw_form.setSpacing(8)
        gw_form.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.ed_server = QtWidgets.QLineEdit()
        self.ed_server.setPlaceholderText("例如：ws://127.0.0.1:8151/ws/skydive-native")
        self._lbl_server = QtWidgets.QLabel("网关地址：")
        gw_form.addRow(self._lbl_server, self.ed_server)

        srv_hint = QtWidgets.QLabel("本机零显卡模式填 ws://127.0.0.1:8151/ws/skydive-native；连远端服务器填 wss://IP:8151/ws/skydive-native")
        srv_hint.setObjectName("HintLbl")
        srv_hint.setWordWrap(True)
        gw_form.addRow("", srv_hint)

        tok_row = QtWidgets.QHBoxLayout()
        tok_row.setSpacing(6)
        self.ed_token = QtWidgets.QLineEdit()
        self.ed_token.setEchoMode(QtWidgets.QLineEdit.Password)
        self.ed_token.setPlaceholderText("客户端与网关一致的共享密钥")
        self.btn_show_token = QtWidgets.QPushButton("👁")
        self.btn_show_token.setFixedWidth(38)
        self.btn_show_token.setCheckable(True)
        self.btn_show_token.setToolTip("显示/隐藏密钥")
        self.btn_show_token.toggled.connect(
            lambda on: self.ed_token.setEchoMode(QtWidgets.QLineEdit.Normal if on else QtWidgets.QLineEdit.Password)
        )
        self._btn_gen_tok = QtWidgets.QPushButton("🎲 随机生成")
        self._btn_gen_tok.setToolTip("生成强随机共享密钥")
        self._btn_gen_tok.clicked.connect(self._generate_token)
        tok_row.addWidget(self.ed_token, 1)
        tok_row.addWidget(self.btn_show_token)
        tok_row.addWidget(self._btn_gen_tok)
        self._lbl_token = QtWidgets.QLabel("共享密钥：")
        gw_form.addRow(self._lbl_token, tok_row)
        lay.addWidget(self._gw_box)

        # LLM Backend settings
        self._llm_box = QtWidgets.QGroupBox("3. 视觉大模型后端（本地 vLLM 或云端 API）")
        llm_form = QtWidgets.QFormLayout(self._llm_box)
        llm_form.setSpacing(8)
        llm_form.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.ed_vlm_url = QtWidgets.QLineEdit()
        self.ed_vlm_url.setPlaceholderText("例如：https://dashscope.aliyuncs.com/compatible-mode/v1")
        self._lbl_vlm_url = QtWidgets.QLabel("模型接口 URL：")
        llm_form.addRow(self._lbl_vlm_url, self.ed_vlm_url)

        self.cb_model = QtWidgets.QComboBox()
        self.cb_model.setEditable(True)
        self.cb_model.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self._lbl_model = QtWidgets.QLabel("模型名称：")
        llm_form.addRow(self._lbl_model, self.cb_model)

        key_row = QtWidgets.QHBoxLayout()
        key_row.setSpacing(6)
        self.ed_api_key = QtWidgets.QLineEdit()
        self.ed_api_key.setEchoMode(QtWidgets.QLineEdit.Password)
        self.ed_api_key.setPlaceholderText("云端 API 必填（如 sk-...），本地自建 vLLM 可留空")
        self.btn_show_key = QtWidgets.QPushButton("👁")
        self.btn_show_key.setFixedWidth(38)
        self.btn_show_key.setCheckable(True)
        self.btn_show_key.setToolTip("显示/隐藏 API Key")
        self.btn_show_key.toggled.connect(
            lambda on: self.ed_api_key.setEchoMode(QtWidgets.QLineEdit.Normal if on else QtWidgets.QLineEdit.Password)
        )
        key_row.addWidget(self.ed_api_key, 1)
        key_row.addWidget(self.btn_show_key)
        self._lbl_api_key = QtWidgets.QLabel("云端 API Key：")
        llm_form.addRow(self._lbl_api_key, key_row)

        self.cb_api_style = QtWidgets.QComboBox()
        for code, label in (
            ("auto", "auto — 自动识别协议（推荐）"),
            ("dashscope", "dashscope — 阿里百炼兼容接口"),
            ("vllm", "vllm — 本地自建 vLLM"),
            ("openai", "openai — 通用 OpenAI 兼容接口"),
        ):
            self.cb_api_style.addItem(label, code)
        self._lbl_api_style = QtWidgets.QLabel("API 协议方言：")
        llm_form.addRow(self._lbl_api_style, self.cb_api_style)
        lay.addWidget(self._llm_box)
        lay.addStretch(1)
        return page

    def _build_behavior_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Reasoning & Reliability
        self._think_box = QtWidgets.QGroupBox("1. 规划思考档位与可靠性")
        tf = QtWidgets.QFormLayout(self._think_box)
        tf.setSpacing(9)
        tf.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.cb_effort = QtWidgets.QComboBox()
        for code, label in (
            ("none", "none — 极速默认（~1-3s，日常语音首选）"),
            ("auto", "auto — 智能升档（常规极速，保存/纠偏自动思考）"),
            ("low", "low — 轻度思考（较快且提升复杂规划）"),
            ("medium", "medium — 中度思考"),
            ("high", "high — 深度思考（较慢，极复杂任务专用）"),
        ):
            self.cb_effort.addItem(label, code)
        self.cb_effort.currentIndexChanged.connect(self._sync_thinking_controls)
        self._lbl_effort = QtWidgets.QLabel("推理思考档位：")
        tf.addRow(self._lbl_effort, self.cb_effort)

        self.cb_complex_effort = QtWidgets.QComboBox()
        for code, label in (
            ("low", "low — 轻度思考（推荐平衡速度与准确度）"),
            ("medium", "medium — 中度思考"),
            ("high", "high — 深度思考"),
        ):
            self.cb_complex_effort.addItem(label, code)
        self._lbl_complex = QtWidgets.QLabel("auto 升档目标：")
        tf.addRow(self._lbl_complex, self.cb_complex_effort)

        self.sp_thinking_tokens = QtWidgets.QSpinBox()
        self.sp_thinking_tokens.setRange(600, 4096)
        self.sp_thinking_tokens.setSingleStep(100)
        self.sp_thinking_tokens.setSuffix(" tokens")
        self._lbl_think_tok = QtWidgets.QLabel("思考输出上限：")
        tf.addRow(self._lbl_think_tok, self.sp_thinking_tokens)

        self.chk_self_verify = QtWidgets.QCheckBox("开启操作后视觉自我验证（点偏或未生效时自动纠偏 1 次）")
        self.chk_self_verify.setToolTip("对应 QWENDIVE_SELF_VERIFY=1")
        tf.addRow(self.chk_self_verify)
        lay.addWidget(self._think_box)

        # Performance & Paths
        self._perf_box = QtWidgets.QGroupBox("2. 并发性能与端侧语音模型目录")
        pf = QtWidgets.QFormLayout(self._perf_box)
        pf.setSpacing(9)
        pf.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.sp_max_lanes = QtWidgets.QSpinBox()
        self.sp_max_lanes.setRange(1, 8)
        self.sp_max_lanes.setSuffix(" 路并行")
        self._lbl_lanes = QtWidgets.QLabel("最大并发通道：")
        pf.addRow(self._lbl_lanes, self.sp_max_lanes)

        self.chk_cpu_gateway = QtWidgets.QCheckBox("0 显存 CPU 网关模式（语音识别与声纹全部留在端侧 CPU，推荐开启）")
        self.chk_cpu_gateway.setToolTip("对应 QWENDIVE_CPU_GATEWAY=1")
        pf.addRow(self.chk_cpu_gateway)

        mdir_row = QtWidgets.QHBoxLayout()
        mdir_row.setSpacing(6)
        self.ed_models_dir = QtWidgets.QLineEdit()
        self.ed_models_dir.setPlaceholderText("留空使用默认 ./client/models")
        self._btn_browse = QtWidgets.QPushButton("📂 浏览…")
        self._btn_browse.clicked.connect(self._browse_models_dir)
        self._btn_clear_mdir = QtWidgets.QPushButton("默认")
        self._btn_clear_mdir.clicked.connect(lambda: self.ed_models_dir.clear())
        mdir_row.addWidget(self.ed_models_dir, 1)
        mdir_row.addWidget(self._btn_browse)
        mdir_row.addWidget(self._btn_clear_mdir)
        self._lbl_mdir = QtWidgets.QLabel("端侧模型目录：")
        pf.addRow(self._lbl_mdir, mdir_row)

        mdir_hint = QtWidgets.QLabel("存放本地 SenseVoice-int8 / Silero VAD / CAM++ ONNX 权重，未自定义时请留空。")
        mdir_hint.setObjectName("HintLbl")
        mdir_hint.setWordWrap(True)
        pf.addRow("", mdir_hint)
        lay.addWidget(self._perf_box)

        # Speech Recognition Engine & Clause Coalescing
        self._asr_box = QtWidgets.QGroupBox(tr("set.grp_asr"))
        af = QtWidgets.QFormLayout(self._asr_box)
        af.setSpacing(8)
        af.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.cb_asr_backend = QtWidgets.QComboBox()
        for code, label in (
            ("sherpa", "sherpa — Offline SenseVoice-Small int8 (Default, 0-GPU CPU)"),
            ("cloud", "cloud — DashScope qwen3-asr-flash / OpenAI Whisper (Best Zh/En)"),
            ("faster-whisper", "faster-whisper — Local Faster-Whisper (requires pip install)"),
            ("qwen3-asr", "qwen3-asr — Local GPU Qwen3-ASR (requires qwen-asr)"),
        ):
            self.cb_asr_backend.addItem(label, code)
        self.cb_asr_backend.currentIndexChanged.connect(self._sync_asr_controls)
        self._lbl_asr_engine = QtWidgets.QLabel(tr("set.lbl_asr_engine"))
        af.addRow(self._lbl_asr_engine, self.cb_asr_backend)

        self.ed_asr_url = QtWidgets.QLineEdit()
        self.ed_asr_url.setPlaceholderText("https://dashscope.aliyuncs.com/compatible-mode/v1")
        self._lbl_asr_url = QtWidgets.QLabel(tr("set.lbl_asr_url"))
        af.addRow(self._lbl_asr_url, self.ed_asr_url)

        self.cb_asr_model = QtWidgets.QComboBox()
        self.cb_asr_model.setEditable(True)
        for m in ("qwen3-asr-flash", "whisper-1", "gpt-4o-mini-transcribe", "whisper-large-v3-turbo"):
            self.cb_asr_model.addItem(m)
        self._lbl_asr_model = QtWidgets.QLabel(tr("set.lbl_asr_model"))
        af.addRow(self._lbl_asr_model, self.cb_asr_model)

        asr_key_row = QtWidgets.QHBoxLayout()
        asr_key_row.setSpacing(6)
        self.ed_asr_key = QtWidgets.QLineEdit()
        self.ed_asr_key.setEchoMode(QtWidgets.QLineEdit.Password)
        self.ed_asr_key.setPlaceholderText(tr("set.asr_key_ph"))
        self.btn_show_asr_key = QtWidgets.QPushButton("👁")
        self.btn_show_asr_key.setFixedWidth(38)
        self.btn_show_asr_key.setCheckable(True)
        self.btn_show_asr_key.toggled.connect(
            lambda on: self.ed_asr_key.setEchoMode(QtWidgets.QLineEdit.Normal if on else QtWidgets.QLineEdit.Password)
        )
        asr_key_row.addWidget(self.ed_asr_key, 1)
        asr_key_row.addWidget(self.btn_show_asr_key)
        self._lbl_asr_key = QtWidgets.QLabel(tr("set.lbl_asr_key"))
        af.addRow(self._lbl_asr_key, asr_key_row)

        self.cb_whisper_model = QtWidgets.QComboBox()
        self.cb_whisper_model.setEditable(True)
        for wm in ("large-v3-turbo", "large-v3", "medium", "small"):
            self.cb_whisper_model.addItem(wm)
        self._lbl_whisper_model = QtWidgets.QLabel(tr("set.lbl_whisper_model"))
        af.addRow(self._lbl_whisper_model, self.cb_whisper_model)

        self.sp_coalesce_ms = QtWidgets.QSpinBox()
        self.sp_coalesce_ms.setRange(0, 2500)
        self.sp_coalesce_ms.setSingleStep(50)
        self.sp_coalesce_ms.setSuffix(tr("set.coalesce_suffix"))
        self._lbl_coalesce = QtWidgets.QLabel(tr("set.lbl_coalesce"))
        af.addRow(self._lbl_coalesce, self.sp_coalesce_ms)

        self._asr_hint = QtWidgets.QLabel(tr("set.asr_hint"))
        self._asr_hint.setObjectName("HintLbl")
        self._asr_hint.setWordWrap(True)
        af.addRow("", self._asr_hint)
        lay.addWidget(self._asr_box)

        # Screen Intro Toggle & Auto-Updater
        self._dev_box = QtWidgets.QGroupBox(tr("set.grp_dev"))
        df = QtWidgets.QVBoxLayout(self._dev_box)
        df.setSpacing(7)

        self.chk_show_intro = QtWidgets.QCheckBox("允许主动弹出界面介绍大卡片（默认关闭，仅在明确要求「讲解/介绍界面」时弹出）")
        self.chk_show_intro.setToolTip("对应 QWENDIVE_SHOW_SCREEN_INTRO=0/1")
        df.addWidget(self.chk_show_intro)

        self.chk_auto_update = QtWidgets.QCheckBox("开启自动检测更新（启动时及每 1 分钟检查新版本并自动后台下载，等待点击更新）")
        self.chk_auto_update.setToolTip("对应 QWENDIVE_AUTO_UPDATE=1")
        df.addWidget(self.chk_auto_update)

        upd_row = QtWidgets.QHBoxLayout()
        upd_row.setSpacing(10)
        self.lbl_upd_status = QtWidgets.QLabel(tr("set.upd_cur", ver=APP_VERSION))
        self.lbl_upd_status.setWordWrap(True)
        self.lbl_upd_status.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        self.btn_check_upd = QtWidgets.QPushButton(tr("set.btn_check_upd"))
        self.btn_check_upd.setObjectName("GhostBtn")
        self.btn_check_upd.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_check_upd.clicked.connect(self._on_check_updates_clicked)
        upd_row.addWidget(self.lbl_upd_status, 1)
        upd_row.addWidget(self.btn_check_upd)
        df.addLayout(upd_row)

        lay.addWidget(self._dev_box)
        lay.addStretch(1)
        return page

    def _set_combo_by_data(self, combo: QtWidgets.QComboBox, data_val: str) -> None:
        idx = combo.findData(data_val)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _populate_model_choices(self, preset_key: str, current_model: str) -> None:
        models = list(PRESETS.get(preset_key, {}).get("suggested_models", []))
        if current_model and current_model not in models:
            models.insert(0, current_model)
        self.cb_model.blockSignals(True)
        self.cb_model.clear()
        for m in models:
            self.cb_model.addItem(m)
        self.cb_model.setEditText(current_model)
        self.cb_model.blockSignals(False)

    def _sync_thinking_controls(self) -> None:
        effort = str(self.cb_effort.currentData() or "none")
        self.cb_complex_effort.setEnabled(effort == "auto")
        self.sp_thinking_tokens.setEnabled(effort != "none")

    def _sync_asr_controls(self) -> None:
        eng = str(self.cb_asr_backend.currentData() or "sherpa")
        is_cloud = eng == "cloud"
        is_whisper = eng == "faster-whisper"
        for w in (self.ed_asr_url, self.cb_asr_model, self.ed_asr_key, self.btn_show_asr_key):
            w.setEnabled(is_cloud)
        self.cb_whisper_model.setEnabled(is_whisper)

    def _generate_token(self) -> None:
        self.ed_token.setText(generate_random_token())
        self.btn_show_token.setChecked(True)
        self._set_banner("info", "已生成新的强随机共享密钥", "记得点击下方「校验并保存」，如连远端服务器请确保服务端 .env 使用相同密钥。")

    def _browse_models_dir(self) -> None:
        start_dir = self.ed_models_dir.text().strip() or str(self.env_path.parent)
        picked = QtWidgets.QFileDialog.getExistingDirectory(self, "选择端侧语音模型目录", start_dir)
        if picked:
            self.ed_models_dir.setText(picked)

    def _set_banner(self, level: str, title: str, detail: str) -> None:
        palette = {
            "info": ("#0F172A", "#1E293B", "#CBD5E1"),
            "ok": ("#06281E", "#10B981", "#6EE7B7"),
            "warn": ("#291E07", "#F59E0B", "#FCD34D"),
            "error": ("#2D0E14", "#EF4444", "#FCA5A5"),
        }
        bg, border, fg = palette.get(level, palette["info"])
        self.banner_frame.setStyleSheet(
            f"QFrame#BannerBox {{ background: {bg}; border: 1px solid {border}; border-radius: 8px; }}"
        )
        self.banner_title.setStyleSheet(f"font-weight: 700; color: {fg};")
        self.banner_title.setText(title)
        self.banner_detail.setText(detail)

    def _apply_values_to_widgets(self, vals: dict[str, str]) -> str:
        preset = detect_preset(vals)
        if preset in self._preset_buttons:
            self._preset_buttons[preset].setChecked(True)

        srv = vals.get("QWENDIVE_SERVER", "")
        if srv and "127.0.0.1" not in srv and "localhost" not in srv and "YOUR_SERVER_HOST" not in srv:
            self._last_remote_server = srv

        self.ed_server.setText(srv)
        self.ed_token.setText(vals.get("QWENDIVE_TOKEN", ""))
        self.ed_vlm_url.setText(vals.get("QWENDIVE_VLLM_URL", ""))
        self._populate_model_choices(preset, vals.get("QWENDIVE_VLLM_MODEL", ""))
        self.ed_api_key.setText(vals.get("QWENDIVE_API_KEY", ""))
        self._set_combo_by_data(self.cb_api_style, vals.get("QWENDIVE_API_STYLE", "auto"))

        self._set_combo_by_data(self.cb_effort, vals.get("QWENDIVE_REASONING_EFFORT", "none"))
        self._set_combo_by_data(self.cb_complex_effort, vals.get("QWENDIVE_COMPLEX_REASONING_EFFORT", "low"))
        try:
            self.sp_thinking_tokens.setValue(int(vals.get("QWENDIVE_THINKING_MAX_TOKENS", "1800")))
        except ValueError:
            self.sp_thinking_tokens.setValue(1800)
        self.chk_self_verify.setChecked(vals.get("QWENDIVE_SELF_VERIFY", "1") == "1")
        try:
            self.sp_max_lanes.setValue(max(1, min(8, int(vals.get("QWENDIVE_MAX_LANES", "8")))))
        except ValueError:
            self.sp_max_lanes.setValue(8)
        self.chk_cpu_gateway.setChecked(vals.get("QWENDIVE_CPU_GATEWAY", "1") == "1")
        self.ed_models_dir.setText(vals.get("QWENDIVE_MODELS_DIR", ""))
        self._set_combo_by_data(self.cb_asr_backend, vals.get("QWENDIVE_ASR_BACKEND", "sherpa"))
        self.ed_asr_url.setText(vals.get("QWENDIVE_ASR_CLOUD_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"))
        self.cb_asr_model.setEditText(vals.get("QWENDIVE_ASR_CLOUD_MODEL", "qwen3-asr-flash"))
        self.ed_asr_key.setText(vals.get("QWENDIVE_ASR_API_KEY", ""))
        self.cb_whisper_model.setEditText(vals.get("QWENDIVE_WHISPER_MODEL", "large-v3-turbo"))
        try:
            self.sp_coalesce_ms.setValue(max(0, min(2500, int(vals.get("QWENDIVE_COALESCE_MS", "850")))))
        except ValueError:
            self.sp_coalesce_ms.setValue(850)
        self._sync_asr_controls()
        self.chk_show_intro.setChecked(vals.get("QWENDIVE_SHOW_SCREEN_INTRO", "0") == "1")
        self.chk_auto_update.setChecked(vals.get("QWENDIVE_AUTO_UPDATE", "1") != "0")
        self._sync_thinking_controls()
        return preset

    def load_from_disk(self) -> None:
        vals = load_effective_settings(self.env_path)
        preset = self._apply_values_to_widgets(vals)
        if self.env_path.is_file():
            self._set_banner("info", "已读取当前 .env 配置", f"当前模式：{PRESETS[preset]['title']}。修改后点击「校验并保存」即可生效。")
        else:
            self._set_banner("warn", "尚未创建 .env 文件", "选择一个上方模式并填入参数后点击「校验并保存」，程序会自动为你生成标准 .env。")

    def restore_defaults(self, *, keep_remote_beta: bool = True) -> None:
        """Reset all editable form controls back to factory DEFAULT_VALUES (not saved until user clicks Save)."""
        from urllib.parse import urlsplit

        defaults = dict(DEFAULT_VALUES)
        cur_srv = self.ed_server.text().strip()
        cur_tok = self.ed_token.text().strip()
        srv_host = (urlsplit(cur_srv).hostname or "").lower()
        preserved_remote = False
        if keep_remote_beta and cur_srv and srv_host and srv_host not in ("localhost", "127.0.0.1", "::1", "0.0.0.0") and "your_server_host" not in srv_host:
            defaults["QWENDIVE_SERVER"] = cur_srv
            if cur_tok:
                defaults["QWENDIVE_TOKEN"] = cur_tok
            preserved_remote = True
        self._apply_values_to_widgets(defaults)
        self._set_banner(
            "warn",
            tr("set.reset_banner_t"),
            tr("set.reset_banner_d" if preserved_remote else "set.reset_banner_d_all"),
        )

    def apply_preset(self, preset_key: str) -> None:
        preset = PRESETS.get(preset_key)
        if not preset:
            return
        if preset_key in self._preset_buttons:
            self._preset_buttons[preset_key].setChecked(True)
        cur_srv = self.ed_server.text().strip()
        if cur_srv and "127.0.0.1" not in cur_srv and "localhost" not in cur_srv and "YOUR_SERVER_HOST" not in cur_srv:
            self._last_remote_server = cur_srv

        pv = preset["values"]
        if preset_key == "remote_gpu" and self._last_remote_server:
            self.ed_server.setText(self._last_remote_server)
        else:
            self.ed_server.setText(pv["QWENDIVE_SERVER"])
        self.ed_vlm_url.setText(pv["QWENDIVE_VLLM_URL"])
        self._populate_model_choices(preset_key, pv["QWENDIVE_VLLM_MODEL"])
        self._set_combo_by_data(self.cb_api_style, pv["QWENDIVE_API_STYLE"])
        self.chk_cpu_gateway.setChecked(pv.get("QWENDIVE_CPU_GATEWAY", "1") == "1")
        self._set_banner("info", f"已套用预设：{preset['title']}", preset["subtitle"])

    def collect_values(self) -> dict[str, str]:
        return {
            "QWENDIVE_SERVER": normalize_server_url(self.ed_server.text()),
            "QWENDIVE_TOKEN": self.ed_token.text().strip(),
            "QWENDIVE_VLLM_URL": self.ed_vlm_url.text().strip(),
            "QWENDIVE_VLLM_MODEL": self.cb_model.currentText().strip(),
            "QWENDIVE_API_KEY": self.ed_api_key.text().strip(),
            "QWENDIVE_API_STYLE": str(self.cb_api_style.currentData() or "auto"),
            "QWENDIVE_REASONING_EFFORT": str(self.cb_effort.currentData() or "none"),
            "QWENDIVE_COMPLEX_REASONING_EFFORT": str(self.cb_complex_effort.currentData() or "low"),
            "QWENDIVE_THINKING_MAX_TOKENS": str(self.sp_thinking_tokens.value()),
            "QWENDIVE_SELF_VERIFY": "1" if self.chk_self_verify.isChecked() else "0",
            "QWENDIVE_MAX_LANES": str(self.sp_max_lanes.value()),
            "QWENDIVE_CPU_GATEWAY": "1" if self.chk_cpu_gateway.isChecked() else "0",
            "QWENDIVE_MODELS_DIR": self.ed_models_dir.text().strip(),
            "QWENDIVE_ASR_BACKEND": str(self.cb_asr_backend.currentData() or "sherpa"),
            "QWENDIVE_ASR_CLOUD_URL": self.ed_asr_url.text().strip(),
            "QWENDIVE_ASR_CLOUD_MODEL": self.cb_asr_model.currentText().strip(),
            "QWENDIVE_ASR_API_KEY": self.ed_asr_key.text().strip(),
            "QWENDIVE_WHISPER_MODEL": self.cb_whisper_model.currentText().strip(),
            "QWENDIVE_COALESCE_MS": str(self.sp_coalesce_ms.value()),
            "QWENDIVE_DEV_MODE": "1",
            # No UI switch: keep a value set by hand; saving settings must not turn raw capture on.
            "QWENDIVE_DEV_CAPTURE_MEDIA": load_effective_settings(self.env_path, include_process_env=True).get(
                "QWENDIVE_DEV_CAPTURE_MEDIA", "0"),
            "QWENDIVE_SHOW_SCREEN_INTRO": "1" if self.chk_show_intro.isChecked() else "0",
            "QWENDIVE_AUTO_UPDATE": "1" if self.chk_auto_update.isChecked() else "0",
            "QWENDIVE_LANG": get_lang(self.env_path),
        }

    def _on_check_updates_clicked(self) -> None:
        if self._ready_upd_ver and self._ready_upd_path:
            ok, msg = apply_downloaded_update(Path(self._ready_upd_path), app_root=ROOT)
            self._set_banner("ok" if ok else "error", msg, "")
            if ok:
                QtCore.QTimer.singleShot(500, QtWidgets.QApplication.quit)
            return
        if self._upd_thread is not None and self._upd_thread.isRunning():
            return
        self.btn_check_upd.setEnabled(False)
        self.lbl_upd_status.setText(tr("set.upd_checking"))
        srv = normalize_server_url(self.ed_server.text())
        self._upd_thread = _ManualUpdateWorker(srv, self)
        self._upd_thread.status_changed.connect(self._on_upd_status)
        self._upd_thread.download_ready.connect(self._on_upd_ready)
        self._upd_thread.start()

    def _on_upd_status(self, kind: str, detail: str) -> None:
        if self._cleaned_up:
            return
        if kind == "checking":
            self.lbl_upd_status.setText(tr("set.upd_checking"))
        elif kind == "downloading":
            self.lbl_upd_status.setText(tr("set.upd_downloading", ver=detail))
        elif kind == "latest":
            self.btn_check_upd.setEnabled(True)
            self.lbl_upd_status.setText(tr("set.upd_latest", ver=detail))
            self._set_banner("ok", tr("set.upd_latest", ver=detail), "")
        elif kind == "ready":
            self.btn_check_upd.setEnabled(True)
            self.btn_check_upd.setText(tr("set.btn_install_upd", ver=detail))
            self.lbl_upd_status.setText(tr("set.upd_ready", ver=detail))
            self._set_banner("ok", tr("set.upd_ready", ver=detail), "")
        else:
            self.btn_check_upd.setEnabled(True)
            self.lbl_upd_status.setText(tr("set.upd_err", err=detail))
            self._set_banner("warn", tr("set.upd_err", err=detail), "")

    def _on_upd_ready(self, ver: str, path: str) -> None:
        if self._cleaned_up:
            return
        self._ready_upd_ver = ver
        self._ready_upd_path = path

    def _run_probe(self) -> None:
        vals = self.collect_values()
        errors, _ = validate_settings(vals)
        if errors:
            self._set_banner("error", "请先修正以下格式错误再测试连接：", "；".join(errors[:2]))
            return
        if self._probe_thread is not None and self._probe_thread.isRunning():
            return
        self.btn_probe.setEnabled(False)
        self._set_banner("info", "正在探测网关与模型接口连通性…", "请稍候（最长 4 秒），不会写入或修改 .env。")
        self._probe_thread = _ProbeWorker(vals, self)
        self._probe_thread.finished_probe.connect(self._on_probe_done)
        self._probe_thread.start()

    def _on_probe_done(self, gw: ProbeStatus, llm: ProbeStatus) -> None:
        if self._cleaned_up:
            return
        self.btn_probe.setEnabled(True)
        if gw.ok and llm.ok:
            self._set_banner("ok", f"✅ 全部连通 · {gw.title} | {llm.title}", f"网关：{gw.detail}\n模型：{llm.detail}")
        elif gw.ok or llm.ok:
            self._set_banner("warn", f"⚠️ 部分连通 · 网关：{gw.title} | 模型：{llm.title}", f"网关：{gw.detail}\n模型：{llm.detail}")
        else:
            self._set_banner("error", f"❌ 暂未连通 · 网关：{gw.title} | 模型：{llm.title}", f"网关：{gw.detail}\n模型：{llm.detail}")

    def _on_save_clicked(self) -> None:
        vals = self.collect_values()
        errors, warnings = validate_settings(vals)
        if errors:
            self._set_banner("error", f"发现 {len(errors)} 项填写问题，已阻止写入以保护 .env：", "\n".join(f"• {e}" for e in errors[:3]))
            return
        try:
            saved_path, changed = save_env_file(vals, env_path=self.env_path)
        except OSError as exc:
            self._set_banner("error", "保存 .env 失败", f"请检查文件权限或是否被其他程序占用：{exc}")
            return

        # Reflect any auto-normalized server URL cleanly back in the input box
        self.ed_server.setText(vals["QWENDIVE_SERVER"])
        self.saved_values = vals
        self.changed_keys = changed

        if self._on_saved is not None:
            try:
                self._on_saved(vals, changed)
            except Exception:
                pass

        need_gw_restart = bool(changed & GATEWAY_ONLY_KEYS)
        notes: list[str] = []
        if not changed:
            notes.append("配置未发生变化，文件格式已确认正常。")
        else:
            notes.append(f"已安全更新 {len(changed)} 项配置并写回 {saved_path.name}。")
        if need_gw_restart:
            notes.append("本次修改了网关/模型参数，如网关正在运行请重启网关使其立即生效。")
        if warnings:
            notes.append("注意：" + " ".join(warnings[:2]))
        self._set_banner("ok" if not warnings else "warn", "✅ 配置已校验并保存", "\n".join(notes))


def main() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
    if hasattr(QtCore.Qt, "HighDpiScaleFactorRoundingPolicy"):
        QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    dlg = SettingsDialog()
    dlg.exec_()


if __name__ == "__main__":
    main()
