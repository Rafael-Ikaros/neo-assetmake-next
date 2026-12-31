"""
02 资源与文件 — 原生 Microsoft Fluent 2 三商店与对标 FilesView.vue 的双视图设备文件管理器

特性：
- 云端干员库 / 第三方应用 / 官方主题包 / 设备文件 4 子页（SegmentedWidget 严格忽略 bool 参数防切页崩溃）；
- 顶栏下方实时传输进度条（SimpleCardWidget + BodyLabel + Fluent ProgressBar），随 Sidecar busy 与多文件上传/推送自动显隐；
- 缩略图使用 ThreadPoolExecutor(max_workers=4) 有界并发限流 + 160 项 LRU 缓存；
- 第 4 子页「设备文件」严格对齐 FilesView.vue：
  - 默认初始路径 `1:/`，支持 Flash (1:/) / TF 卡 (0:/) 快速切换与 sd_mounted 提示；
  - 两行工具栏（路径胶囊 + 网格/列表双视图 SegmentedWidget + 上级/刷新/新建目录/多选上传/打开 MTP 资源管理器 + 5 个快捷目录书签）；
  - 网格视图（3 列 CardWidget，48x48 真实缩略图或 OP/APP/THM/IMG/VID/DIR/FILE 徽章、display_name/subtitle、受保护禁删、打开/下载）；
  - 列表视图（高密度原生 Fluent TableWidget，32x32 缩略图、双击目录进入、受保护禁删、打开/下载）。
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SearchLineEdit,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    TableWidget,
    TitleLabel,
)

from core.operator_compat import (
    ensure_f1c_compatible_operator_zip,
    resolve_operator_cache_zip,
)
from core.sidecar_client import SidecarClient, SidecarStatus
from gui.styles import (
    CTRL_H_SM,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XS,
    SPACE_XXL,
)
from gui.widgets.operator_transfer_dialog import OperatorTransferDialog

FILE_BOOKMARKS: tuple[tuple[str, str], ...] = (
    ("", "根目录 (/)"),
    ("assets", "干员 (assets)"),
    ("apps", "应用 (apps)"),
    ("themes", "主题 (themes)"),
    ("dispimg", "扩列图 (dispimg)"),
)


def fmt_file_size(size_bytes: int | float | None) -> str:
    b = int(size_bytes or 0)
    if b <= 0:
        return "0 B"
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    if b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    return f"{b / (1024 * 1024 * 1024):.2f} GB"


def entry_kind_tag(entry: dict) -> str:
    kind = str(entry.get("kind") or "").lower()
    if kind == "operator":
        return "OP"
    if kind == "app":
        return "APP"
    if kind == "theme":
        return "THM"
    if kind == "image":
        return "IMG"
    if kind == "video":
        return "VID"
    return "DIR" if bool(entry.get("is_dir") or entry.get("dir")) else "FILE"


def entry_subtitle_text(entry: dict) -> str:
    name = str(entry.get("name") or "")
    disp = str(entry.get("display_name") or "")
    sub = str(entry.get("subtitle") or "").strip()
    is_dir = bool(entry.get("is_dir") or entry.get("dir"))
    if sub:
        return sub
    if disp and disp != name:
        return name
    return "目录" if is_dir else fmt_file_size(entry.get("size") or entry.get("size_bytes") or 0)


class StoreFilesPage(QWidget):
    """02 资源与文件（原生 Fluent 2 封面网格 + 实时传输进度条 + 双视图设备文件管理器）。"""

    open_in_studio_requested = pyqtSignal(str)
    toast_requested = pyqtSignal(str, str)

    _page_loaded = pyqtSignal(str, dict, str)   # (tab, payload, err)
    _thumb_loaded = pyqtSignal(str, bytes)
    _action_done = pyqtSignal(str, str, bool)   # (msg, level, reload_after)
    _upload_progress = pyqtSignal(int, str)     # (pct, stage)
    _op_transfer_progress = pyqtSignal(object, int, int, str)  # (dlg, stage_idx, pct, detail)
    _op_transfer_codec = pyqtSignal(object, str, str)          # (dlg, badge_text, status)
    _op_transfer_done = pyqtSignal(object, bool, str)          # (dlg, ok, message)

    def __init__(self, sidecar: SidecarClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._sidecar = sidecar
        self._active_tab = "operators"
        self._to_sd = False
        self._sd_mounted = False
        self._file_drive = "1:"
        self._file_dir = "1:/"
        self._file_view_mode = "grid"  # "grid" | "list"
        self._selected_faction = ""
        self._factions: list[str] = []
        self._current_page = 1
        self._total_pages = 1
        self._total_items = 0
        self._items: list[dict] = []
        self._filtered_file_entries: list[dict] = []
        self._local_transfer_busy = False
        self._local_transfer_label = ""
        self._sidecar_busy = False
        self._op_transfer_inflight = 0
        self._active_transfer_dialogs: list[OperatorTransferDialog] = []

        self._thumb_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._thumb_labels: dict[str, list[QLabel]] = {}
        self._thumb_inflight: set[str] = set()
        self._thumb_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="StoreThumb")

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(260)
        self._search_timer.timeout.connect(self._on_search_debounced)

        self._setup_ui()
        self._page_loaded.connect(self._on_page_loaded)
        self._thumb_loaded.connect(self._on_thumb_loaded)
        self._action_done.connect(self._on_action_done)
        self._upload_progress.connect(self._on_upload_progress)
        self._op_transfer_progress.connect(self._on_op_transfer_progress)
        self._op_transfer_codec.connect(self._on_op_transfer_codec)
        self._op_transfer_done.connect(self._on_op_transfer_done)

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
        title_col.addWidget(TitleLabel("资源与文件"))
        title_col.addWidget(CaptionLabel("官方镜像高速分发 · 封面预览 · 一键 EPM 推送与双视图文件管理"))
        h_lay.addLayout(title_col)
        h_lay.addStretch()

        self.target_seg = SegmentedWidget()
        self.target_seg.addItem("flash", "板载 Flash (1:/)", onClick=lambda _c=False: self._set_target_media(False))
        self.target_seg.addItem("sd", "TF 卡 (0:/)", onClick=lambda _c=False: self._set_target_media(True))
        self.target_seg.setCurrentItem("flash")
        self.target_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _item in self.target_seg.items.values():
            _item.setFixedHeight(32)
        self.target_seg.setFixedHeight(32)
        h_lay.addWidget(self.target_seg, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_sync = PushButton(FluentIcon.SYNC, "刷新云端索引")
        self.btn_sync.setFixedHeight(32)
        self.btn_sync.clicked.connect(self._on_force_refresh_store)
        h_lay.addWidget(self.btn_sync, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(header)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(SPACE_XXL, SPACE_MD, SPACE_XXL, SPACE_MD)
        body_lay.setSpacing(SPACE_MD)

        # 实时传输进度条（默认隐藏）
        self.transfer_card = SimpleCardWidget()
        tr_lay = QVBoxLayout(self.transfer_card)
        tr_lay.setContentsMargins(SPACE_LG, SPACE_SM, SPACE_LG, SPACE_SM)
        tr_lay.setSpacing(SPACE_XS)
        tr_top = QHBoxLayout()
        self.lbl_transfer_stage = BodyLabel("正在传输资源...")
        self.lbl_transfer_pct = CaptionLabel("0%")
        tr_top.addWidget(self.lbl_transfer_stage, 1)
        tr_top.addWidget(self.lbl_transfer_pct)
        tr_lay.addLayout(tr_top)
        self.transfer_bar = ProgressBar()
        self.transfer_bar.setRange(0, 100)
        self.transfer_bar.setValue(0)
        tr_lay.addWidget(self.transfer_bar)
        self.transfer_card.setVisible(False)
        body_lay.addWidget(self.transfer_card)

        # 4 子页 SegmentedWidget + SearchLineEdit
        top_bar = QHBoxLayout()
        top_bar.setSpacing(SPACE_MD)
        self.tab_seg = SegmentedWidget()
        for tid, text in (
            ("operators", "云端干员库"),
            ("apps", "第三方应用"),
            ("themes", "官方主题包"),
            ("files", "设备文件"),
        ):
            self.tab_seg.addItem(tid, text, onClick=lambda _c=False, t=tid: self._switch_tab(t))
        self.tab_seg.setCurrentItem("operators")
        self.tab_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _item in self.tab_seg.items.values():
            _item.setFixedHeight(32)
        self.tab_seg.setFixedHeight(32)
        top_bar.addWidget(self.tab_seg)

        self.txt_search = SearchLineEdit()
        self.txt_search.setPlaceholderText("搜索干员中文名 / 代号 / 应用 / 文件名...")
        self.txt_search.textChanged.connect(self._on_search_changed)
        top_bar.addWidget(self.txt_search, 1)

        self.lbl_count = QLabel("0 项")
        self.lbl_count.setProperty("class", "pill")
        top_bar.addWidget(self.lbl_count)
        body_lay.addLayout(top_bar)

        # 干员阵营筛选条（仅 operators 显示）
        self.faction_bar_host = QWidget()
        self.faction_bar = QHBoxLayout(self.faction_bar_host)
        self.faction_bar.setContentsMargins(0, 0, 0, 0)
        self.faction_bar.setSpacing(SPACE_XS)
        body_lay.addWidget(self.faction_bar_host)

        # 设备文件两行工具栏（仅 files 显示）
        self.file_bar_host = QWidget()
        fb_outer = QVBoxLayout(self.file_bar_host)
        fb_outer.setContentsMargins(0, 0, 0, 0)
        fb_outer.setSpacing(SPACE_SM)

        # 第一行：路径胶囊 + 网格/列表双视图切换 + 上级/刷新/新建/上传/MTP
        fb_row1 = QHBoxLayout()
        fb_row1.setContentsMargins(0, 0, 0, 0)
        fb_row1.setSpacing(SPACE_SM)
        self.lbl_file_path = QLabel("1:/")
        self.lbl_file_path.setProperty("class", "pill-accent")
        self.lbl_sd_hint = CaptionLabel("")
        self.lbl_sd_hint.setVisible(False)
        fb_row1.addWidget(self.lbl_file_path)
        fb_row1.addWidget(self.lbl_sd_hint)
        fb_row1.addStretch()

        self.file_view_seg = SegmentedWidget()
        self.file_view_seg.addItem("grid", "网格", onClick=lambda _c=False: self._set_file_view_mode("grid"))
        self.file_view_seg.addItem("list", "列表", onClick=lambda _c=False: self._set_file_view_mode("list"))
        self.file_view_seg.setCurrentItem("grid")
        self.file_view_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _it in self.file_view_seg.items.values():
            _it.setFixedHeight(32)
        self.file_view_seg.setFixedHeight(32)
        fb_row1.addWidget(self.file_view_seg)

        self.btn_file_up = PushButton(FluentIcon.UP, "上级")
        self.btn_file_up.setFixedHeight(32)
        self.btn_file_up.clicked.connect(self._on_file_up)
        self.btn_file_refresh = PushButton(FluentIcon.SYNC, "刷新")
        self.btn_file_refresh.setFixedHeight(32)
        self.btn_file_refresh.clicked.connect(self.reload_active_tab)
        self.btn_file_mkdir = PushButton(FluentIcon.ADD, "新建目录")
        self.btn_file_mkdir.setFixedHeight(32)
        self.btn_file_mkdir.clicked.connect(self._on_file_mkdir)
        self.btn_file_upload = PrimaryPushButton(FluentIcon.FOLDER, "上传文件")
        self.btn_file_upload.setFixedHeight(32)
        self.btn_file_upload.clicked.connect(self._on_file_upload)
        self.btn_open_mtp = PushButton(FluentIcon.LINK, "资源管理器 (MTP)")
        self.btn_open_mtp.setFixedHeight(32)
        self.btn_open_mtp.clicked.connect(self._on_open_mtp_explorer)

        for _b in (
            self.btn_file_up,
            self.btn_file_refresh,
            self.btn_file_mkdir,
            self.btn_file_upload,
            self.btn_open_mtp,
        ):
            fb_row1.addWidget(_b)
        fb_outer.addLayout(fb_row1)

        # 第二行：5 个快捷目录书签
        self.bookmark_bar = QHBoxLayout()
        self.bookmark_bar.setContentsMargins(0, 0, 0, 0)
        self.bookmark_bar.setSpacing(SPACE_XS)
        self._bookmark_btns: dict[str, PushButton] = {}
        fb_outer.addLayout(self.bookmark_bar)
        self._rebuild_bookmark_bar()

        self.file_bar_host.setVisible(False)
        body_lay.addWidget(self.file_bar_host)

        # 内容视图栈：0=卡片网格滚动区，1=设备文件高密度列表视图 (TableWidget)
        self.view_stack = QStackedWidget()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 4, 4, 4)
        self.grid.setSpacing(SPACE_MD)
        self.scroll.setWidget(self.grid_host)
        self.view_stack.addWidget(self.scroll)  # index 0: grid

        self.file_table = TableWidget()
        self.file_table.setColumnCount(3)
        self.file_table.setHorizontalHeaderLabels(["名称", "大小", "操作"])
        self.file_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.file_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.file_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.setBorderVisible(False)
        self.file_table.setWordWrap(False)
        hdr = self.file_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.file_table.setColumnWidth(1, 108)
        self.file_table.setColumnWidth(2, 180)
        self.file_table.cellDoubleClicked.connect(self._on_file_table_double_clicked)
        self.view_stack.addWidget(self.file_table)  # index 1: list

        body_lay.addWidget(self.view_stack, 1)

        # 底部分页条（仅 operators 显示）
        self.pager_host = QWidget()
        pg_lay = QHBoxLayout(self.pager_host)
        pg_lay.setContentsMargins(0, 0, 0, 0)
        pg_lay.setSpacing(SPACE_SM)
        self.btn_prev = PushButton(FluentIcon.LEFT_ARROW, "上一页")
        self.btn_prev.clicked.connect(lambda: self._go_page(self._current_page - 1))
        self.lbl_page = QLabel("第 1 / 1 页")
        self.lbl_page.setProperty("class", "pill")
        self.btn_next = PushButton(FluentIcon.RIGHT_ARROW, "下一页")
        self.btn_next.clicked.connect(lambda: self._go_page(self._current_page + 1))
        pg_lay.addStretch()
        pg_lay.addWidget(self.btn_prev)
        pg_lay.addWidget(self.lbl_page)
        pg_lay.addWidget(self.btn_next)
        pg_lay.addStretch()
        body_lay.addWidget(self.pager_host)

        root.addWidget(body, 1)
        self._render_placeholder("连接 Go Sidecar 后将自动拉取云端资源与设备文件。")

    # ------------------------------------------------------------------
    # Sidecar Progress & Transfer Bar
    # ------------------------------------------------------------------
    def apply_sidecar_status(self, st: SidecarStatus) -> None:
        """同步 Sidecar 实时传输进度与 TF 卡挂载状态。"""
        self._sd_mounted = bool(st.sd_mounted)
        if self._active_tab == "files" and self._to_sd and not self._sd_mounted:
            self.lbl_sd_hint.setText("未检测到已挂载的 TF 卡 (0:/)")
            self.lbl_sd_hint.setVisible(True)
        else:
            self.lbl_sd_hint.setVisible(False)

        self._sidecar_busy = bool(st.running and st.busy)
        active = (self._sidecar_busy and self._op_transfer_inflight == 0) or self._local_transfer_busy
        self.transfer_card.setVisible(active)
        if not active:
            self.transfer_bar.setValue(0)
            self.lbl_transfer_pct.setText("0%")
            return
        pct = max(0, min(100, int(st.progress_pct))) if self._sidecar_busy else max(8, self.transfer_bar.value())
        stage = (st.progress_stage or "").strip() if self._sidecar_busy else ""
        if not stage:
            stage = self._local_transfer_label or "正在传输资源至通行证..."
        self.lbl_transfer_stage.setText(stage)
        self.transfer_bar.setValue(pct)
        self.lbl_transfer_pct.setText(f"{pct}%")

    def _begin_local_transfer(self, label: str, pct: int = 10) -> None:
        self._local_transfer_busy = True
        self._local_transfer_label = label
        self.lbl_transfer_stage.setText(label)
        self.transfer_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_transfer_pct.setText(f"{max(0, min(100, int(pct)))}%")
        self.transfer_card.setVisible(True)

    def _on_upload_progress(self, pct: int, stage: str) -> None:
        self._local_transfer_busy = True
        self._local_transfer_label = stage
        self.lbl_transfer_stage.setText(stage)
        self.transfer_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_transfer_pct.setText(f"{max(0, min(100, int(pct)))}%")
        self.transfer_card.setVisible(True)

    def _end_local_transfer(self) -> None:
        self._local_transfer_busy = False
        self._local_transfer_label = ""
        if not self._sidecar_busy:
            self.transfer_card.setVisible(False)
            self.transfer_bar.setValue(0)
            self.lbl_transfer_pct.setText("0%")

    # ------------------------------------------------------------------
    # Media, Tabs, View Mode & Bookmarks
    # ------------------------------------------------------------------
    def _set_target_media(self, to_sd: bool) -> None:
        self._to_sd = bool(to_sd)
        self._file_drive = "0:" if self._to_sd else "1:"
        self.target_seg.setCurrentItem("sd" if self._to_sd else "flash")
        if self._active_tab == "files":
            self._file_dir = f"{self._file_drive}/"
            self.lbl_file_path.setText(self._file_dir)
            self._rebuild_bookmark_bar()
            if self._to_sd and not self._sd_mounted:
                self.lbl_sd_hint.setText("未检测到已挂载的 TF 卡 (0:/)")
                self.lbl_sd_hint.setVisible(True)
                self.toast_requested.emit("当前未检测到已挂载的 TF 卡 (0:/)，尝试读取根目录...", "warning")
            else:
                self.lbl_sd_hint.setVisible(False)
            self.reload_active_tab()
        else:
            label = "TF 卡 (0:/)" if self._to_sd else "板载 Flash (1:/)"
            self.toast_requested.emit(f"推送目标已切换为：{label}", "info")

    def _switch_tab(self, tab_id: str) -> None:
        if not isinstance(tab_id, str) or tab_id not in ("operators", "apps", "themes", "files"):
            return
        self._active_tab = tab_id
        self._current_page = 1
        self.tab_seg.setCurrentItem(tab_id)
        self.faction_bar_host.setVisible(tab_id == "operators")
        self.pager_host.setVisible(tab_id == "operators")
        self.file_bar_host.setVisible(tab_id == "files")
        if tab_id == "files":
            self.lbl_file_path.setText(self._file_dir)
            self._rebuild_bookmark_bar()
            self.view_stack.setCurrentIndex(1 if self._file_view_mode == "list" else 0)
        else:
            self.view_stack.setCurrentIndex(0)
        self.reload_active_tab()

    def _set_file_view_mode(self, mode: str) -> None:
        if mode not in ("grid", "list"):
            return
        self._file_view_mode = mode
        self.file_view_seg.setCurrentItem(mode)
        if self._active_tab == "files":
            self._render_grid()

    def _active_bookmark_sub(self) -> str:
        clean = self._file_dir.rstrip("/")
        prefix = f"{self._file_drive}"
        if clean == prefix or clean == f"{prefix}/":
            return ""
        rest = clean[len(prefix) + 1 :] if clean.startswith(f"{prefix}/") else ""
        return rest.split("/", 1)[0].lower()

    def _rebuild_bookmark_bar(self) -> None:
        while self.bookmark_bar.count():
            it = self.bookmark_bar.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
                it.widget().deleteLater()
        self._bookmark_btns.clear()
        cur_sub = self._active_bookmark_sub()
        for sub, label in FILE_BOOKMARKS:
            is_active = cur_sub == sub
            btn = PrimaryPushButton(label) if is_active else PushButton(label)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda _c=False, s=sub: self._jump_file_bookmark(s))
            self._bookmark_btns[sub] = btn
            self.bookmark_bar.addWidget(btn)
        self.bookmark_bar.addStretch()

    def _jump_file_bookmark(self, sub: str) -> None:
        target = f"{self._file_drive}/{sub}" if sub else f"{self._file_drive}/"
        self._file_dir = target
        self.lbl_file_path.setText(self._file_dir)
        self._rebuild_bookmark_bar()
        self.reload_active_tab()

    def _on_search_changed(self) -> None:
        if self._active_tab == "operators":
            self._current_page = 1
            self._search_timer.start()
        else:
            self._render_grid()

    def _on_search_debounced(self) -> None:
        if self._active_tab == "operators":
            self.reload_active_tab()

    def _go_page(self, page: int) -> None:
        target = max(1, min(self._total_pages, page))
        if target != self._current_page:
            self._current_page = target
            self.reload_active_tab()

    def _on_force_refresh_store(self) -> None:
        if not self._sidecar.is_running:
            self.toast_requested.emit("Sidecar 未运行，无法刷新云端索引", "warning")
            return
        self._begin_local_transfer("正在同步刷新云端商店索引...")

        def _worker():
            try:
                self._sidecar.refresh_cloud_store()
                self._action_done.emit("云端商店索引已同步刷新", "success", True)
            except Exception as exc:
                self._action_done.emit(f"刷新云端失败: {exc}", "error", False)

        threading.Thread(target=_worker, name="StoreRefresh", daemon=True).start()

    # ------------------------------------------------------------------
    # Data Loading & Rendering
    # ------------------------------------------------------------------
    def reload_active_tab(self) -> None:
        if not self._sidecar.is_running:
            self._items = []
            self._render_placeholder("Go Sidecar 引擎尚未启动，暂无法拉取资源列表。")
            return
        tab = str(self._active_tab)
        kw = self.txt_search.text().strip()
        faction = self._selected_faction
        page = self._current_page
        file_dir = self._file_dir
        self._render_placeholder("正在异步拉取资源列表...")

        def _worker():
            try:
                if tab == "operators":
                    res = self._sidecar.query_operators_page(query=kw, faction=faction, page=page, page_size=24)
                    self._page_loaded.emit(tab, res, "")
                elif tab == "apps":
                    items = self._sidecar.list_cloud_apps()
                    self._page_loaded.emit(tab, {"items": items, "total": len(items)}, "")
                elif tab == "themes":
                    items = self._sidecar.list_cloud_themes(refresh_if_needed=True)
                    self._page_loaded.emit(tab, {"items": items, "total": len(items)}, "")
                else:
                    res = self._sidecar.list_device_files_ex(file_dir)
                    self._page_loaded.emit(tab, res, "")
            except Exception as exc:
                self._page_loaded.emit(tab, {}, str(exc))

        threading.Thread(target=_worker, name=f"StoreLoad-{tab}", daemon=True).start()

    def _on_page_loaded(self, tab: str, payload: dict, err: str) -> None:
        if tab != self._active_tab:
            return
        if err:
            self._items = []
            self._render_placeholder(f"加载失败: {err}")
            return
        if tab == "files":
            if payload.get("drive"):
                self._file_drive = str(payload["drive"])
                self._to_sd = self._file_drive == "0:"
                self.target_seg.setCurrentItem("sd" if self._to_sd else "flash")
            if payload.get("path"):
                self._file_dir = str(payload["path"])
                self.lbl_file_path.setText(self._file_dir)
            if "sd_mounted" in payload:
                self._sd_mounted = bool(payload.get("sd_mounted"))
                self.lbl_sd_hint.setVisible(self._to_sd and not self._sd_mounted)
                if self._to_sd and not self._sd_mounted:
                    self.lbl_sd_hint.setText("未检测到已挂载的 TF 卡 (0:/)")
            self._rebuild_bookmark_bar()
            self._items = list(payload.get("entries") or payload.get("files") or [])
            self._total_items = len(self._items)
        else:
            self._items = list(payload.get("items") or payload.get("operators") or payload.get("themes") or [])
            self._total_items = int(payload.get("total") or len(self._items))
            self._total_pages = max(1, int(payload.get("total_pages") or 1))
            if tab == "operators":
                factions = list(payload.get("factions") or [])
                if factions and factions != self._factions:
                    self._factions = factions
                    self._rebuild_faction_chips()
                self.lbl_page.setText(f"第 {self._current_page} / {self._total_pages} 页 · 共 {self._total_items} 名")
                self.btn_prev.setEnabled(self._current_page > 1)
                self.btn_next.setEnabled(self._current_page < self._total_pages)
        self._render_grid()

    def _rebuild_faction_chips(self) -> None:
        while self.faction_bar.count():
            it = self.faction_bar.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
                it.widget().deleteLater()
        options = [("", "全部阵营")] + [(f, f) for f in self._factions[:8]]
        for fid, label in options:
            selected = fid == self._selected_faction
            chip = PrimaryPushButton(label) if selected else PushButton(label)
            chip.setFixedHeight(CTRL_H_SM)
            chip.clicked.connect(lambda _c=False, v=fid: self._select_faction(v))
            self.faction_bar.addWidget(chip)
        self.faction_bar.addStretch()

    def _select_faction(self, faction: str) -> None:
        self._selected_faction = faction
        self._current_page = 1
        self._rebuild_faction_chips()
        self.reload_active_tab()

    def _clear_grid(self) -> None:
        self._thumb_labels.clear()
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _render_placeholder(self, text: str) -> None:
        self._clear_grid()
        self.file_table.setRowCount(0)
        self._filtered_file_entries = []
        self.view_stack.setCurrentIndex(0)
        lbl = CaptionLabel(text)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setMinimumHeight(180)
        self.grid.addWidget(lbl, 0, 0, 1, 3)
        self.lbl_count.setText("0 项")

    def _render_grid(self) -> None:
        self._clear_grid()
        kw = self.txt_search.text().strip().lower()
        filtered = []
        for it in self._items:
            if self._active_tab == "operators":
                filtered.append(it)
                continue
            name = str(it.get("display_name") or it.get("name") or it.get("title") or it.get("slug") or it.get("id") or "")
            raw_name = str(it.get("name") or "")
            code = str(it.get("subtitle") or it.get("code_name") or it.get("faction") or it.get("desc") or "")
            if not kw or kw in name.lower() or kw in raw_name.lower() or kw in code.lower():
                filtered.append(it)

        self.lbl_count.setText(f"{self._total_items if self._active_tab == 'operators' else len(filtered)} 项")
        if not filtered:
            self._render_placeholder("当前目录为空或无匹配项。" if self._active_tab == "files" else "当前筛选条件下暂无匹配项。")
            return

        if self._active_tab == "files" and self._file_view_mode == "list":
            self._render_file_list(filtered)
            return

        self.view_stack.setCurrentIndex(0)
        cols = 3
        limit = len(filtered) if self._active_tab == "files" else 48
        for idx, it in enumerate(filtered[:limit]):
            card = self._build_file_card(it) if self._active_tab == "files" else self._build_item_card(it)
            self.grid.addWidget(card, idx // cols, idx % cols)
        self.grid.setRowStretch((min(len(filtered), limit) + cols - 1) // cols, 1)

    # ------------------------------------------------------------------
    # Files Grid Card & Compact Table View (1:1 aligned with FilesView.vue)
    # ------------------------------------------------------------------
    def _build_file_card(self, entry: dict) -> CardWidget:
        card = CardWidget()
        outer = QVBoxLayout(card)
        outer.setContentsMargins(SPACE_MD, SPACE_MD, SPACE_MD, SPACE_MD)
        outer.setSpacing(SPACE_SM)

        is_dir = bool(entry.get("is_dir") or entry.get("dir"))
        protected = bool(entry.get("protected"))
        thumb_url = str(entry.get("thumb_url") or "").strip()
        disp_name = str(entry.get("display_name") or entry.get("name") or "未命名")
        sub_text = entry_subtitle_text(entry)

        top = QHBoxLayout()
        top.setSpacing(SPACE_MD)

        thumb = QLabel(entry_kind_tag(entry))
        thumb.setFixedSize(48, 48)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setProperty("class", "ark-preview-box")
        if thumb_url:
            self._bind_thumb(thumb, f"file:{thumb_url}", entry)
        top.addWidget(thumb)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        lbl_title = StrongBodyLabel(disp_name)
        lbl_title.setWordWrap(True)
        lbl_sub = CaptionLabel(sub_text)
        lbl_sub.setWordWrap(True)
        text_col.addWidget(lbl_title)
        text_col.addWidget(lbl_sub)
        top.addLayout(text_col, 1)
        outer.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACE_XS)
        size_badge_txt = "受保护" if protected else ("DIR" if is_dir else fmt_file_size(entry.get("size") or entry.get("size_bytes") or 0))
        badge = QLabel(size_badge_txt)
        badge.setProperty("class", "pill-warn" if protected else "pill")
        bottom.addWidget(badge)
        bottom.addStretch()

        if is_dir:
            btn_open = PrimaryPushButton("打开")
            btn_open.setFixedHeight(CTRL_H_SM)
            btn_open.clicked.connect(lambda _c=False, d=dict(entry): self._enter_dir(d))
            bottom.addWidget(btn_open)
        else:
            btn_dl = PushButton(FluentIcon.DOWNLOAD, "下载")
            btn_dl.setFixedHeight(CTRL_H_SM)
            btn_dl.clicked.connect(lambda _c=False, d=dict(entry): self._on_download_file(d))
            bottom.addWidget(btn_dl)

        btn_del = PushButton(FluentIcon.DELETE, "删除")
        btn_del.setFixedHeight(CTRL_H_SM)
        if protected:
            btn_del.setEnabled(False)
            btn_del.setToolTip("系统受保护文件/目录，禁止删除")
        else:
            btn_del.clicked.connect(lambda _c=False, d=dict(entry): self._on_delete_file(d))
        bottom.addWidget(btn_del)
        outer.addLayout(bottom)
        return card

    def _render_file_list(self, entries: list[dict]) -> None:
        self.view_stack.setCurrentIndex(1)
        self._filtered_file_entries = list(entries)
        self.file_table.setRowCount(len(entries))

        for row_idx, entry in enumerate(entries):
            is_dir = bool(entry.get("is_dir") or entry.get("dir"))
            protected = bool(entry.get("protected"))
            thumb_url = str(entry.get("thumb_url") or "").strip()
            disp_name = str(entry.get("display_name") or entry.get("name") or "未命名")
            raw_name = str(entry.get("name") or "")
            sub_parts = [p for p in (str(entry.get("subtitle") or "").strip(), raw_name if disp_name != raw_name else "") if p]
            sub_line = " · ".join(sub_parts)

            # Col 0: 32x32 thumb/tag + title + subtitle
            name_cell = QWidget()
            nc_lay = QHBoxLayout(name_cell)
            nc_lay.setContentsMargins(SPACE_SM, SPACE_XS, SPACE_SM, SPACE_XS)
            nc_lay.setSpacing(SPACE_SM)

            thumb = QLabel(entry_kind_tag(entry))
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if thumb_url:
                thumb.setFixedSize(32, 32)
                thumb.setProperty("class", "ark-preview-box")
                self._bind_thumb(thumb, f"file:{thumb_url}", entry)
            else:
                thumb.setFixedSize(40, 28)
                thumb.setProperty("class", "pill")
                thumb.setStyleSheet("padding: 0px; font-size: 10px;")
            nc_lay.addWidget(thumb)

            txt_box = QVBoxLayout()
            txt_box.setContentsMargins(0, 0, 0, 0)
            txt_box.setSpacing(1)
            txt_box.addWidget(BodyLabel(disp_name))
            if sub_line:
                txt_box.addWidget(CaptionLabel(sub_line))
            nc_lay.addLayout(txt_box, 1)
            self.file_table.setCellWidget(row_idx, 0, name_cell)

            # Col 1: Size or DIR
            size_text = "DIR" if is_dir else fmt_file_size(entry.get("size") or entry.get("size_bytes") or 0)
            size_item = QTableWidgetItem(size_text)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            self.file_table.setItem(row_idx, 1, size_item)

            # Col 2: Actions (打开/下载 + 删除)
            act_cell = QWidget()
            ac_lay = QHBoxLayout(act_cell)
            ac_lay.setContentsMargins(SPACE_XS, SPACE_XS, SPACE_XS, SPACE_XS)
            ac_lay.setSpacing(SPACE_XS)
            if is_dir:
                b_open = PushButton("打开")
                b_open.setFixedHeight(CTRL_H_SM)
                b_open.clicked.connect(lambda _c=False, d=dict(entry): self._enter_dir(d))
                ac_lay.addWidget(b_open)
            else:
                b_dl = PushButton("下载")
                b_dl.setFixedHeight(CTRL_H_SM)
                b_dl.clicked.connect(lambda _c=False, d=dict(entry): self._on_download_file(d))
                ac_lay.addWidget(b_dl)

            b_del = PushButton("删除")
            b_del.setFixedHeight(CTRL_H_SM)
            if protected:
                b_del.setEnabled(False)
                b_del.setToolTip("系统受保护项，禁止删除")
            else:
                b_del.clicked.connect(lambda _c=False, d=dict(entry): self._on_delete_file(d))
            ac_lay.addWidget(b_del)
            ac_lay.addStretch()
            self.file_table.setCellWidget(row_idx, 2, act_cell)
            self.file_table.setRowHeight(row_idx, 52)

    def _on_file_table_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._filtered_file_entries):
            entry = self._filtered_file_entries[row]
            if bool(entry.get("is_dir") or entry.get("dir")):
                self._enter_dir(entry)

    # ------------------------------------------------------------------
    # Store Item Card (Operators / Apps / Themes)
    # ------------------------------------------------------------------
    def _build_item_card(self, it: dict) -> CardWidget:
        card = CardWidget()
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACE_MD, SPACE_MD, SPACE_MD, SPACE_MD)
        row.setSpacing(SPACE_MD)

        if self._active_tab in ("operators", "apps"):
            thumb = QLabel("—")
            thumb.setFixedSize(56, 72 if self._active_tab == "operators" else 56)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            thumb.setProperty("class", "ark-preview-box")
            key = f"op:{it.get('id')}" if self._active_tab == "operators" else f"app:{it.get('slug')}"
            self._bind_thumb(thumb, key, it)
            row.addWidget(thumb)

        info = QVBoxLayout()
        info.setSpacing(SPACE_XS)

        name = str(it.get("name") or it.get("title") or it.get("slug") or "未命名")
        top = QHBoxLayout()
        lbl_name = StrongBodyLabel(name)
        top.addWidget(lbl_name, 1)

        installed = bool(it.get("installed_flash") or it.get("installed_sd") or it.get("installed"))
        if installed and self._active_tab != "operators":
            badge = QLabel("已装")
            badge.setProperty("class", "pill-ok")
            top.addWidget(badge)
        info.addLayout(top)

        sub_parts = []
        for k in ("code_name", "faction", "version", "desc", "description"):
            val = str(it.get(k) or "").strip()
            if val and val not in sub_parts:
                sub_parts.append(val)
            if len(sub_parts) >= 2:
                break
        size_b = int(it.get("size") or it.get("size_bytes") or 0)
        if size_b > 0:
            sub_parts.append(fmt_file_size(size_b))

        lbl_sub = CaptionLabel(" · ".join(sub_parts) or "ArkEPass Resource")
        lbl_sub.setWordWrap(True)
        info.addWidget(lbl_sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACE_XS)
        if self._active_tab == "themes":
            b_apply = PrimaryPushButton("安装并应用")
            b_apply.setFixedHeight(CTRL_H_SM)
            b_apply.clicked.connect(lambda _c=False, d=dict(it): self._on_apply_theme(d))
            btn_row.addWidget(b_apply)
        elif self._active_tab == "apps":
            b_inst = PrimaryPushButton("更新/安装")
            b_inst.setFixedHeight(CTRL_H_SM)
            b_inst.clicked.connect(lambda _c=False, d=dict(it): self._on_install_app(d))
            btn_row.addWidget(b_inst)
            if installed:
                b_un = PushButton("卸载")
                b_un.setFixedHeight(CTRL_H_SM)
                b_un.clicked.connect(lambda _c=False, d=dict(it): self._on_uninstall_app(d))
                btn_row.addWidget(b_un)
        else:
            b_push = PrimaryPushButton("一键推送")
            b_push.setFixedHeight(CTRL_H_SM)
            b_push.clicked.connect(lambda _c=False, d=dict(it): self._on_push_operator(d))
            b_edit = PushButton("导入工坊")
            b_edit.setFixedHeight(CTRL_H_SM)
            op_id = str(it.get("id") or "")
            b_edit.clicked.connect(lambda _c=False, oid=op_id: self.open_in_studio_requested.emit(oid))
            btn_row.addWidget(b_push)
            btn_row.addWidget(b_edit)

        btn_row.addStretch()
        info.addLayout(btn_row)
        row.addLayout(info, 1)
        return card

    # ------------------------------------------------------------------
    # Bounded-Concurrency Thumbnail Loader (4 Workers + 160-item LRU)
    # ------------------------------------------------------------------
    def _bind_thumb(self, lbl: QLabel, key: str, item: dict) -> None:
        if key in self._thumb_cache:
            self._thumb_cache.move_to_end(key)
            self._set_label_pixmap(lbl, self._thumb_cache[key])
            return
        self._thumb_labels.setdefault(key, []).append(lbl)
        if key in self._thumb_inflight or not self._sidecar.is_running:
            return
        self._thumb_inflight.add(key)

        def _fetch():
            raw = b""
            try:
                if key.startswith("file:"):
                    raw = self._sidecar.fetch_file_thumb(key[len("file:") :])
                elif key.startswith("op:") and item.get("id"):
                    raw = self._sidecar.fetch_operator_preview(str(item["id"]))
                elif key.startswith("app:") and item.get("slug"):
                    raw = self._sidecar.fetch_app_icon(str(item["slug"]))
            except Exception:
                raw = b""
            finally:
                self._thumb_inflight.discard(key)
            if raw:
                self._thumb_loaded.emit(key, raw)

        try:
            self._thumb_pool.submit(_fetch)
        except RuntimeError:
            self._thumb_inflight.discard(key)

    def _on_thumb_loaded(self, key: str, raw: bytes) -> None:
        pm = QPixmap()
        if not pm.loadFromData(raw):
            return
        self._thumb_cache[key] = pm
        while len(self._thumb_cache) > 160:
            self._thumb_cache.popitem(last=False)
        for lbl in self._thumb_labels.get(key, ()):
            try:
                self._set_label_pixmap(lbl, pm)
            except RuntimeError:
                pass

    @staticmethod
    def _set_label_pixmap(lbl: QLabel, pm: QPixmap) -> None:
        scaled = pm.scaled(
            max(16, lbl.width() - 4),
            max(16, lbl.height() - 4),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        lbl.setPixmap(scaled)

    def clear_thumb_cache(self) -> int:
        """清空商店与设备文件内存缩略图 LRU 缓存，返回释放的条目数。"""
        count = len(self._thumb_cache)
        self._thumb_cache.clear()
        self._thumb_inflight.clear()
        return count

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _on_action_done(self, msg: str, level: str, reload_after: bool) -> None:
        self._end_local_transfer()
        self.toast_requested.emit(msg, level)
        if reload_after:
            self.reload_active_tab()

    def _on_op_transfer_progress(self, dlg: object, stage_idx: int, pct: int, detail: str) -> None:
        if isinstance(dlg, OperatorTransferDialog):
            try:
                dlg.set_progress(stage_idx, pct, detail)
            except RuntimeError:
                pass

    def _on_op_transfer_codec(self, dlg: object, badge_text: str, status: str) -> None:
        if isinstance(dlg, OperatorTransferDialog):
            try:
                dlg.set_codec_badge(badge_text, status)
            except RuntimeError:
                pass

    def _on_op_transfer_done(self, dlg: object, ok: bool, message: str) -> None:
        self._op_transfer_inflight = max(0, self._op_transfer_inflight - 1)
        if isinstance(dlg, OperatorTransferDialog):
            try:
                if ok:
                    dlg.mark_finished(message)
                else:
                    dlg.mark_failed(message)
            except RuntimeError:
                pass
        self.toast_requested.emit(message, "success" if ok else "error")

    def _on_push_operator(self, item: dict) -> None:
        op_id = str(item.get("id") or "")
        to_sd = self._to_sd
        cover = self._thumb_cache.get(f"op:{op_id}")
        parent_win = self.window() or self
        dlg = OperatorTransferDialog(item=item, to_sd=to_sd, cover_pixmap=cover, parent=parent_win)
        self._active_transfer_dialogs.append(dlg)
        dlg.finished.connect(
            lambda _res, d=dlg: (
                self._active_transfer_dialogs.remove(d)
                if d in self._active_transfer_dialogs
                else None
            )
        )
        dlg.retry_requested.connect(
            lambda d=dlg, it=dict(item), sd=to_sd: self._start_operator_transfer_pipeline(d, it, sd)
        )
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        self._start_operator_transfer_pipeline(dlg, dict(item), to_sd)

    def _start_operator_transfer_pipeline(
        self, dlg: OperatorTransferDialog, item: dict, to_sd: bool
    ) -> None:
        name = str(item.get("name") or item.get("id") or "干员")
        op_id = str(item.get("id") or "")
        dst_label = "TF 卡 (0:/assets)" if to_sd else "板载 Flash (1:/assets)"
        self._op_transfer_inflight += 1

        def _worker():
            try:
                # 阶段 1：云端下载缓存（0% -> 35%）
                zip_path = resolve_operator_cache_zip(op_id)
                if zip_path.is_file() and zip_path.stat().st_size > 0:
                    self._op_transfer_progress.emit(dlg, 1, 35, "已命中本地干员缓存包，跳过下载")
                else:
                    self._op_transfer_progress.emit(dlg, 1, 3, f"正在请求云端下载干员「{name}」...")
                    self._sidecar.download_cloud_operator(op_id)
                    deadline = time.monotonic() + 180.0
                    saw_downloading = False
                    while time.monotonic() < deadline:
                        time.sleep(0.25)
                        st = self._sidecar.fetch_status()
                        if st.store_downloading:
                            saw_downloading = True
                            dl_pct = max(0, min(100, int(st.store_download_pct)))
                            mapped_pct = 3 + int((dl_pct / 100.0) * 32)
                            spd = f" ({st.store_download_speed_kb} KB/s)" if st.store_download_speed_kb > 0 else ""
                            stage_txt = st.store_download_stage or f"正在下载... {dl_pct}%{spd}"
                            if spd and spd.strip() not in stage_txt:
                                stage_txt = f"{stage_txt}{spd}"
                            self._op_transfer_progress.emit(dlg, 1, mapped_pct, stage_txt)
                            continue
                        if zip_path.is_file() and zip_path.stat().st_size > 0:
                            break
                        stage_low = (st.store_download_stage or "").lower()
                        if saw_downloading and ("失败" in stage_low or "错误" in stage_low or "error" in stage_low):
                            raise RuntimeError(st.store_download_stage or "云端干员下载失败")
                    if not (zip_path.is_file() and zip_path.stat().st_size > 0):
                        raise RuntimeError("云端干员素材下载超时或缓存文件未生成，请检查网络或镜像源")
                    self._op_transfer_progress.emit(dlg, 1, 35, "云端素材包下载并校验完成")

                # 阶段 2：编码体检与 HEVC 自动转码适配（35% -> 65%）
                self._op_transfer_progress.emit(dlg, 2, 38, "正在体检 MP4 编码兼容性（F1C200s H.264 8-bit）...")
                app_dir = getattr(self._sidecar, "_app_dir", None)

                def _on_compat_prog(sub_pct: int, msg: str) -> None:
                    mapped = 35 + int((max(0, min(100, sub_pct)) / 100.0) * 30)
                    if "转码" in msg:
                        self._op_transfer_codec.emit(dlg, "HEVC → 自动转码 H.264", "warn")
                    self._op_transfer_progress.emit(dlg, 2, mapped, msg)

                try:
                    was_transcoded, report, compat_msg = ensure_f1c_compatible_operator_zip(
                        zip_path, app_dir=app_dir, on_progress=_on_compat_prog
                    )
                except Exception:
                    self._op_transfer_codec.emit(dlg, "编码不兼容", "danger")
                    raise

                if was_transcoded:
                    self._op_transfer_codec.emit(dlg, "HEVC → 自动转码 H.264", "ok")
                else:
                    self._op_transfer_codec.emit(dlg, "H.264 原生兼容", "ok")
                self._op_transfer_progress.emit(dlg, 2, 65, compat_msg)

                # 阶段 3：通过 EPM 写入设备（65% -> 100%）
                self._op_transfer_progress.emit(dlg, 3, 67, f"正在通过 EPM 写入{dst_label}...")
                self._sidecar.install_cloud_operator(op_id, to_sd=to_sd)
                epm_deadline = time.monotonic() + 180.0
                saw_busy = False
                idle_ticks_after_start = 0
                last_stage = ""
                while time.monotonic() < epm_deadline:
                    time.sleep(0.25)
                    st = self._sidecar.fetch_status()
                    stage = (st.progress_stage or "").strip()
                    if stage:
                        last_stage = stage
                    if "失败" in stage or "错误" in stage:
                        raise RuntimeError(stage)
                    if st.busy:
                        saw_busy = True
                        idle_ticks_after_start = 0
                        epm_pct = max(0, min(100, int(st.progress_pct)))
                        mapped = 65 + int((epm_pct / 100.0) * 34)
                        self._op_transfer_progress.emit(
                            dlg, 3, mapped, stage or f"正在通过 EPM 写入{dst_label}... {epm_pct}%"
                        )
                        if epm_pct >= 100:
                            break
                    else:
                        if st.progress_pct >= 100:
                            break
                        if saw_busy:
                            break
                        idle_ticks_after_start += 1
                        if idle_ticks_after_start >= 8 and ("完成" in last_stage or "已推送" in last_stage or "就绪" in last_stage):
                            break
                        if idle_ticks_after_start >= 20:
                            # Sidecar 极速完成未捕获到 busy 峰值且无错误，直接视为完成
                            break

                suffix = "（已自动转码 H.264 适配 F1C200s）" if was_transcoded else ""
                self._op_transfer_done.emit(dlg, True, f"已推送干员「{name}」至 {dst_label}{suffix}")
            except Exception as exc:
                self._op_transfer_done.emit(dlg, False, f"推送「{name}」失败: {exc}")

        threading.Thread(target=_worker, name=f"PushOpPipeline-{op_id}", daemon=True).start()

    def _on_install_app(self, item: dict) -> None:
        slug = str(item.get("slug") or "")
        name = str(item.get("name") or slug)
        to_sd = self._to_sd
        self._begin_local_transfer(f"正在安装应用「{name}」...")
        self.toast_requested.emit(f"正在安装应用「{name}」...", "info")

        def _do():
            try:
                self._sidecar.install_cloud_app(slug, to_sd=to_sd)
                self._action_done.emit(f"应用「{name}」安装完成", "success", True)
            except Exception as exc:
                self._action_done.emit(f"安装「{name}」失败: {exc}", "error", False)

        threading.Thread(target=_do, name="InstallApp", daemon=True).start()

    def _on_uninstall_app(self, item: dict) -> None:
        slug = str(item.get("slug") or "")
        name = str(item.get("name") or slug)
        to_sd = self._to_sd
        self._begin_local_transfer(f"正在卸载应用「{name}」...")

        def _do():
            try:
                self._sidecar.uninstall_cloud_app(slug, to_sd=to_sd)
                self._action_done.emit(f"应用「{name}」已卸载", "success", True)
            except Exception as exc:
                self._action_done.emit(f"卸载失败: {exc}", "error", False)

        threading.Thread(target=_do, name="UninstallApp", daemon=True).start()

    def _on_apply_theme(self, item: dict) -> None:
        tid = str(item.get("id") or "")
        name = str(item.get("name") or tid)
        to_sd = self._to_sd
        self._begin_local_transfer(f"正在安装并应用主题「{name}」...")
        self.toast_requested.emit(f"正在安装并应用主题「{name}」...", "info")

        def _do():
            try:
                self._sidecar.install_and_apply_theme(tid, to_sd=to_sd)
                self._action_done.emit(f"主题「{name}」已下发并生效", "success", False)
            except Exception as exc:
                self._action_done.emit(f"应用主题失败: {exc}", "error", False)

        threading.Thread(target=_do, name="ApplyTheme", daemon=True).start()

    def _enter_dir(self, item: dict) -> None:
        explicit_path = str(item.get("path") or "").strip()
        if explicit_path:
            self._file_dir = explicit_path
        else:
            name = str(item.get("name") or "")
            if not name:
                return
            base = self._file_dir.rstrip("/")
            self._file_dir = f"{base}/{name}"
        self.lbl_file_path.setText(self._file_dir)
        self._rebuild_bookmark_bar()
        self.reload_active_tab()

    def _on_file_up(self) -> None:
        clean = self._file_dir.rstrip("/")
        prefix = f"{self._file_drive}/"
        if len(clean) <= len(self._file_drive):
            return
        idx = clean.rfind("/")
        parent = prefix if idx <= 2 else clean[:idx]
        self._file_dir = parent
        self.lbl_file_path.setText(self._file_dir)
        self._rebuild_bookmark_bar()
        self.reload_active_tab()

    def _on_file_mkdir(self) -> None:
        name, ok = QInputDialog.getText(self, "新建目录", "输入新文件夹名称：")
        if not ok or not name.strip():
            return
        dir_path = self._file_dir
        folder_name = name.strip()

        def _do():
            try:
                self._sidecar.mkdir_device(dir_path, folder_name)
                self._action_done.emit(f"已新建目录: {folder_name}", "success", True)
            except Exception as exc:
                self._action_done.emit(f"新建目录失败: {exc}", "error", False)

        threading.Thread(target=_do, name="FileMkdir", daemon=True).start()

    def _on_file_upload(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "选择要上传到设备的文件（支持多选）")
        if not paths:
            return
        remote_dir = self._file_dir
        total = len(paths)
        self._begin_local_transfer(f"正在上传第 1/{total} 个文件: {Path(paths[0]).name}", pct=5)

        def _do():
            ok_cnt = 0
            last_err = ""
            for idx, fp in enumerate(paths, start=1):
                fname = Path(fp).name
                pct = max(5, min(98, int(((idx - 1) / total) * 100) + 5))
                self._upload_progress.emit(pct, f"正在上传第 {idx}/{total} 个文件: {fname}")
                try:
                    self._sidecar.upload_device_file(fp, remote_dir=remote_dir)
                    ok_cnt += 1
                except Exception as exc:
                    last_err = f"{fname}: {exc}"
            if ok_cnt == total:
                self._action_done.emit(f"已完成上传 {ok_cnt} 个文件至 {remote_dir}", "success", True)
            elif ok_cnt > 0:
                self._action_done.emit(f"已上传 {ok_cnt}/{total} 个文件，部分失败: {last_err}", "warning", True)
            else:
                self._action_done.emit(f"上传失败: {last_err}", "error", False)

        threading.Thread(target=_do, name="FileMultiUpload", daemon=True).start()

    def _on_download_file(self, item: dict) -> None:
        name = str(item.get("name") or "download.bin")
        remote_path = str(item.get("path") or f"{self._file_dir.rstrip('/')}/{name}")
        save_path, _ = QFileDialog.getSaveFileName(self, "保存设备文件", name)
        if not save_path:
            return
        self._begin_local_transfer(f"正在从设备下载: {name}...")

        def _do():
            try:
                written = self._sidecar.download_device_file(remote_path, save_path)
                self._action_done.emit(f"已下载 {name}（{fmt_file_size(written)}）", "success", False)
            except Exception as exc:
                self._action_done.emit(f"下载 {name} 失败: {exc}", "error", False)

        threading.Thread(target=_do, name="FileDownload", daemon=True).start()

    def _on_delete_file(self, item: dict) -> None:
        if bool(item.get("protected")):
            self.toast_requested.emit("系统受保护文件/目录，禁止删除", "warning")
            return
        name = str(item.get("name") or "")
        disp = str(item.get("display_name") or "")
        label = f"{disp} ({name})" if disp and disp != name else name
        path = str(item.get("path") or f"{self._file_dir.rstrip('/')}/{name}")
        ans = QMessageBox.question(self, "确认删除", f"确定从设备删除「{label}」吗？")
        if ans != QMessageBox.StandardButton.Yes:
            return

        def _do():
            try:
                self._sidecar.delete_device_file(path)
                self._action_done.emit(f"已删除: {label}", "success", True)
            except Exception as exc:
                self._action_done.emit(f"删除失败: {exc}", "error", False)

        threading.Thread(target=_do, name="FileDelete", daemon=True).start()

    def _on_open_mtp_explorer(self) -> None:
        def _do():
            try:
                self._sidecar.open_mtp_explorer()
                self._action_done.emit("已在资源管理器中打开通行证 (MTP)", "success", False)
            except Exception as exc:
                self._action_done.emit(f"打开资源管理器失败: {exc}", "error", False)

        threading.Thread(target=_do, name="OpenMTP", daemon=True).start()
