"""Qt review of local, category-only feedback. Sharing is entirely manual."""
from __future__ import annotations

import ctypes
import sqlite3
import sys
import time

from PyQt5 import QtCore, QtWidgets as Qt

if __package__:
    from .feedback import FeedbackStore, KEEP_DAYS, MAX_EVENTS, REASONS
    from .settings_ui import install_no_wheel_selection_guard
    from .ui_theme import FONT_UI, UI_FONT_FAMILY, apply_capture_exclusion, apply_win11_dark_frame
else:
    from feedback import FeedbackStore, KEEP_DAYS, MAX_EVENTS, REASONS
    from settings_ui import install_no_wheel_selection_guard
    from ui_theme import FONT_UI, UI_FONT_FAMILY, apply_capture_exclusion, apply_win11_dark_frame


class FeedbackDialog(Qt.QDialog):
    def __init__(self, store: FeedbackStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("QwenDive · 本机反馈记录")
        flags = (
            self.windowFlags()
            | QtCore.Qt.WindowMinimizeButtonHint
            | QtCore.Qt.WindowMaximizeButtonHint
            | QtCore.Qt.WindowCloseButtonHint
        ) & ~QtCore.Qt.WindowContextHelpButtonHint
        self.setWindowFlags(flags)
        self.resize(770, 620)
        self.setStyleSheet(
            f"QDialog, QWidget {{ font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; }}"
            "QDialog { background: #141414; color: #ECECEC; }"
            "QLabel, QCheckBox { color: #ECECEC; }"
            "QTreeWidget, QPlainTextEdit, QComboBox { background: #1C1C1E; color: #ECECEC; border: 1px solid #2E2E33; border-radius: 7px; }"
            "QHeaderView::section { background: #18181A; color: #9A9AA0; border: none; border-bottom: 1px solid #2A2A2F; padding: 4px 8px; }"
            "QPushButton { background: #222225; color: #ECECEC; border: 1px solid #303035; border-radius: 7px; padding: 5px 11px; font-weight: 600; }"
            "QPushButton:hover { background: #2C2C30; }"
        )
        layout = Qt.QVBoxLayout(self)
        self.toggle = Qt.QCheckBox("在本机记录不满、纠正和连续失败的信号")
        self.toggle.setChecked(store.enabled)
        self.toggle.toggled.connect(self._toggle)
        layout.addWidget(self.toggle)
        note = Qt.QLabel(
            f"反馈库只保存时间和分类，保留 {KEEP_DAYS} 天内最近 {MAX_EVENTS} 条。"
            "关闭后停止新增，已有记录可单独清空。此设置不改变原有会话记忆或屏幕共享。"
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        controls = Qt.QHBoxLayout()
        layout.addLayout(controls)
        self.reason = Qt.QComboBox()
        for key, label in REASONS.items():
            if key not in ("pure", "mixed", "repeat"):
                self.reason.addItem(label, key)
        controls.addWidget(self.reason)
        self.flag = Qt.QPushButton("标记刚才的问题")
        self.flag.clicked.connect(self._mark)
        controls.addWidget(self.flag)
        controls.addStretch()
        controls.addWidget(Qt.QPushButton("刷新", clicked=self._refresh))
        self.clear_button = Qt.QPushButton("清空反馈…", clicked=self._clear)
        controls.addWidget(self.clear_button)

        self.table = Qt.QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels(["本机时间", "反馈", "近期请求（推测）", "最近操作", "执行器状态"])
        self.table.header().setSectionResizeMode(Qt.QHeaderView.ResizeToContents)
        self.table.currentItemChanged.connect(self._preview)
        layout.addWidget(self.table, 1)

        layout.addWidget(Qt.QLabel("GitHub 反馈草稿 · 仅复制下方文字。请在提交前补充复现步骤，避免填写私人信息。"))
        self.preview = Qt.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("尚无可预览的记录")
        layout.addWidget(self.preview, 1)
        bottom = Qt.QHBoxLayout()
        layout.addLayout(bottom)
        self.status = Qt.QLabel()
        bottom.addWidget(self.status, 1)
        self.copy = Qt.QPushButton("复制草稿", clicked=self._copy)
        bottom.addWidget(self.copy)
        bottom.addWidget(Qt.QPushButton("关闭", clicked=self.accept))
        for button in self.findChildren(Qt.QPushButton):
            button.setAutoDefault(False)
        self._wheel_guard = install_no_wheel_selection_guard(self)
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == "win32":
            # Match QwenDive's capture visibility setting & dark chrome cleanly.
            try:
                hwnd = int(self.winId())
                apply_capture_exclusion(hwnd)
                apply_win11_dark_frame(hwnd, rounded=False)
            except Exception:
                pass

    def _toggle(self, enabled):
        try:
            self.store.set_enabled(enabled)
        except sqlite3.Error:
            self.toggle.blockSignals(True)
            self.toggle.setChecked(self.store.enabled)
            self.toggle.blockSignals(False)
            self.status.setText("无法保存设置，请检查本机反馈库。")
            return
        self._refresh()

    def _mark(self):
        saved = self.store.record(self.reason.currentData())
        self._refresh()
        if not saved and not self.store.unavailable:
            self.status.setText("暂未新增，可能短时间内重复标记。")

    def _refresh(self):
        self.table.clear()
        self.rows = self.store.recent()
        for row in self.rows:
            when = time.strftime("%m-%d %H:%M:%S", time.localtime(row.ts))
            self.table.addTopLevelItem(Qt.QTreeWidgetItem([when, *row.labels()]))
        self.flag.setEnabled(self.store.enabled and not self.store.unavailable)
        self.clear_button.setEnabled(bool(self.rows))
        self.table.setCurrentItem(self.table.topLevelItem(0))
        self._preview()
        self.status.setText("无法打开本机反馈库。" if self.store.unavailable else f"共 {len(self.rows)} 条 · 不会自动上传")

    def _preview(self):
        index = self.table.indexOfTopLevelItem(self.table.currentItem())
        self.preview.setPlainText(self.rows[index].markdown() if index >= 0 else "")
        self.copy.setEnabled(index >= 0)

    def _copy(self):
        text = self.preview.toPlainText()
        if text:
            Qt.QApplication.clipboard().setText(text)
            self.status.setText("已复制草稿，可手动粘贴到 GitHub Issue。")

    def _clear(self):
        if Qt.QMessageBox.question(self, "清空反馈", "清空本机全部反馈记录？此操作无法撤销。",
                                  Qt.QMessageBox.Yes | Qt.QMessageBox.No, Qt.QMessageBox.No) != Qt.QMessageBox.Yes:
            return
        try:
            self.store.clear()
        except sqlite3.Error:
            self.status.setText("未能清空反馈记录，请稍后再试。")
            return
        self._refresh()
