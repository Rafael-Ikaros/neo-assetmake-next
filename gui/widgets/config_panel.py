"""
配置面板 - 原生 Microsoft Fluent 2 左侧配置控制台

特性：
- 顶部原生 Fluent 2 SegmentedWidget + QStackedWidget（4 页：基本信息 / 视频配置 / 过渡效果 / 叠加 UI），
  每页独立无边框 QScrollArea；
- 底部常驻「验证配置 / 导出素材 / 导出并直推通行证」操作栏，切到任何页签都可一键执行；
- 叠加 UI 完整对齐 ArkEpass-RTOS 固件 13 套模板：
  - arknights / endfield：主代号 + 异格定语双输入框（自动 split/compose）、条码同步代号、endfield 不透明面板开关；
  - starrail / genshin / zzz / wuwa / bangdream / manosaba / danganronpa_v3 / eva：13 字段通用通行证表单；
  - image / bluearchive：图片叠加表单。
"""

from __future__ import annotations

import os
import shutil
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
    ComboBox,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    RadioButton,
    SegmentedWidget,
    SimpleCardWidget,
    SpinBox,
    TextEdit,
)

from config.constants import (
    OVERLAY_TYPE_LABELS,
    OVERLAY_TYPES,
    RESOLUTION_SPECS,
    TRANSITION_TYPES,
    microseconds_to_seconds,
)
from config.epconfig import (
    ARKNIGHTS_FAMILY_OVERLAY_TYPES,
    IMAGE_FAMILY_OVERLAY_TYPES,
    PROFILE_OVERLAY_TYPES,
    ArknightsOverlayOptions,
    EPConfig,
    ImageOverlayOptions,
    Overlay,
    OverlayType,
    PassProfileOverlayOptions,
    ScreenType,
    Transition,
    TransitionOptions,
    TransitionType,
)
from gui.styles import SPACE_MD, SPACE_SM, SPACE_XS
from gui.widgets.fluent_group_box import FluentGroupBox


class ConfigPanel(QWidget):
    """素材工坊左侧配置面板（原生 Fluent 2 分段切页 + 底部常驻导出操作栏）。"""

    config_changed = pyqtSignal()  # 配置变更信号
    video_file_selected = pyqtSignal(str)  # 视频文件选择信号
    intro_video_selected = pyqtSignal(str)  # 入场视频文件选择信号
    loop_image_selected = pyqtSignal(str)  # 循环图片选择信号
    loop_mode_changed = pyqtSignal(bool)  # 循环模式切换信号 (True=图片, False=视频)
    validate_requested = pyqtSignal()  # 验证配置请求信号
    export_requested = pyqtSignal()  # 导出素材请求信号
    capture_frame_requested = pyqtSignal()  # 截取视频帧请求信号
    transition_image_changed = pyqtSignal(
        str, str
    )  # 过渡图片变更信号 (trans_type, abs_path)
    remote_upload_requested = pyqtSignal()  # 远程上传请求信号

    def __init__(self, parent=None):
        super().__init__(parent)

        self._config: Optional[EPConfig] = None
        self._base_dir: str = ""
        self._updating = False  # 防止循环更新

        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self):
        """构建原生 Fluent 2 顶部分段切换 + 中部独立滚动页 + 底部常驻操作栏。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACE_SM, SPACE_XS, SPACE_SM, SPACE_SM)
        root.setSpacing(SPACE_SM)

        # 顶部 4 页原生 SegmentedWidget（显式忽略 clicked bool 参数，统一 32px 高）
        self.section_seg = SegmentedWidget()
        for idx, (rk, title) in enumerate((
            ("basic", "基本信息"),
            ("video", "视频配置"),
            ("transition", "过渡效果"),
            ("overlay", "叠加 UI"),
        )):
            self.section_seg.addItem(
                rk, title, onClick=lambda _c=False, i=idx: self._switch_section(i)
            )
        self.section_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _item in self.section_seg.items.values():
            _item.setFixedHeight(32)
        self.section_seg.setFixedHeight(32)
        root.addWidget(self.section_seg)

        # 中部 4 页堆叠，每页独立无边框 QScrollArea
        self.section_stack = QStackedWidget()
        self.tab_basic = self._create_basic_tab()
        self.tab_video = self._create_video_tab()
        self.tab_transition = self._create_transition_tab()
        self.tab_overlay = self._create_overlay_tab()

        self.section_stack.addWidget(self._wrap_scroll_page(self.tab_basic))
        self.section_stack.addWidget(self._wrap_scroll_page(self.tab_video))
        self.section_stack.addWidget(self._wrap_scroll_page(self.tab_transition))
        self.section_stack.addWidget(self._wrap_scroll_page(self.tab_overlay))
        root.addWidget(self.section_stack, 1)

        # 底部常驻操作栏（任何标签页均可见可点击）
        self.actions_bar = SimpleCardWidget()
        act_lay = QVBoxLayout(self.actions_bar)
        act_lay.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)
        act_lay.setSpacing(SPACE_SM)

        top_btns = QHBoxLayout()
        top_btns.setContentsMargins(0, 0, 0, 0)
        top_btns.setSpacing(SPACE_SM)
        self.btn_validate = PushButton(FluentIcon.ACCEPT, "验证配置")
        self.btn_validate.setToolTip("验证配置是否有效 (Ctrl+T)")
        self.btn_export = PushButton(FluentIcon.DOWNLOAD, "导出素材")
        self.btn_export.setToolTip("导出素材文件 (Ctrl+E)")
        top_btns.addWidget(self.btn_validate, 1)
        top_btns.addWidget(self.btn_export, 1)
        act_lay.addLayout(top_btns)

        self.btn_remote_upload = PrimaryPushButton(FluentIcon.CLOUD, "导出并直推通行证")
        self.btn_remote_upload.setToolTip("导出素材包并通过 Go Sidecar EPM 直推至电子通行证")
        act_lay.addWidget(self.btn_remote_upload)

        root.addWidget(self.actions_bar)

        self.setMinimumWidth(380)
        self.setMaximumWidth(500)
        self._switch_section(0)

    def _switch_section(self, idx: int) -> None:
        keys = ("basic", "video", "transition", "overlay")
        idx = max(0, min(len(keys) - 1, int(idx)))
        self.section_stack.setCurrentIndex(idx)
        self.section_seg.setCurrentItem(keys[idx])

    @staticmethod
    def _wrap_scroll_page(widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(widget)
        return scroll

    def _create_basic_tab(self) -> QWidget:
        """创建基本信息选项卡"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(2, 4, 6, 8)
        layout.setSpacing(SPACE_SM)

        group_uuid = FluentGroupBox("UUID")
        uuid_layout = QHBoxLayout()
        self.edit_uuid = LineEdit()
        self.edit_uuid.setReadOnly(True)
        self.edit_uuid.setToolTip("素材的唯一标识符")
        uuid_layout.addWidget(self.edit_uuid)
        self.btn_new_uuid = PushButton("生成新UUID")
        self.btn_new_uuid.setToolTip("生成新的唯一标识符")
        uuid_layout.addWidget(self.btn_new_uuid)
        group_uuid.addLayout(uuid_layout)
        layout.addWidget(group_uuid)

        group_info = FluentGroupBox("基本信息")
        info_layout = QFormLayout()

        self.edit_name = LineEdit()
        self.edit_name.setPlaceholderText("素材名称")
        self.edit_name.setToolTip("素材显示名称")
        info_layout.addRow("名称:", self.edit_name)

        self.edit_description = TextEdit()
        self.edit_description.setMaximumHeight(80)
        self.edit_description.setPlaceholderText("素材描述")
        self.edit_description.setToolTip("素材详细描述")
        self.edit_description.setAcceptRichText(False)
        info_layout.addRow("描述:", self.edit_description)

        self.combo_screen = ComboBox()
        for screen in RESOLUTION_SPECS:
            desc = RESOLUTION_SPECS[screen].get("description", screen)
            self.combo_screen.addItem(desc, userData=screen)
        self.combo_screen.setToolTip("选择目标屏幕分辨率")
        info_layout.addRow("分辨率:", self.combo_screen)

        group_info.addLayout(info_layout)
        layout.addWidget(group_info)

        group_icon = FluentGroupBox("图标")
        icon_layout = QHBoxLayout()
        self.edit_icon = LineEdit()
        self.edit_icon.setPlaceholderText("图标文件路径")
        self.edit_icon.setToolTip("素材图标文件路径")
        icon_layout.addWidget(self.edit_icon)
        self.btn_browse_icon = PushButton("浏览...")
        self.btn_browse_icon.setToolTip("选择图标文件")
        icon_layout.addWidget(self.btn_browse_icon)
        self.btn_capture_frame = PushButton("截取视频帧")
        self.btn_capture_frame.setToolTip("从当前视频帧截取作为图标")
        icon_layout.addWidget(self.btn_capture_frame)
        group_icon.addLayout(icon_layout)
        layout.addWidget(group_icon)

        layout.addStretch()
        return widget

    def _create_video_tab(self) -> QWidget:
        """创建视频配置选项卡"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(2, 4, 6, 8)
        layout.setSpacing(SPACE_SM)

        group_loop = FluentGroupBox("循环视频 (必选)")
        loop_main_layout = QVBoxLayout()

        mode_layout = QHBoxLayout()
        self.radio_loop_video = RadioButton("视频")
        self.radio_loop_video.setToolTip("使用视频文件作为循环背景")
        self.radio_loop_image = RadioButton("图片")
        self.radio_loop_image.setToolTip("使用静态图片作为循环背景")
        self.radio_loop_video.setChecked(True)
        self.loop_mode_group = QButtonGroup(self)
        self.loop_mode_group.addButton(self.radio_loop_video, 0)
        self.loop_mode_group.addButton(self.radio_loop_image, 1)
        mode_layout.addWidget(BodyLabel("模式:"))
        mode_layout.addWidget(self.radio_loop_video)
        mode_layout.addWidget(self.radio_loop_image)
        mode_layout.addStretch()
        loop_main_layout.addLayout(mode_layout)

        file_layout = QHBoxLayout()
        self.edit_loop_file = LineEdit()
        self.edit_loop_file.setPlaceholderText("loop.mp4")
        self.edit_loop_file.setToolTip("循环视频/图片文件路径")
        file_layout.addWidget(self.edit_loop_file)
        self.btn_browse_loop = PushButton("浏览...")
        self.btn_browse_loop.setToolTip("选择循环视频/图片文件")
        file_layout.addWidget(self.btn_browse_loop)
        loop_main_layout.addLayout(file_layout)
        group_loop.addLayout(loop_main_layout)
        layout.addWidget(group_loop)

        group_intro = FluentGroupBox("入场视频 (可选)")
        intro_layout = QFormLayout()

        self.check_intro_enabled = CheckBox("启用入场动画")
        self.check_intro_enabled.setToolTip("是否启用入场动画效果")
        intro_layout.addRow(self.check_intro_enabled)

        intro_file_layout = QHBoxLayout()
        self.edit_intro_file = LineEdit()
        self.edit_intro_file.setPlaceholderText("intro.mp4")
        self.edit_intro_file.setToolTip("入场动画视频文件路径")
        intro_file_layout.addWidget(self.edit_intro_file)
        self.btn_browse_intro = PushButton("浏览...")
        self.btn_browse_intro.setToolTip("选择入场动画视频文件")
        intro_file_layout.addWidget(self.btn_browse_intro)
        intro_layout.addRow("文件:", intro_file_layout)

        self.spin_intro_duration = SpinBox()
        self.spin_intro_duration.setRange(0, 600000000)
        self.spin_intro_duration.setSingleStep(100000)
        self.spin_intro_duration.setSuffix(" 微秒")
        self.spin_intro_duration.setValue(5000000)
        self.spin_intro_duration.setToolTip("入场动画持续时间(微秒)")
        intro_layout.addRow("时长:", self.spin_intro_duration)

        self.label_intro_seconds = CaptionLabel("= 5.0 秒")
        intro_layout.addRow("", self.label_intro_seconds)
        group_intro.addLayout(intro_layout)
        layout.addWidget(group_intro)

        layout.addStretch()
        return widget

    def _create_transition_tab(self) -> QWidget:
        """创建过渡效果选项卡"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(2, 4, 6, 8)
        layout.setSpacing(SPACE_SM)

        group_in = FluentGroupBox("进入过渡 (transition_in)")
        in_layout = QFormLayout()

        self.combo_trans_in_type = ComboBox()
        for t in TRANSITION_TYPES:
            self.combo_trans_in_type.addItem(t, userData=t)
        self.combo_trans_in_type.setToolTip("进入过渡效果类型")
        in_layout.addRow("类型:", self.combo_trans_in_type)

        self.spin_trans_in_duration = SpinBox()
        self.spin_trans_in_duration.setRange(0, 30000000)
        self.spin_trans_in_duration.setSingleStep(50000)
        self.spin_trans_in_duration.setValue(500000)
        self.spin_trans_in_duration.setToolTip("进入过渡持续时间(微秒)")
        in_layout.addRow("时长(微秒):", self.spin_trans_in_duration)

        color_layout_in = QHBoxLayout()
        self.edit_trans_in_color = LineEdit()
        self.edit_trans_in_color.setText("#000000")
        self.edit_trans_in_color.setToolTip("进入过渡背景颜色")
        color_layout_in.addWidget(self.edit_trans_in_color)
        self.btn_trans_in_color = PushButton("选择颜色")
        self.btn_trans_in_color.setToolTip("选择进入过渡背景颜色")
        color_layout_in.addWidget(self.btn_trans_in_color)
        in_layout.addRow("背景色:", color_layout_in)

        image_layout_in = QHBoxLayout()
        self.edit_trans_in_image = LineEdit()
        self.edit_trans_in_image.setPlaceholderText("可选，用于过渡效果的图片")
        self.edit_trans_in_image.setToolTip("进入过渡使用的图片")
        image_layout_in.addWidget(self.edit_trans_in_image)
        self.btn_trans_in_image = PushButton("浏览...")
        self.btn_trans_in_image.setToolTip("选择进入过渡图片")
        self.btn_trans_in_image.clicked.connect(
            lambda: self._browse_transition_image("in")
        )
        image_layout_in.addWidget(self.btn_trans_in_image)
        in_layout.addRow("过渡图片:", image_layout_in)
        group_in.addLayout(in_layout)
        layout.addWidget(group_in)

        group_loop = FluentGroupBox("循环过渡 (transition_loop)")
        loop_layout = QFormLayout()

        self.combo_trans_loop_type = ComboBox()
        for t in TRANSITION_TYPES:
            self.combo_trans_loop_type.addItem(t, userData=t)
        self.combo_trans_loop_type.setToolTip("循环过渡效果类型")
        loop_layout.addRow("类型:", self.combo_trans_loop_type)

        self.spin_trans_loop_duration = SpinBox()
        self.spin_trans_loop_duration.setRange(0, 30000000)
        self.spin_trans_loop_duration.setSingleStep(50000)
        self.spin_trans_loop_duration.setValue(500000)
        self.spin_trans_loop_duration.setToolTip("循环过渡持续时间(微秒)")
        loop_layout.addRow("时长(微秒):", self.spin_trans_loop_duration)

        color_layout_loop = QHBoxLayout()
        self.edit_trans_loop_color = LineEdit()
        self.edit_trans_loop_color.setText("#000000")
        self.edit_trans_loop_color.setToolTip("循环过渡背景颜色")
        color_layout_loop.addWidget(self.edit_trans_loop_color)
        self.btn_trans_loop_color = PushButton("选择颜色")
        self.btn_trans_loop_color.setToolTip("选择循环过渡背景颜色")
        color_layout_loop.addWidget(self.btn_trans_loop_color)
        loop_layout.addRow("背景色:", color_layout_loop)

        image_layout_loop = QHBoxLayout()
        self.edit_trans_loop_image = LineEdit()
        self.edit_trans_loop_image.setPlaceholderText("可选，用于过渡效果的图片")
        self.edit_trans_loop_image.setToolTip("循环过渡使用的图片")
        image_layout_loop.addWidget(self.edit_trans_loop_image)
        self.btn_trans_loop_image = PushButton("浏览...")
        self.btn_trans_loop_image.setToolTip("选择循环过渡图片")
        self.btn_trans_loop_image.clicked.connect(
            lambda: self._browse_transition_image("loop")
        )
        image_layout_loop.addWidget(self.btn_trans_loop_image)
        loop_layout.addRow("过渡图片:", image_layout_loop)
        group_loop.addLayout(loop_layout)
        layout.addWidget(group_loop)

        layout.addStretch()
        return widget

    def _create_overlay_tab(self) -> QWidget:
        """创建叠加UI选项卡（支持固件全部 12 套模板 + 异格干员双输入 + 多二游 13 字段表单）。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(2, 4, 6, 8)
        layout.setSpacing(SPACE_SM)

        group_type = FluentGroupBox("叠加 UI 模板")
        type_layout = QFormLayout()

        self.combo_overlay_type = ComboBox()
        for t in OVERLAY_TYPES:
            label = OVERLAY_TYPE_LABELS.get(t, t)
            self.combo_overlay_type.addItem(label, userData=t)
        self.combo_overlay_type.setToolTip("选择通行证叠加 UI 模板（完整对齐固件 operators.c）")
        type_layout.addRow("模板:", self.combo_overlay_type)
        group_type.addLayout(type_layout)
        layout.addWidget(group_type)

        self.overlay_stack = QStackedWidget()

        # Index 0: 无叠加占位
        self.overlay_stack.addWidget(QWidget())

        # Index 1: 明日方舟 / 终末地选项 (arknights / endfield)
        self.arknights_widget = QWidget()
        ark_main_layout = QVBoxLayout(self.arknights_widget)
        ark_main_layout.setContentsMargins(0, 0, 0, 0)

        self.group_arknights = FluentGroupBox("明日方舟 / 终末地通行证选项")
        ark_layout = QFormLayout()

        self.spin_ark_appear = SpinBox()
        self.spin_ark_appear.setRange(0, 600000000)
        self.spin_ark_appear.setValue(100000)
        self.spin_ark_appear.setToolTip("叠加UI出现时间(微秒)")
        ark_layout.addRow("出现时间(微秒):", self.spin_ark_appear)

        self.edit_ark_name = LineEdit()
        self.edit_ark_name.setText("OPERATOR")
        self.edit_ark_name.setPlaceholderText("如 LAPPLAND / AMIYA")
        self.edit_ark_name.setToolTip("干员主代号，显示在UI大号字体区域")
        ark_layout.addRow("干员主代号:", self.edit_ark_name)

        self.edit_ark_epithet = LineEdit()
        self.edit_ark_epithet.setPlaceholderText("可选，如 THE DECADENZA 或 UNCHAINED")
        self.edit_ark_epithet.setToolTip("异格干员定语（留空为普通干员）")
        ark_layout.addRow("异格定语(可选):", self.edit_ark_epithet)

        self.lbl_ark_alter_hint = CaptionLabel(
            "留空为普通干员；填写如 THE DECADENZA 或任意自定义定语将自动触发固件双字号底对齐排版"
        )
        self.lbl_ark_alter_hint.setWordWrap(True)
        ark_layout.addRow("", self.lbl_ark_alter_hint)

        self.chk_ark_opaque_panel = CheckBox("不透明信息面板 (opaque_panel)")
        self.chk_ark_opaque_panel.setToolTip("仅终末地 (endfield) 生效：启用纯色不透明底部信息面板")
        self.chk_ark_opaque_panel.setVisible(False)
        ark_layout.addRow("", self.chk_ark_opaque_panel)

        self.edit_ark_top_left_rhodes = LineEdit()
        self.edit_ark_top_left_rhodes.setPlaceholderText("可选，非空时替代默认Rhodes Logo")
        self.edit_ark_top_left_rhodes.setToolTip("左上角自定义文字（旋转90°竖排显示），留空使用默认图片")
        ark_layout.addRow("左上角文字:", self.edit_ark_top_left_rhodes)

        self.edit_ark_top_right_bar_text = LineEdit()
        self.edit_ark_top_right_bar_text.setPlaceholderText("可选，非空时覆盖右上栏文字")
        self.edit_ark_top_right_bar_text.setToolTip("右上角栏自定义文字（旋转90°竖排显示）")
        ark_layout.addRow("右上栏文字:", self.edit_ark_top_right_bar_text)

        self.edit_ark_code = LineEdit()
        self.edit_ark_code.setText("ARKNIGHTS - UNK0")
        self.edit_ark_code.setToolTip("干员代号，显示在名称下方")
        ark_layout.addRow("干员代号:", self.edit_ark_code)

        barcode_layout = QHBoxLayout()
        barcode_layout.setSpacing(SPACE_XS)
        self.edit_ark_barcode = LineEdit()
        self.edit_ark_barcode.setText("ARKNIGHTS - UNK0")
        self.edit_ark_barcode.setToolTip("条码右侧编号文本（官方正序如 ARKNIGHTS - SR04）")
        self.btn_sync_barcode = PushButton("同步代号")
        self.btn_sync_barcode.setToolTip("将上方「干员代号」一键同步至条码文本")
        barcode_layout.addWidget(self.edit_ark_barcode, 1)
        barcode_layout.addWidget(self.btn_sync_barcode)
        ark_layout.addRow("条码文本:", barcode_layout)

        self.edit_ark_aux = TextEdit()
        self.edit_ark_aux.setMaximumHeight(60)
        self.edit_ark_aux.setPlainText(
            "Operator of Rhodes Island\nUndefined/Rhodes Island\n Hypergryph"
        )
        self.edit_ark_aux.setToolTip("辅助描述文本")
        self.edit_ark_aux.setAcceptRichText(False)
        ark_layout.addRow("辅助文本:", self.edit_ark_aux)

        self.edit_ark_staff = LineEdit()
        self.edit_ark_staff.setText("STAFF")
        self.edit_ark_staff.setToolTip("STAFF标签文本")
        ark_layout.addRow("STAFF文本:", self.edit_ark_staff)

        color_layout = QHBoxLayout()
        self.edit_ark_color = LineEdit()
        self.edit_ark_color.setText("#000000")
        self.edit_ark_color.setToolTip("主题颜色，影响装饰线条")
        color_layout.addWidget(self.edit_ark_color)
        self.btn_ark_color = PushButton("选择颜色")
        self.btn_ark_color.setToolTip("选择主题颜色")
        color_layout.addWidget(self.btn_ark_color)
        ark_layout.addRow("主题颜色:", color_layout)

        class_icon_layout = QHBoxLayout()
        self.edit_ark_class_icon = LineEdit()
        self.edit_ark_class_icon.setPlaceholderText("可选，50x50")
        self.edit_ark_class_icon.setReadOnly(True)
        self.edit_ark_class_icon.setToolTip("职业图标，建议尺寸50x50像素")
        class_icon_layout.addWidget(self.edit_ark_class_icon)
        self.btn_ark_class_icon = PushButton("选择...")
        self.btn_ark_class_icon.setToolTip("选择职业图标文件")
        class_icon_layout.addWidget(self.btn_ark_class_icon)
        self.btn_clear_class_icon = PushButton("清除")
        self.btn_clear_class_icon.setToolTip("清除职业图标")
        class_icon_layout.addWidget(self.btn_clear_class_icon)
        ark_layout.addRow("职业图标:", class_icon_layout)

        logo_layout = QHBoxLayout()
        self.edit_ark_logo = LineEdit()
        self.edit_ark_logo.setPlaceholderText("可选，75x35")
        self.edit_ark_logo.setReadOnly(True)
        self.edit_ark_logo.setToolTip("自定义Logo，建议尺寸75x35像素")
        logo_layout.addWidget(self.edit_ark_logo)
        self.btn_ark_logo = PushButton("选择...")
        self.btn_ark_logo.setToolTip("选择Logo文件")
        logo_layout.addWidget(self.btn_ark_logo)
        self.btn_clear_logo = PushButton("清除")
        self.btn_clear_logo.setToolTip("清除Logo")
        logo_layout.addWidget(self.btn_clear_logo)
        ark_layout.addRow("Logo:", logo_layout)

        self.group_arknights.addLayout(ark_layout)
        ark_main_layout.addWidget(self.group_arknights)
        ark_main_layout.addStretch()
        self.overlay_stack.addWidget(self.arknights_widget)

        # Index 2: 图片 / 蔚蓝档案叠加选项 (image / bluearchive)
        self.image_widget = QWidget()
        img_main_layout = QVBoxLayout(self.image_widget)
        img_main_layout.setContentsMargins(0, 0, 0, 0)

        self.group_image_overlay = FluentGroupBox("图片 / 学园通行证叠加选项")
        img_layout = QFormLayout()

        self.spin_img_appear = SpinBox()
        self.spin_img_appear.setRange(0, 600000000)
        self.spin_img_appear.setValue(100000)
        self.spin_img_appear.setToolTip("图片叠加出现时间(微秒)")
        img_layout.addRow("出现时间(微秒):", self.spin_img_appear)

        self.spin_img_duration = SpinBox()
        self.spin_img_duration.setRange(0, 600000000)
        self.spin_img_duration.setValue(0)
        self.spin_img_duration.setToolTip("图片叠加持续时间(微秒，0 表示一直显示)")
        img_layout.addRow("持续时间(微秒):", self.spin_img_duration)

        image_layout = QHBoxLayout()
        self.edit_img_overlay = LineEdit()
        self.edit_img_overlay.setPlaceholderText("overlay.png")
        self.edit_img_overlay.setToolTip("叠加图片文件路径")
        image_layout.addWidget(self.edit_img_overlay)
        self.btn_img_overlay = PushButton("浏览...")
        self.btn_img_overlay.setToolTip("选择叠加图片文件")
        image_layout.addWidget(self.btn_img_overlay)
        img_layout.addRow("叠加图片:", image_layout)
        self.group_image_overlay.addLayout(img_layout)

        img_main_layout.addWidget(self.group_image_overlay)
        img_main_layout.addStretch()
        self.overlay_stack.addWidget(self.image_widget)

        # Index 3: 多二游通用通行证表单 (PassProfileOverlayOptions 全部 13 字段)
        self.profile_widget = QWidget()
        prof_main_layout = QVBoxLayout(self.profile_widget)
        prof_main_layout.setContentsMargins(0, 0, 0, 0)

        self.group_profile = FluentGroupBox("多二游通用通行证选项 (pass_profile_t)")
        prof_layout = QFormLayout()

        self.spin_prof_appear = SpinBox()
        self.spin_prof_appear.setRange(0, 600000000)
        self.spin_prof_appear.setValue(100000)
        self.spin_prof_appear.setToolTip("叠加UI出现时间(微秒)")
        prof_layout.addRow("出现时间(微秒):", self.spin_prof_appear)

        self.edit_prof_name = LineEdit()
        self.edit_prof_name.setPlaceholderText("角色名称 (留空回退顶层素材名)")
        prof_layout.addRow("角色名称:", self.edit_prof_name)

        self.edit_prof_alias = LineEdit()
        self.edit_prof_alias.setPlaceholderText("英文名 / 别名 / 副名")
        prof_layout.addRow("别名/副名:", self.edit_prof_alias)

        self.edit_prof_group = LineEdit()
        self.edit_prof_group.setPlaceholderText("所属阵营 / 学院 / 乐队 / 组织")
        prof_layout.addRow("所属阵营:", self.edit_prof_group)

        self.edit_prof_role = LineEdit()
        self.edit_prof_role.setPlaceholderText("命途 / 元素 / 属性 / 职阶定位")
        prof_layout.addRow("职阶/定位:", self.edit_prof_role)

        self.edit_prof_tag = LineEdit()
        self.edit_prof_tag.setPlaceholderText("短标签 / 称号")
        prof_layout.addRow("标签:", self.edit_prof_tag)

        self.edit_prof_code = LineEdit()
        self.edit_prof_code.setPlaceholderText("编号 / 代号")
        prof_layout.addRow("编号:", self.edit_prof_code)

        self.edit_prof_quote = LineEdit()
        self.edit_prof_quote.setPlaceholderText("角色台词 / 格言")
        prof_layout.addRow("台词/格言:", self.edit_prof_quote)

        self.edit_prof_detail = TextEdit()
        self.edit_prof_detail.setMaximumHeight(60)
        self.edit_prof_detail.setPlaceholderText("补充详情说明")
        self.edit_prof_detail.setAcceptRichText(False)
        prof_layout.addRow("补充详情:", self.edit_prof_detail)

        self.spin_prof_rating = SpinBox()
        self.spin_prof_rating.setRange(0, 5)
        self.spin_prof_rating.setValue(0)
        self.spin_prof_rating.setToolTip("星级/评级 (0~5，0 表示不显示星级)")
        prof_layout.addRow("星级/评级:", self.spin_prof_rating)

        prof_color_row = QHBoxLayout()
        self.edit_prof_color = LineEdit()
        self.edit_prof_color.setText("#23ADE5")
        self.btn_prof_color = PushButton("选择颜色")
        prof_color_row.addWidget(self.edit_prof_color)
        prof_color_row.addWidget(self.btn_prof_color)
        prof_layout.addRow("主题色:", prof_color_row)

        prof_icon_row = QHBoxLayout()
        self.edit_prof_icon = LineEdit()
        self.edit_prof_icon.setPlaceholderText("可选，图标文件")
        self.edit_prof_icon.setReadOnly(True)
        self.btn_prof_icon = PushButton("选择...")
        self.btn_clear_prof_icon = PushButton("清除")
        prof_icon_row.addWidget(self.edit_prof_icon)
        prof_icon_row.addWidget(self.btn_prof_icon)
        prof_icon_row.addWidget(self.btn_clear_prof_icon)
        prof_layout.addRow("图标:", prof_icon_row)

        prof_logo_row = QHBoxLayout()
        self.edit_prof_logo = LineEdit()
        self.edit_prof_logo.setPlaceholderText("可选，阵营/游戏 Logo")
        self.edit_prof_logo.setReadOnly(True)
        self.btn_prof_logo = PushButton("选择...")
        self.btn_clear_prof_logo = PushButton("清除")
        prof_logo_row.addWidget(self.edit_prof_logo)
        prof_logo_row.addWidget(self.btn_prof_logo)
        prof_logo_row.addWidget(self.btn_clear_prof_logo)
        prof_layout.addRow("Logo:", prof_logo_row)

        self.group_profile.addLayout(prof_layout)
        prof_main_layout.addWidget(self.group_profile)
        prof_main_layout.addStretch()
        self.overlay_stack.addWidget(self.profile_widget)

        layout.addWidget(self.overlay_stack)
        layout.addStretch()
        return widget

    def _connect_signals(self):
        """连接全部控件变更与动作信号。"""
        self.btn_new_uuid.clicked.connect(lambda: self._on_new_uuid())
        self.edit_name.textChanged.connect(self._on_config_changed)
        self.edit_description.textChanged.connect(self._on_config_changed)
        self.combo_screen.currentIndexChanged.connect(self._on_config_changed)
        self.edit_icon.textChanged.connect(self._on_config_changed)
        self.btn_browse_icon.clicked.connect(lambda: self._browse_icon())
        self.btn_capture_frame.clicked.connect(self.capture_frame_requested.emit)

        self.edit_loop_file.textChanged.connect(self._on_config_changed)
        self.btn_browse_loop.clicked.connect(lambda: self._browse_loop())
        self.loop_mode_group.buttonClicked.connect(self._on_loop_mode_changed)
        self.check_intro_enabled.stateChanged.connect(self._on_config_changed)
        self.edit_intro_file.textChanged.connect(self._on_config_changed)
        self.btn_browse_intro.clicked.connect(lambda: self._browse_intro())
        self.spin_intro_duration.valueChanged.connect(self._on_intro_duration_changed)

        self.combo_trans_in_type.currentIndexChanged.connect(self._on_config_changed)
        self.spin_trans_in_duration.valueChanged.connect(self._on_config_changed)
        self.edit_trans_in_color.textChanged.connect(self._on_config_changed)
        self.btn_trans_in_color.clicked.connect(
            lambda: self._pick_color(self.edit_trans_in_color)
        )
        self.edit_trans_in_image.textChanged.connect(self._on_config_changed)

        self.combo_trans_loop_type.currentIndexChanged.connect(self._on_config_changed)
        self.spin_trans_loop_duration.valueChanged.connect(self._on_config_changed)
        self.edit_trans_loop_color.textChanged.connect(self._on_config_changed)
        self.btn_trans_loop_color.clicked.connect(
            lambda: self._pick_color(self.edit_trans_loop_color)
        )
        self.edit_trans_loop_image.textChanged.connect(self._on_config_changed)

        self.combo_overlay_type.currentIndexChanged.connect(
            self._on_overlay_type_changed
        )
        self.spin_ark_appear.valueChanged.connect(self._on_config_changed)
        self.edit_ark_name.textChanged.connect(self._on_config_changed)
        self.edit_ark_epithet.textChanged.connect(self._on_config_changed)
        self.chk_ark_opaque_panel.stateChanged.connect(self._on_config_changed)
        self.edit_ark_top_left_rhodes.textChanged.connect(self._on_config_changed)
        self.edit_ark_top_right_bar_text.textChanged.connect(self._on_config_changed)
        self.edit_ark_code.textChanged.connect(self._on_config_changed)
        self.edit_ark_barcode.textChanged.connect(self._on_config_changed)
        self.btn_sync_barcode.clicked.connect(self._on_sync_barcode_from_code)
        self.edit_ark_aux.textChanged.connect(self._on_config_changed)
        self.edit_ark_staff.textChanged.connect(self._on_config_changed)
        self.edit_ark_color.textChanged.connect(self._on_config_changed)
        self.btn_ark_color.clicked.connect(
            lambda: self._pick_color(self.edit_ark_color)
        )
        self.btn_ark_class_icon.clicked.connect(lambda: self._on_select_class_icon())
        self.btn_clear_class_icon.clicked.connect(lambda: self._on_clear_class_icon())
        self.btn_ark_logo.clicked.connect(lambda: self._on_select_logo())
        self.btn_clear_logo.clicked.connect(lambda: self._on_clear_logo())

        self.spin_img_appear.valueChanged.connect(self._on_config_changed)
        self.spin_img_duration.valueChanged.connect(self._on_config_changed)
        self.edit_img_overlay.textChanged.connect(self._on_config_changed)
        self.btn_img_overlay.clicked.connect(lambda: self._on_select_img_overlay())

        # 多二游通用通行证 13 字段信号
        self.spin_prof_appear.valueChanged.connect(self._on_config_changed)
        self.edit_prof_name.textChanged.connect(self._on_config_changed)
        self.edit_prof_alias.textChanged.connect(self._on_config_changed)
        self.edit_prof_group.textChanged.connect(self._on_config_changed)
        self.edit_prof_role.textChanged.connect(self._on_config_changed)
        self.edit_prof_tag.textChanged.connect(self._on_config_changed)
        self.edit_prof_code.textChanged.connect(self._on_config_changed)
        self.edit_prof_quote.textChanged.connect(self._on_config_changed)
        self.edit_prof_detail.textChanged.connect(self._on_config_changed)
        self.spin_prof_rating.valueChanged.connect(self._on_config_changed)
        self.edit_prof_color.textChanged.connect(self._on_config_changed)
        self.btn_prof_color.clicked.connect(
            lambda: self._pick_color(self.edit_prof_color)
        )
        self.btn_prof_icon.clicked.connect(lambda: self._on_select_prof_icon())
        self.btn_clear_prof_icon.clicked.connect(lambda: self._on_clear_prof_icon())
        self.btn_prof_logo.clicked.connect(lambda: self._on_select_prof_logo())
        self.btn_clear_prof_logo.clicked.connect(lambda: self._on_clear_prof_logo())

        self.btn_validate.clicked.connect(self.validate_requested.emit)
        self.btn_export.clicked.connect(self.export_requested.emit)
        self.btn_remote_upload.clicked.connect(self.remote_upload_requested.emit)

    def set_config(self, config: EPConfig, base_dir: str = ""):
        """设置配置到 UI 控件（严格隔离跨项目残值）。"""
        self._config = config
        self._base_dir = base_dir
        self._updating = True

        try:
            self._reset_transition_and_overlay_widgets()

            self.edit_uuid.setText(config.uuid)
            self.edit_name.setText(config.name)
            self.edit_description.setPlainText(config.description)
            self.edit_icon.setText(config.icon)

            index = self.combo_screen.findData(config.screen.value)
            if index >= 0:
                self.combo_screen.setCurrentIndex(index)

            self.edit_loop_file.setText(config.loop.file)
            if config.loop.is_image:
                self.radio_loop_image.setChecked(True)
            else:
                self.radio_loop_video.setChecked(True)

            self.check_intro_enabled.setChecked(config.intro.enabled)
            self.edit_intro_file.setText(config.intro.file)
            self.spin_intro_duration.setValue(config.intro.duration)
            self.label_intro_seconds.setText(
                f"= {microseconds_to_seconds(config.intro.duration):.1f} 秒"
            )

            if config.transition_in.type != TransitionType.NONE:
                index = self.combo_trans_in_type.findData(
                    config.transition_in.type.value
                )
                if index >= 0:
                    self.combo_trans_in_type.setCurrentIndex(index)
                if config.transition_in.options:
                    self.spin_trans_in_duration.setValue(
                        config.transition_in.options.duration
                    )
                    self.edit_trans_in_color.setText(
                        config.transition_in.options.background_color
                    )
                    self.edit_trans_in_image.setText(
                        config.transition_in.options.image or ""
                    )
                    if config.transition_in.options.image and self._base_dir:
                        src_path = self._find_transition_src(self._base_dir, "in")
                        abs_path = src_path or os.path.join(
                            self._base_dir, config.transition_in.options.image
                        )
                        if os.path.exists(abs_path):
                            self.transition_image_changed.emit("in", abs_path)

            if config.transition_loop.type != TransitionType.NONE:
                index = self.combo_trans_loop_type.findData(
                    config.transition_loop.type.value
                )
                if index >= 0:
                    self.combo_trans_loop_type.setCurrentIndex(index)
                if config.transition_loop.options:
                    self.spin_trans_loop_duration.setValue(
                        config.transition_loop.options.duration
                    )
                    self.edit_trans_loop_color.setText(
                        config.transition_loop.options.background_color
                    )
                    self.edit_trans_loop_image.setText(
                        config.transition_loop.options.image or ""
                    )
                    if config.transition_loop.options.image and self._base_dir:
                        src_path = self._find_transition_src(self._base_dir, "loop")
                        abs_path = src_path or os.path.join(
                            self._base_dir, config.transition_loop.options.image
                        )
                        if os.path.exists(abs_path):
                            self.transition_image_changed.emit("loop", abs_path)

            index = self.combo_overlay_type.findData(config.overlay.type.value)
            if index >= 0:
                self.combo_overlay_type.setCurrentIndex(index)

            if config.overlay.arknights_options:
                opts = config.overlay.arknights_options
                self.spin_ark_appear.setValue(opts.appear_time)
                main_name, epithet = ArknightsOverlayOptions.split_alter_name(
                    opts.operator_name
                )
                self.edit_ark_name.setText(main_name)
                self.edit_ark_epithet.setText(epithet)
                self.chk_ark_opaque_panel.setChecked(bool(opts.opaque_panel))
                self.edit_ark_top_left_rhodes.setText(opts.top_left_rhodes or "")
                self.edit_ark_top_right_bar_text.setText(opts.top_right_bar_text or "")
                self.edit_ark_code.setText(opts.operator_code)
                self.edit_ark_barcode.setText(opts.barcode_text)
                self.edit_ark_aux.setPlainText(opts.aux_text)
                self.edit_ark_staff.setText(opts.staff_text)
                self.edit_ark_color.setText(opts.color)
                self.edit_ark_class_icon.setText(opts.operator_class_icon or "")
                self.edit_ark_logo.setText(opts.logo or "")

            if config.overlay.image_options:
                opts = config.overlay.image_options
                self.spin_img_appear.setValue(opts.appear_time)
                self.spin_img_duration.setValue(opts.duration)
                self.edit_img_overlay.setText(opts.image or "")

            if config.overlay.profile_options:
                po = config.overlay.profile_options
                self.spin_prof_appear.setValue(po.appear_time)
                self.edit_prof_name.setText(po.name)
                self.edit_prof_alias.setText(po.alias)
                self.edit_prof_group.setText(po.group)
                self.edit_prof_role.setText(po.role)
                self.edit_prof_tag.setText(po.tag)
                self.edit_prof_code.setText(po.code)
                self.edit_prof_quote.setText(po.quote)
                self.edit_prof_detail.setPlainText(po.detail)
                self.spin_prof_rating.setValue(max(0, min(5, int(po.rating))))
                self.edit_prof_color.setText(po.color or "#23ADE5")
                self.edit_prof_icon.setText(po.icon or "")
                self.edit_prof_logo.setText(po.logo or "")

            self._apply_overlay_stack_visibility()

        finally:
            self._updating = False

    def _reset_transition_and_overlay_widgets(self):
        """把过渡/叠加子控件重置为 dataclass 默认值(仅在 _updating 保护内调用)。"""
        for combo in (self.combo_trans_in_type, self.combo_trans_loop_type):
            idx = combo.findData(TransitionType.NONE.value)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        default_opts = TransitionOptions()
        self.spin_trans_in_duration.setValue(default_opts.duration)
        self.edit_trans_in_color.setText(default_opts.background_color)
        self.edit_trans_in_image.setText("")
        self.spin_trans_loop_duration.setValue(default_opts.duration)
        self.edit_trans_loop_color.setText(default_opts.background_color)
        self.edit_trans_loop_image.setText("")

        ark = ArknightsOverlayOptions()
        self.spin_ark_appear.setValue(ark.appear_time)
        self.edit_ark_name.setText(ark.operator_name)
        self.edit_ark_epithet.setText("")
        self.chk_ark_opaque_panel.setChecked(False)
        self.edit_ark_top_left_rhodes.setText("")
        self.edit_ark_top_right_bar_text.setText("")
        self.edit_ark_code.setText(ark.operator_code)
        self.edit_ark_barcode.setText(ark.barcode_text)
        self.edit_ark_aux.setPlainText(ark.aux_text)
        self.edit_ark_staff.setText(ark.staff_text)
        self.edit_ark_color.setText(ark.color)
        self.edit_ark_class_icon.setText("")
        self.edit_ark_logo.setText("")

        img = ImageOverlayOptions()
        self.spin_img_appear.setValue(img.appear_time)
        self.spin_img_duration.setValue(img.duration)
        self.edit_img_overlay.setText("")

        prof = PassProfileOverlayOptions()
        self.spin_prof_appear.setValue(prof.appear_time)
        self.edit_prof_name.setText("")
        self.edit_prof_alias.setText("")
        self.edit_prof_group.setText("")
        self.edit_prof_role.setText("")
        self.edit_prof_tag.setText("")
        self.edit_prof_code.setText("")
        self.edit_prof_quote.setText("")
        self.edit_prof_detail.setPlainText("")
        self.spin_prof_rating.setValue(0)
        self.edit_prof_color.setText(prof.color)
        self.edit_prof_icon.setText("")
        self.edit_prof_logo.setText("")

    def get_config(self) -> Optional[EPConfig]:
        """获取配置"""
        return self._config

    def update_config_from_ui(self):
        """从UI更新配置"""
        if self._config is None:
            return

        self._config.name = self.edit_name.text()
        self._config.description = self.edit_description.toPlainText()
        self._config.icon = self.edit_icon.text()

        screen_value = self.combo_screen.currentData()
        self._config.screen = ScreenType.from_string(screen_value)

        self._config.loop.file = self.edit_loop_file.text()
        self._config.loop.is_image = self.radio_loop_image.isChecked()

        self._config.intro.enabled = self.check_intro_enabled.isChecked()
        self._config.intro.file = self.edit_intro_file.text()
        self._config.intro.duration = self.spin_intro_duration.value()

        trans_in_type = TransitionType.from_string(
            self.combo_trans_in_type.currentData()
        )
        if trans_in_type != TransitionType.NONE:
            self._config.transition_in = Transition(
                type=trans_in_type,
                options=TransitionOptions(
                    duration=self.spin_trans_in_duration.value(),
                    background_color=self.edit_trans_in_color.text(),
                    image=self.edit_trans_in_image.text() or None,
                ),
            )
        else:
            self._config.transition_in = Transition()

        trans_loop_type = TransitionType.from_string(
            self.combo_trans_loop_type.currentData()
        )
        if trans_loop_type != TransitionType.NONE:
            self._config.transition_loop = Transition(
                type=trans_loop_type,
                options=TransitionOptions(
                    duration=self.spin_trans_loop_duration.value(),
                    background_color=self.edit_trans_loop_color.text(),
                    image=self.edit_trans_loop_image.text() or None,
                ),
            )
        else:
            self._config.transition_loop = Transition()

        overlay_type = OverlayType.from_string(self.combo_overlay_type.currentData())
        if overlay_type in ARKNIGHTS_FAMILY_OVERLAY_TYPES:
            composed_name = ArknightsOverlayOptions.compose_alter_name(
                self.edit_ark_name.text(), self.edit_ark_epithet.text()
            )
            self._config.overlay = Overlay(
                type=overlay_type,
                arknights_options=ArknightsOverlayOptions(
                    appear_time=self.spin_ark_appear.value(),
                    operator_name=composed_name,
                    top_left_rhodes=self.edit_ark_top_left_rhodes.text(),
                    top_right_bar_text=self.edit_ark_top_right_bar_text.text(),
                    operator_code=self.edit_ark_code.text(),
                    barcode_text=self.edit_ark_barcode.text(),
                    aux_text=self.edit_ark_aux.toPlainText(),
                    staff_text=self.edit_ark_staff.text(),
                    color=self.edit_ark_color.text(),
                    operator_class_icon=self.edit_ark_class_icon.text(),
                    logo=self.edit_ark_logo.text(),
                    opaque_panel=(
                        self.chk_ark_opaque_panel.isChecked()
                        if overlay_type == OverlayType.ENDFIELD
                        else False
                    ),
                ),
            )
        elif overlay_type in IMAGE_FAMILY_OVERLAY_TYPES:
            self._config.overlay = Overlay(
                type=overlay_type,
                image_options=ImageOverlayOptions(
                    appear_time=self.spin_img_appear.value(),
                    duration=self.spin_img_duration.value(),
                    image=self.edit_img_overlay.text(),
                ),
            )
        elif overlay_type in PROFILE_OVERLAY_TYPES:
            self._config.overlay = Overlay(
                type=overlay_type,
                profile_options=PassProfileOverlayOptions(
                    appear_time=self.spin_prof_appear.value(),
                    name=self.edit_prof_name.text(),
                    alias=self.edit_prof_alias.text(),
                    group=self.edit_prof_group.text(),
                    role=self.edit_prof_role.text(),
                    tag=self.edit_prof_tag.text(),
                    code=self.edit_prof_code.text(),
                    quote=self.edit_prof_quote.text(),
                    detail=self.edit_prof_detail.toPlainText(),
                    rating=self.spin_prof_rating.value(),
                    color=self.edit_prof_color.text() or "#23ADE5",
                    icon=self.edit_prof_icon.text(),
                    logo=self.edit_prof_logo.text(),
                ),
            )
        else:
            self._config.overlay = Overlay(type=overlay_type)

    def _on_config_changed(self):
        """配置变更处理"""
        if self._updating:
            return
        self.update_config_from_ui()
        self.config_changed.emit()

    def _on_new_uuid(self):
        """生成新UUID"""
        if self._config:
            self._config.generate_new_uuid()
            self.edit_uuid.setText(self._config.uuid)
            self.config_changed.emit()

    def _on_intro_duration_changed(self, value: int):
        """入场时长变更"""
        seconds = microseconds_to_seconds(value)
        self.label_intro_seconds.setText(f"= {seconds:.1f} 秒")
        self._on_config_changed()

    def _on_sync_barcode_from_code(self):
        """一键将干员代号同步填入条码文本（官方正序）。"""
        code = self.edit_ark_code.text().strip()
        if code:
            self.edit_ark_barcode.setText(code)

    def _apply_overlay_stack_visibility(self) -> None:
        raw = str(self.combo_overlay_type.currentData() or "none")
        ov_type = OverlayType.from_string(raw)

        if ov_type in ARKNIGHTS_FAMILY_OVERLAY_TYPES:
            index = 1
            self.chk_ark_opaque_panel.setVisible(ov_type == OverlayType.ENDFIELD)
        elif ov_type in IMAGE_FAMILY_OVERLAY_TYPES:
            index = 2
            self.chk_ark_opaque_panel.setVisible(False)
        elif ov_type in PROFILE_OVERLAY_TYPES:
            index = 3
            self.chk_ark_opaque_panel.setVisible(False)
        else:
            index = 0
            self.chk_ark_opaque_panel.setVisible(False)

        self.overlay_stack.setCurrentIndex(index)
        self.overlay_stack.setVisible(ov_type != OverlayType.NONE)

    def _on_overlay_type_changed(self):
        """叠加类型变更"""
        self._apply_overlay_stack_visibility()
        self._on_config_changed()

    def _browse_icon(self):
        """浏览图标文件"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图标", self._base_dir, "图片文件 (*.png *.jpg *.jpeg)"
        )
        if path:
            if self._base_dir:
                filename = os.path.basename(path)
                _, ext = os.path.splitext(filename)
                dest_path = os.path.join(self._base_dir, f"icon{ext}")

                if os.path.exists(dest_path) and not os.path.samefile(path, dest_path):
                    counter = 1
                    while os.path.exists(dest_path):
                        dest_path = os.path.join(self._base_dir, f"icon_{counter}{ext}")
                        counter += 1

                if not os.path.exists(dest_path) or not os.path.samefile(
                    path, dest_path
                ):
                    try:
                        shutil.copy2(path, dest_path)
                    except Exception:
                        self.edit_icon.setText(path)
                        return

                rel_path = os.path.basename(dest_path)
                self.edit_icon.setText(rel_path)
            else:
                self.edit_icon.setText(path)

    def _browse_loop(self):
        """浏览循环视频/图片"""
        if self.radio_loop_image.isChecked():
            path, _ = QFileDialog.getOpenFileName(
                self, "选择循环图片", self._base_dir, "图片文件 (*.png *.jpg *.jpeg)"
            )
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "选择循环视频", self._base_dir, "视频文件 (*.mp4 *.avi *.mov)"
            )
        if path:
            rel_path = self._copy_to_project_dir(path, "loop")
            if rel_path:
                self.edit_loop_file.setText(rel_path)
            else:
                self.edit_loop_file.setText(path)
            if self.radio_loop_image.isChecked():
                self.loop_image_selected.emit(path)
            else:
                self.video_file_selected.emit(path)

    def _on_loop_mode_changed(self, button=None):
        """循环模式变更"""
        if self._updating:
            return

        is_image = self.radio_loop_image.isChecked()
        self.edit_loop_file.setPlaceholderText("loop.png" if is_image else "loop.mp4")
        self.edit_loop_file.clear()
        self.loop_mode_changed.emit(is_image)
        self._on_config_changed()

    def _browse_intro(self):
        """浏览入场视频"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择入场视频", self._base_dir, "视频文件 (*.mp4 *.avi *.mov)"
        )
        if path:
            rel_path = self._copy_to_project_dir(path, "intro")
            if rel_path:
                self.edit_intro_file.setText(rel_path)
            else:
                self.edit_intro_file.setText(path)
            self.intro_video_selected.emit(path)

    def _pick_color(self, edit: LineEdit):
        """选择颜色"""
        from PyQt6.QtGui import QColor as QC

        current = QC(edit.text())
        color = QColorDialog.getColor(current, self, "选择颜色")
        if color.isValid():
            edit.setText(color.name())

    def _on_select_class_icon(self):
        """选择职业图标"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择职业图标", self._base_dir, "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            rel_path = self._copy_to_project_dir(file_path, "class_icon")
            if rel_path:
                self.edit_ark_class_icon.setText(rel_path)
                self._on_config_changed()

    def _on_clear_class_icon(self):
        """清除职业图标"""
        self.edit_ark_class_icon.clear()
        self._on_config_changed()

    def _on_select_logo(self):
        """选择Logo"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择Logo", self._base_dir, "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            rel_path = self._copy_to_project_dir(file_path, "ark_logo")
            if rel_path:
                self.edit_ark_logo.setText(rel_path)
                self._on_config_changed()

    def _on_clear_logo(self):
        """清除Logo"""
        self.edit_ark_logo.clear()
        self._on_config_changed()

    def _on_select_prof_icon(self):
        """选择多二游通行证图标"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择通行证图标", self._base_dir, "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            rel_path = self._copy_to_project_dir(file_path, "pass_icon")
            if rel_path:
                self.edit_prof_icon.setText(rel_path)
                self._on_config_changed()

    def _on_clear_prof_icon(self):
        self.edit_prof_icon.clear()
        self._on_config_changed()

    def _on_select_prof_logo(self):
        """选择多二游通行证 Logo"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择通行证 Logo", self._base_dir, "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            rel_path = self._copy_to_project_dir(file_path, "pass_logo")
            if rel_path:
                self.edit_prof_logo.setText(rel_path)
                self._on_config_changed()

    def _on_clear_prof_logo(self):
        self.edit_prof_logo.clear()
        self._on_config_changed()

    def _copy_to_project_dir(self, src_path: str, base_name: str) -> str:
        """将文件复制到项目目录并返回相对路径。"""
        if not self._base_dir:
            return src_path

        try:
            _, ext = os.path.splitext(src_path)
            dest_path = os.path.join(self._base_dir, f"{base_name}{ext}")

            counter = 1
            while os.path.exists(dest_path):
                if os.path.samefile(src_path, dest_path):
                    return f"{base_name}{ext}"
                dest_path = os.path.join(self._base_dir, f"{base_name}_{counter}{ext}")
                counter += 1

            shutil.copy2(src_path, dest_path)
            return os.path.basename(dest_path)

        except Exception as e:
            import logging

            logging.getLogger(__name__).warning(f"复制文件失败: {e}")
            return src_path

    @staticmethod
    def _find_transition_src(base_dir: str, trans_type: str):
        """查找过渡图片的原始源文件（_src 文件）。"""
        import glob

        pattern = os.path.join(base_dir, f"trans_{trans_type}_src.*")
        matches = glob.glob(pattern)
        if matches:
            return matches[0]
        return None

    def _browse_transition_image(self, trans_type: str):
        """浏览过渡图片"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择过渡图片", self._base_dir, "图片文件 (*.png *.jpg *.jpeg)"
        )
        if file_path:
            self._process_transition_image(file_path, trans_type)

    def _process_transition_image(self, file_path: str, trans_type: str):
        """处理过渡图片文件（从浏览按钮或拖拽调用）。"""
        if not file_path or not self._base_dir:
            return
        from PyQt6.QtWidgets import QApplication
        from core.image_processor import ImageProcessor

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            img = ImageProcessor.load_image(file_path)
            if img is None:
                return

            _, ext = os.path.splitext(file_path)
            src_filename = f"trans_{trans_type}_src{ext}"
            src_path = os.path.join(self._base_dir, src_filename)
            ImageProcessor.save_image(img, src_path)

            dest_filename = f"trans_{trans_type}_image.png"
            dest_path = os.path.join(self._base_dir, dest_filename)
            ImageProcessor.save_image(img, dest_path)

            if trans_type == "in":
                self.edit_trans_in_image.setText(dest_filename)
            else:
                self.edit_trans_loop_image.setText(dest_filename)
            self._on_config_changed()

            self.transition_image_changed.emit(trans_type, src_path)
        finally:
            QApplication.restoreOverrideCursor()

    def _on_select_img_overlay(self):
        """选择叠加图片"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择叠加图片", self._base_dir, "图片文件 (*.png *.jpg *.jpeg)"
        )
        if file_path:
            rel_path = self._copy_to_project_dir(file_path, "overlay")
            if rel_path:
                self.edit_img_overlay.setText(rel_path)
                self._on_config_changed()
