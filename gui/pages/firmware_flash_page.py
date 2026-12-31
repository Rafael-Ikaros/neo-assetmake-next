"""
03 固件与刷机 — 原生 Microsoft Fluent 2 四模式交互工作台（完全对齐 FlashView.vue & epu.go）

支持四大完整工作流（全部直连 Go Sidecar，带原生 Fluent 2 控件、实时进度条与 Toast 反馈）：
1. 免拆机 A/B OTA（云端拉取/本地上传 .epu + 一键 OTA + 固化槽位 + 安全回滚）
2. USB FEL 单机烧录（5 主板 + 5 屏幕自动联动反色 + 3 开机落点 + 动态/自定义主题 .zip + 免拆机 ADB 踢 FEL + Zadig）
3. 产线批量烧录（共享标准版 v0.2~v0.6 RFJ1 预配置 + 成功/失败实时计数 KPI + 全自动/单次/清零）
4. TF 卡镜像写入（SD 镜像摘要 + 在线下载 TF 镜像 + 本地 .img/.zip 导入 + 管理员提权写卡）
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    SwitchButton,
    TitleLabel,
    ToolButton,
)

from core.sidecar_client import SidecarClient, SidecarStatus
from gui.styles import (
    CTRL_H_SM,
    CTRL_H_XL,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
    SPACE_XS,
    SPACE_XXL,
)

# 严格对齐 ArkEpass-RTOS tools/flasher_gui/core/epu.go DefaultSwapBRForScreen
AUTO_SWAP_BR_SCREENS = frozenset({0, 6})

# 严格对齐 ArkEpass-RTOS tools/flasher_gui/frontend/src/api/client.ts OFFICIAL_THEMES
OFFICIAL_THEME_INDEX_MAP: dict[str, int] = {
    "prts": 1,
    "rhine": 0,
    "endfield": 2,
    "starrail": 3,
    "zzz": 4,
    "genshin": 5,
}

DEFAULT_OFFICIAL_THEMES: tuple[dict, ...] = (
    {"id": "prts", "index": 1, "name": "明日方舟 PRTS", "builtin": True, "ready": True},
    {"id": "rhine", "index": 0, "name": "莱茵生命", "builtin": False, "ready": False},
    {"id": "endfield", "index": 2, "name": "明日方舟：终末地", "builtin": False, "ready": False},
    {"id": "starrail", "index": 3, "name": "崩坏：星穹铁道", "builtin": False, "ready": False},
    {"id": "zzz", "index": 4, "name": "绝区零 · 新艾利都", "builtin": False, "ready": False},
    {"id": "genshin", "index": 5, "name": "原神 · 提瓦特", "builtin": False, "ready": False},
)


def default_swap_br_for_screen(screen_type: int) -> bool:
    """老五屏 (0) 与 10 寸 B0.1 屏 (6) 默认自动开启红蓝通道反色，其余面板默认关闭。"""
    return int(screen_type) in AUTO_SWAP_BR_SCREENS


def _format_theme_option_label(item: dict) -> str:
    tid = str(item.get("id") or "")
    name = str(item.get("name") or tid)
    if item.get("is_custom"):
        badge = "自定义"
    elif item.get("builtin") or tid == "prts":
        badge = "内置"
    elif item.get("is_store_theme") and tid not in OFFICIAL_THEME_INDEX_MAP:
        badge = "已缓存" if item.get("ready") else "云端社区"
    else:
        badge = "已缓存" if item.get("ready") else "按需下载"
    return f"{name} [{badge}]"


class FirmwareFlashPage(QWidget):
    """03 固件与刷机交互工作台（原生 Fluent 2 四模式完整对齐实现）。"""

    toast_requested = pyqtSignal(str, str)
    _action_done = pyqtSignal(str, str, bool)       # (msg, level, append_log)
    _themes_loaded = pyqtSignal(list, str)          # (themes, preferred_theme_id)

    _DEFAULT_FLASH_LOG_HINT = "[flash] 就绪：支持官方镜像自动拉取或本地上传 .epu/.zip 固件包。"
    _FLASH_LOG_EXCLUDE_KEYWORDS = (
        "[拓竹",
        "[云端干员",
        "[云端应用",
        "[MTP]",
        "[RNDIS]",
        "[自动校时]",
        "反向网络隧道",
    )
    _FLASH_LOG_INCLUDE_KEYWORDS = (
        "[FEL]",
        "[ADB]",
        "[OTA]",
        "[批量]",
        "[TF]",
        "[写卡]",
        "[刷机]",
        "[固件]",
        "[主题]",
        "[Zadig]",
        "FEL",
        "OTA",
        "ADB",
        "xfel",
        "Zadig",
        "NAND",
        "烧录",
        "刷机",
        "固件",
        "槽位",
        "写卡",
        "镜像",
        "TF 卡",
        "RFJ1",
        "reboot:efex",
    )

    def __init__(self, sidecar: SidecarClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._sidecar = sidecar
        self._local_fw_path = ""
        self._log_expanded = False
        self._batch_running = False
        self._syncing_controls = False
        self._themes_fetched_once = False
        self._variant_sig: tuple = ()
        self._local_logs: list[str] = []
        self._sidecar_flash_logs: list[str] = []
        self._suppressed_sidecar_logs: tuple[str, ...] = ()
        self._last_filtered_sidecar_logs: tuple[str, ...] = ()
        self._last_log_text: str = self._DEFAULT_FLASH_LOG_HINT
        self._setup_ui()
        self._action_done.connect(self._on_action_done)
        self._themes_loaded.connect(self._apply_theme_list)

    @classmethod
    def _is_flash_log_line(cls, line: str) -> bool:
        """仅保留与刷机/底层直接相关的日志，过滤拓竹/商店/MTP/RNDIS/校时等无关杂项。"""
        text = str(line or "").strip()
        if not text:
            return False
        low = text.lower()
        for bad in cls._FLASH_LOG_EXCLUDE_KEYWORDS:
            if bad.lower() in low:
                return False
        for kw in cls._FLASH_LOG_INCLUDE_KEYWORDS:
            if kw.lower() in low:
                return True
        return False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._themes_fetched_once and self._sidecar.is_running:
            self._themes_fetched_once = True
            self.refresh_theme_choices_async()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 页头
        header = QWidget()
        header.setProperty("class", "page-header")
        header.setFixedHeight(64)
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(SPACE_XXL, 0, SPACE_XXL, 0)
        h_lay.setSpacing(SPACE_SM)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_col.addWidget(TitleLabel("固件与刷机"))
        title_col.addWidget(CaptionLabel("免拆机 A/B OTA · USB FEL 单机/ADB 踢 FEL · 产线批量 · TF 卡写入"))
        h_lay.addLayout(title_col)
        h_lay.addStretch()

        self.lbl_fw_pill = QLabel("未加载固件包")
        self.lbl_fw_pill.setProperty("class", "pill")
        self.lbl_fw_pill.setFixedHeight(32)
        self.lbl_fw_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h_lay.addWidget(self.lbl_fw_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_check_upd = PushButton(FluentIcon.CLOUD, "拉取标准版")
        self.btn_check_upd.setFixedHeight(32)
        self.btn_check_upd.setToolTip("下载最新标准完整版固件 (standard · v0.2~v0.6 手持通行证)")
        self.btn_check_upd.clicked.connect(lambda _c=False: self._on_download_cloud_fw("standard"))
        h_lay.addWidget(self.btn_check_upd, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_download_b01 = PushButton(FluentIcon.CLOUD, "拉取 B0.1 版")
        self.btn_download_b01.setFixedHeight(32)
        self.btn_download_b01.setToolTip("下载最新大屏精简版固件 (lite · B0.1 10 寸价签/拓竹副屏专用)")
        self.btn_download_b01.clicked.connect(lambda _c=False: self._on_download_cloud_fw("lite"))
        h_lay.addWidget(self.btn_download_b01, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_pick_fw = PushButton(FluentIcon.FOLDER, "本地 .epu/.zip")
        self.btn_pick_fw.setFixedHeight(32)
        self.btn_pick_fw.setToolTip("选择本地固件包 (.epu / .epfw / .zip)")
        self.btn_pick_fw.clicked.connect(self._on_pick_fw)
        h_lay.addWidget(self.btn_pick_fw, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(header)

        # 主内容区
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(SPACE_XXL, SPACE_MD, SPACE_XXL, SPACE_LG)
        body_lay.setSpacing(SPACE_MD)

        # 固件变体切换条（仅当 bundle_variants 非空时显示）
        self.variant_bar_host = QWidget()
        self.variant_bar = QHBoxLayout(self.variant_bar_host)
        self.variant_bar.setContentsMargins(0, 0, 0, 0)
        self.variant_bar.setSpacing(SPACE_SM)
        self.variant_bar_host.setVisible(False)
        body_lay.addWidget(self.variant_bar_host)

        # 原生 Fluent SegmentedWidget 四模式切换条
        mode_bar = QHBoxLayout()
        mode_bar.setSpacing(SPACE_MD)
        self.mode_seg = SegmentedWidget()
        for idx, (rk, txt) in enumerate((
            ("ota", "免拆机 A/B OTA"),
            ("fel", "USB FEL / ADB 烧录"),
            ("batch", "产线批量烧录"),
            ("sd", "TF 卡镜像写入"),
        )):
            self.mode_seg.addItem(rk, txt, onClick=lambda _c=False, i=idx: self._switch_mode(i))
        self.mode_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _it in self.mode_seg.items.values():
            _it.setFixedHeight(32)
        self.mode_seg.setFixedHeight(32)
        mode_bar.addWidget(self.mode_seg)
        mode_bar.addStretch()
        self.lbl_conn_state = QLabel("● 等待探测设备")
        self.lbl_conn_state.setProperty("class", "pill")
        mode_bar.addWidget(self.lbl_conn_state)
        body_lay.addLayout(mode_bar)

        # 模式堆叠工作台（4 页）
        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._build_ota_panel())
        self.mode_stack.addWidget(self._build_fel_panel())
        self.mode_stack.addWidget(self._build_batch_panel())
        self.mode_stack.addWidget(self._build_sd_panel())
        body_lay.addWidget(self.mode_stack, 1)

        # 底部共享进度条 + 可折叠日志终端
        prog_card = SimpleCardWidget()
        p_lay = QVBoxLayout(prog_card)
        p_lay.setContentsMargins(SPACE_XL, SPACE_MD, SPACE_XL, SPACE_MD)
        p_lay.setSpacing(SPACE_SM)

        p_top = QHBoxLayout()
        self.lbl_stage = StrongBodyLabel("就绪：请选择固件来源并点击开始操作")
        self.lbl_pct = CaptionLabel("0%")
        self.btn_toggle_log = PushButton(FluentIcon.COMMAND_PROMPT, "展开刷机终端")
        self.btn_toggle_log.setFixedHeight(28)
        self.btn_toggle_log.clicked.connect(self._toggle_log)
        self.btn_clear_log = PushButton(FluentIcon.DELETE, "清空")
        self.btn_clear_log.setFixedHeight(28)
        self.btn_clear_log.clicked.connect(self._on_clear_log)
        p_top.addWidget(self.lbl_stage, 1)
        p_top.addWidget(self.lbl_pct)
        p_top.addWidget(self.btn_toggle_log)
        p_top.addWidget(self.btn_clear_log)
        p_lay.addLayout(p_top)

        self.progress_bar = ProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        p_lay.addWidget(self.progress_bar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setProperty("class", "ark-term")
        self.txt_log.setFixedHeight(130)
        self.txt_log.setPlainText(self._DEFAULT_FLASH_LOG_HINT)
        self.txt_log.setVisible(False)
        p_lay.addWidget(self.txt_log)
        body_lay.addWidget(prog_card)

        root.addWidget(body, 1)
        self._refresh_batch_summary()
        self._switch_mode(0)

    # ------------------------------------------------------------------
    # Mode 0: 免拆机 A/B OTA
    # ------------------------------------------------------------------
    def _build_ota_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_MD)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(SPACE_MD)
        self.ota_kpi_dev = self._make_kpi_box("EPM 设备", "未连接")
        self.ota_kpi_slot = self._make_kpi_box("运行槽位 / 状态", "—")
        self.ota_kpi_fw = self._make_kpi_box("设备当前固件", "—")
        self.ota_kpi_pkg = self._make_kpi_box("待烧录升级包", "未加载")
        for box, _ in (self.ota_kpi_dev, self.ota_kpi_slot, self.ota_kpi_fw, self.ota_kpi_pkg):
            kpi_row.addWidget(box, 1)
        lay.addLayout(kpi_row)

        act_card = CardWidget()
        a_lay = QVBoxLayout(act_card)
        a_lay.setContentsMargins(SPACE_XXL, SPACE_XL, SPACE_XXL, SPACE_XL)
        a_lay.setSpacing(SPACE_MD)

        a_lay.addWidget(StrongBodyLabel("免拆机双槽安全升级（A/B OTA）"))
        desc = CaptionLabel(
            "通过 USB EPM 协议直接写入备用槽位，校验 CRC32 后自动试启动；5 秒健康运行自动固化，任何异常将自动回滚至上一可用系统，无需拆机短接。"
        )
        desc.setWordWrap(True)
        a_lay.addWidget(desc)

        rb_row = QHBoxLayout()
        rb_row.addWidget(BodyLabel("升级校验通过后自动重启进入新槽位"))
        rb_row.addStretch()
        self.chk_ota_reboot = SwitchButton()
        self.chk_ota_reboot.setOnText("开启")
        self.chk_ota_reboot.setOffText("关闭")
        self.chk_ota_reboot.setChecked(True)
        rb_row.addWidget(self.chk_ota_reboot)
        a_lay.addLayout(rb_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACE_MD)
        self.btn_start_ota = PrimaryPushButton(FluentIcon.UPDATE, "开始免拆机 A/B OTA 升级")
        self.btn_start_ota.setFixedHeight(CTRL_H_XL)
        self.btn_start_ota.clicked.connect(self._on_trigger_ota)

        self.btn_confirm_slot = PushButton(FluentIcon.ACCEPT, "固化当前槽位")
        self.btn_confirm_slot.setFixedHeight(CTRL_H_XL)
        self.btn_confirm_slot.clicked.connect(self._on_confirm_slot)

        self.btn_rollback_slot = PushButton(FluentIcon.RETURN, "回滚上一槽位")
        self.btn_rollback_slot.setFixedHeight(CTRL_H_XL)
        self.btn_rollback_slot.clicked.connect(self._on_rollback_slot)

        btn_row.addWidget(self.btn_start_ota, 2)
        btn_row.addWidget(self.btn_confirm_slot, 1)
        btn_row.addWidget(self.btn_rollback_slot, 1)
        a_lay.addLayout(btn_row)
        lay.addWidget(act_card)
        lay.addStretch()
        return panel

    # ------------------------------------------------------------------
    # Mode 1: USB FEL 单机烧录 + RFJ1 预配置 + 免拆机 ADB 踢 FEL + Zadig
    # ------------------------------------------------------------------
    def _build_fel_panel(self) -> QWidget:
        panel = QWidget()
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_LG)

        cfg_card = SimpleCardWidget()
        c_lay = QVBoxLayout(cfg_card)
        c_lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        c_lay.setSpacing(SPACE_MD)

        hdr = QHBoxLayout()
        hdr.addWidget(StrongBodyLabel("RFJ1 硬件与出厂默认主题预配置"))
        hdr.addStretch()
        self.chk_preconfig = CheckBox("写入出厂配置（免首次向导）")
        self.chk_preconfig.setChecked(True)
        self.chk_preconfig.toggled.connect(self._sync_flash_config)
        hdr.addWidget(self.chk_preconfig)
        c_lay.addLayout(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_LG)
        grid.setVerticalSpacing(SPACE_MD)

        # 5 款主板版本（对齐 FlashView.vue）
        grid.addWidget(BodyLabel("主板版本"), 0, 0)
        self.cmb_board = ComboBox()
        for rev, label in (
            (3, "v0.6 (主流手持版)"),
            (2, "v0.5"),
            (1, "v0.3"),
            (0, "v0.2"),
            (4, "B0.1 (10 寸价签屏)"),
        ):
            self.cmb_board.addItem(label, userData=rev)
        self.cmb_board.currentIndexChanged.connect(self._on_board_changed)
        grid.addWidget(self.cmb_board, 0, 1)

        # 5 款屏幕面板（对齐 epu.go & FlashView.vue）
        grid.addWidget(BodyLabel("屏幕面板"), 1, 0)
        self.cmb_screen = ComboBox()
        for stype, label in (
            (0, "老五屏 (laowu，自动反色)"),
            (1, "HSD 屏 (hsd)"),
            (2, "BOE 屏 (boe)"),
            (5, "HG4274 屏 (hg4274)"),
            (6, "10 寸 B0.1 屏 (lcd10，自动反色)"),
        ):
            self.cmb_screen.addItem(label, userData=stype)
        self.cmb_screen.currentIndexChanged.connect(self._on_screen_changed)
        grid.addWidget(self.cmb_screen, 1, 1)

        # 首次开机落点（3 项）
        grid.addWidget(BodyLabel("首次开机落点"), 2, 0)
        self.cmb_boot = ComboBox()
        for bmode, label in (
            (1, "直进快速上手 + 9.6s 启动仪式"),
            (0, "首次硬件选择向导"),
            (2, "跳过全部向导直进主屏"),
        ):
            self.cmb_boot.addItem(label, userData=bmode)
        self.cmb_boot.currentIndexChanged.connect(self._sync_flash_config)
        grid.addWidget(self.cmb_boot, 2, 1)

        # 出厂预置 UI 主题 + 刷新 + 导入自定义主题 (.zip)
        grid.addWidget(BodyLabel("出厂预置主题"), 3, 0)
        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(SPACE_SM)
        self.cmb_theme = ComboBox()
        self._populate_theme_combo(list(DEFAULT_OFFICIAL_THEMES), preferred_id="prts")
        self.cmb_theme.currentIndexChanged.connect(self._sync_flash_config)
        self.btn_refresh_themes = ToolButton(FluentIcon.SYNC)
        self.btn_refresh_themes.setFixedSize(32, 32)
        self.btn_refresh_themes.setToolTip("刷新本地与云端社区主题列表")
        self.btn_refresh_themes.clicked.connect(lambda: self.refresh_theme_choices_async(force_toast=True))
        self.btn_import_theme = PushButton(FluentIcon.ADD, "导入主题 .zip")
        self.btn_import_theme.clicked.connect(self._on_import_theme_zip)
        theme_row.addWidget(self.cmb_theme, 1)
        theme_row.addWidget(self.btn_refresh_themes)
        theme_row.addWidget(self.btn_import_theme)
        grid.addLayout(theme_row, 3, 1)

        grid.setColumnStretch(1, 1)
        c_lay.addLayout(grid)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(SPACE_LG)
        self.chk_swap_br = CheckBox("红蓝通道反色 (Swap BR)")
        # 初始默认老五屏 (0)，与 DefaultSwapBRForScreen 保持严格一致
        self.chk_swap_br.setChecked(default_swap_br_for_screen(0))
        self.chk_swap_br.toggled.connect(self._sync_flash_config)
        self.chk_factory_clean = CheckBox("整片擦除 SPI-NAND")
        self.chk_factory_clean.setChecked(True)
        self.chk_factory_clean.toggled.connect(self._sync_flash_config)
        self.chk_turbo_ram = CheckBox("Turbo RAM 极速写入")
        self.chk_turbo_ram.setChecked(True)
        self.chk_turbo_ram.toggled.connect(self._sync_flash_config)
        opt_row.addWidget(self.chk_swap_br)
        opt_row.addWidget(self.chk_factory_clean)
        opt_row.addWidget(self.chk_turbo_ram)
        opt_row.addStretch()
        c_lay.addLayout(opt_row)
        c_lay.addStretch()
        lay.addWidget(cfg_card, 3)

        # 右侧操作卡：FEL 硬件信息 + 免拆机 ADB → FEL + 工具行 + 烧录主 CTA
        op_card = CardWidget()
        o_lay = QVBoxLayout(op_card)
        o_lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        o_lay.setSpacing(SPACE_SM)

        o_lay.addWidget(StrongBodyLabel("USB FEL 救砖 / 全量烧录"))
        self.lbl_fel_status = QLabel("● 未检测到 FEL 设备")
        self.lbl_fel_status.setProperty("class", "pill")
        o_lay.addWidget(self.lbl_fel_status)

        self.lbl_fel_detail = CaptionLabel(
            "按住板载 FEL 键上电（或使用下方免拆机 ADB 一键踢进 FEL），识别后写入 SPL + 双槽固件 + 预置主题。"
        )
        self.lbl_fel_detail.setWordWrap(True)
        o_lay.addWidget(self.lbl_fel_detail)

        # 免拆机 ADB → FEL 区域
        adb_box = SimpleCardWidget()
        adb_lay = QVBoxLayout(adb_box)
        adb_lay.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)
        adb_lay.setSpacing(SPACE_XS)
        adb_top = QHBoxLayout()
        adb_top.addWidget(BodyLabel("免拆机原厂 ADB → FEL"))
        adb_top.addStretch()
        self.lbl_adb_status = QLabel("● 未检测到原厂 Android ADB")
        self.lbl_adb_status.setProperty("class", "pill")
        adb_top.addWidget(self.lbl_adb_status)
        adb_lay.addLayout(adb_top)
        self.btn_adb_kick_fel = PushButton(FluentIcon.ROBOT, "免拆机 ADB 一键进入 FEL")
        self.btn_adb_kick_fel.clicked.connect(self._on_adb_kick_fel)
        adb_lay.addWidget(self.btn_adb_kick_fel)
        o_lay.addWidget(adb_box)

        fel_tools = QHBoxLayout()
        fel_tools.setSpacing(SPACE_SM)
        btn_probe = PushButton(FluentIcon.SEARCH, "探测 FEL")
        btn_probe.clicked.connect(self._on_probe_fel)
        btn_reset = PushButton(FluentIcon.POWER_BUTTON, "复位退出")
        btn_reset.clicked.connect(self._on_reset_fel)
        self.btn_open_zadig = PushButton(FluentIcon.DEVELOPER_TOOLS, "WinUSB 驱动 (Zadig)")
        self.btn_open_zadig.clicked.connect(self._on_open_zadig)
        fel_tools.addWidget(btn_probe)
        fel_tools.addWidget(btn_reset)
        fel_tools.addWidget(self.btn_open_zadig)
        o_lay.addLayout(fel_tools)

        o_lay.addStretch()
        self.btn_start_fel = PrimaryPushButton(FluentIcon.DOWNLOAD, "开始 USB FEL 全量烧录")
        self.btn_start_fel.setFixedHeight(CTRL_H_XL)
        self.btn_start_fel.clicked.connect(self._on_start_fel_flash)
        o_lay.addWidget(self.btn_start_fel)
        lay.addWidget(op_card, 2)
        return panel

    # ------------------------------------------------------------------
    # Mode 2: 产线批量烧录
    # ------------------------------------------------------------------
    def _build_batch_panel(self) -> QWidget:
        panel = QWidget()
        lay = QHBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_LG)

        sum_card = SimpleCardWidget()
        s_lay = QVBoxLayout(sum_card)
        s_lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        s_lay.setSpacing(SPACE_MD)

        s_lay.addWidget(StrongBodyLabel("产线 RFJ1 预配置摘要"))
        s_desc = CaptionLabel(
            "复用「USB FEL 单机烧录」页中的 5 板型、5 屏幕、3 启动落点与主题配置，自动同步至 Go Sidecar 产线烧录引擎。\n"
            "注意：产线批量模式针对标准手持版 v0.2~v0.6；B0.1 请使用单机 FEL。"
        )
        s_desc.setWordWrap(True)
        s_lay.addWidget(s_desc)

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_MD)
        grid.setVerticalSpacing(SPACE_SM)
        self.lbl_batch_board = BodyLabel("—")
        self.lbl_batch_screen = BodyLabel("—")
        self.lbl_batch_theme = BodyLabel("—")
        self.lbl_batch_boot = BodyLabel("—")
        self.lbl_batch_swap = BodyLabel("—")
        for r_idx, (k, w) in enumerate((
            ("主板版本", self.lbl_batch_board),
            ("屏幕面板", self.lbl_batch_screen),
            ("出厂主题", self.lbl_batch_theme),
            ("首次开机落点", self.lbl_batch_boot),
            ("红蓝反色 (Swap BR)", self.lbl_batch_swap),
        )):
            w.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(CaptionLabel(k), r_idx, 0)
            grid.addWidget(w, r_idx, 1)
        grid.setColumnStretch(1, 1)
        s_lay.addLayout(grid)

        s_lay.addStretch()
        cfg_btns = QHBoxLayout()
        cfg_btns.setSpacing(SPACE_SM)
        btn_edit_cfg = PushButton(FluentIcon.SETTING, "调整预配置参数")
        btn_edit_cfg.clicked.connect(lambda: self._switch_mode(1))
        btn_sync_cfg = PushButton(FluentIcon.SYNC, "同步到产线引擎")
        btn_sync_cfg.clicked.connect(self._on_sync_batch_config_clicked)
        cfg_btns.addWidget(btn_edit_cfg, 1)
        cfg_btns.addWidget(btn_sync_cfg, 1)
        s_lay.addLayout(cfg_btns)
        lay.addWidget(sum_card, 3)

        ctrl_card = CardWidget()
        c_lay = QVBoxLayout(ctrl_card)
        c_lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        c_lay.setSpacing(SPACE_MD)

        hdr = QHBoxLayout()
        hdr.addWidget(StrongBodyLabel("产线自动批量烧录"))
        hdr.addStretch()
        self.lbl_batch_status = QLabel("● 待机")
        self.lbl_batch_status.setProperty("class", "pill")
        hdr.addWidget(self.lbl_batch_status)
        c_lay.addLayout(hdr)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(SPACE_MD)
        self.batch_kpi_ok = self._make_kpi_box("已成功烧录", "0", "kpi-val-ok")
        self.batch_kpi_fail = self._make_kpi_box("烧录失败", "0", "kpi-val-accent")
        kpi_row.addWidget(self.batch_kpi_ok[0], 1)
        kpi_row.addWidget(self.batch_kpi_fail[0], 1)
        c_lay.addLayout(kpi_row)

        self.lbl_batch_detail = CaptionLabel("开启全自动批量模式后，插入一台进入 FEL 的设备即自动烧录并校验。")
        self.lbl_batch_detail.setWordWrap(True)
        c_lay.addWidget(self.lbl_batch_detail)

        c_lay.addStretch()

        self.btn_batch_toggle = PrimaryPushButton(FluentIcon.PLAY, "开始全自动批量烧录")
        self.btn_batch_toggle.setFixedHeight(CTRL_H_XL)
        self.btn_batch_toggle.clicked.connect(self._on_batch_toggle)
        c_lay.addWidget(self.btn_batch_toggle)

        sub_btns = QHBoxLayout()
        sub_btns.setSpacing(SPACE_SM)
        self.btn_batch_single = PushButton(FluentIcon.DOWNLOAD, "单次批量烧录")
        self.btn_batch_single.clicked.connect(self._on_batch_single)
        self.btn_batch_reset = PushButton(FluentIcon.DELETE, "计数清零")
        self.btn_batch_reset.clicked.connect(self._on_batch_reset_count)
        sub_btns.addWidget(self.btn_batch_single, 1)
        sub_btns.addWidget(self.btn_batch_reset, 1)
        c_lay.addLayout(sub_btns)

        lay.addWidget(ctrl_card, 2)
        return panel

    # ------------------------------------------------------------------
    # Mode 3: TF 卡镜像写入
    # ------------------------------------------------------------------
    def _build_sd_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_MD)

        card = CardWidget()
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(SPACE_XXL, SPACE_XL, SPACE_XXL, SPACE_XL)
        c_lay.setSpacing(SPACE_MD)

        hdr = QHBoxLayout()
        hdr.addWidget(StrongBodyLabel("TF 卡冷启动镜像写入"))
        hdr.addStretch()
        self.lbl_sd_img_badge = QLabel("未加载 TF 镜像")
        self.lbl_sd_img_badge.setProperty("class", "pill")
        hdr.addWidget(self.lbl_sd_img_badge)
        c_lay.addLayout(hdr)

        self.lbl_sd_summary = CaptionLabel(
            "将完整的 epass-sdcard.img 写入可移动 TF 卡（会覆盖整张卡数据，请务必核对盘符与容量）。"
        )
        self.lbl_sd_summary.setWordWrap(True)
        c_lay.addWidget(self.lbl_sd_summary)

        # 镜像获取与管理员提权行
        src_row = QHBoxLayout()
        src_row.setSpacing(SPACE_SM)
        self.btn_dl_sd = PushButton(FluentIcon.CLOUD, "下载标准版 TF 镜像")
        self.btn_dl_sd.setToolTip("下载最新标准完整版 TF 卡冷启动镜像 (standard · sdcard)")
        self.btn_dl_sd.clicked.connect(lambda _c=False: self._on_download_sd_img("standard"))
        self.btn_dl_sd_img = self.btn_dl_sd
        self.btn_dl_sd_b01 = PushButton(FluentIcon.CLOUD, "下载 B0.1 TF 镜像")
        self.btn_dl_sd_b01.setToolTip("下载最新 B0.1 大屏精简版 TF 卡冷启动镜像 (lite · sdcard)")
        self.btn_dl_sd_b01.clicked.connect(lambda _c=False: self._on_download_sd_img("lite"))
        self.btn_pick_sd_img = PushButton(FluentIcon.FOLDER, "选择本地 .img / .zip")
        self.btn_pick_sd_img.clicked.connect(self._on_pick_sd_img)
        self.btn_sd_elevate = PrimaryPushButton(FluentIcon.POWER_BUTTON, "以管理员身份重启写卡")
        self.btn_sd_elevate.clicked.connect(self._on_sd_elevate)
        src_row.addWidget(self.btn_dl_sd)
        src_row.addWidget(self.btn_dl_sd_b01)
        src_row.addWidget(self.btn_pick_sd_img)
        src_row.addStretch()
        src_row.addWidget(self.btn_sd_elevate)
        c_lay.addLayout(src_row)

        row = QHBoxLayout()
        row.setSpacing(SPACE_SM)
        self.cmb_sd_disks = ComboBox()
        self.cmb_sd_disks.addItem("点击右侧「刷新可移动磁盘」扫描 TF 卡", userData=-1)
        self.cmb_sd_disks.currentIndexChanged.connect(self._on_sd_disk_selected)
        btn_scan = PushButton(FluentIcon.SYNC, "刷新可移动磁盘")
        btn_scan.clicked.connect(self._on_refresh_sd)
        row.addWidget(self.cmb_sd_disks, 1)
        row.addWidget(btn_scan)
        c_lay.addLayout(row)

        self.btn_write_sd = PrimaryPushButton(FluentIcon.DOWNLOAD, "写入选定 TF 卡（将清空卡内数据）")
        self.btn_write_sd.setFixedHeight(CTRL_H_XL)
        self.btn_write_sd.clicked.connect(self._on_write_sd)
        c_lay.addWidget(self.btn_write_sd)
        lay.addWidget(card)
        lay.addStretch()
        return panel

    # ------------------------------------------------------------------
    # Hardware & Theme Linkage
    # ------------------------------------------------------------------
    def _find_combo_index_by_data(self, cmb: ComboBox, target: object) -> int:
        for i in range(cmb.count()):
            if cmb.itemData(i) == target:
                return i
        return -1

    def _on_board_changed(self) -> None:
        if self._syncing_controls:
            return
        rev = int(self.cmb_board.currentData() or 0)
        if rev == 4:
            idx = self._find_combo_index_by_data(self.cmb_screen, 6)
            if idx >= 0 and self.cmb_screen.currentIndex() != idx:
                self._syncing_controls = True
                try:
                    self.cmb_screen.setCurrentIndex(idx)
                    self.chk_swap_br.setChecked(default_swap_br_for_screen(6))
                finally:
                    self._syncing_controls = False
        self._sync_flash_config()

    def _on_screen_changed(self) -> None:
        if self._syncing_controls:
            return
        stype = int(self.cmb_screen.currentData() or 0)
        want_swap = default_swap_br_for_screen(stype)
        self._syncing_controls = True
        try:
            self.chk_swap_br.setChecked(want_swap)
        finally:
            self._syncing_controls = False
        self._sync_flash_config()

    def _populate_theme_combo(self, themes: list[dict], preferred_id: str = "") -> None:
        cur_data = self.cmb_theme.currentData()
        cur_id = preferred_id or (str(cur_data[0]) if isinstance(cur_data, tuple) and cur_data else "prts")

        by_id: dict[str, dict] = {}
        for item in themes or []:
            tid = str(item.get("id") or "").strip()
            if tid:
                by_id[tid] = item

        ordered: list[dict] = []
        for off in DEFAULT_OFFICIAL_THEMES:
            tid = off["id"]
            merged = dict(off)
            if tid in by_id:
                merged.update(by_id[tid])
            merged["index"] = OFFICIAL_THEME_INDEX_MAP[tid]
            ordered.append(merged)
        for tid, item in by_id.items():
            if tid not in OFFICIAL_THEME_INDEX_MAP:
                ordered.append(item)

        self._syncing_controls = True
        try:
            self.cmb_theme.clear()
            sel_idx = 0
            for idx, item in enumerate(ordered):
                tid = str(item.get("id") or "")
                ui_idx = int(item.get("index") if item.get("index") is not None else OFFICIAL_THEME_INDEX_MAP.get(tid, 1))
                self.cmb_theme.addItem(_format_theme_option_label(item), userData=(tid, ui_idx))
                if tid == cur_id:
                    sel_idx = idx
            if self.cmb_theme.count() > 0:
                self.cmb_theme.setCurrentIndex(sel_idx)
        finally:
            self._syncing_controls = False
        self._refresh_batch_summary()

    def refresh_theme_choices_async(self, preferred_id: str = "", force_toast: bool = False) -> None:
        if not self._sidecar.is_running:
            return

        def _worker():
            try:
                themes = self._sidecar.list_cloud_themes(refresh_if_needed=True)
                self._themes_loaded.emit(themes, preferred_id)
                if force_toast:
                    self._action_done.emit(f"已刷新主题列表（共 {len(themes)} 套）", "success", False)
            except Exception as exc:
                if force_toast:
                    self._action_done.emit(f"刷新主题列表失败: {exc}", "error", False)

        threading.Thread(target=_worker, name="FlashThemeList", daemon=True).start()

    def _apply_theme_list(self, themes: list, preferred_id: str) -> None:
        self._populate_theme_combo(list(themes or []), preferred_id=preferred_id)

    def _on_import_theme_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择自定义主题包 (.zip)", "", "主题压缩包 (*.zip);;所有文件 (*)"
        )
        if not path:
            return
        name = path.split("\\")[-1].split("/")[-1]
        self.lbl_stage.setText(f"正在导入自定义主题包: {name}...")

        def _do():
            res = self._sidecar.import_custom_theme_zip(path, select_for_flash=True)
            new_tid = ""
            if isinstance(res, dict):
                theme_obj = res.get("theme")
                if isinstance(theme_obj, dict):
                    new_tid = str(theme_obj.get("id") or "")
                new_tid = new_tid or str(res.get("theme_id") or res.get("id") or "")
            themes = self._sidecar.list_cloud_themes(refresh_if_needed=False)
            self._themes_loaded.emit(themes, new_tid)
            msg = str(res.get("message") or f"已导入并选中自定义主题: {name}") if isinstance(res, dict) else f"已导入自定义主题: {name}"
            return msg, "success"

        self._run_bg(_do, self.btn_import_theme)

    # ------------------------------------------------------------------
    # Firmware Variants Bar
    # ------------------------------------------------------------------
    def _rebuild_variant_bar(self, variants: tuple[dict, ...], active_id: str) -> None:
        sig = (active_id, tuple((str(v.get("id") or ""), str(v.get("label") or ""), str(v.get("version") or v.get("tag") or "")) for v in variants))
        if sig == self._variant_sig:
            return
        self._variant_sig = sig

        while self.variant_bar.count():
            it = self.variant_bar.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
                it.widget().deleteLater()

        if not variants:
            self.variant_bar_host.setVisible(False)
            return

        self.variant_bar.addWidget(CaptionLabel("固件变体："))
        for v in variants:
            vid = str(v.get("id") or "")
            label = str(v.get("label") or vid)
            ver = str(v.get("version") or v.get("tag") or "")
            text = f"{label} ({ver})" if ver else label
            btn = PrimaryPushButton(text) if vid == active_id else PushButton(text)
            btn.setFixedHeight(CTRL_H_SM)
            btn.clicked.connect(lambda _c=False, target_id=vid, target_label=label: self._on_select_fw_variant(target_id, target_label))
            self.variant_bar.addWidget(btn)
        self.variant_bar.addStretch()
        self.variant_bar_host.setVisible(True)

    def _on_select_fw_variant(self, variant_id: str, label: str) -> None:
        self._run_bg(
            lambda: (self._sidecar.select_fw_variant(variant_id), f"已切换固件变体：{label}")[1:]
        )

    # ------------------------------------------------------------------
    # Helpers & Live State Sync
    # ------------------------------------------------------------------
    def _make_kpi_box(self, title: str, value: str, val_class: str = "kpi-val") -> tuple[SimpleCardWidget, QLabel]:
        box = SimpleCardWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_MD)
        lay.setSpacing(SPACE_XS)
        lt = QLabel(title)
        lt.setProperty("class", "kpi-label")
        lv = QLabel(value)
        lv.setProperty("class", val_class)
        lay.addWidget(lt)
        lay.addWidget(lv)
        return box, lv

    def _switch_mode(self, idx: int) -> None:
        keys = ("ota", "fel", "batch", "sd")
        idx = max(0, min(3, int(idx)))
        self.mode_stack.setCurrentIndex(idx)
        self.mode_seg.setCurrentItem(keys[idx])
        if idx == 2:
            self._refresh_batch_summary()

    def _toggle_log(self) -> None:
        self._log_expanded = not self._log_expanded
        self.txt_log.setVisible(self._log_expanded)
        self.btn_toggle_log.setText("收起刷机终端" if self._log_expanded else "展开刷机终端")

    def _on_clear_log(self) -> None:
        self._local_logs.clear()
        self._suppressed_sidecar_logs = self._last_filtered_sidecar_logs
        self._sidecar_flash_logs = []
        self._refresh_flash_log_view()

    def _refresh_flash_log_view(self) -> None:
        merged = list(self._sidecar_flash_logs[-40:]) + list(self._local_logs[-60:])
        text = "\n".join(merged) if merged else self._DEFAULT_FLASH_LOG_HINT
        if text == self._last_log_text:
            return
        self._last_log_text = text
        self.txt_log.setPlainText(text)
        sb = self.txt_log.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _build_batch_cfg_payload(self) -> dict:
        theme_data = self.cmb_theme.currentData() or ("prts", 1)
        return {
            "pre_board_rev": int(self.cmb_board.currentData() or 0),
            "pre_screen": int(self.cmb_screen.currentData() or 0),
            "pre_swap_br": self.chk_swap_br.isChecked(),
            "pre_boot_mode": int(self.cmb_boot.currentData() if self.cmb_boot.currentData() is not None else 1),
            "pre_theme_id": str(theme_data[0]),
            "pre_ui_theme": int(theme_data[1]),
        }

    def _refresh_batch_summary(self) -> None:
        if not hasattr(self, "lbl_batch_board"):
            return
        self.lbl_batch_board.setText(self.cmb_board.currentText())
        self.lbl_batch_screen.setText(self.cmb_screen.currentText())
        self.lbl_batch_theme.setText(self.cmb_theme.currentText())
        self.lbl_batch_boot.setText(self.cmb_boot.currentText())
        self.lbl_batch_swap.setText("开启" if self.chk_swap_br.isChecked() else "关闭")

    def apply_sidecar_status(self, st: SidecarStatus) -> None:
        """由主窗口轮询回调，实时驱动进度条、变体条、ADB/FEL 状态、产线批量计数与 TF 写卡状态。"""
        if not st.running:
            self.lbl_conn_state.setText("● Sidecar 未运行")
            return

        if not self._themes_fetched_once:
            self._themes_fetched_once = True
            self.refresh_theme_choices_async()

        self._rebuild_variant_bar(st.bundle_variants, st.bundle_active_variant)

        if st.epm_connected:
            self.lbl_conn_state.setText(f"● EPM · {st.epm_serial or '已连接'}")
            self.lbl_conn_state.setProperty("class", "pill-ok")
            self.ota_kpi_dev[1].setText(st.epm_serial or "已连接")
            slot_txt = f"Slot {st.active_slot or 'A'} · {'已固化' if st.ota_confirmed else '试启动'}"
            self.ota_kpi_slot[1].setText(slot_txt)
            self.ota_kpi_fw[1].setText(st.fw_version or "ArkEPass-RTOS")
        elif st.fel_connected:
            soc_txt = st.fel_soc_name or "FEL"
            self.lbl_conn_state.setText(f"● FEL · {soc_txt}")
            self.lbl_conn_state.setProperty("class", "pill-sec")
            self.ota_kpi_dev[1].setText("FEL 模式")
        else:
            self.lbl_conn_state.setText("● 等待设备连接")
            self.lbl_conn_state.setProperty("class", "pill")
            self.ota_kpi_dev[1].setText("未连接")
        self.lbl_conn_state.style().unpolish(self.lbl_conn_state)
        self.lbl_conn_state.style().polish(self.lbl_conn_state)

        # FEL 硬件状态与 SoC / SPI-NAND 详情
        if st.fel_connected:
            soc = st.fel_soc_name or "Allwinner Suniv"
            self.lbl_fel_status.setText(f"● 已连接 FEL · {soc}")
            self.lbl_fel_status.setProperty("class", "pill-ok")
            nand = st.fel_nand_info or "已就绪"
            self.lbl_fel_detail.setText(f"SoC: {soc}  |  SPI-NAND: {nand}")
        else:
            self.lbl_fel_status.setText("● 未检测到 FEL 设备")
            self.lbl_fel_status.setProperty("class", "pill")
            self.lbl_fel_detail.setText(
                "按住板载 FEL 键上电（或使用下方免拆机 ADB 一键踢进 FEL），识别后写入 SPL + 双槽固件 + 预置主题。"
            )
        self.lbl_fel_status.style().unpolish(self.lbl_fel_status)
        self.lbl_fel_status.style().polish(self.lbl_fel_status)

        # 原厂 Android ADB 状态胶囊
        if st.adb_connected:
            banner = st.adb_banner or f"{max(1, st.adb_count)} 台设备"
            self.lbl_adb_status.setText(f"● 已检测到原厂 ADB · {banner}")
            self.lbl_adb_status.setProperty("class", "pill-ok")
        elif st.adb_err:
            self.lbl_adb_status.setText(f"● ADB 提示 · {st.adb_err[:24]}")
            self.lbl_adb_status.setProperty("class", "pill-warn")
        else:
            self.lbl_adb_status.setText("● 未检测到原厂 Android ADB")
            self.lbl_adb_status.setProperty("class", "pill")
        self.lbl_adb_status.style().unpolish(self.lbl_adb_status)
        self.lbl_adb_status.style().polish(self.lbl_adb_status)
        self.btn_adb_kick_fel.setEnabled(not st.adb_busy)

        # 产线批量烧录状态与成功/失败计数
        self._batch_running = bool(st.batch_running)
        self.batch_kpi_ok[1].setText(str(st.batch_ok))
        self.batch_kpi_fail[1].setText(str(st.batch_fail))
        if self._batch_running:
            self.lbl_batch_status.setText("● 自动产线运行中")
            self.lbl_batch_status.setProperty("class", "pill-ok")
            self.btn_batch_toggle.setText("停止全自动批量烧录")
            self.btn_batch_toggle.setIcon(FluentIcon.PAUSE)
        else:
            self.lbl_batch_status.setText("● 待机")
            self.lbl_batch_status.setProperty("class", "pill")
            self.btn_batch_toggle.setText("开始全自动批量烧录")
            self.btn_batch_toggle.setIcon(FluentIcon.PLAY)
        self.lbl_batch_status.style().unpolish(self.lbl_batch_status)
        self.lbl_batch_status.style().polish(self.lbl_batch_status)
        if st.batch_status:
            self.lbl_batch_detail.setText(st.batch_status)

        # 固件摘要
        if st.has_fw and st.fw_summary:
            full_fw = st.fw_summary.strip()
            short_fw = (full_fw[:28] + "…") if len(full_fw) > 28 else full_fw
            self.lbl_fw_pill.setText(short_fw)
            self.lbl_fw_pill.setToolTip(full_fw)
            self.lbl_fw_pill.setProperty("class", "pill-accent")
            self.ota_kpi_pkg[1].setText(short_fw)
        elif st.cloud_fw_tag:
            self.ota_kpi_pkg[1].setText(f"云端 {st.cloud_fw_tag}")
        self.lbl_fw_pill.style().unpolish(self.lbl_fw_pill)
        self.lbl_fw_pill.style().polish(self.lbl_fw_pill)

        # TF 卡写卡状态与管理员提权按钮
        if st.has_sd_img and st.sd_summary:
            self.lbl_sd_img_badge.setText("TF 镜像已就绪")
            self.lbl_sd_img_badge.setProperty("class", "pill-ok")
            self.lbl_sd_summary.setText(st.sd_summary)
        else:
            self.lbl_sd_img_badge.setText("未加载 TF 镜像")
            self.lbl_sd_img_badge.setProperty("class", "pill")
            if st.sd_summary:
                self.lbl_sd_summary.setText(st.sd_summary)
        self.lbl_sd_img_badge.style().unpolish(self.lbl_sd_img_badge)
        self.lbl_sd_img_badge.style().polish(self.lbl_sd_img_badge)
        self.btn_sd_elevate.setVisible(not st.is_admin)

        pct = max(0, min(100, int(st.progress_pct)))
        self.progress_bar.setValue(pct)
        self.lbl_pct.setText(f"{pct}%")
        if st.progress_stage:
            self.lbl_stage.setText(st.progress_stage)

        if st.sd_disks and self.cmb_sd_disks.count() != len(st.sd_disks):
            self.cmb_sd_disks.blockSignals(True)
            self.cmb_sd_disks.clear()
            for i, d in enumerate(st.sd_disks):
                label = str(d.get("label") or d.get("name") or d.get("path") or f"磁盘 #{i}")
                self.cmb_sd_disks.addItem(label, userData=i)
            self.cmb_sd_disks.blockSignals(False)

        if st.logs:
            filtered = tuple(line for line in st.logs if self._is_flash_log_line(line))
            self._last_filtered_sidecar_logs = filtered
            if self._suppressed_sidecar_logs:
                sup_len = len(self._suppressed_sidecar_logs)
                if len(filtered) >= sup_len and filtered[:sup_len] == self._suppressed_sidecar_logs:
                    visible_sidecar = list(filtered[sup_len:])
                else:
                    self._suppressed_sidecar_logs = ()
                    visible_sidecar = list(filtered)
            else:
                visible_sidecar = list(filtered)
            self._sidecar_flash_logs = visible_sidecar
        else:
            self._last_filtered_sidecar_logs = ()
            self._suppressed_sidecar_logs = ()
            self._sidecar_flash_logs = []
        self._refresh_flash_log_view()

    # ------------------------------------------------------------------
    # Async Sidecar Actions
    # ------------------------------------------------------------------
    def _run_bg(self, fn: Callable[[], tuple[str, str]], busy_btn: Optional[QWidget] = None) -> None:
        if busy_btn is not None:
            busy_btn.setEnabled(False)

        def _worker():
            try:
                msg, level = fn()
                self._action_done.emit(msg, level, True)
            except Exception as exc:
                self._action_done.emit(str(exc), "error", True)
            finally:
                if busy_btn is not None:
                    busy_btn.setEnabled(True)

        threading.Thread(target=_worker, name="FlashWorker", daemon=True).start()

    def _on_action_done(self, msg: str, level: str, append_log: bool) -> None:
        if append_log:
            self._local_logs.append(f"[{level}] {msg}")
            if len(self._local_logs) > 60:
                self._local_logs = self._local_logs[-60:]
            self._refresh_flash_log_view()
        self.lbl_stage.setText(msg)
        self.toast_requested.emit(msg, level)

    def _on_download_cloud_fw(self, variant: str = "standard") -> None:
        v = variant if isinstance(variant, str) and variant in ("standard", "lite") else "standard"
        is_lite = v == "lite"
        label = "B0.1 大屏精简版 (lite)" if is_lite else "标准完整版 (standard)"
        btn = self.btn_download_b01 if is_lite else self.btn_check_upd
        self.lbl_stage.setText(f"正在通过官方镜像检查并下载最新 {label} 固件...")

        def _do():
            self._sidecar.check_firmware_update()
            self._sidecar.download_cloud_firmware(variant=v, part="epu")
            return f"已触发云端最新 {label} 固件拉取", "success"

        self._run_bg(_do, btn)

    def _on_pick_fw(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择固件包", "", "ArkEPass 固件 (*.epu *.zip *.epfw *.img);;所有文件 (*)"
        )
        if not path:
            return
        self._local_fw_path = path
        name = path.split("\\")[-1].split("/")[-1]
        short_name = (name[:28] + "…") if len(name) > 28 else name
        self.lbl_fw_pill.setText(short_name)
        self.lbl_fw_pill.setToolTip(name)
        self.lbl_stage.setText(f"正在加载本地固件包: {name}...")

        def _do():
            self._sidecar.upload_firmware_file(path)
            return f"本地固件已加载就绪: {name}", "success"

        self._run_bg(_do, self.btn_pick_fw)

    def _sync_flash_config(self) -> None:
        self._refresh_batch_summary()
        if self._syncing_controls or not self._sidecar.is_running:
            return
        theme_data = self.cmb_theme.currentData() or ("prts", 1)
        payload = {
            "preconfig": self.chk_preconfig.isChecked(),
            "board_rev": int(self.cmb_board.currentData() if self.cmb_board.currentData() is not None else 3),
            "screen_type": int(self.cmb_screen.currentData() if self.cmb_screen.currentData() is not None else 0),
            "swap_br": self.chk_swap_br.isChecked(),
            "boot_mode": int(self.cmb_boot.currentData() if self.cmb_boot.currentData() is not None else 1),
            "theme_id": str(theme_data[0]),
            "ui_theme": int(theme_data[1]),
            "factory_clean": self.chk_factory_clean.isChecked(),
            "turbo_ram": self.chk_turbo_ram.isChecked(),
        }
        batch_payload = self._build_batch_cfg_payload()

        def _sync():
            try:
                self._sidecar.set_flash_config(payload)
                self._sidecar.batch_config(batch_payload)
            except Exception:
                pass

        threading.Thread(target=_sync, name="FlashCfgSync", daemon=True).start()

    def _on_adb_kick_fel(self) -> None:
        self.toast_requested.emit("正在发送 reboot:efex，请等待 2~4 秒自动识别 FEL...", "info")
        self._run_bg(
            lambda: (self._sidecar.adb_kick_fel(), "已发送 ADB reboot:efex，请等待 2~4 秒自动识别 FEL")[1:],
            self.btn_adb_kick_fel,
        )

    def _on_open_zadig(self) -> None:
        self._run_bg(
            lambda: (self._sidecar.open_zadig(), "已启动 Zadig WinUSB 驱动安装工具")[1:],
            self.btn_open_zadig,
        )

    def _on_sync_batch_config_clicked(self) -> None:
        payload = self._build_batch_cfg_payload()
        self._run_bg(lambda: (self._sidecar.batch_config(payload), "产线 RFJ1 预配置已同步至 Sidecar")[1:])

    def _on_batch_toggle(self) -> None:
        payload = self._build_batch_cfg_payload()
        want_stop = self._batch_running

        def _do():
            self._sidecar.batch_config(payload)
            self._sidecar.batch_toggle()
            return ("已请求停止全自动批量烧录" if want_stop else "全自动产线批量烧录已启动，插入设备即自动刷机"), "info"

        self._run_bg(_do, self.btn_batch_toggle)

    def _on_batch_single(self) -> None:
        payload = self._build_batch_cfg_payload()

        def _do():
            self._sidecar.batch_config(payload)
            self._sidecar.batch_single()
            return "已触发单次产线批量烧录", "info"

        self._run_bg(_do, self.btn_batch_single)

    def _on_batch_reset_count(self) -> None:
        self._run_bg(lambda: (self._sidecar.batch_reset_count(), "产线批量计数已清零")[1:], self.btn_batch_reset)

    def _on_trigger_ota(self) -> None:
        auto_rb = self.chk_ota_reboot.isChecked()
        self.lbl_stage.setText("正在启动免拆机 A/B OTA 升级...")

        def _do():
            self._sidecar.trigger_ota_upgrade(auto_reboot=auto_rb)
            return "A/B OTA 升级任务已下发，请关注进度条", "success"

        self._run_bg(_do, self.btn_start_ota)

    def _on_confirm_slot(self) -> None:
        self._run_bg(lambda: (self._sidecar.confirm_ota_slot(), "当前运行槽位已固化为稳定版本")[1:], self.btn_confirm_slot)

    def _on_rollback_slot(self) -> None:
        ans = QMessageBox.question(self, "确认回滚", "确定回滚到上一个固件槽位并重启设备吗？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._run_bg(lambda: (self._sidecar.rollback_ota_slot(), "已请求回滚至上一固件槽位")[1:], self.btn_rollback_slot)

    def _on_probe_fel(self) -> None:
        self._run_bg(lambda: (self._sidecar.probe_fel(), "已完成 USB FEL 硬件探测")[1:])

    def _on_reset_fel(self) -> None:
        self._run_bg(lambda: (self._sidecar.reset_fel(), "已发送 FEL 芯片复位指令")[1:])

    def _on_start_fel_flash(self) -> None:
        self._sync_flash_config()
        self.lbl_stage.setText("正在启动 USB FEL 全量烧录...")

        def _do():
            self._sidecar.start_fel_flash()
            return "USB FEL 全量烧录已开始，烧录期间请勿拔线", "info"

        self._run_bg(_do, self.btn_start_fel)

    def _on_download_sd_img(self, variant: str = "standard") -> None:
        v = variant if isinstance(variant, str) and variant in ("standard", "lite") else "standard"
        is_lite = v == "lite"
        label = "B0.1 精简版 (lite)" if is_lite else "标准版 (standard)"
        btn = self.btn_dl_sd_b01 if is_lite else self.btn_dl_sd
        self.lbl_stage.setText(f"正在在线下载最新 {label} TF 卡冷启动镜像...")

        def _do():
            self._sidecar.check_firmware_update()
            self._sidecar.download_cloud_firmware(variant=v, part="sdcard")
            return f"已开始在线下载 {label} TF 卡冷启动镜像，请关注进度条", "success"

        self._run_bg(_do, btn)

    def _on_pick_sd_img(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 TF 卡冷启动镜像", "", "TF 卡镜像 (*.img *.zip *.epu);;所有文件 (*)"
        )
        if not path:
            return
        name = path.split("\\")[-1].split("/")[-1]
        self.lbl_stage.setText(f"正在导入本地镜像包: {name}...")

        def _do():
            self._sidecar.upload_pkg_file(path)
            return f"本地 TF 卡镜像已加载: {name}", "success"

        self._run_bg(_do, self.btn_pick_sd_img)

    def _on_sd_elevate(self) -> None:
        self._run_bg(
            lambda: (self._sidecar.sd_elevate(), "已请求以管理员身份重启写卡引擎，请在 UAC 弹窗中确认")[1:],
            self.btn_sd_elevate,
        )

    def _on_refresh_sd(self) -> None:
        self._run_bg(lambda: (self._sidecar.refresh_sd_disks(), "已刷新本机可移动 TF 卡列表")[1:])

    def _on_sd_disk_selected(self) -> None:
        idx = self.cmb_sd_disks.currentData()
        if idx is None or int(idx) < 0 or not self._sidecar.is_running:
            return
        threading.Thread(
            target=lambda: self._sidecar.select_sd_disk(int(idx)),
            name="SelectSD",
            daemon=True,
        ).start()

    def _on_write_sd(self) -> None:
        ans = QMessageBox.warning(
            self,
            "确认写入 TF 卡",
            "该操作会清空所选 TF 卡上的全部数据并写入系统镜像，确定继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._run_bg(lambda: (self._sidecar.write_sd_card(), "TF 卡写入任务已启动，请等待校验完成")[1:], self.btn_write_sd)
