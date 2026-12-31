"""
JSON预览组件 - 实时显示配置JSON和验证状态
"""
import json
from typing import Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout,
    QHBoxLayout, QFrame
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QColor, QTextCharFormat, QSyntaxHighlighter, QTextDocument
from qfluentwidgets import (
    TextEdit, StrongBodyLabel, CaptionLabel
)

from config.epconfig import EPConfig
from core.validator import EPConfigValidator, ValidationLevel
from gui.styles import SPACE_MD, SPACE_SM
from gui.widgets.drop_overlay import DropOverlayWidget


class JsonSyntaxHighlighter(QSyntaxHighlighter):
    """JSON语法高亮"""

    def __init__(self, document: QTextDocument):
        super().__init__(document)

        self._key_format = QTextCharFormat()
        self._key_format.setForeground(QColor("#9cdcfe"))

        self._string_format = QTextCharFormat()
        self._string_format.setForeground(QColor("#ce9178"))

        self._number_format = QTextCharFormat()
        self._number_format.setForeground(QColor("#b5cea8"))

        self._bool_format = QTextCharFormat()
        self._bool_format.setForeground(QColor("#569cd6"))

        self._null_format = QTextCharFormat()
        self._null_format.setForeground(QColor("#569cd6"))

    def highlightBlock(self, text: str):
        """高亮代码块"""
        import re

        for match in re.finditer(r'"([^"]+)"\s*:', text):
            self.setFormat(match.start(), match.end() - match.start() - 1, self._key_format)

        for match in re.finditer(r':\s*"([^"]*)"', text):
            start = text.find('"', match.start() + 1)
            end = text.find('"', start + 1) + 1
            self.setFormat(start, end - start, self._string_format)

        for match in re.finditer(r':\s*(-?\d+\.?\d*)', text):
            self.setFormat(match.start(1), len(match.group(1)), self._number_format)

        for match in re.finditer(r'\b(true|false)\b', text):
            self.setFormat(match.start(), match.end() - match.start(), self._bool_format)

        for match in re.finditer(r'\bnull\b', text):
            self.setFormat(match.start(), match.end() - match.start(), self._null_format)


class JsonPreviewWidget(QWidget):
    """JSON预览组件"""

    json_file_dropped = pyqtSignal(str)  # 拖放JSON文件路径

    def __init__(self, parent=None):
        super().__init__(parent)

        self._config: Optional[EPConfig] = None
        self._validator: Optional[EPConfigValidator] = None

        self._setup_ui()

    def _setup_ui(self):
        """设置UI（继承 DESIGN.md 双主题 Token）"""
        self.setObjectName("json_preview_panel")
        self.setProperty("class", "ark-card")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_SM, SPACE_SM, SPACE_SM, SPACE_SM)
        layout.setSpacing(SPACE_SM)

        title_label = StrongBodyLabel("配置预览 (JSON)")
        title_label.setProperty("class", "sec-title")
        layout.addWidget(title_label)

        self.text_edit = TextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setAcceptDrops(False)
        self.text_edit.viewport().setAcceptDrops(False)
        self.text_edit.setFont(QFont("Consolas", 10))
        self.text_edit.setProperty("class", "ark-term")
        layout.addWidget(self.text_edit)

        self._highlighter = JsonSyntaxHighlighter(self.text_edit.document())

        self.status_frame = QFrame()
        self.status_frame.setProperty("class", "ark-card-sub")
        status_layout = QHBoxLayout(self.status_frame)
        status_layout.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)

        self.status_icon = CaptionLabel()
        status_layout.addWidget(self.status_icon)

        self.status_label = CaptionLabel("未加载配置")
        self.status_label.setProperty("class", "page-sub")
        status_layout.addWidget(self.status_label)

        status_layout.addStretch()

        self.error_count_label = CaptionLabel()
        self.error_count_label.setProperty("class", "pill-danger")
        self.error_count_label.hide()
        status_layout.addWidget(self.error_count_label)

        self.warning_count_label = CaptionLabel()
        self.warning_count_label.setProperty("class", "pill-warn")
        self.warning_count_label.hide()
        status_layout.addWidget(self.warning_count_label)

        layout.addWidget(self.status_frame)

        # 拖放支持 — 接受 .json 文件导入
        self._drop_overlay = DropOverlayWidget(self)
        self._drop_overlay.set_context((".json",), "释放以导入配置文件")
        self._drop_overlay.file_dropped.connect(self._on_file_dropped)

    def _on_file_dropped(self, file_path: str, drop_pos):
        """处理拖放文件 — 转发为 json_file_dropped 信号"""
        self.json_file_dropped.emit(file_path)

    def set_config(self, config: EPConfig, base_dir: str = ""):
        """设置配置"""
        self._config = config
        self._validator = EPConfigValidator(base_dir)

        self._update_json()
        self._update_validation()

    def update_preview(self):
        """更新预览"""
        if self._config:
            self._update_json()
            self._update_validation()

    def _update_json(self):
        """更新JSON显示"""
        if self._config is None:
            self.text_edit.setText("")
            return

        config_dict = self._config.to_dict(normalize_paths=True)
        json_str = json.dumps(config_dict, ensure_ascii=False, indent=4)
        self.text_edit.setText(json_str)

    def _update_validation(self):
        """更新验证状态"""
        if self._config is None or self._validator is None:
            self.status_label.setText("未加载配置")
            self.status_icon.setText("")
            self.error_count_label.setText("")
            self.warning_count_label.setText("")
            return

        results = self._validator.validate_config(self._config)
        errors = self._validator.get_errors()
        warnings = self._validator.get_warnings()

        if len(errors) == 0:
            self.status_icon.setText("✓")
            self.status_label.setText("配置有效")
            self.status_label.setProperty("class", "pill-ok")
        else:
            self.status_icon.setText("✗")
            self.status_label.setText("配置无效")
            self.status_label.setProperty("class", "pill-danger")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

        if len(errors) > 0:
            self.error_count_label.setText(f"{len(errors)} 个错误")
            tooltip_lines = ["<b>错误列表:</b>"]
            for r in errors:
                tooltip_lines.append(f"• {r.field}: {r.message}")
            self.error_count_label.setToolTip("<br>".join(tooltip_lines))
            self.error_count_label.show()
        else:
            self.error_count_label.setText("")
            self.error_count_label.setToolTip("")
            self.error_count_label.hide()

        if len(warnings) > 0:
            self.warning_count_label.setText(f"{len(warnings)} 个警告")
            tooltip_lines = ["<b>警告列表:</b>"]
            for r in warnings:
                tooltip_lines.append(f"• {r.field}: {r.message}")
            self.warning_count_label.setToolTip("<br>".join(tooltip_lines))
            self.warning_count_label.show()
        else:
            self.warning_count_label.setText("")
            self.warning_count_label.setToolTip("")
            self.warning_count_label.hide()

    def clear(self):
        """清空预览"""
        self._config = None
        self._validator = None
        self.text_edit.setText("")
        self.status_label.setText("未加载配置")
        self.status_icon.setText("")
        self.error_count_label.setText("")
        self.warning_count_label.setText("")
