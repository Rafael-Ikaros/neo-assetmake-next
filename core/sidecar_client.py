"""
ArkEPass Go Sidecar 进程托管与完整 HTTP+JSON 协议客户端

将 ArkEpass-RTOS/tools/flasher_gui 编译产物 `bin/arkepass-sidecar.exe` 以 `--serve-only`
模式运行在本地回环随机端口上，作为 FEL / EPM / A/B OTA / 三商店 / 自建镜像源 /
Wi-Fi / 拓竹副屏的单一协议真源。
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"http://127\.0\.0\.1:\d+")


class ScreenFrameUnsupportedError(RuntimeError):
    """设备固件未实现 EPM_MSG_SCREEN_FRAME (31) 时抛出（HTTP 501）。"""


@dataclass(frozen=True)
class SidecarStatus:
    running: bool = False
    base_url: str = ""
    binary_path: str = ""
    error: str = ""
    busy: bool = False
    progress_pct: int = 0
    progress_stage: str = ""
    is_admin: bool = False
    epm_connected: bool = False
    epm_serial: str = ""
    epm_devices: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    adb_connected: bool = False
    adb_count: int = 0
    adb_banner: str = ""
    adb_err: str = ""
    adb_busy: bool = False
    fel_connected: bool = False
    fel_soc_name: str = ""
    fel_nand_info: str = ""
    fw_version: str = ""
    active_slot: str = ""
    ota_confirmed: bool = False
    flash_free_mb: float = 0.0
    flash_total_mb: float = 0.0
    sd_mounted: bool = False
    has_fw: bool = False
    fw_summary: str = ""
    bundle_active_variant: str = ""
    bundle_variants: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    zadig_ok: bool = False
    has_sd_img: bool = False
    sd_summary: str = ""
    sd_disks: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    wifi_status: dict[str, Any] = field(default_factory=dict)
    wifi_aps: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    bambu_logged_in: bool = False
    bambu_status: str = ""
    bambu_devices: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    batch_running: bool = False
    batch_ok: int = 0
    batch_fail: int = 0
    batch_status: str = ""
    store_downloading: bool = False
    store_download_task: str = ""
    store_download_pct: int = 0
    store_download_speed_kb: int = 0
    store_download_stage: str = ""
    cloud_fw_tag: str = ""
    logs: tuple[str, ...] = field(default_factory=tuple)


class SidecarClient:
    """管理本地 Go Sidecar 生命周期并封装全部设备/商店/刷机/Wi-Fi/拓竹 HTTP API。"""

    def __init__(self, app_dir: str | Path, binary_path: Optional[str | Path] = None):
        self._app_dir = Path(app_dir).resolve()
        self._explicit_binary = Path(binary_path).resolve() if binary_path else None
        self._proc: Optional[subprocess.Popen] = None
        self._base_url: str = ""
        self._last_error: str = ""
        self._lock = threading.RLock()
        self._reader_thread: Optional[threading.Thread] = None
        self._url_ready = threading.Event()

    def resolve_binary(self) -> Optional[Path]:
        if self._explicit_binary and self._explicit_binary.is_file():
            return self._explicit_binary
        candidates = [
            self._app_dir / "bin" / "arkepass-sidecar.exe",
            self._app_dir / "arkepass-sidecar.exe",
            self._app_dir / "tools" / "arkepass-sidecar.exe",
        ]
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    @property
    def base_url(self) -> str:
        with self._lock:
            return self._base_url

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and bool(self._base_url)

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def start(self, timeout_s: float = 8.0) -> bool:
        """启动 Go Sidecar（幂等；若已在运行直接返回 True）。"""
        with self._lock:
            if self.is_running:
                return True
            bin_path = self.resolve_binary()
            if bin_path is None:
                self._last_error = "未找到 bin/arkepass-sidecar.exe，请先编译或安装 Sidecar 引擎"
                logger.warning(self._last_error)
                return False

            self._url_ready.clear()
            self._base_url = ""
            self._last_error = ""

            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            try:
                self._proc = subprocess.Popen(
                    [str(bin_path), "--serve-only"],
                    cwd=str(self._app_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                )
            except OSError as exc:
                self._last_error = f"启动 Sidecar 失败: {exc}"
                logger.error(self._last_error)
                self._proc = None
                return False

            self._reader_thread = threading.Thread(
                target=self._drain_stdout,
                args=(self._proc,),
                name="ArkEPassSidecarStdout",
                daemon=True,
            )
            self._reader_thread.start()

        if self._url_ready.wait(timeout=timeout_s):
            logger.info("Go Sidecar 已就绪: %s", self.base_url)
            return True

        with self._lock:
            if not self._last_error:
                self._last_error = "等待 Sidecar 本地 HTTP 端口就绪超时"
        self.stop()
        return False

    def restart(self, timeout_s: float = 8.0) -> bool:
        self.stop()
        return self.start(timeout_s=timeout_s)

    def _drain_stdout(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = raw_line.strip()
                if not line:
                    continue
                if not self._url_ready.is_set():
                    m = _URL_RE.search(line)
                    if m:
                        with self._lock:
                            self._base_url = m.group(0)
                        self._url_ready.set()
                logger.debug("[sidecar] %s", line)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._base_url = ""
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Low-level HTTP helpers
    # ------------------------------------------------------------------

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        url = self.base_url
        if not url:
            raise RuntimeError(self._last_error or "Sidecar 引擎未运行")
        full_url = f"{url}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urlrequest.Request(full_url, data=data, headers=headers, method=method)
        try:
            with urlrequest.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw) if raw else {"ok": True}
                if isinstance(parsed, dict) and parsed.get("error"):
                    raise RuntimeError(str(parsed["error"]))
                return parsed if isinstance(parsed, dict) else {"items": parsed}
        except urlerror.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"HTTP {exc.code}: {body or exc.reason}") from exc
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Sidecar 请求失败 ({path}): {exc}") from exc

    def _request_bytes(self, path: str, timeout_s: float = 10.0) -> bytes:
        url = self.base_url
        if not url:
            raise RuntimeError(self._last_error or "Sidecar 引擎未运行")
        req = urlrequest.Request(f"{url}{path}", method="GET")
        with urlrequest.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    def _upload_multipart(
        self,
        path: str,
        field_name: str,
        file_path: str | Path,
        extra_fields: Optional[dict[str, str]] = None,
        timeout_s: float = 60.0,
    ) -> dict[str, Any]:
        url = self.base_url
        if not url:
            raise RuntimeError(self._last_error or "Sidecar 引擎未运行")
        fp = Path(file_path).resolve()
        if not fp.is_file():
            raise FileNotFoundError(f"文件不存在: {fp}")
        boundary = f"----ArkEPassBoundary{int(time.time() * 1000)}"
        parts: list[bytes] = []
        for k, v in (extra_fields or {}).items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
            )
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{fp.name}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
        )
        parts.append(fp.read_bytes())
        parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        req = urlrequest.Request(
            f"{url}{path}",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlrequest.urlopen(req, timeout=timeout_s) as resp:
                txt = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(txt) if txt else {"ok": True}
                if isinstance(parsed, dict) and parsed.get("error"):
                    raise RuntimeError(str(parsed["error"]))
                return parsed if isinstance(parsed, dict) else {"ok": True}
        except urlerror.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc

    # ------------------------------------------------------------------
    # State & Device Hub
    # ------------------------------------------------------------------

    def fetch_status(self) -> SidecarStatus:
        bin_path = self.resolve_binary()
        if not self.is_running:
            return SidecarStatus(
                running=False,
                binary_path=str(bin_path) if bin_path else "",
                error=self._last_error,
            )
        try:
            st = self._request_json("GET", "/api/state", timeout_s=3.5)
        except Exception as exc:
            return SidecarStatus(
                running=True,
                base_url=self.base_url,
                binary_path=str(bin_path) if bin_path else "",
                error=str(exc),
            )

        epm = st.get("epm") or {}
        ota = st.get("ota") or {}
        adb = st.get("adb") or {}
        fel = st.get("fel") or {}
        prog = st.get("progress") or {}
        flash = st.get("flash") or {}
        sd = st.get("sd") or {}
        wifi = st.get("wifi") or {}
        bambu = st.get("bambu") or {}
        batch = st.get("batch") or {}
        store = st.get("store") or {}
        upd = st.get("update") or {}
        bundle = st.get("bundle") or {}
        tools_info = st.get("tools") or {}
        env_info = st.get("env") or {}

        raw_logs = st.get("logs") or []
        parsed_logs: list[str] = []
        for entry in raw_logs[-40:]:
            if isinstance(entry, dict):
                parsed_logs.append(str(entry.get("line", "")))
            else:
                parsed_logs.append(str(entry))

        nand_total = float(epm.get("nand_total") or epm.get("nand_total_bytes") or 0) / (1024 * 1024)
        nand_free = float(epm.get("nand_free") or epm.get("nand_free_bytes") or 0) / (1024 * 1024)
        active_slot = str(ota.get("running_slot") or ota.get("active_slot") or epm.get("active_slot") or "")
        fw_ver = str(
            epm.get("kernel")
            or epm.get("fw_version")
            or epm.get("model")
            or st.get("app_version")
            or ""
        )

        return SidecarStatus(
            running=True,
            base_url=self.base_url,
            binary_path=str(bin_path) if bin_path else "",
            busy=bool(st.get("busy")),
            progress_pct=int(prog.get("pct") or 0),
            progress_stage=str(prog.get("stage") or ""),
            is_admin=bool(st.get("is_admin")),
            epm_connected=bool(epm.get("connected")),
            epm_serial=str(epm.get("serial") or epm.get("device_id") or ""),
            epm_devices=tuple(epm.get("devices") or ()),
            adb_connected=bool(adb.get("connected")),
            adb_count=int(adb.get("count") or 0),
            adb_banner=str(adb.get("banner") or ""),
            adb_err=str(adb.get("err") or ""),
            adb_busy=bool(adb.get("busy")),
            fel_connected=bool(fel.get("connected") or st.get("fel_connected")),
            fel_soc_name=str(fel.get("soc_name") or fel.get("soc") or ""),
            fel_nand_info=str(fel.get("nand_info") or fel.get("nand") or ""),
            fw_version=fw_ver,
            active_slot=active_slot,
            ota_confirmed=bool(ota.get("confirmed")),
            flash_free_mb=round(nand_free, 1),
            flash_total_mb=round(nand_total, 1),
            sd_mounted=bool(epm.get("sd_mounted")),
            has_fw=bool(flash.get("has_fw") or bundle.get("has_fw")),
            fw_summary=str(flash.get("fw_summary") or bundle.get("fw_summary") or ""),
            bundle_active_variant=str(bundle.get("active_variant") or ""),
            bundle_variants=tuple(bundle.get("variants") or ()),
            zadig_ok=bool(tools_info.get("zadig_ok") or env_info.get("zadig_ok") or st.get("zadig_ok")),
            has_sd_img=bool(sd.get("has_img") or bundle.get("has_sd")),
            sd_summary=str(sd.get("summary") or bundle.get("sd_summary") or ""),
            sd_disks=tuple(sd.get("disks") or ()),
            wifi_status=dict(wifi.get("status") or {}),
            wifi_aps=tuple(wifi.get("aps") or ()),
            bambu_logged_in=bool(bambu.get("logged_in")),
            bambu_status=str(bambu.get("status") or ""),
            bambu_devices=tuple(bambu.get("devices") or ()),
            batch_running=bool(batch.get("running") or batch.get("active")),
            batch_ok=int(batch.get("ok") if batch.get("ok") is not None else (batch.get("ok_count") or 0)),
            batch_fail=int(batch.get("fail") if batch.get("fail") is not None else (batch.get("fail_count") or 0)),
            batch_status=str(batch.get("status") or ""),
            store_downloading=bool(store.get("downloading")),
            store_download_task=str(store.get("download_task") or ""),
            store_download_pct=int(store.get("download_pct") or 0),
            store_download_speed_kb=int(store.get("download_speed_kb") or 0),
            store_download_stage=str(store.get("download_stage") or ""),
            cloud_fw_tag=str(upd.get("latest_fw_tag") or bundle.get("tag") or ""),
            logs=tuple(parsed_logs),
        )

    def probe_epm(self, quiet: bool = False, timeout_s: float = 6.0) -> dict[str, Any]:
        """仅主动探测 USB EPM 设备（不触发全套 MTP/ADB/FEL/RNDIS 扫描）。"""
        return self._request_json("POST", "/api/epm/probe", {"quiet": bool(quiet)}, timeout_s=timeout_s)

    def clear_logs(self) -> dict[str, Any]:
        """清空 Sidecar 后端诊断日志缓冲。"""
        return self._request_json("POST", "/api/logs/clear", {}, timeout_s=5.0)

    def probe_devices(self, timeout_s: float = 8.0) -> dict[str, Any]:
        """触发全接口探测（Go 后端 /api/probe-all 内部已涵盖 EPM/FEL/ADB/MTP/RNDIS）。"""
        return self._request_json("POST", "/api/probe-all", {}, timeout_s=timeout_s)

    def select_epm_device(self, device_id: str) -> dict[str, Any]:
        return self._request_json("POST", "/api/device/select", {"id": device_id}, timeout_s=8.0)

    def fetch_screenshot_bytes(self, timeout_s: float = 12.0) -> bytes:
        return self._request_bytes("/api/remote/screenshot", timeout_s=timeout_s)

    def fetch_screen_frame(
        self, width: int = 180, height: int = 320, timeout_s: float = 3.0
    ) -> tuple[int, int, int, bytes]:
        """调用 Sidecar 纯内存高频实时画面流接口（零 SPI-NAND 写入）。

        返回 (width, height, seq, rgb565_le_bytes)。
        """
        url = self.base_url
        if not url:
            raise RuntimeError(self._last_error or "Sidecar 引擎未运行")
        req_w = max(16, int(width))
        req_h = max(16, int(height))
        req = urlrequest.Request(
            f"{url}/api/epm/screen_frame?w={req_w}&h={req_h}",
            headers={"Accept": "application/octet-stream"},
            method="GET",
        )
        try:
            with urlrequest.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read()
                hdrs = resp.headers
                w = int(hdrs.get("X-Frame-Width") or 0)
                h = int(hdrs.get("X-Frame-Height") or 0)
                seq = int(hdrs.get("X-Frame-Seq") or 0)
        except urlerror.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()
            if exc.code == 501:
                raise ScreenFrameUnsupportedError(body or "screen_frame unsupported") from exc
            raise RuntimeError(f"HTTP {exc.code}: {body or exc.reason}") from exc
        except Exception as exc:
            raise RuntimeError(f"拉取实时画面帧失败: {exc}") from exc

        expected = w * h * 2
        if w <= 0 or h <= 0 or len(raw) != expected:
            raise RuntimeError(
                f"实时画面帧长度异常: {w}x{h} got={len(raw)} want={expected}"
            )
        return w, h, seq, raw

    def exec_command(self, cmd: str, timeout_s: float = 10.0) -> dict[str, Any]:
        return self._request_json("POST", "/api/remote/cmd", {"cmd": cmd}, timeout_s=timeout_s)

    def send_key(self, key_name: str) -> dict[str, Any]:
        return self.exec_command(f"ui key {key_name}", timeout_s=5.0)

    def set_brightness(self, level: int) -> dict[str, Any]:
        lvl = max(1, min(9, int(level)))
        pwm = int(round((lvl / 9.0) * 255))
        return self.exec_command(f"bl {pwm}", timeout_s=5.0)

    def sync_time(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/remote/sync-time", {}, timeout_s=5.0)

    def reboot_device(self) -> dict[str, Any]:
        return self.exec_command("reboot", timeout_s=5.0)

    def enter_fel(self) -> dict[str, Any]:
        return self.exec_command("reboot fel", timeout_s=5.0)

    # ------------------------------------------------------------------
    # Wi-Fi & Bambu Cloud (Device Hub Extensions)
    # ------------------------------------------------------------------

    def wifi_scan(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/wifi/scan", {}, timeout_s=15.0)

    def wifi_join(self, ssid: str, password: str, save_config: bool = True) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/wifi/join",
            {"ssid": ssid, "password": password, "auto_switch_ip": False, "save_config": save_config},
            timeout_s=15.0,
        )

    def wifi_disconnect(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/wifi/disconnect", {}, timeout_s=10.0)

    def bambu_send_code(self, account: str, region: str = "cn") -> dict[str, Any]:
        return self._request_json("POST", "/api/bambu/send-code", {"region": region, "account": account}, timeout_s=15.0)

    def bambu_login(self, account: str, code: str, region: str = "cn") -> dict[str, Any]:
        return self._request_json(
            "POST", "/api/bambu/login", {"region": region, "account": account, "code": code}, timeout_s=20.0
        )

    def bambu_bind(self, dev_id: str) -> dict[str, Any]:
        return self._request_json("POST", "/api/bambu/bind", {"dev_id": dev_id}, timeout_s=20.0)

    def bambu_logout(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/bambu/logout", {}, timeout_s=10.0)

    # ------------------------------------------------------------------
    # Store (Operators / Apps / Themes) & Device Files
    # ------------------------------------------------------------------

    def query_operators_page(
        self, query: str = "", faction: str = "", page: int = 1, page_size: int = 36
    ) -> dict[str, Any]:
        params = urlparse.urlencode(
            {"page": page, "page_size": page_size, "q": query, "faction": faction}
        )
        return self._request_json("GET", f"/api/store/operators/page?{params}", timeout_s=15.0)

    def list_cloud_operators(self, query: str = "", page: int = 1, page_size: int = 48) -> list[dict[str, Any]]:
        data = self.query_operators_page(query=query, page=page, page_size=page_size)
        return list(data.get("items") or data.get("operators") or [])

    def fetch_operator_preview(self, op_id: str) -> bytes:
        return self._request_bytes(f"/api/store/operators/preview/{urlparse.quote(op_id)}", timeout_s=8.0)

    def fetch_app_icon(self, slug: str) -> bytes:
        return self._request_bytes(f"/api/apps/icon/{urlparse.quote(slug)}", timeout_s=8.0)

    def list_cloud_apps(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/state", timeout_s=10.0)
        apps = data.get("apps") or {}
        return list(apps.get("catalog") or apps.get("items") or [])

    def install_cloud_app(self, slug: str, to_sd: bool = False) -> dict[str, Any]:
        self._request_json("POST", "/api/apps/target", {"to_sd": bool(to_sd)}, timeout_s=8.0)
        self._request_json("POST", "/api/apps/select-all", {"selected": False}, timeout_s=8.0)
        self._request_json("POST", "/api/apps/toggle", {"slug": slug, "selected": True}, timeout_s=8.0)
        return self._request_json("POST", "/api/apps/install", {}, timeout_s=60.0)

    def uninstall_cloud_app(self, slug: str, to_sd: bool = False) -> dict[str, Any]:
        self._request_json("POST", "/api/apps/target", {"to_sd": bool(to_sd)}, timeout_s=8.0)
        self._request_json("POST", "/api/apps/select-all", {"selected": False}, timeout_s=8.0)
        self._request_json("POST", "/api/apps/toggle", {"slug": slug, "selected": True}, timeout_s=8.0)
        return self._request_json("POST", "/api/apps/uninstall", {}, timeout_s=30.0)

    def list_cloud_themes(self, refresh_if_needed: bool = False) -> list[dict[str, Any]]:
        try:
            data = self._request_json("GET", "/api/themes/list", timeout_s=10.0)
            themes = list(data.get("themes") or data.get("items") or [])
            if refresh_if_needed and not data.get("store_loaded"):
                try:
                    refreshed = self._request_json("POST", "/api/themes/refresh", {}, timeout_s=15.0)
                    ref_themes = list(refreshed.get("themes") or refreshed.get("items") or [])
                    if ref_themes:
                        themes = ref_themes
                except Exception as exc:
                    logger.debug("刷新云端社区主题失败（静默降级）: %s", exc)
            if themes:
                return themes
        except Exception:
            pass
        # 官方 6 套默认兜底索引（严格对齐 ArkEpass-RTOS client.ts: prts=1, rhine=0, endfield=2, starrail=3, zzz=4, genshin=5）
        return [
            {"id": "prts", "index": 1, "name": "明日方舟 PRTS", "code_name": "ARKNIGHTS // DEFAULT", "version": "官方内置", "builtin": True, "ready": True},
            {"id": "rhine", "index": 0, "name": "莱茵生命", "code_name": "RHINE LAB // LIGHT", "version": "store-themes", "builtin": False, "ready": False},
            {"id": "endfield", "index": 2, "name": "明日方舟：终末地", "code_name": "ENDFIELD // INDUSTRIAL", "version": "store-themes", "builtin": False, "ready": False},
            {"id": "starrail", "index": 3, "name": "崩坏：星穹铁道", "code_name": "STAR RAIL // ASTRAL", "version": "store-themes", "builtin": False, "ready": False},
            {"id": "zzz", "index": 4, "name": "绝区零 · 新艾利都", "code_name": "ZENLESS // NEW ERIDU", "version": "store-themes", "builtin": False, "ready": False},
            {"id": "genshin", "index": 5, "name": "原神 · 提瓦特", "code_name": "GENSHIN // TEYVAT", "version": "store-themes", "builtin": False, "ready": False},
        ]

    def import_custom_theme_zip(
        self, file_path: str | Path, select_for_flash: bool = True
    ) -> dict[str, Any]:
        """导入自定义主题包 (.zip)，可选自动设为出厂刷机预置主题。"""
        return self._upload_multipart(
            "/api/themes/import",
            "file",
            file_path,
            extra_fields={"select_for_flash": "true" if select_for_flash else "false"},
            timeout_s=60.0,
        )

    def install_and_apply_theme(self, theme_id: str, to_sd: bool = False) -> dict[str, Any]:
        self._request_json("POST", "/api/themes/install", {"id": theme_id, "to_sd": bool(to_sd)}, timeout_s=45.0)
        return self._request_json("POST", "/api/themes/apply", {"id": theme_id}, timeout_s=15.0)

    def refresh_cloud_store(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/store/refresh", {}, timeout_s=20.0)

    def download_cloud_operator(self, op_id: str) -> dict[str, Any]:
        """触发 Sidecar 仅下载指定云端干员包到本地缓存目录。"""
        return self._request_json(
            "POST",
            "/api/store/operators/download",
            {"id": op_id},
            timeout_s=30.0,
        )

    def clear_operator_cache(self) -> dict[str, Any]:
        """通知 Sidecar 清空本地云端干员缓存目录。"""
        return self._request_json("POST", "/api/store/operators/clear-cache", {}, timeout_s=15.0)

    def clear_firmware_cache(self, keep_latest: bool = False) -> dict[str, Any]:
        """通知 Sidecar 清空本地固件下载缓存目录。"""
        return self._request_json(
            "POST",
            "/api/update/clear-cache",
            {"keep_latest": bool(keep_latest)},
            timeout_s=15.0,
        )

    def install_cloud_operator(self, op_id: str, to_sd: bool = False) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/store/operators/install",
            {"id": op_id, "to_sd": bool(to_sd)},
            timeout_s=120.0,
        )

    def list_device_files_ex(self, path: str = "1:/") -> dict[str, Any]:
        """列出设备目录并返回完整结构（含 drive / path / sd_mounted / enriched entries）。"""
        q = urlparse.urlencode({"path": path})
        return self._request_json("GET", f"/api/files/list?{q}", timeout_s=15.0)

    def list_device_files(self, path: str = "1:/") -> list[dict[str, Any]]:
        data = self.list_device_files_ex(path)
        return list(data.get("entries") or data.get("files") or [])

    def mkdir_device(self, path_or_dir: str, name: str = "") -> dict[str, Any]:
        if name:
            payload = {"dir": path_or_dir, "name": name}
        else:
            payload = {"path": path_or_dir}
        return self._request_json("POST", "/api/files/mkdir", payload, timeout_s=10.0)

    def delete_device_file(self, path: str) -> dict[str, Any]:
        return self._request_json("POST", "/api/files/delete", {"path": path}, timeout_s=15.0)

    def download_device_file(
        self, remote_path: str, local_save_path: str | Path, timeout_s: float = 60.0
    ) -> int:
        """从设备下载文件并保存到本地路径，返回写入字节数。"""
        q = urlparse.urlencode({"path": remote_path})
        data = self._request_bytes(f"/api/files/download?{q}", timeout_s=timeout_s)
        dest = Path(local_save_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return len(data)

    def fetch_file_thumb(self, thumb_url: str, timeout_s: float = 8.0) -> bytes:
        """拉取设备文件缩略图（接收如 /api/files/thumb?path=... 的相对路径）。"""
        rel = str(thumb_url or "").strip()
        if not rel:
            return b""
        if not rel.startswith("/"):
            rel = "/" + rel
        return self._request_bytes(rel, timeout_s=timeout_s)

    def open_mtp_explorer(self) -> dict[str, Any]:
        """在 Windows 资源管理器中打开已连接的 MTP 通行证。"""
        return self._request_json("POST", "/api/mtp/open-explorer", {}, timeout_s=10.0)

    def upload_device_file(self, local_path: str | Path, remote_dir: str = "1:/assets") -> dict[str, Any]:
        return self._upload_multipart(
            "/api/files/upload", "file", local_path, extra_fields={"dir": remote_dir}, timeout_s=120.0
        )

    def push_operator_directory(self, local_dir: str | Path, target_root: str = "1:/assets") -> dict[str, Any]:
        """将素材工坊导出的干员目录逐文件上传到设备并触发 prts reload。"""
        folder = Path(local_dir).resolve()
        if not folder.is_dir():
            raise FileNotFoundError(f"导出目录不存在: {folder}")
        remote_dir = f"{target_root.rstrip('/')}/{folder.name}"
        try:
            self.mkdir_device(remote_dir)
        except Exception:
            pass
        uploaded = 0
        for item in sorted(folder.iterdir()):
            if item.is_file():
                self.upload_device_file(item, remote_dir=remote_dir)
                uploaded += 1
        try:
            self.exec_command("prts reload", timeout_s=8.0)
        except Exception:
            pass
        return {"ok": True, "remote_dir": remote_dir, "files": uploaded}

    # ------------------------------------------------------------------
    # Firmware, A/B OTA, FEL + RFJ1, ADB Kick-FEL, Zadig & TF Card Flashing
    # ------------------------------------------------------------------

    def check_firmware_update(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/update/check", {}, timeout_s=20.0)

    def download_cloud_firmware(
        self, variant: str = "standard", part: str = "epu"
    ) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/update/download-fw",
            {"variant": variant, "part": part},
            timeout_s=60.0,
        )

    def select_fw_variant(self, variant_id: str) -> dict[str, Any]:
        return self._request_json("POST", "/api/fw/select-variant", {"id": variant_id}, timeout_s=10.0)

    def set_update_mirror(self, mirror: str) -> dict[str, Any]:
        return self._request_json("POST", "/api/update/config", {"mirror": mirror}, timeout_s=10.0)

    def upload_firmware_file(self, file_path: str | Path, timeout_s: float = 60.0) -> dict[str, Any]:
        return self._upload_multipart("/api/upload/fw", "file", file_path, timeout_s=timeout_s)

    def upload_pkg_file(self, file_path: str | Path, timeout_s: float = 90.0) -> dict[str, Any]:
        """导入本地 .img / .img.zip / .epu / .zip 综合固件或 SD 镜像包。"""
        return self._upload_multipart("/api/upload/pkg", "file", file_path, timeout_s=timeout_s)

    def adb_kick_fel(self) -> dict[str, Any]:
        """免拆机通过原厂 Android ADB 发送 reboot:efex 一键踢进 FEL。"""
        return self._request_json("POST", "/api/adb/kick-fel", {}, timeout_s=15.0)

    def open_zadig(self) -> dict[str, Any]:
        """拉起内置 Zadig WinUSB 驱动安装工具。"""
        return self._request_json("POST", "/api/tools/zadig", {}, timeout_s=10.0)

    def trigger_ota_upgrade(self, auto_reboot: bool = True) -> dict[str, Any]:
        return self._request_json(
            "POST", "/api/ota/upgrade", {"auto_reboot": bool(auto_reboot)}, timeout_s=30.0
        )

    def confirm_ota_slot(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/ota/confirm", {}, timeout_s=10.0)

    def rollback_ota_slot(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/ota/rollback", {}, timeout_s=10.0)

    def probe_fel(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/fel/probe", {}, timeout_s=10.0)

    def reset_fel(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/fel/reset", {}, timeout_s=10.0)

    def set_flash_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        return self._request_json("POST", "/api/flash/config", cfg, timeout_s=10.0)

    def start_fel_flash(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/flash/start", {}, timeout_s=30.0)

    def batch_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """同步产线批量烧录 RFJ1 预配置。"""
        return self._request_json("POST", "/api/batch/config", cfg, timeout_s=10.0)

    def batch_toggle(self) -> dict[str, Any]:
        """启停全自动产线批量烧录（插一台自动刷一台）。"""
        return self._request_json("POST", "/api/batch/toggle", {}, timeout_s=15.0)

    def batch_single(self) -> dict[str, Any]:
        """触发一次产线批量烧录。"""
        return self._request_json("POST", "/api/batch/single", {}, timeout_s=30.0)

    def batch_reset_count(self) -> dict[str, Any]:
        """将产线批量成功/失败计数清零。"""
        return self._request_json("POST", "/api/batch/reset-count", {}, timeout_s=10.0)

    def refresh_sd_disks(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/sd/refresh", {}, timeout_s=10.0)

    def select_sd_disk(self, index: int) -> dict[str, Any]:
        return self._request_json("POST", "/api/sd/select", {"index": int(index)}, timeout_s=8.0)

    def write_sd_card(self) -> dict[str, Any]:
        return self._request_json("POST", "/api/sd/write", {}, timeout_s=30.0)

    def sd_elevate(self) -> dict[str, Any]:
        """请求以管理员权限重启 Sidecar 以便直接写入物理 TF 卡。"""
        return self._request_json("POST", "/api/sd/elevate", {}, timeout_s=10.0)
