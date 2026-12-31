"""
公共 FluentGroupBox 组件 - 基于原生 SimpleCardWidget 的柔和无硬线分组容器
"""
from PyQt6.QtWidgets import QVBoxLayout
from qfluentwidgets import SimpleCardWidget, StrongBodyLabel


class FluentGroupBox(SimpleCardWidget):
    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(16, 16, 16, 16)
        self.main_layout.setSpacing(12)
        if title:
            self.title_label = StrongBodyLabel(title)
            self.main_layout.addWidget(self.title_label)

    def addLayout(self, layout):
        """添加布局"""
        self.main_layout.addLayout(layout)

    def addWidget(self, widget):
        """添加控件"""
        self.main_layout.addWidget(widget)
