"""
05 系统设置 — Windows 11 原生 Fluent 2 风格轻量设置页

特性：
- 全面采用 PyQt6-Fluent-Widgets 原生控件（SimpleCardWidget、SegmentedWidget、
  ComboBox、SwitchButton、ProgressBar、PushButton、PrimaryPushButton、FluentIcon）；
- 集成 RIFE AI 补帧唯一按需 DLC 一键在线下载校验安装（实时进度条 + 镜像加速回退）与本地 ZIP 导入；
- 底部内置「关于 ArkEPass Studio」信息卡（作者 Rafael-Ikaros、桌面/固件项目链接、QQ 群号一键复制与进群二维码）。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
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
)

from config.constants import APP_VERSION_LABEL
from core.dlc_manager import DlcManager
from core.operator_compat import (
    clear_directory_contents,
    dir_size_bytes,
    resolve_sidecar_cache_dirs,
)
from core.sidecar_client import SidecarClient
from gui.styles import (
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
    SPACE_XS,
    SPACE_XXL,
    get_theme_id,
)

REPO_DESKTOP_URL = "https://github.com/Rafael-Ikaros/neo-assetmake-next"
REPO_FIRMWARE_URL = "https://github.com/Rafael-Ikaros/ArkEpass-RTOS"
QQ_GROUP_NUMBER = "754652150"
QQ_GROUP_NAME = "Ikaros 的小基地"


class SettingsPage(QWidget):
    """05 系统设置（Microsoft Fluent 2 原生实现，含 RIFE 在线下载与关于卡片）。"""

    theme_changed = pyqtSignal(str)
    setting_changed = pyqtSignal(str, object)
    check_update_requested = pyqtSignal()
    show_shortcuts_requested = pyqtSignal()
    clear_rife_cache_requested = pyqtSignal()
    clear_thumb_cache_requested = pyqtSignal()
    toast_requested = pyqtSignal(str, str)
    dlc_changed = pyqtSignal()

    _rife_dl_progress = pyqtSignal(int, str)
    _rife_dl_done = pyqtSignal(bool, str)
    _cache_stats_ready = pyqtSignal(dict)
    _cache_clean_done = pyqtSignal(bool, str)

    def __init__(
        self,
        sidecar: SidecarClient,
        dlc_manager: DlcManager,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._sidecar = sidecar
        self._dlc = dlc_manager
        self._loading = False
        self._rife_downloading = False
        self._cache_scanning = False
        self._setup_ui()
        self._rife_dl_progress.connect(self._on_rife_dl_progress)
        self._rife_dl_done.connect(self._on_rife_dl_done)
        self._cache_stats_ready.connect(self._on_cache_stats_ready)
        self._cache_clean_done.connect(self._on_cache_clean_done)
        self.refresh_rife_status()
        self.refresh_cache_stats()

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
        h_lay.setSpacing(SPACE_MD)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_col.addWidget(TitleLabel("系统设置"))
        title_col.addWidget(CaptionLabel("主题外观 · 镜像源与 Sidecar · 工坊默认项 · RIFE AI 补帧 DLC · 关于"))
        h_lay.addLayout(title_col)
        h_lay.addStretch()

        btn_keys = PushButton(FluentIcon.HELP, "快捷键总览")
        btn_keys.clicked.connect(self.show_shortcuts_requested.emit)
        h_lay.addWidget(btn_keys)
        root.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(SPACE_XXL, SPACE_XL, SPACE_XXL, SPACE_XXL)
        lay.setSpacing(SPACE_LG)

        # 01 外观与交互
        c_ui, u_lay = self._section_card("外观与交互")
        row_theme = QHBoxLayout()
        row_theme.setSpacing(SPACE_MD)
        row_theme.addWidget(
            self._row_desc("界面主题", "默认 PRTS 深色，可无闪烁切换至莱茵生命浅色"), 1
        )
        self.theme_seg = SegmentedWidget()
        self.theme_seg.addItem("prts", "PRTS 深色", onClick=lambda _c=False: self._select_theme("prts"))
        self.theme_seg.addItem("rhine", "莱茵浅色", onClick=lambda _c=False: self._select_theme("rhine"))
        self.theme_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _it in self.theme_seg.items.values():
            _it.setFixedHeight(32)
        self.theme_seg.setFixedHeight(32)
        row_theme.addWidget(self.theme_seg)
        u_lay.addLayout(row_theme)

        row_sb = QHBoxLayout()
        row_sb.setSpacing(SPACE_MD)
        row_sb.addWidget(self._row_desc("底部状态栏", "在窗口底部显示当前操作提示与状态信息"), 1)
        self.chk_status_bar = SwitchButton()
        self.chk_status_bar.setOnText("开启")
        self.chk_status_bar.setOffText("关闭")
        self.chk_status_bar.setChecked(True)
        self.chk_status_bar.checkedChanged.connect(lambda v: self._emit_setting("show_status_bar", v))
        row_sb.addWidget(self.chk_status_bar)
        u_lay.addLayout(row_sb)
        lay.addWidget(c_ui)

        # 02 下载镜像源与 Go Sidecar 引擎
        c_net, n_lay = self._section_card("下载镜像源与 Go Sidecar 引擎")
        row_mir = QHBoxLayout()
        row_mir.setSpacing(SPACE_MD)
        row_mir.addWidget(
            self._row_desc("固件与资源加速源", "优先从官方高速镜像拉取，不可达时自动回退 GitHub"), 1
        )
        self.cmb_mirror = ComboBox()
        self.cmb_mirror.setMinimumWidth(220)
        self.cmb_mirror.addItem("官方镜像优先（推荐）", userData="auto")
        self.cmb_mirror.addItem("直连 GitHub", userData="direct")
        self.cmb_mirror.addItem("gh-proxy.com 镜像加速", userData="ghproxy")
        self.cmb_mirror.currentIndexChanged.connect(self._on_mirror_changed)
        row_mir.addWidget(self.cmb_mirror)
        n_lay.addLayout(row_mir)

        row_sc = QHBoxLayout()
        row_sc.setSpacing(SPACE_MD)
        self.lbl_sidecar_info = CaptionLabel("Go Sidecar 状态：检测中...")
        btn_restart_sc = PushButton(FluentIcon.SYNC, "重启 Sidecar 引擎")
        btn_restart_sc.clicked.connect(self._on_restart_sidecar)
        row_sc.addWidget(self.lbl_sidecar_info, 1)
        row_sc.addWidget(btn_restart_sc)
        n_lay.addLayout(row_sc)
        lay.addWidget(c_net)

        # 03 素材工坊默认配置
        c_st, s_lay = self._section_card("素材工坊默认配置（核心渲染引擎已内置）")
        row_hw = QHBoxLayout()
        row_hw.setSpacing(SPACE_MD)
        row_hw.addWidget(
            self._row_desc("视频预览 GPU 硬件加速", "仅影响预览解码流畅度，不影响最终导出画质"), 1
        )
        self.chk_hw_accel = SwitchButton()
        self.chk_hw_accel.setOnText("开启")
        self.chk_hw_accel.setOffText("关闭")
        self.chk_hw_accel.setChecked(True)
        self.chk_hw_accel.checkedChanged.connect(lambda v: self._emit_setting("hw_accel_preview", v))
        row_hw.addWidget(self.chk_hw_accel)
        s_lay.addLayout(row_hw)

        row_as = QHBoxLayout()
        row_as.setSpacing(SPACE_MD)
        row_as.addWidget(
            self._row_desc("编辑时自动保存临时工程", "定期备份当前素材工坊配置防止意外丢失"), 1
        )
        self.chk_auto_save = SwitchButton()
        self.chk_auto_save.setOnText("开启")
        self.chk_auto_save.setOffText("关闭")
        self.chk_auto_save.setChecked(True)
        self.chk_auto_save.checkedChanged.connect(lambda v: self._emit_setting("auto_save_enabled", v))
        row_as.addWidget(self.chk_auto_save)
        s_lay.addLayout(row_as)
        lay.addWidget(c_st)

        # 03.5 存储与缓存管理（异步统计 + 分类清理 + 一键全清）
        self.cache_card = self._build_cache_card()
        lay.addWidget(self.cache_card)

        # 04 唯一按需 DLC：RIFE AI 补帧加速包（支持一键在线下载校验）
        c_dlc, d_lay = self._section_card("扩展加速（唯一按需 DLC：RIFE AI 补帧）")
        top_dlc = QHBoxLayout()
        top_dlc.setSpacing(SPACE_MD)
        top_dlc.addWidget(
            self._row_desc(
                "RIFE AI 补帧加速包（vs-rife）",
                "核心素材工坊已随主程序内置；仅在需要将 24/30 FPS 动态立绘 AI 补帧至 60 FPS 时才需安装本包（~85 MB，自动校验 SHA-256）。",
            ),
            1,
        )
        self.lbl_rife_badge = QLabel("未安装")
        self.lbl_rife_badge.setProperty("class", "pill-sec")
        self.lbl_rife_badge.setFixedHeight(26)
        self.lbl_rife_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top_dlc.addWidget(self.lbl_rife_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        d_lay.addLayout(top_dlc)

        row_dlc_act = QHBoxLayout()
        row_dlc_act.setSpacing(SPACE_SM)
        self.btn_download_rife = PrimaryPushButton(FluentIcon.DOWNLOAD, "一键在线下载并安装")
        self.btn_download_rife.clicked.connect(self._on_download_rife_online)
        self.btn_install_rife = PushButton(FluentIcon.FOLDER, "导入本地 ZIP")
        self.btn_install_rife.clicked.connect(self._on_install_rife_zip)
        self.btn_recheck_rife = PushButton(FluentIcon.SYNC, "重新检测")
        self.btn_recheck_rife.clicked.connect(self.refresh_rife_status)
        self.lbl_rife_dir = CaptionLabel("")
        row_dlc_act.addWidget(self.btn_download_rife)
        row_dlc_act.addWidget(self.btn_install_rife)
        row_dlc_act.addWidget(self.btn_recheck_rife)
        row_dlc_act.addWidget(self.lbl_rife_dir, 1)
        d_lay.addLayout(row_dlc_act)

        self.lbl_rife_dl_stage = CaptionLabel("")
        self.lbl_rife_dl_stage.setVisible(False)
        self.rife_progress_bar = ProgressBar()
        self.rife_progress_bar.setRange(0, 100)
        self.rife_progress_bar.setValue(0)
        self.rife_progress_bar.setVisible(False)
        d_lay.addWidget(self.lbl_rife_dl_stage)
        d_lay.addWidget(self.rife_progress_bar)
        lay.addWidget(c_dlc)

        # 05 关于 ArkEPass Studio（作者、项目链接与 QQ 进群二维码）
        self.about_card = self._build_about_card()
        lay.addWidget(self.about_card)

        lay.addStretch()
        scroll.setWidget(host)
        root.addWidget(scroll, 1)
        self._sync_theme_buttons(get_theme_id())

    def _build_cache_card(self) -> SimpleCardWidget:
        card = SimpleCardWidget()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        lay.setSpacing(SPACE_MD)

        hdr = QHBoxLayout()
        hdr.setSpacing(SPACE_SM)
        hdr.addWidget(StrongBodyLabel("存储与缓存管理"))
        hdr.addStretch()
        self.lbl_cache_total = QLabel("合计可释放: 统计中...")
        self.lbl_cache_total.setProperty("class", "pill-accent")
        self.lbl_cache_total.setFixedHeight(26)
        self.lbl_cache_total.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_refresh_cache = PushButton(FluentIcon.SYNC, "刷新统计")
        self.btn_refresh_cache.clicked.connect(self.refresh_cache_stats)
        hdr.addWidget(self.lbl_cache_total, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.btn_refresh_cache, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(hdr)

        def _metric_row(title: str, desc: str) -> tuple[QHBoxLayout, QLabel]:
            r = QHBoxLayout()
            r.setSpacing(SPACE_MD)
            r.addWidget(self._row_desc(title, desc), 1)
            val = QLabel("0.0 MB")
            val.setProperty("class", "pill")
            val.setFixedHeight(24)
            val.setAlignment(Qt.AlignmentFlag.AlignCenter)
            r.addWidget(val, 0, Qt.AlignmentFlag.AlignVCenter)
            return r, val

        r_ops, self.lbl_cache_ops = _metric_row(
            "云端干员素材缓存",
            "ArkEPassToolbox/store_operators（下载的干员 pack.zip 与转码缓存）",
        )
        r_fw, self.lbl_cache_fw = _metric_row(
            "固件下载缓存",
            "ArkEPassToolbox/firmware 与 updates（云端固件包与更新安装包）",
        )
        r_misc, self.lbl_cache_misc = _metric_row(
            "应用 / 补帧 / 临时缓存",
            "ArkEPassToolbox/store_apps、项目 temp/补帧缓存与内存缩略图缓存",
        )
        lay.addLayout(r_ops)
        lay.addLayout(r_fw)
        lay.addLayout(r_misc)

        act_row = QHBoxLayout()
        act_row.setSpacing(SPACE_SM)
        self.btn_clear_ops_cache = PushButton(FluentIcon.DELETE, "清理干员缓存")
        self.btn_clear_ops_cache.clicked.connect(lambda _c=False: self._on_clear_cache("operators"))
        self.btn_clear_fw_cache = PushButton(FluentIcon.DELETE, "清理固件缓存")
        self.btn_clear_fw_cache.clicked.connect(lambda _c=False: self._on_clear_cache("firmware"))
        self.btn_clear_misc_cache = PushButton(FluentIcon.DELETE, "清理补帧与临时缓存")
        self.btn_clear_misc_cache.clicked.connect(lambda _c=False: self._on_clear_cache("misc"))
        self.btn_clear_all_cache = PrimaryPushButton(FluentIcon.DELETE, "一键清理全部缓存")
        self.btn_clear_all_cache.clicked.connect(lambda _c=False: self._on_clear_cache("all"))
        act_row.addWidget(self.btn_clear_ops_cache)
        act_row.addWidget(self.btn_clear_fw_cache)
        act_row.addWidget(self.btn_clear_misc_cache)
        act_row.addStretch()
        act_row.addWidget(self.btn_clear_all_cache)
        lay.addLayout(act_row)
        return card

    def _local_misc_cache_dirs(self) -> list[Path]:
        app_dir = self._dlc.app_dir
        dirs = [resolve_sidecar_cache_dirs()["apps"]]
        for rel in ("temp", "cache", "rife_cache"):
            cand = app_dir / rel
            if cand.exists():
                dirs.append(cand)
        return dirs

    def refresh_cache_stats(self) -> None:
        """异步扫描 4 项本地缓存目录体积并刷新展示。"""
        if self._cache_scanning:
            return
        self._cache_scanning = True

        def _scan():
            try:
                sc_dirs = resolve_sidecar_cache_dirs()
                ops_b = dir_size_bytes(sc_dirs["operators"])
                fw_b = dir_size_bytes(sc_dirs["firmware"]) + dir_size_bytes(sc_dirs["updates"])
                misc_b = sum(dir_size_bytes(d) for d in self._local_misc_cache_dirs())
                self._cache_stats_ready.emit(
                    {
                        "operators": ops_b,
                        "firmware": fw_b,
                        "misc": misc_b,
                        "total": ops_b + fw_b + misc_b,
                    }
                )
            finally:
                self._cache_scanning = False

        threading.Thread(target=_scan, name="SettingsCacheScan", daemon=True).start()

    @staticmethod
    def _fmt_mb(num_bytes: int) -> str:
        return f"{max(0, int(num_bytes)) / (1024 * 1024):.1f} MB"

    def _on_cache_stats_ready(self, stats: dict) -> None:
        self.lbl_cache_ops.setText(self._fmt_mb(stats.get("operators", 0)))
        self.lbl_cache_fw.setText(self._fmt_mb(stats.get("firmware", 0)))
        self.lbl_cache_misc.setText(self._fmt_mb(stats.get("misc", 0)))
        self.lbl_cache_total.setText(f"合计可释放: {self._fmt_mb(stats.get('total', 0))}")

    def _set_cache_buttons_enabled(self, enabled: bool) -> None:
        for b in (
            self.btn_refresh_cache,
            self.btn_clear_ops_cache,
            self.btn_clear_fw_cache,
            self.btn_clear_misc_cache,
            self.btn_clear_all_cache,
        ):
            b.setEnabled(enabled)

    def _on_clear_cache(self, scope: str) -> None:
        self._set_cache_buttons_enabled(False)
        if scope in ("misc", "all"):
            self.clear_rife_cache_requested.emit()
            self.clear_thumb_cache_requested.emit()

        def _worker():
            freed = 0
            try:
                sc_dirs = resolve_sidecar_cache_dirs()
                if scope in ("operators", "all"):
                    before = dir_size_bytes(sc_dirs["operators"])
                    called_api = False
                    if self._sidecar.is_running:
                        try:
                            self._sidecar.clear_operator_cache()
                            called_api = True
                        except Exception:
                            called_api = False
                    if not called_api:
                        clear_directory_contents(sc_dirs["operators"])
                    else:
                        # 确保残留转码临时文件也被清除
                        clear_directory_contents(sc_dirs["operators"])
                    freed += max(0, before - dir_size_bytes(sc_dirs["operators"]))

                if scope in ("firmware", "all"):
                    before = dir_size_bytes(sc_dirs["firmware"]) + dir_size_bytes(sc_dirs["updates"])
                    called_api = False
                    if self._sidecar.is_running:
                        try:
                            self._sidecar.clear_firmware_cache(keep_latest=False)
                            called_api = True
                        except Exception:
                            called_api = False
                    if not called_api:
                        clear_directory_contents(sc_dirs["firmware"])
                        clear_directory_contents(sc_dirs["updates"])
                    else:
                        clear_directory_contents(sc_dirs["updates"])
                    after = dir_size_bytes(sc_dirs["firmware"]) + dir_size_bytes(sc_dirs["updates"])
                    freed += max(0, before - after)

                if scope in ("misc", "all"):
                    for d in self._local_misc_cache_dirs():
                        freed += clear_directory_contents(d)

                label_map = {
                    "operators": "干员素材缓存",
                    "firmware": "固件下载缓存",
                    "misc": "应用 / 补帧与临时缓存",
                    "all": "全部缓存",
                }
                self._cache_clean_done.emit(
                    True, f"已清理{label_map.get(scope, '缓存')}，释放约 {self._fmt_mb(freed)}"
                )
            except Exception as exc:
                self._cache_clean_done.emit(False, f"清理缓存失败: {exc}")

        threading.Thread(target=_worker, name=f"SettingsCacheClean-{scope}", daemon=True).start()

    def _on_cache_clean_done(self, ok: bool, msg: str) -> None:
        self._set_cache_buttons_enabled(True)
        self.refresh_cache_stats()
        self.toast_requested.emit(msg, "success" if ok else "error")

    def _build_about_card(self) -> SimpleCardWidget:
        card = SimpleCardWidget()
        outer = QHBoxLayout(card)
        outer.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        outer.setSpacing(SPACE_XL)

        left = QVBoxLayout()
        left.setSpacing(SPACE_SM)
        left.addWidget(StrongBodyLabel("关于 ArkEPass Studio"))
        self.lbl_about_ver = CaptionLabel(f"ArkEPass Studio & Toolbox v{APP_VERSION_LABEL} · Microsoft Fluent 2")
        self.lbl_about_author = BodyLabel("作者 / 维护者：Rafael-Ikaros（Ikaros）")
        left.addWidget(self.lbl_about_ver)
        left.addWidget(self.lbl_about_author)

        links_row = QHBoxLayout()
        links_row.setSpacing(SPACE_SM)
        link_icon = getattr(FluentIcon, "LINK", FluentIcon.CLOUD)
        self.btn_link_desktop = PushButton(link_icon, "桌面项目 · neo-assetmake-next")
        self.btn_link_desktop.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(REPO_DESKTOP_URL))
        )
        self.btn_link_firmware = PushButton(link_icon, "固件项目 · ArkEpass-RTOS")
        self.btn_link_firmware.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(REPO_FIRMWARE_URL))
        )
        links_row.addWidget(self.btn_link_desktop)
        links_row.addWidget(self.btn_link_firmware)
        links_row.addStretch()
        left.addLayout(links_row)

        qq_row = QHBoxLayout()
        qq_row.setSpacing(SPACE_SM)
        self.lbl_qq_group = BodyLabel(f"QQ 交流群：{QQ_GROUP_NUMBER}（{QQ_GROUP_NAME}）")
        copy_icon = getattr(FluentIcon, "COPY", FluentIcon.DOCUMENT)
        self.btn_copy_qq = PushButton(copy_icon, "复制群号")
        self.btn_copy_qq.clicked.connect(self._on_copy_qq_group)
        qq_row.addWidget(self.lbl_qq_group)
        qq_row.addWidget(self.btn_copy_qq)
        qq_row.addStretch()
        left.addLayout(qq_row)
        left.addStretch()
        outer.addLayout(left, 1)

        # 右侧：QQ 进群二维码
        right = QVBoxLayout()
        right.setSpacing(SPACE_XS)
        right.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_qq_qr = QLabel()
        self.lbl_qq_qr.setFixedSize(140, 180)
        self.lbl_qq_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_path = self._resolve_qq_qr_path()
        if qr_path is not None:
            pm = QPixmap(str(qr_path))
            if not pm.isNull():
                self.lbl_qq_qr.setPixmap(
                    pm.scaled(
                        140,
                        180,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            else:
                self.lbl_qq_qr.setText("QQ 群二维码")
        else:
            self.lbl_qq_qr.setText("QQ 群二维码")
        right.addWidget(self.lbl_qq_qr)
        qr_cap = CaptionLabel("扫码加入交流群")
        qr_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.addWidget(qr_cap)
        outer.addLayout(right)
        return card

    def _resolve_qq_qr_path(self) -> Optional[Path]:
        candidates = [
            self._dlc.app_dir / "resources" / "images" / "qq_group_qr.jpg",
            Path(__file__).resolve().parents[2] / "resources" / "images" / "qq_group_qr.jpg",
        ]
        for p in candidates:
            if p.is_file():
                return p
        return None

    def _on_copy_qq_group(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(QQ_GROUP_NUMBER)
        self.toast_requested.emit(f"已复制 QQ 群号：{QQ_GROUP_NUMBER}（{QQ_GROUP_NAME}）", "success")

    @staticmethod
    def _section_card(title: str) -> tuple[SimpleCardWidget, QVBoxLayout]:
        card = SimpleCardWidget()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(SPACE_XL, SPACE_LG, SPACE_XL, SPACE_LG)
        lay.setSpacing(SPACE_MD)
        lbl = StrongBodyLabel(title)
        lay.addWidget(lbl)
        return card, lay

    @staticmethod
    def _row_desc(title: str, desc: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        lt = BodyLabel(title)
        ld = CaptionLabel(desc)
        ld.setWordWrap(True)
        v.addWidget(lt)
        v.addWidget(ld)
        return w

    def _emit_setting(self, key: str, val: object) -> None:
        if not self._loading:
            self.setting_changed.emit(key, val)

    def _select_theme(self, theme_id: str) -> None:
        self._sync_theme_buttons(theme_id)
        self.theme_changed.emit(theme_id)

    def _sync_theme_buttons(self, theme_id: str) -> None:
        key = "rhine" if theme_id == "rhine" else "prts"
        self.theme_seg.setCurrentItem(key)

    def sync_from_settings(self, settings: dict) -> None:
        self._loading = True
        try:
            self.chk_status_bar.setChecked(bool(settings.get("show_status_bar", True)))
            self.chk_hw_accel.setChecked(bool(settings.get("hw_accel_preview", True)))
            self.chk_auto_save.setChecked(bool(settings.get("auto_save_enabled", True)))
            self._sync_theme_buttons(get_theme_id())
            self.refresh_rife_status()
            self.refresh_cache_stats()
            if self._sidecar.is_running:
                self.lbl_sidecar_info.setText(f"Go Sidecar 运行中：{self._sidecar.base_url}")
            else:
                self.lbl_sidecar_info.setText("Go Sidecar 未启动（离线模式）")
        finally:
            self._loading = False

    def refresh_rife_status(self) -> None:
        rife_ok = self._dlc.is_rife_installed()
        self.lbl_rife_badge.setText("已安装 · vs-rife" if rife_ok else "未安装 · 可选 DLC")
        self.lbl_rife_badge.setProperty("class", "pill-ok" if rife_ok else "pill-sec")
        self.lbl_rife_badge.style().unpolish(self.lbl_rife_badge)
        self.lbl_rife_badge.style().polish(self.lbl_rife_badge)
        self.lbl_rife_dir.setText(f"目录: {self._dlc.app_dir / 'tools' / 'vs-rife'}")

    def _on_mirror_changed(self) -> None:
        if self._loading or not self._sidecar.is_running:
            return
        mirror = str(self.cmb_mirror.currentData() or "auto")
        threading.Thread(
            target=lambda: self._sidecar.set_update_mirror(mirror),
            name="MirrorCfg",
            daemon=True,
        ).start()
        self.toast_requested.emit(f"已切换下载加速源: {self.cmb_mirror.currentText()}", "success")

    def _on_restart_sidecar(self) -> None:
        self.lbl_sidecar_info.setText("正在重启 Go Sidecar 引擎...")

        def _do():
            ok = self._sidecar.restart(timeout_s=8.0)
            if ok:
                self.toast_requested.emit(f"Sidecar 重启成功: {self._sidecar.base_url}", "success")
            else:
                self.toast_requested.emit(f"Sidecar 启动失败: {self._sidecar.last_error}", "error")

        threading.Thread(target=_do, name="RestartSidecar", daemon=True).start()

    def _on_download_rife_online(self) -> None:
        if self._rife_downloading:
            return
        self._rife_downloading = True
        self.btn_download_rife.setEnabled(False)
        self.btn_install_rife.setEnabled(False)
        self.rife_progress_bar.setValue(0)
        self.rife_progress_bar.setVisible(True)
        self.lbl_rife_dl_stage.setText("正在连接镜像源下载 RIFE AI 补帧加速包...")
        self.lbl_rife_dl_stage.setVisible(True)
        use_mirror = str(self.cmb_mirror.currentData() or "auto") != "direct"

        def _worker():
            try:
                dest = self._dlc.download_rife_from_manifest(
                    progress_cb=lambda pct, msg: self._rife_dl_progress.emit(pct, msg),
                    use_mirror=use_mirror,
                )
                self._rife_dl_done.emit(True, f"RIFE AI 补帧加速包已安装至 {dest}")
            except Exception as exc:
                self._rife_dl_done.emit(False, f"RIFE 在线安装失败: {exc}")

        threading.Thread(target=_worker, name="RifeDlcDownload", daemon=True).start()

    def _on_rife_dl_progress(self, pct: int, stage: str) -> None:
        self.rife_progress_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_rife_dl_stage.setText(stage)

    def _on_rife_dl_done(self, ok: bool, msg: str) -> None:
        self._rife_downloading = False
        self.btn_download_rife.setEnabled(True)
        self.btn_install_rife.setEnabled(True)
        self.lbl_rife_dl_stage.setText(msg)
        if ok:
            self.rife_progress_bar.setValue(100)
            self.refresh_rife_status()
            self.dlc_changed.emit()
            self.toast_requested.emit(msg, "success")
        else:
            self.toast_requested.emit(msg, "error")

    def _on_install_rife_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 RIFE AI 补帧 DLC ZIP", "", "ZIP 归档 (*.zip)")
        if not path:
            return
        try:
            dest = self._dlc.install_archive_file(DlcManager.DLC_RIFE_INTERP, path)
            self.refresh_rife_status()
            self.dlc_changed.emit()
            self.toast_requested.emit(f"RIFE AI 补帧加速包已安装至 {dest}", "success")
        except Exception as exc:
            self.toast_requested.emit(f"RIFE 安装失败: {exc}", "error")
