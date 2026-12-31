"""
干员素材推送与编码适配实时进度弹窗（原生 Microsoft Fluent 2）

展示完整的 4 阶段真实流水线：
1/4 云端下载 -> 2/4 编码体检与适配 -> 3/4 EPM 写入设备 -> 4/4 导入完成
支持双主题（PRTS 深色 / 莱茵浅色）、后台运行不中断传输、失败重试。
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
)
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
)

from gui.styles import (
    RADIUS_MD,
    RADIUS_SM,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
    SPACE_XS,
    get_palette,
)

STAGE_TITLES = {
    1: "1/4 云端下载",
    2: "2/4 编码体检与适配",
    3: "3/4 EPM 写入设备",
    4: "4/4 导入完成",
}


def _fmt_size(size_b: int | float | None) -> str:
    b = int(size_b or 0)
    if b <= 0:
        return ""
    if b < 1024 * 1024:
        return f"{b / 1024:.0f} KB"
    return f"{b / (1024 * 1024):.1f} MB"


class OperatorTransferDialog(QDialog):
    """原生 Microsoft Fluent 2 干员一键推送与转码适配进度弹窗。"""

    retry_requested = pyqtSignal()

    def __init__(
        self,
        item: dict,
        to_sd: bool = False,
        cover_pixmap: Optional[QPixmap] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._item = dict(item or {})
        self._to_sd = bool(to_sd)
        self._cover_pixmap = cover_pixmap
        self._finished = False
        self._failed = False

        name = str(self._item.get("name") or self._item.get("id") or "干员素材")
        self.setWindowTitle(f"推送干员 — {name}")
        self.setFixedWidth(500)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName("op_transfer_dialog")
        self._apply_dialog_theme()
        self._setup_ui()

    def _apply_dialog_theme(self) -> None:
        pal = get_palette()
        self.setStyleSheet(
            f"""
            QDialog#op_transfer_dialog {{
                background-color: {pal.bg};
                color: {pal.text};
            }}
            QDialog#op_transfer_dialog QLabel#op_cover_box {{
                background-color: #06090f;
                color: {pal.term_text};
                border: 1px solid {pal.border};
                border-radius: {RADIUS_MD}px;
                font-weight: 700;
            }}
            QDialog#op_transfer_dialog QLabel.op-pill {{
                background-color: {pal.surface_sub};
                color: {pal.muted};
                border-radius: {RADIUS_SM}px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel.op-pill-accent {{
                background-color: {pal.accent_soft};
                color: {pal.accent};
                border-radius: {RADIUS_SM}px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel.op-pill-ok {{
                background-color: {pal.ok_soft};
                color: {pal.ok};
                border-radius: {RADIUS_SM}px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel.op-pill-warn {{
                background-color: {pal.warn_soft};
                color: {pal.warn};
                border-radius: {RADIUS_SM}px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel.op-pill-danger {{
                background-color: {pal.danger_soft};
                color: {pal.danger};
                border-radius: {RADIUS_SM}px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel#op_result_ok {{
                color: {pal.ok};
                font-weight: 600;
            }}
            QDialog#op_transfer_dialog QLabel#op_result_err {{
                color: {pal.danger};
                font-weight: 600;
            }}
            """
        )

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        root.setSpacing(SPACE_LG)

        # 1. 干员信息卡片
        info_card = SimpleCardWidget()
        ic_lay = QHBoxLayout(info_card)
        ic_lay.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_MD)
        ic_lay.setSpacing(SPACE_LG)

        self.lbl_cover = QLabel("OP")
        self.lbl_cover.setObjectName("op_cover_box")
        self.lbl_cover.setFixedSize(72, 96)
        self.lbl_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._cover_pixmap is not None and not self._cover_pixmap.isNull():
            self.lbl_cover.setPixmap(
                self._cover_pixmap.scaled(
                    68,
                    92,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        ic_lay.addWidget(self.lbl_cover)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(SPACE_XS)

        name = str(self._item.get("name") or self._item.get("id") or "未命名干员")
        self.lbl_op_name = StrongBodyLabel(name)
        meta_col.addWidget(self.lbl_op_name)

        meta_parts = []
        for k in ("faction", "author", "code_name"):
            v = str(self._item.get(k) or "").strip()
            if v and v not in meta_parts:
                meta_parts.append(v)
        sz_txt = _fmt_size(self._item.get("size") or self._item.get("size_bytes") or 0)
        if sz_txt:
            meta_parts.append(sz_txt)
        self.lbl_op_meta = CaptionLabel(" · ".join(meta_parts) or "ArkEPass 云端干员素材")
        self.lbl_op_meta.setWordWrap(True)
        meta_col.addWidget(self.lbl_op_meta)
        meta_col.addStretch()

        pills_row = QHBoxLayout()
        pills_row.setSpacing(SPACE_SM)
        target_txt = "TF 卡 (0:/assets)" if self._to_sd else "板载 Flash (1:/assets)"
        self.lbl_target_pill = QLabel(target_txt)
        self.lbl_target_pill.setProperty("class", "op-pill-accent")
        self.lbl_codec_badge = QLabel("待体检")
        self.lbl_codec_badge.setProperty("class", "op-pill")
        pills_row.addWidget(self.lbl_target_pill)
        pills_row.addWidget(self.lbl_codec_badge)
        pills_row.addStretch()
        meta_col.addLayout(pills_row)

        ic_lay.addLayout(meta_col, 1)
        root.addWidget(info_card)

        # 2. 4 阶段进度条区域
        prog_card = SimpleCardWidget()
        pc_lay = QVBoxLayout(prog_card)
        pc_lay.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_MD)
        pc_lay.setSpacing(SPACE_SM)

        hdr = QHBoxLayout()
        self.lbl_stage_title = StrongBodyLabel(STAGE_TITLES[1])
        self.lbl_pct = CaptionLabel("0%")
        hdr.addWidget(self.lbl_stage_title, 1)
        hdr.addWidget(self.lbl_pct)
        pc_lay.addLayout(hdr)

        self.progress_bar = ProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        pc_lay.addWidget(self.progress_bar)

        self.lbl_detail = CaptionLabel("正在准备下载与编码体检流水线...")
        self.lbl_detail.setWordWrap(True)
        pc_lay.addWidget(self.lbl_detail)
        root.addWidget(prog_card)

        # 3. 终态提示 + 底部操作区
        self.lbl_result = QLabel("")
        self.lbl_result.setWordWrap(True)
        self.lbl_result.setVisible(False)
        root.addWidget(self.lbl_result)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACE_SM)
        btn_row.addStretch()

        self.btn_background = PushButton(FluentIcon.MINIMIZE, "后台运行")
        self.btn_background.setAutoDefault(False)
        self.btn_background.setDefault(False)
        self.btn_background.clicked.connect(self._on_background_clicked)

        self.btn_retry = PrimaryPushButton(FluentIcon.SYNC, "重试")
        self.btn_retry.setAutoDefault(False)
        self.btn_retry.setDefault(False)
        self.btn_retry.clicked.connect(self._on_retry_clicked)
        self.btn_retry.setVisible(False)

        self.btn_close = PushButton("关闭")
        self.btn_close.setAutoDefault(False)
        self.btn_close.setDefault(False)
        self.btn_close.clicked.connect(self.reject)
        self.btn_close.setVisible(False)

        self.btn_done = PrimaryPushButton(FluentIcon.ACCEPT, "完成")
        self.btn_done.setAutoDefault(False)
        self.btn_done.setDefault(False)
        self.btn_done.clicked.connect(self.accept)
        self.btn_done.setVisible(False)

        btn_row.addWidget(self.btn_background)
        btn_row.addWidget(self.btn_retry)
        btn_row.addWidget(self.btn_close)
        btn_row.addWidget(self.btn_done)
        root.addLayout(btn_row)

    def _on_background_clicked(self) -> None:
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.hide()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and not self._finished and not self._failed:
            event.ignore()
            return
        super().keyPressEvent(event)

    def _on_retry_clicked(self) -> None:
        self.reset_for_retry()
        self.retry_requested.emit()

    def reset_for_retry(self) -> None:
        self._finished = False
        self._failed = False
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.lbl_result.setVisible(False)
        self.lbl_result.setText("")
        self.btn_background.setVisible(True)
        self.btn_retry.setVisible(False)
        self.btn_close.setVisible(False)
        self.btn_done.setVisible(False)
        self.set_codec_badge("待体检", "neutral")
        self.set_progress(1, 0, "正在重新发起下载与适配...")

    def set_codec_badge(self, text: str, status: str = "neutral") -> None:
        cls_map = {
            "ok": "op-pill-ok",
            "warn": "op-pill-warn",
            "danger": "op-pill-danger",
            "accent": "op-pill-accent",
            "neutral": "op-pill",
        }
        self.lbl_codec_badge.setText(text)
        self.lbl_codec_badge.setProperty("class", cls_map.get(status, "op-pill"))
        self.lbl_codec_badge.style().unpolish(self.lbl_codec_badge)
        self.lbl_codec_badge.style().polish(self.lbl_codec_badge)

    def set_progress(self, stage_idx: int, pct: int, detail: str = "") -> None:
        stage_num = max(1, min(4, int(stage_idx)))
        val = max(0, min(100, int(pct)))
        self.lbl_stage_title.setText(STAGE_TITLES[stage_num])
        self.progress_bar.setValue(val)
        self.lbl_pct.setText(f"{val}%")
        if detail:
            self.lbl_detail.setText(detail)

    def mark_finished(self, summary: str = "") -> None:
        self._finished = True
        self._failed = False
        self.set_progress(4, 100, summary or "干员素材已成功写入通行证并生效。")
        self.lbl_result.setObjectName("op_result_ok")
        self.lbl_result.setText("✓ 干员导入已完成，点击下方「完成」关闭窗口")
        self.lbl_result.style().unpolish(self.lbl_result)
        self.lbl_result.style().polish(self.lbl_result)
        self.lbl_result.setVisible(True)
        self.btn_background.setVisible(False)
        self.btn_retry.setVisible(False)
        self.btn_close.setVisible(False)
        self.btn_done.setVisible(True)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.adjustSize()
        self.show()
        self.raise_()
        self.activateWindow()

    def mark_failed(self, error_msg: str) -> None:
        self._finished = False
        self._failed = True
        msg = str(error_msg or "未知错误").strip()
        self.lbl_detail.setText(msg)
        self.lbl_result.setObjectName("op_result_err")
        self.lbl_result.setText(f"✕ 导入失败：{msg}")
        self.lbl_result.style().unpolish(self.lbl_result)
        self.lbl_result.style().polish(self.lbl_result)
        self.lbl_result.setVisible(True)
        self.btn_background.setVisible(False)
        self.btn_done.setVisible(False)
        self.btn_retry.setVisible(True)
        self.btn_close.setVisible(True)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.adjustSize()
        self.show()
        self.raise_()
        self.activateWindow()
