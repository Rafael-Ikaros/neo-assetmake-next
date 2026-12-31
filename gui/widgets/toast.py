"""
非阻塞式 Toast 浮层提示组件（遵循 DESIGN.md Carbon + Fluent 2 Token）
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from gui.styles import FONT_BASE, FONT_MONO, RADIUS_MD, SPACE_MD, SPACE_SM, get_palette


class ToastBanner(QFrame):
    """锚定在主窗口右上角的轻量级非阻塞反馈条。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("ark_toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)
        lay.setSpacing(SPACE_SM)

        self._tag = QLabel("INFO")
        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        self._msg.setMaximumWidth(360)
        lay.addWidget(self._tag)
        lay.addWidget(self._msg, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_toast(self, message: str, level: str = "info", duration_ms: int = 3200) -> None:
        pal = get_palette()
        level_map = {
            "info": ("INFO", pal.accent, pal.accent_soft),
            "success": ("OK", pal.ok, pal.ok_soft),
            "warning": ("WARN", pal.warn, pal.warn_soft),
            "error": ("ERR", pal.danger, pal.danger_soft),
        }
        tag_text, accent, bg = level_map.get(level, level_map["info"])
        self._tag.setText(tag_text)
        self._msg.setText(message)
        self.setStyleSheet(
            f"QFrame#ark_toast {{ background-color: {pal.surface}; border: 1px solid {accent}; "
            f"border-left: 4px solid {accent}; border-radius: {RADIUS_MD}px; }}"
        )
        self._tag.setStyleSheet(
            f"background-color: {bg}; color: {accent}; font-family: {FONT_MONO}; "
            f"font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 2px;"
        )
        self._msg.setStyleSheet(f"color: {pal.text}; font-size: {FONT_BASE}px; background: transparent;")
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(max(1200, int(duration_ms)))

    def reposition(self) -> None:
        p: Optional[QWidget] = self.parentWidget()
        if p is None:
            return
        x = max(16, p.width() - self.width() - 20)
        y = 54
        self.move(x, y)
