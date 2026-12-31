"""
01 设备中心 — 原生 Microsoft Fluent 2 设备数据与硬件控制台

布局（无实时拉帧卡顿，释放全部 USB 带宽）：
- 左栏（固定 360px，CardWidget 设备数据面板）：
  多设备切换下拉框 + 刷新探测按钮、结构化硬件信息（序列号/运行槽位/固件版本/
  板载 Flash 进度条/TF 卡状态/Sidecar 状态）、底部同步时间/安全重启/进入 FEL 快捷操作；
- 右栏（弹性展宽）：
  上方虚拟四键遥控与背光亮度滑块，下方原生 SegmentedWidget 3 合 1 扩展卡
  （实时诊断日志 / 板载 Wi-Fi 配置 / 拓竹副屏绑定）。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    EditableComboBox,
    FluentIcon,
    LineEdit,
    PasswordLineEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SegmentedWidget,
    SimpleCardWidget,
    Slider,
    StrongBodyLabel,
    TitleLabel,
    ToolButton,
)

from core.sidecar_client import SidecarClient, SidecarStatus
from gui.styles import (
    CTRL_H_XL,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XS,
    SPACE_XXL,
)

logger = logging.getLogger(__name__)


class DeviceHubPage(QWidget):
    """01 设备中心：多设备切换、结构化硬件遥测、虚拟按键、Wi-Fi 与拓竹副屏配置。"""

    theme_toggle_requested = pyqtSignal()
    status_updated = pyqtSignal(object)
    toast_requested = pyqtSignal(str, str)

    _async_status_ready = pyqtSignal(object)
    _async_action_done = pyqtSignal(str, str)
    _async_refresh_finished = pyqtSignal(str, str)  # (toast_msg, level)

    def __init__(self, sidecar: SidecarClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._sidecar = sidecar
        self._status_inflight = False
        self._refresh_inflight = False
        self._syncing_devices = False
        self._device_signature: tuple[tuple[str, str, bool], ...] = ()
        self._last_sidecar_logs_sig: tuple[str, ...] = ()
        self._last_logs_text: str = ""

        self._setup_ui()

        self._async_status_ready.connect(self._apply_status)
        self._async_action_done.connect(self._on_action_done)
        self._async_refresh_finished.connect(self._on_refresh_finished)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2500)
        self._poll_timer.timeout.connect(self.refresh_status)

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
        title_col.addWidget(TitleLabel("设备中心"))
        title_col.addWidget(CaptionLabel("多设备 EPM 切换 · 硬件状态遥测 · 虚拟遥控 · Wi-Fi 与拓竹副屏"))
        h_lay.addLayout(title_col)
        h_lay.addStretch()

        self.lbl_conn_badge = QLabel("● 等待连接")
        self.lbl_conn_badge.setProperty("class", "pill")
        h_lay.addWidget(self.lbl_conn_badge)
        root.addWidget(header)

        # 主内容区：左设备数据卡 (360px) + 右控制与扩展区 (stretch=1)
        body = QWidget()
        split = QHBoxLayout(body)
        split.setContentsMargins(SPACE_XXL, SPACE_LG, SPACE_XXL, SPACE_LG)
        split.setSpacing(SPACE_LG)

        # === 左栏：设备数据与多设备切换卡 (360px) ===
        dev_card = CardWidget()
        dev_card.setFixedWidth(360)
        dl = QVBoxLayout(dev_card)
        dl.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        dl.setSpacing(SPACE_MD)

        dl.addWidget(StrongBodyLabel("当前连接设备"))

        # 顶部多设备切换行
        dev_row = QHBoxLayout()
        dev_row.setSpacing(SPACE_SM)
        self.cmb_devices = ComboBox()
        self.cmb_devices.addItem("等待连接 EPM 通行证...", userData="")
        self.cmb_devices.currentIndexChanged.connect(self._on_device_selected)
        self.btn_refresh = ToolButton(FluentIcon.SYNC)
        self.btn_refresh.setFixedSize(32, 32)
        self.btn_refresh.setToolTip("重新探测本机 USB EPM 设备")
        self.btn_refresh.clicked.connect(self._on_manual_refresh)
        dev_row.addWidget(self.cmb_devices, 1)
        dev_row.addWidget(self.btn_refresh)
        dl.addLayout(dev_row)

        # 结构化硬件信息列表
        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(SPACE_MD)
        info_grid.setVerticalSpacing(SPACE_SM)

        self.val_serial = StrongBodyLabel("未连接")
        self.val_slot = BodyLabel("—")
        self.val_fw = BodyLabel("—")
        self.val_flash = BodyLabel("—")
        self.val_sd = BodyLabel("未挂载")
        self.val_sidecar = BodyLabel("待机")

        rows = [
            ("设备序列号", self.val_serial),
            ("运行槽位 / 状态", self.val_slot),
            ("固件 / 内核版本", self.val_fw),
            ("板载 Flash 容量", self.val_flash),
            ("TF 卡挂载状态", self.val_sd),
            ("Sidecar 引擎", self.val_sidecar),
        ]
        for r_idx, (label_text, val_widget) in enumerate(rows):
            lbl = CaptionLabel(label_text)
            val_widget.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            info_grid.addWidget(lbl, r_idx, 0)
            info_grid.addWidget(val_widget, r_idx, 1)
        info_grid.setColumnStretch(1, 1)
        dl.addLayout(info_grid)

        # 板载 Flash 已用比例条
        flash_box = QVBoxLayout()
        flash_box.setSpacing(SPACE_XS)
        flash_hdr = QHBoxLayout()
        flash_hdr.addWidget(CaptionLabel("板载存储占用"))
        flash_hdr.addStretch()
        self.lbl_flash_pct = CaptionLabel("0%")
        flash_hdr.addWidget(self.lbl_flash_pct)
        flash_box.addLayout(flash_hdr)
        self.bar_flash = ProgressBar()
        self.bar_flash.setRange(0, 100)
        self.bar_flash.setValue(0)
        flash_box.addWidget(self.bar_flash)
        dl.addLayout(flash_box)

        dl.addStretch()

        # 底部 3 个硬件快捷按钮
        dl.addWidget(CaptionLabel("快捷硬件操作"))
        self.btn_sync_time = PrimaryPushButton(FluentIcon.SYNC, "同步时间 (UTC+8)")
        self.btn_sync_time.clicked.connect(self._on_sync_time)
        dl.addWidget(self.btn_sync_time)

        act_row = QHBoxLayout()
        act_row.setSpacing(SPACE_SM)
        self.btn_reboot = PushButton(FluentIcon.POWER_BUTTON, "安全重启")
        self.btn_reboot.clicked.connect(self._on_reboot)
        self.btn_fel = PushButton(FluentIcon.DOWNLOAD, "进入 FEL")
        self.btn_fel.clicked.connect(self._on_enter_fel)
        act_row.addWidget(self.btn_reboot, 1)
        act_row.addWidget(self.btn_fel, 1)
        dl.addLayout(act_row)

        split.addWidget(dev_card)

        # === 右栏：上（虚拟四键遥控 + 背光亮度） + 下（3 合 1 扩展卡）===
        right_col = QVBoxLayout()
        right_col.setSpacing(SPACE_LG)

        remote_card = SimpleCardWidget()
        rm_lay = QVBoxLayout(remote_card)
        rm_lay.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_MD)
        rm_lay.setSpacing(SPACE_MD)

        rm_hdr = QHBoxLayout()
        rm_hdr.addWidget(StrongBodyLabel("虚拟按键遥控与背光调节"))
        rm_hdr.addStretch()
        rm_hdr.addWidget(CaptionLabel("EPM 直连 · 低延迟"))
        rm_lay.addLayout(rm_hdr)

        key_grid = QGridLayout()
        key_grid.setSpacing(SPACE_SM)
        keys = [
            (FluentIcon.LEFT_ARROW, "KEY1 · 上一项", "left", False, 0, 0),
            (FluentIcon.RIGHT_ARROW, "KEY2 · 下一项", "right", False, 0, 1),
            (FluentIcon.ACCEPT, "KEY3 · 确认 / 切换干员", "enter", True, 1, 0),
            (FluentIcon.RETURN, "KEY4 · 返回 / 菜单", "esc", False, 1, 1),
        ]
        for icon, text, code, is_primary, r, c in keys:
            btn = PrimaryPushButton(icon, text) if is_primary else PushButton(icon, text)
            btn.setFixedHeight(CTRL_H_XL)
            btn.clicked.connect(lambda _chk=False, k=code: self._on_send_key(k))
            key_grid.addWidget(btn, r, c)
        rm_lay.addLayout(key_grid)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(SPACE_MD)
        ctrl_row.addWidget(BodyLabel("背光亮度"))
        self.slider_bl = Slider(Qt.Orientation.Horizontal)
        self.slider_bl.setRange(1, 9)
        self.slider_bl.setValue(6)
        self.lbl_bl_val = CaptionLabel("6 / 9")
        self.slider_bl.valueChanged.connect(lambda v: self.lbl_bl_val.setText(f"{v} / 9"))
        self.slider_bl.sliderReleased.connect(self._on_apply_brightness)
        ctrl_row.addWidget(self.slider_bl, 1)
        ctrl_row.addWidget(self.lbl_bl_val)
        rm_lay.addLayout(ctrl_row)
        right_col.addWidget(remote_card)

        # 下半部扩展子面板卡（原生 SegmentedWidget，显式忽略 bool 参数防止 TypeError）
        ext_card = SimpleCardWidget()
        ex_lay = QVBoxLayout(ext_card)
        ex_lay.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_LG)
        ex_lay.setSpacing(SPACE_MD)

        sub_hdr = QHBoxLayout()
        self.ext_seg = SegmentedWidget()
        for idx, (rk, txt) in enumerate((
            ("logs", "实时诊断日志"),
            ("wifi", "板载 Wi-Fi 配置"),
            ("bambu", "拓竹副屏绑定"),
        )):
            self.ext_seg.addItem(rk, txt, onClick=lambda _c=False, i=idx: self._switch_ext_tab(i))
        self.ext_seg.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        for _it in self.ext_seg.items.values():
            _it.setFixedHeight(32)
        self.ext_seg.setFixedHeight(32)
        sub_hdr.addWidget(self.ext_seg)
        sub_hdr.addStretch()
        self.btn_probe_all = PushButton(FluentIcon.SEARCH, "全接口探测")
        self.btn_probe_all.setFixedHeight(28)
        self.btn_probe_all.setToolTip("扫描全部接口（EPM / FEL / ADB / MTP / RNDIS）")
        self.btn_probe_all.clicked.connect(self._on_probe_all)
        self.btn_clear_logs = PushButton(FluentIcon.DELETE, "清空日志")
        self.btn_clear_logs.setFixedHeight(28)
        self.btn_clear_logs.clicked.connect(self._on_clear_logs)
        self.lbl_ext_hint = CaptionLabel("Go Sidecar")
        sub_hdr.addWidget(self.btn_probe_all)
        sub_hdr.addWidget(self.btn_clear_logs)
        sub_hdr.addWidget(self.lbl_ext_hint)
        ex_lay.addLayout(sub_hdr)

        self.ext_stack = QStackedWidget()
        self.ext_stack.addWidget(self._build_log_subpanel())
        self.ext_stack.addWidget(self._build_wifi_subpanel())
        self.ext_stack.addWidget(self._build_bambu_subpanel())
        ex_lay.addWidget(self.ext_stack, 1)

        right_col.addWidget(ext_card, 1)
        split.addLayout(right_col, 1)
        root.addWidget(body, 1)
        self._switch_ext_tab(0)

    def _build_log_subpanel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.txt_logs = QPlainTextEdit()
        self.txt_logs.setReadOnly(True)
        self.txt_logs.setProperty("class", "ark-term")
        self.txt_logs.setPlainText("[sidecar] 正在启动 Go Sidecar 并探测本机 EPM 设备...")
        lay.addWidget(self.txt_logs)
        return w

    def _build_wifi_subpanel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_MD)

        top = QHBoxLayout()
        self.lbl_wifi_state = CaptionLabel("Wi-Fi 状态：未探测（支持 XR819 无线联网）")
        btn_scan = PushButton(FluentIcon.WIFI, "扫描周边 Wi-Fi")
        btn_scan.clicked.connect(self._on_wifi_scan)
        btn_disc = PushButton(FluentIcon.CANCEL, "断开连接")
        btn_disc.clicked.connect(self._on_wifi_disconnect)
        top.addWidget(self.lbl_wifi_state, 1)
        top.addWidget(btn_scan)
        top.addWidget(btn_disc)
        lay.addLayout(top)

        form = QGridLayout()
        form.setSpacing(SPACE_SM)
        self.cmb_wifi_ssid = EditableComboBox()
        self.cmb_wifi_ssid.setPlaceholderText("扫描选择或直接输入 2.4G Wi-Fi 名称")

        self.txt_wifi_pwd = PasswordLineEdit()
        self.txt_wifi_pwd.setPlaceholderText("输入无线密码（开放网络可留空）")

        form.addWidget(BodyLabel("Wi-Fi 名称 (SSID)"), 0, 0)
        form.addWidget(self.cmb_wifi_ssid, 0, 1)
        form.addWidget(BodyLabel("Wi-Fi 密码"), 1, 0)
        form.addWidget(self.txt_wifi_pwd, 1, 1)
        form.setColumnStretch(1, 1)
        lay.addLayout(form)

        row_act = QHBoxLayout()
        row_act.addStretch()
        btn_join = PrimaryPushButton(FluentIcon.WIFI, "连接并保存至通行证")
        btn_join.clicked.connect(self._on_wifi_join)
        row_act.addWidget(btn_join)
        lay.addLayout(row_act)
        lay.addStretch()
        return w

    def _build_bambu_subpanel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_SM)

        self.lbl_bambu_state = CaptionLabel(
            "输入拓竹账号发送验证码登录，自动拉取名下打印机并绑定至通行证副屏。"
        )
        self.lbl_bambu_state.setWordWrap(True)
        lay.addWidget(self.lbl_bambu_state)

        row1 = QHBoxLayout()
        row1.setSpacing(SPACE_SM)
        self.cmb_bambu_region = ComboBox()
        self.cmb_bambu_region.addItem("中国大陆 (CN)", userData="cn")
        self.cmb_bambu_region.addItem("海外区 (Global)", userData="global")
        self.cmb_bambu_region.setFixedWidth(140)
        self.txt_bambu_account = LineEdit()
        self.txt_bambu_account.setPlaceholderText("拓竹账号（邮箱或手机号）")
        btn_code = PushButton(FluentIcon.SYNC, "发验证码")
        btn_code.clicked.connect(self._on_bambu_send_code)
        row1.addWidget(self.cmb_bambu_region)
        row1.addWidget(self.txt_bambu_account, 1)
        row1.addWidget(btn_code)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(SPACE_SM)
        self.txt_bambu_code = LineEdit()
        self.txt_bambu_code.setPlaceholderText("输入收到的验证码")
        btn_login = PrimaryPushButton(FluentIcon.ACCEPT, "登录拓竹账号")
        btn_login.clicked.connect(self._on_bambu_login)
        btn_logout = PushButton(FluentIcon.CANCEL, "退出登录")
        btn_logout.clicked.connect(self._on_bambu_logout)
        row2.addWidget(self.txt_bambu_code, 1)
        row2.addWidget(btn_login)
        row2.addWidget(btn_logout)
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(SPACE_SM)
        self.cmb_bambu_devs = ComboBox()
        self.cmb_bambu_devs.addItem("登录后自动识别名下拓竹打印机", userData="")
        btn_bind = PrimaryPushButton(FluentIcon.PRINT, "绑定选定打印机至通行证")
        btn_bind.clicked.connect(self._on_bambu_bind)
        row3.addWidget(self.cmb_bambu_devs, 1)
        row3.addWidget(btn_bind)
        lay.addLayout(row3)
        lay.addStretch()
        return w

    def _switch_ext_tab(self, idx: int) -> None:
        keys = ("logs", "wifi", "bambu")
        idx = max(0, min(2, int(idx)))
        self.ext_stack.setCurrentIndex(idx)
        self.ext_seg.setCurrentItem(keys[idx])
        is_logs = idx == 0
        if hasattr(self, "btn_probe_all"):
            self.btn_probe_all.setVisible(is_logs)
            self.btn_clear_logs.setVisible(is_logs)
            self.lbl_ext_hint.setVisible(not is_logs)

    def _set_logs_text_if_changed(self, text: str) -> None:
        if text == self._last_logs_text:
            return
        self._last_logs_text = text
        self.txt_logs.setPlainText(text)
        sb = self.txt_logs.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def set_live_visible(self, visible: bool) -> None:
        """兼容保留钩子：实时拉帧已移除，不再抢占 USB 带宽。"""
        _ = visible

    def start_polling(self) -> None:
        if not self._poll_timer.isActive():
            self._poll_timer.start()
        self.refresh_status()

    def stop_polling(self) -> None:
        self._poll_timer.stop()

    def append_log(self, msg: str) -> None:
        self.txt_logs.appendPlainText(msg)
        self._last_logs_text = self.txt_logs.toPlainText()
        sb = self.txt_logs.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _run_bg(self, fn: Callable[[], tuple[str, str]]) -> None:
        def _worker():
            try:
                msg, level = fn()
                if msg:
                    self._async_action_done.emit(msg, level)
            except Exception as exc:
                self._async_action_done.emit(str(exc), "error")

        threading.Thread(target=_worker, name="DeviceHubAction", daemon=True).start()

    def _on_action_done(self, msg: str, level: str) -> None:
        self.append_log(f"[{level}] {msg}")
        self.toast_requested.emit(msg, level)

    def refresh_status(self) -> None:
        if self._status_inflight:
            return
        self._status_inflight = True

        def _worker():
            try:
                st = self._sidecar.fetch_status()
            finally:
                self._status_inflight = False
            self._async_status_ready.emit(st)

        threading.Thread(target=_worker, name="SidecarPoll", daemon=True).start()

    def _sync_device_selector(self, st: SidecarStatus) -> None:
        devices = list(st.epm_devices or ())
        if not devices and st.epm_connected:
            devices = [{"id": st.epm_serial or "default", "serial": st.epm_serial or "EPM 已连接", "active": True}]

        sig = tuple(
            (
                str(d.get("id") or d.get("serial") or ""),
                str(d.get("label") or d.get("serial") or d.get("id") or ""),
                bool(d.get("active")),
            )
            for d in devices
        )
        if sig == self._device_signature and self.cmb_devices.count() > 0:
            return
        self._device_signature = sig

        self._syncing_devices = True
        try:
            self.cmb_devices.clear()
            if not devices:
                self.cmb_devices.addItem("等待连接 EPM 通行证...", userData="")
                return
            active_idx = 0
            for idx, d in enumerate(devices):
                dev_id = str(d.get("id") or d.get("serial") or "")
                serial = str(d.get("serial") or dev_id or "ArkEPass")
                model = str(d.get("model") or "").strip()
                label = str(d.get("label") or (f"{serial} · {model}" if model else serial))
                self.cmb_devices.addItem(label, userData=dev_id)
                if d.get("active") or (st.epm_serial and serial == st.epm_serial):
                    active_idx = idx
            self.cmb_devices.setCurrentIndex(active_idx)
        finally:
            self._syncing_devices = False

    def _on_device_selected(self) -> None:
        if self._syncing_devices:
            return
        dev_id = str(self.cmb_devices.currentData() or "").strip()
        if not dev_id:
            return
        label = self.cmb_devices.currentText()
        if not self._sidecar.is_running:
            return

        def _do():
            self._sidecar.select_epm_device(dev_id)
            return f"已切换目标通行证：{label}", "success"

        self._run_bg(_do)
        QTimer.singleShot(350, self.refresh_status)

    def _apply_status(self, st: SidecarStatus) -> None:
        self.status_updated.emit(st)
        self._sync_device_selector(st)

        if not st.running:
            self.val_sidecar.setText("未启动（离线）")
            self.val_serial.setText("未连接")
            self.val_slot.setText("—")
            self.val_fw.setText("—")
            self.val_flash.setText("—")
            self.val_sd.setText("—")
            self.bar_flash.setValue(0)
            self.lbl_flash_pct.setText("0%")
            self.lbl_conn_badge.setText("● Sidecar 未运行")
            self.lbl_conn_badge.setProperty("class", "pill")
            self.lbl_conn_badge.style().unpolish(self.lbl_conn_badge)
            self.lbl_conn_badge.style().polish(self.lbl_conn_badge)
            if st.error:
                self._set_logs_text_if_changed(f"[sidecar] {st.error}")
            return

        self.val_sidecar.setText("在线 · 镜像源")
        if st.epm_connected:
            dev_cnt = len(st.epm_devices)
            self.val_serial.setText(st.epm_serial or "EPM 已连接")
            slot_state = "已固化" if st.ota_confirmed else "试启动"
            self.val_slot.setText(f"Slot {st.active_slot or 'A'} · {slot_state}")
            self.val_fw.setText(st.fw_version or "ArkEPass-RTOS")
            if st.flash_total_mb > 0:
                used_mb = max(0.0, st.flash_total_mb - st.flash_free_mb)
                pct = max(0, min(100, int(round((used_mb / st.flash_total_mb) * 100))))
                self.val_flash.setText(f"余 {st.flash_free_mb:.1f} / {st.flash_total_mb:.1f} MB")
                self.bar_flash.setValue(pct)
                self.lbl_flash_pct.setText(f"已用 {pct}%")
            else:
                self.val_flash.setText("—")
                self.bar_flash.setValue(0)
                self.lbl_flash_pct.setText("—")
            self.val_sd.setText("已挂载 (0:/)" if st.sd_mounted else "未插入 / 未挂载")
            badge_txt = f"● {dev_cnt} 台 EPM 在线" if dev_cnt > 1 else "● EPM 已连接"
            self.lbl_conn_badge.setText(badge_txt)
            self.lbl_conn_badge.setProperty("class", "pill-ok")
        elif st.fel_connected:
            self.val_serial.setText("FEL 刷机模式")
            self.val_slot.setText("USB FEL")
            self.val_fw.setText("—")
            self.val_flash.setText("—")
            self.val_sd.setText("—")
            self.bar_flash.setValue(0)
            self.lbl_flash_pct.setText("—")
            self.lbl_conn_badge.setText("● FEL 刷机模式")
            self.lbl_conn_badge.setProperty("class", "pill-warn")
        else:
            self.val_serial.setText("未连接")
            self.val_slot.setText("—")
            self.val_fw.setText("—")
            self.val_flash.setText("—")
            self.val_sd.setText("未挂载")
            self.bar_flash.setValue(0)
            self.lbl_flash_pct.setText("0%")
            self.lbl_conn_badge.setText("● 等待设备连接")
            self.lbl_conn_badge.setProperty("class", "pill")
        self.lbl_conn_badge.style().unpolish(self.lbl_conn_badge)
        self.lbl_conn_badge.style().polish(self.lbl_conn_badge)

        if st.wifi_status:
            ssid = st.wifi_status.get("ssid") or ""
            ip = st.wifi_status.get("ip") or ""
            if ssid or ip:
                self.lbl_wifi_state.setText(f"已连接 Wi-Fi：{ssid}  IP: {ip or '获取中'}")
        if st.wifi_aps and self.cmb_wifi_ssid.count() < len(st.wifi_aps):
            cur_text = self.cmb_wifi_ssid.currentText()
            self.cmb_wifi_ssid.clear()
            for ap in st.wifi_aps:
                s = str(ap.get("ssid") or "")
                if s:
                    self.cmb_wifi_ssid.addItem(s)
            if cur_text:
                self.cmb_wifi_ssid.setCurrentText(cur_text)

        if st.bambu_status:
            self.lbl_bambu_state.setText(st.bambu_status)
        if st.bambu_devices and self.cmb_bambu_devs.count() != len(st.bambu_devices):
            self.cmb_bambu_devs.clear()
            for d in st.bambu_devices:
                name = str(d.get("name") or d.get("dev_id") or "Bambu Printer")
                ip = str(d.get("lan_ip") or "")
                self.cmb_bambu_devs.addItem(
                    f"{name} ({ip or 'LAN 探测中'})",
                    userData=str(d.get("dev_id") or ""),
                )

        if st.logs:
            tail = tuple(st.logs[-40:])
            if tail != self._last_sidecar_logs_sig:
                self._last_sidecar_logs_sig = tail
                self._set_logs_text_if_changed("\n".join(tail))

    def _on_manual_refresh(self) -> None:
        """仅触发 EPM 探测并立即拉取最新状态（不扫描 MTP/ADB/FEL/RNDIS 刷屏）。"""
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self.btn_refresh.setEnabled(False)

        def _worker():
            msg, level = "已刷新本机 EPM 设备状态", "success"
            try:
                self._sidecar.probe_epm(quiet=False, timeout_s=6.0)
                time.sleep(0.35)
                st = self._sidecar.fetch_status()
                self._async_status_ready.emit(st)
            except Exception as exc:
                msg, level = f"刷新 EPM 设备失败: {exc}", "error"
            finally:
                self._async_refresh_finished.emit(msg, level)

        threading.Thread(target=_worker, name="DeviceHubRefreshEPM", daemon=True).start()

    def _on_refresh_finished(self, msg: str, level: str) -> None:
        self._refresh_inflight = False
        self.btn_refresh.setEnabled(True)
        if hasattr(self, "btn_probe_all"):
            self.btn_probe_all.setEnabled(True)
        if msg:
            self.toast_requested.emit(msg, level)

    def _on_probe_all(self) -> None:
        """显式触发全接口探测（EPM / FEL / ADB / MTP / RNDIS）。"""
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self.btn_refresh.setEnabled(False)
        self.btn_probe_all.setEnabled(False)

        def _worker():
            msg, level = "已完成全接口设备探测（EPM / FEL / ADB / MTP / RNDIS）", "info"
            try:
                self._sidecar.probe_devices(timeout_s=8.0)
                time.sleep(0.35)
                st = self._sidecar.fetch_status()
                self._async_status_ready.emit(st)
            except Exception as exc:
                msg, level = f"全接口探测失败: {exc}", "error"
            finally:
                self._async_refresh_finished.emit(msg, level)

        threading.Thread(target=_worker, name="DeviceHubProbeAll", daemon=True).start()

    def _on_clear_logs(self) -> None:
        self._last_sidecar_logs_sig = ()
        self._last_logs_text = ""
        self.txt_logs.clear()

        def _do():
            if self._sidecar.is_running:
                self._sidecar.clear_logs()
            return "已清空诊断日志", "info"

        self._run_bg(_do)

    def _on_send_key(self, key_name: str) -> None:
        self._run_bg(lambda: (self._sidecar.send_key(key_name), f"已发送按键: {key_name}")[1:])

    def _on_apply_brightness(self) -> None:
        lvl = self.slider_bl.value()
        self._run_bg(lambda: (self._sidecar.set_brightness(lvl), f"已设置背光亮度: {lvl}/9")[1:])

    def _on_sync_time(self) -> None:
        self._run_bg(lambda: (self._sidecar.sync_time(), "已同步本机时间 (UTC+8) 至通行证")[1:])

    def _on_reboot(self) -> None:
        self._run_bg(lambda: (self._sidecar.reboot_device(), "已发送安全重启指令")[1:])

    def _on_enter_fel(self) -> None:
        self._run_bg(lambda: (self._sidecar.enter_fel(), "已请求重启进入 USB FEL 刷机模式")[1:])

    def _on_wifi_scan(self) -> None:
        self._run_bg(lambda: (self._sidecar.wifi_scan(), "正在扫描周边 2.4G Wi-Fi 网络...")[1:])

    def _on_wifi_join(self) -> None:
        ssid = self.cmb_wifi_ssid.currentText().strip()
        pwd = self.txt_wifi_pwd.text()
        if not ssid:
            self.toast_requested.emit("请先输入或选择 Wi-Fi 名称 (SSID)", "warning")
            return
        self._run_bg(lambda: (self._sidecar.wifi_join(ssid, pwd, True), f"已下发 Wi-Fi 连接请求: {ssid}")[1:])

    def _on_wifi_disconnect(self) -> None:
        self._run_bg(lambda: (self._sidecar.wifi_disconnect(), "已断开设备 Wi-Fi 连接")[1:])

    def _on_bambu_send_code(self) -> None:
        acc = self.txt_bambu_account.text().strip()
        reg = str(self.cmb_bambu_region.currentData() or "cn")
        if not acc:
            self.toast_requested.emit("请先输入拓竹邮箱或手机号", "warning")
            return
        self._run_bg(lambda: (self._sidecar.bambu_send_code(acc, reg), "验证码已发送，请查收")[1:])

    def _on_bambu_login(self) -> None:
        acc = self.txt_bambu_account.text().strip()
        code = self.txt_bambu_code.text().strip()
        reg = str(self.cmb_bambu_region.currentData() or "cn")
        if not acc or not code:
            self.toast_requested.emit("请输入拓竹账号与验证码", "warning")
            return
        self._run_bg(lambda: (self._sidecar.bambu_login(acc, code, reg), "正在登录拓竹账号并探测打印机...")[1:])

    def _on_bambu_bind(self) -> None:
        dev_id = str(self.cmb_bambu_devs.currentData() or "")
        if not dev_id:
            self.toast_requested.emit("请先登录并选择一台拓竹打印机", "warning")
            return
        self._run_bg(lambda: (self._sidecar.bambu_bind(dev_id), f"已绑定打印机 {dev_id} 至通行证副屏")[1:])

    def _on_bambu_logout(self) -> None:
        self._run_bg(lambda: (self._sidecar.bambu_logout(), "已退出拓竹账号")[1:])
