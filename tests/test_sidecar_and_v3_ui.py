"""测试 v3.0 原生 Fluent 2 全量功能：Sidecar 协议对齐、烧录页 5板/5屏/ADB/变体/主题、设备文件双视图与保护禁删。"""

from __future__ import annotations

import hashlib
import io
import json
import struct
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib import error as urlerror

from tests.qt_harness import ensure_app

from core.dlc_manager import DlcManager
from core.sidecar_client import (
    ScreenFrameUnsupportedError,
    SidecarClient,
    SidecarStatus,
)
from gui.pages.firmware_flash_page import (
    OFFICIAL_THEME_INDEX_MAP,
    default_swap_br_for_screen,
)
from gui.pages.store_files_page import entry_kind_tag, entry_subtitle_text
from gui.styles import (
    PALETTE_PRTS,
    PALETTE_RHINE,
    apply_app_theme,
    build_shell_qss,
    get_palette,
)


def setUpModule():
    ensure_app()


class _FakeHTTPResp:
    def __init__(self, body: bytes, headers: dict[str, str]):
        self._buf = io.BytesIO(body)
        self.headers = headers

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SidecarAndDlcTests(unittest.TestCase):
    def test_dlc_manager_lists_rife_as_sole_optional_dlc_and_installs_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            mgr = DlcManager(app_dir)
            self.assertFalse(mgr.is_studio_media_installed())
            self.assertFalse(mgr.is_rife_installed())
            comps = mgr.list_components()
            self.assertEqual(len(comps), 1)
            self.assertEqual(comps[0].dlc_id, DlcManager.DLC_RIFE_INTERP)
            self.assertFalse(comps[0].installed)

            zpath = app_dir / "rife_test.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("tools/vs-rife/marker.txt", "ok")
            mgr.install_archive_file(DlcManager.DLC_RIFE_INTERP, zpath)
            self.assertTrue(mgr.is_rife_installed())

    def test_dlc_manager_download_rife_from_manifest_with_mirror_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            pkg_dir = app_dir / "resources" / "packaging"
            pkg_dir.mkdir(parents=True, exist_ok=True)
            f1_bytes = b"fake-dll-payload"
            f2_bytes = b"fake-flownet-param"
            manifest = {
                "schema_version": 1,
                "install_root": "tools/vs-rife",
                "packages": [
                    {
                        "id": "rife",
                        "url": "https://github.com/example/rife/librife_windows_x86-64.dll",
                        "archive_sha256": hashlib.sha256(f1_bytes).hexdigest(),
                        "files": [{"path": "librife_windows_x86-64.dll"}],
                    },
                    {
                        "id": "rife_model_param",
                        "url": "https://raw.githubusercontent.com/example/rife/flownet.param",
                        "archive_sha256": hashlib.sha256(f2_bytes).hexdigest(),
                        "files": [{"path": "models/rife-v4.6_ensembleFalse/flownet.param"}],
                    },
                ],
            }
            (pkg_dir / "vs-rife.json").write_text(json.dumps(manifest), encoding="utf-8")

            requested_urls: list[str] = []

            def fake_urlopen(req, timeout=60):
                url = req.full_url
                requested_urls.append(url)
                if url.startswith("https://gh-proxy.com/") and url.endswith(".dll"):
                    raise OSError("mirror timeout")
                payload = f1_bytes if url.endswith(".dll") else f2_bytes
                return _FakeHTTPResp(payload, {"Content-Length": str(len(payload))})

            events: list[tuple[int, str]] = []
            mgr = DlcManager(app_dir)
            with mock.patch("core.dlc_manager.urlrequest.urlopen", side_effect=fake_urlopen):
                out_dir = mgr.download_rife_from_manifest(
                    progress_cb=lambda pct, st: events.append((pct, st)),
                    use_mirror=True,
                )

            self.assertEqual(out_dir, (app_dir / "tools" / "vs-rife").resolve())
            self.assertTrue((out_dir / "librife_windows_x86-64.dll").is_file())
            self.assertTrue((out_dir / "models" / "rife-v4.6_ensembleFalse" / "flownet.param").is_file())
            self.assertTrue(mgr.is_rife_installed())
            self.assertIn("https://gh-proxy.com/https://github.com/example/rife/librife_windows_x86-64.dll", requested_urls)
            self.assertIn("https://github.com/example/rife/librife_windows_x86-64.dll", requested_urls)
            self.assertEqual(events[-1][0], 100)

    def test_sidecar_client_missing_binary_is_non_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = SidecarClient(tmp)
            self.assertIsNone(client.resolve_binary())
            self.assertFalse(client.start(timeout_s=0.5))
            st = client.fetch_status()
            self.assertFalse(st.running)
            self.assertIn("arkepass-sidecar.exe", st.error)

    def test_sidecar_fetch_status_parses_adb_fel_bundle_admin_and_zadig(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = SidecarClient(tmp)
            client._base_url = "http://127.0.0.1:18999"
            state_payload = {
                "is_admin": True,
                "busy": False,
                "adb": {"connected": True, "count": 1, "banner": "device::product=f1c", "err": "", "busy": False},
                "fel": {"connected": True, "soc": "Allwinner F1C200s", "nand": "W25N01GV (128 MiB)"},
                "bundle": {
                    "active_variant": "standard",
                    "variants": [{"id": "standard", "label": "标准手持版", "version": "v1.3.1"}],
                },
                "env": {"zadig_ok": True},
                "epm": {"connected": True, "serial": "EP-0203-ABCD", "sd_mounted": True},
                "sd": {"has_img": True, "summary": "epass-sdcard.img (52 MiB)", "disks": [{"label": "Disk 1", "number": 1}]},
                "store": {
                    "downloading": True,
                    "download_task": "维什戴尔EP",
                    "download_pct": 48,
                    "download_speed_kb": 1240,
                    "download_stage": "正在下载 pack.zip",
                },
            }
            with mock.patch.object(SidecarClient, "is_running", new_callable=mock.PropertyMock, return_value=True):
                with mock.patch.object(client, "_request_json", return_value=state_payload):
                    st = client.fetch_status()

            self.assertTrue(st.is_admin)
            self.assertTrue(st.adb_connected)
            self.assertEqual(st.adb_count, 1)
            self.assertEqual(st.adb_banner, "device::product=f1c")
            self.assertTrue(st.fel_connected)
            self.assertEqual(st.fel_soc_name, "Allwinner F1C200s")
            self.assertEqual(st.fel_nand_info, "W25N01GV (128 MiB)")
            self.assertEqual(st.bundle_active_variant, "standard")
            self.assertEqual(len(st.bundle_variants), 1)
            self.assertTrue(st.zadig_ok)
            self.assertTrue(st.sd_mounted)
            self.assertTrue(st.store_downloading)
            self.assertEqual(st.store_download_task, "维什戴尔EP")
            self.assertEqual(st.store_download_pct, 48)
            self.assertEqual(st.store_download_speed_kb, 1240)
            self.assertEqual(st.store_download_stage, "正在下载 pack.zip")

    def test_sidecar_extended_api_methods_and_file_ops(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            client = SidecarClient(tmp_dir)
            client._base_url = "http://127.0.0.1:18999"

            json_calls: list[tuple[str, str, object]] = []
            upload_calls: list[tuple[str, str, dict | None]] = []

            def fake_json(method, path, payload=None, timeout_s=10.0):
                json_calls.append((method, path, payload))
                if path == "/api/themes/list":
                    return {"ok": True, "store_loaded": False, "themes": [{"id": "prts", "index": 1, "name": "PRTS"}]}
                if path == "/api/themes/refresh":
                    return {
                        "ok": True,
                        "store_loaded": True,
                        "themes": [
                            {"id": "prts", "index": 1, "name": "PRTS", "builtin": True},
                            {"id": "community_demo", "index": 10, "name": "社区演示", "is_store_theme": True, "ready": False},
                        ],
                    }
                if path.startswith("/api/files/list?"):
                    return {
                        "ok": True,
                        "drive": "1:",
                        "path": "1:/assets",
                        "sd_mounted": True,
                        "entries": [{"name": "amiya", "path": "1:/assets/amiya", "is_dir": True, "protected": False}],
                    }
                return {"ok": True}

            def fake_upload(path, field_name, file_path, extra_fields=None, timeout_s=60.0):
                upload_calls.append((path, field_name, extra_fields))
                return {"ok": True, "path": path}

            dummy_file = tmp_dir / "demo.zip"
            dummy_file.write_bytes(b"PK\x03\x04demo")

            with mock.patch.object(client, "_request_json", side_effect=fake_json):
                with mock.patch.object(client, "_upload_multipart", side_effect=fake_upload):
                    client.adb_kick_fel()
                    client.open_zadig()
                    client.select_fw_variant("b01")
                    client.download_cloud_firmware(variant="standard", part="sd")
                    client.upload_pkg_file(dummy_file)
                    client.sd_elevate()
                    client.import_custom_theme_zip(dummy_file, select_for_flash=True)
                    themes = client.list_cloud_themes(refresh_if_needed=True)
                    fl_ex = client.list_device_files_ex("1:/assets")
                    client.mkdir_device("1:/assets", "new_op")
                    client.mkdir_device("1:/legacy_dir")
                    client.open_mtp_explorer()

            self.assertIn(("POST", "/api/adb/kick-fel", {}), json_calls)
            self.assertIn(("POST", "/api/tools/zadig", {}), json_calls)
            self.assertIn(("POST", "/api/fw/select-variant", {"id": "b01"}), json_calls)
            self.assertIn(("POST", "/api/update/download-fw", {"variant": "standard", "part": "sd"}), json_calls)
            self.assertIn(("POST", "/api/sd/elevate", {}), json_calls)
            self.assertIn(("POST", "/api/files/mkdir", {"dir": "1:/assets", "name": "new_op"}), json_calls)
            self.assertIn(("POST", "/api/files/mkdir", {"path": "1:/legacy_dir"}), json_calls)
            self.assertIn(("POST", "/api/mtp/open-explorer", {}), json_calls)
            self.assertIn(("/api/upload/pkg", "file", None), upload_calls)
            self.assertIn(("/api/themes/import", "file", {"select_for_flash": "true"}), upload_calls)
            self.assertEqual(len(themes), 2)
            self.assertEqual(fl_ex["drive"], "1:")
            self.assertTrue(fl_ex["sd_mounted"])

            # 新增的干员下载与缓存清理接口
            extra_calls: list[tuple[str, str, object]] = []
            with mock.patch.object(
                client,
                "_request_json",
                side_effect=lambda m, p, payload=None, timeout_s=10.0: extra_calls.append((m, p, payload)) or {"ok": True},
            ):
                client.download_cloud_operator("op_wisadel")
                client.clear_operator_cache()
                client.clear_firmware_cache(keep_latest=True)
            self.assertEqual(
                extra_calls,
                [
                    ("POST", "/api/store/operators/download", {"id": "op_wisadel"}),
                    ("POST", "/api/store/operators/clear-cache", {}),
                    ("POST", "/api/update/clear-cache", {"keep_latest": True}),
                ],
            )

            # 下载文件与缩略图拉取
            save_dest = tmp_dir / "out" / "epconfig.json"
            with mock.patch.object(client, "_request_bytes", side_effect=[b'{"ok":true}', b"\x89PNG\r\n"]):
                written = client.download_device_file("1:/assets/amiya/epconfig.json", save_dest)
                thumb = client.fetch_file_thumb("/api/files/thumb?path=1:/assets/amiya")
            self.assertEqual(written, 11)
            self.assertEqual(save_dest.read_bytes(), b'{"ok":true}')
            self.assertEqual(thumb, b"\x89PNG\r\n")

            # 官方 6 套默认兜底主题索引严格对齐 client.ts
            with mock.patch.object(client, "_request_json", side_effect=RuntimeError("offline")):
                fallback = client.list_cloud_themes()
            idx_map = {t["id"]: t["index"] for t in fallback}
            self.assertEqual(idx_map, {"prts": 1, "rhine": 0, "endfield": 2, "starrail": 3, "zzz": 4, "genshin": 5})

    def test_probe_devices_and_batch_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = SidecarClient(tmp)
            calls: list[tuple[str, str, object]] = []

            def fake_req(method, path, payload=None, timeout_s=10.0):
                calls.append((method, path, payload))
                return {"ok": True, "path": path}

            with mock.patch.object(client, "_request_json", side_effect=fake_req):
                res = client.probe_devices(timeout_s=5.0)
                client.probe_epm(quiet=False, timeout_s=6.0)
                client.clear_logs()
                client.batch_config({"pre_board_rev": 3, "pre_screen": 0, "pre_theme_id": "prts", "pre_ui_theme": 1})
                client.batch_toggle()
                client.batch_single()
                client.batch_reset_count()

            self.assertTrue(res.get("ok"))
            self.assertEqual(
                calls,
                [
                    ("POST", "/api/probe-all", {}),
                    ("POST", "/api/epm/probe", {"quiet": False}),
                    ("POST", "/api/logs/clear", {}),
                    ("POST", "/api/batch/config", {"pre_board_rev": 3, "pre_screen": 0, "pre_theme_id": "prts", "pre_ui_theme": 1}),
                    ("POST", "/api/batch/toggle", {}),
                    ("POST", "/api/batch/single", {}),
                    ("POST", "/api/batch/reset-count", {}),
                ],
            )

    def test_flash_log_filter_isolates_flash_lines_from_unrelated_logs(self):
        from gui.pages.firmware_flash_page import FirmwareFlashPage

        allowed = [
            "[FEL] 检测到 Allwinner F1C200s",
            "[ADB] 发送 reboot:efex 踢进 FEL",
            "[OTA] 写入 Slot B 校验通过",
            "[批量] 第 3 台烧录完成",
            "[TF] 正在写入 epass-sdcard.img 镜像",
            "[写卡] TF 卡校验完成",
            "[刷机] RFJ1 预配置已写入 SPI-NAND",
            "[固件] 已加载标准版固件",
            "[主题] 预置主题 prts 就绪",
            "[Zadig] 启动 WinUSB 驱动安装工具",
            "xfel spinand write 0x0 ok",
            "当前运行槽位已固化",
        ]
        for line in allowed:
            self.assertTrue(FirmwareFlashPage._is_flash_log_line(line), f"should keep: {line}")

        blocked = [
            "[拓竹云] 登录态检查完成",
            "[云端干员库] 已缓存 215 名干员",
            "[云端应用商店] 索引已最新",
            "[MTP] 未检测到 MTP 设备",
            "[RNDIS] 192.168.7.1 离线",
            "[自动校时] 已同步 UTC+8",
            "反向网络隧道未启用",
            "",
        ]
        for line in blocked:
            self.assertFalse(FirmwareFlashPage._is_flash_log_line(line), f"should filter: {line}")

    def test_fetch_screen_frame_parses_headers_and_handles_501(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = SidecarClient(tmp)
            client._base_url = "http://127.0.0.1:18999"
            raw_px = bytes([0x1F, 0x00, 0xE0, 0x07, 0x00, 0xF8, 0xFF, 0xFF])
            fake_resp = _FakeHTTPResp(
                raw_px,
                {
                    "X-Frame-Width": "2",
                    "X-Frame-Height": "2",
                    "X-Frame-Format": "rgb565le",
                    "X-Frame-Seq": "19",
                },
            )
            with mock.patch("core.sidecar_client.urlrequest.urlopen", return_value=fake_resp) as m_open:
                w, h, seq, data = client.fetch_screen_frame(180, 320, timeout_s=3.0)
                req_url = m_open.call_args[0][0].full_url
                self.assertIn("/api/epm/screen_frame?w=180&h=320", req_url)

            self.assertEqual((w, h, seq), (2, 2, 19))
            self.assertEqual(data, raw_px)

            err501 = urlerror.HTTPError(
                "http://127.0.0.1:18999/api/epm/screen_frame",
                501,
                "Not Implemented",
                {},
                io.BytesIO(b"unsupported"),
            )
            with mock.patch("core.sidecar_client.urlrequest.urlopen", side_effect=err501):
                with self.assertRaises(ScreenFrameUnsupportedError):
                    client.fetch_screen_frame()

    def test_design_theme_defaults_to_prts_and_switches_to_rhine(self):
        pal_prts = apply_app_theme("prts")
        self.assertEqual(pal_prts, PALETTE_PRTS)
        self.assertTrue(pal_prts.is_dark)

        pal_rhine = apply_app_theme("rhine")
        self.assertEqual(pal_rhine, PALETTE_RHINE)
        self.assertFalse(pal_rhine.is_dark)

        qss_rhine = build_shell_qss(pal_rhine)
        self.assertNotIn("QCheckBox::indicator", qss_rhine)
        self.assertNotIn("QComboBox::drop-down", qss_rhine)
        self.assertIn("QWidget#ark_root QPlainTextEdit.ark-term", qss_rhine)
        self.assertIn("QWidget#studio_config_container QLabel", qss_rhine)
        self.assertIn(PALETTE_RHINE.term_text, qss_rhine)

        apply_app_theme("prts")
        self.assertEqual(get_palette(), PALETTE_PRTS)

    @staticmethod
    def _build_synthetic_mp4(fourcc: bytes, width: int, height: int) -> bytes:
        def _box(btype: bytes, payload: bytes) -> bytes:
            return struct.pack(">I4s", 8 + len(payload), btype) + payload

        # VisualSampleEntry: 6 reserved + 2 data_ref_idx + 16 predef/reserved + 2 width + 2 height + 50 tail = 78 bytes
        sample_payload = (
            b"\x00" * 6
            + struct.pack(">H", 1)
            + b"\x00" * 16
            + struct.pack(">HH", width, height)
            + b"\x00" * 50
        )
        sample_entry = _box(fourcc, sample_payload)
        stsd_payload = struct.pack(">II", 0, 1) + sample_entry
        stsd = _box(b"stsd", stsd_payload)
        moov = _box(b"moov", _box(b"trak", _box(b"mdia", _box(b"minf", _box(b"stbl", stsd)))))
        ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isommp41")
        return ftyp + moov

    def test_operator_compat_mp4_probe_and_hevc_auto_transcode(self):
        from core.operator_compat import (
            ensure_f1c_compatible_operator_zip,
            inspect_operator_zip_codecs,
            resolve_operator_cache_zip,
            resolve_sidecar_cache_dirs,
            sanitize_op_id,
        )

        self.assertEqual(sanitize_op_id("  a/b\\c..d "), "a_b_c_d")
        self.assertEqual(sanitize_op_id(""), "unknown")
        cdirs = resolve_sidecar_cache_dirs()
        self.assertEqual(set(cdirs.keys()), {"operators", "firmware", "updates", "apps"})
        self.assertTrue(str(resolve_operator_cache_zip("op_demo")).endswith("pack.zip"))

        avc_mp4 = self._build_synthetic_mp4(b"avc1", 360, 640)
        hevc_mp4 = self._build_synthetic_mp4(b"hvc1", 720, 1280)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. 原生 H.264 ZIP -> all_compatible=True，不触发转码
            z_ok = root / "ok_pack.zip"
            with zipfile.ZipFile(z_ok, "w") as zf:
                zf.writestr("epconfig.json", '{"name":"阿米娅"}')
                zf.writestr("loop.mp4", avc_mp4)
            rep_ok = inspect_operator_zip_codecs(z_ok, ffprobe_path="")
            self.assertTrue(rep_ok.all_compatible)
            self.assertFalse(rep_ok.needs_transcode)
            self.assertEqual(len(rep_ok.videos), 1)
            self.assertEqual(rep_ok.videos[0].codec, "avc1")
            self.assertEqual((rep_ok.videos[0].width, rep_ok.videos[0].height), (360, 640))

            with mock.patch("core.operator_compat.find_ffmpeg_binaries", return_value=("", "")):
                changed, rep2, msg = ensure_f1c_compatible_operator_zip(z_ok)
            self.assertFalse(changed)
            self.assertTrue(rep2.all_compatible)
            self.assertIn("原生兼容", msg)

            # 2. 含 HEVC (hvc1) ZIP -> needs_transcode=True；无 ffmpeg 时给出中文错误
            z_hevc = root / "pack.zip"
            with zipfile.ZipFile(z_hevc, "w") as zf:
                zf.writestr("epconfig.json", '{"name":"维什戴尔EP"}')
                zf.writestr("icon.png", b"\x89PNG_ICON")
                zf.writestr("marks/logo.png", b"\x89PNG_LOGO")
                zf.writestr("intro.mp4", hevc_mp4)
                zf.writestr("loop.mp4", avc_mp4)

            rep_bad = inspect_operator_zip_codecs(z_hevc, ffprobe_path="")
            self.assertFalse(rep_bad.all_compatible)
            self.assertTrue(rep_bad.needs_transcode)
            by_name = {v.entry_name: v for v in rep_bad.videos}
            self.assertFalse(by_name["intro.mp4"].compatible)
            self.assertEqual(by_name["intro.mp4"].codec, "hvc1")
            self.assertTrue(by_name["loop.mp4"].compatible)

            with mock.patch("core.operator_compat.find_ffmpeg_binaries", return_value=("", "")):
                with self.assertRaises(RuntimeError) as ctx:
                    ensure_f1c_compatible_operator_zip(z_hevc)
                self.assertIn("ffmpeg", str(ctx.exception))

            # 3. Mock ffmpeg 转码：仅转码 intro.mp4，保留 epconfig.json / icon.png / marks/logo.png 与 loop.mp4
            ffmpeg_cmds: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                ffmpeg_cmds.append(list(cmd))
                Path(cmd[-1]).write_bytes(avc_mp4)
                return mock.Mock(returncode=0, stdout="", stderr="")

            progress_events: list[tuple[int, str]] = []
            with mock.patch("core.operator_compat.find_ffmpeg_binaries", return_value=("C:/fake/ffmpeg.exe", "")):
                with mock.patch("core.operator_compat.subprocess.run", side_effect=fake_run):
                    changed, _rep, msg = ensure_f1c_compatible_operator_zip(
                        z_hevc,
                        on_progress=lambda p, m: progress_events.append((p, m)),
                    )

            self.assertTrue(changed)
            self.assertIn("H.264", msg)
            self.assertEqual(len(ffmpeg_cmds), 1)
            self.assertIn("libx264", ffmpeg_cmds[0])
            self.assertIn("yuv420p", ffmpeg_cmds[0])
            self.assertEqual(progress_events[-1][0], 100)

            # 验证原子写回后的 pack.zip 保留全部非视频资源且所有 MP4 均已兼容
            with zipfile.ZipFile(z_hevc, "r") as zf:
                self.assertEqual(zf.read("epconfig.json"), '{"name":"维什戴尔EP"}'.encode("utf-8"))
                self.assertEqual(zf.read("icon.png"), b"\x89PNG_ICON")
                self.assertEqual(zf.read("marks/logo.png"), b"\x89PNG_LOGO")
            rep_after = inspect_operator_zip_codecs(z_hevc, ffprobe_path="")
            self.assertTrue(rep_after.all_compatible)
            self.assertFalse(rep_after.needs_transcode)

    def test_operator_transfer_dialog_lifecycle_and_states(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QKeyEvent
        from gui.widgets.operator_transfer_dialog import OperatorTransferDialog

        dlg = OperatorTransferDialog(
            item={"id": "op_wisadel", "name": "维什戴尔", "faction": "罗德岛", "author": "社区", "size": 12 * 1024 * 1024},
            to_sd=False,
        )
        try:
            dlg.show()
            self.assertEqual(dlg.windowModality(), Qt.WindowModality.WindowModal)
            self.assertEqual(dlg.lbl_op_name.text(), "维什戴尔")
            self.assertIn("板载 Flash", dlg.lbl_target_pill.text())
            self.assertEqual(dlg.lbl_codec_badge.text(), "待体检")
            self.assertFalse(dlg.btn_background.isHidden())
            for btn in (dlg.btn_background, dlg.btn_retry, dlg.btn_close, dlg.btn_done):
                self.assertFalse(btn.autoDefault())

            # 传输中按 Esc 不应关闭弹窗
            esc_evt = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
            dlg.keyPressEvent(esc_evt)
            self.assertTrue(dlg.isVisible())

            # 点击后台运行切换为 NonModal 并隐藏
            dlg.btn_background.click()
            self.assertEqual(dlg.windowModality(), Qt.WindowModality.NonModal)
            self.assertFalse(dlg.isVisible())

            dlg.set_progress(1, 20, "正在下载... 48% (1240 KB/s)")
            self.assertEqual(dlg.progress_bar.value(), 20)
            self.assertIn("1/4", dlg.lbl_stage_title.text())

            dlg.set_codec_badge("HEVC → 自动转码 H.264", "warn")
            self.assertEqual(dlg.lbl_codec_badge.text(), "HEVC → 自动转码 H.264")
            self.assertEqual(dlg.lbl_codec_badge.property("class"), "op-pill-warn")

            dlg.mark_failed("测试网络超时")
            self.assertTrue(dlg.isVisible())
            self.assertEqual(dlg.windowModality(), Qt.WindowModality.WindowModal)
            self.assertTrue(dlg.btn_background.isHidden())
            self.assertFalse(dlg.btn_retry.isHidden())
            self.assertFalse(dlg.btn_close.isHidden())
            self.assertIn("测试网络超时", dlg.lbl_result.text())

            dlg.reset_for_retry()
            self.assertFalse(dlg.btn_background.isHidden())
            self.assertTrue(dlg.btn_retry.isHidden())
            self.assertEqual(dlg.lbl_codec_badge.text(), "待体检")

            dlg.mark_finished("已推送干员「维什戴尔」至 板载 Flash (1:/assets)")
            self.assertTrue(dlg.isVisible())
            self.assertTrue(dlg.btn_done.isVisible())
            self.assertFalse(dlg.btn_done.autoDefault())
            self.assertEqual(dlg.windowModality(), Qt.WindowModality.WindowModal)
            self.assertEqual(dlg.progress_bar.value(), 100)
            self.assertTrue(dlg.btn_background.isHidden())
            self.assertIn("4/4", dlg.lbl_stage_title.text())
            self.assertNotEqual(dlg.lbl_detail.text(), dlg.lbl_result.text())

            # 只有用户亲手点击「完成」按钮才关闭
            dlg.btn_done.click()
            self.assertFalse(dlg.isVisible())
        finally:
            dlg.close()

    def test_epconfig_12_templates_480x854_alter_name_and_validator(self):
        from config.epconfig import (
            ArknightsOverlayOptions,
            EPConfig,
            ImageOverlayOptions,
            Overlay,
            OverlayType,
            PassProfileOverlayOptions,
            ScreenType,
        )
        from core.validator import EPConfigValidator

        # 1. ScreenType.S480x854 与默认正序 barcode_text
        self.assertEqual(ScreenType.S480x854.value, "480x854")
        self.assertEqual(ScreenType.from_string("480x854"), ScreenType.S480x854)
        self.assertEqual(ArknightsOverlayOptions().barcode_text, "ARKNIGHTS - UNK0")

        # 2. 异格干员名称拆分与合成（对齐固件 opinfo.c:ark_split_alter_name）
        self.assertEqual(
            ArknightsOverlayOptions.split_alter_name("LAPPLAND THE DECADENZA"),
            ("LAPPLAND", "THE DECADENZA"),
        )
        self.assertEqual(
            ArknightsOverlayOptions.split_alter_name("LAPPLAND|THE DECADENZA"),
            ("LAPPLAND", "THE DECADENZA"),
        )
        self.assertEqual(
            ArknightsOverlayOptions.split_alter_name("SPECTER|UNCHAINED"),
            ("SPECTER", "UNCHAINED"),
        )
        self.assertEqual(ArknightsOverlayOptions.split_alter_name("AMIYA"), ("AMIYA", ""))
        self.assertEqual(
            ArknightsOverlayOptions.compose_alter_name("LAPPLAND", "THE DECADENZA"),
            "LAPPLAND THE DECADENZA",
        )
        self.assertEqual(
            ArknightsOverlayOptions.compose_alter_name("SPECTER", "UNCHAINED"),
            "SPECTER|UNCHAINED",
        )
        self.assertEqual(
            ArknightsOverlayOptions.compose_alter_name("AMIYA", ""),
            "AMIYA",
        )

        # 3. endfield (含 opaque_panel=True) 序列化/反序列化，且 arknights 不输出 opaque_panel
        cfg_ef = EPConfig(
            screen=ScreenType.S480x854,
            overlay=Overlay(
                type=OverlayType.ENDFIELD,
                arknights_options=ArknightsOverlayOptions(
                    operator_name="PERLICA",
                    operator_code="ENDFIELD - 01",
                    barcode_text="",
                    opaque_panel=True,
                ),
            ),
        )
        cfg_ef.loop.file = "loop.mp4"
        ef_dict = cfg_ef.to_dict()
        self.assertEqual(ef_dict["screen"], "480x854")
        self.assertEqual(ef_dict["overlay"]["type"], "endfield")
        self.assertTrue(ef_dict["overlay"]["options"]["opaque_panel"])
        ef_rt = EPConfig.from_dict(ef_dict)
        self.assertEqual(ef_rt.screen, ScreenType.S480x854)
        self.assertEqual(ef_rt.overlay.type, OverlayType.ENDFIELD)
        self.assertTrue(ef_rt.overlay.arknights_options.opaque_panel)
        val = EPConfigValidator()
        val.validate_config(ef_rt)
        self.assertFalse(val.has_errors(), [str(e) for e in val.get_errors()])

        cfg_ak = EPConfig(
            overlay=Overlay(
                type=OverlayType.ARKNIGHTS,
                arknights_options=ArknightsOverlayOptions(opaque_panel=True),
            )
        )
        self.assertNotIn("opaque_panel", cfg_ak.to_dict()["overlay"]["options"])

        # 4. 多二游通行证 7 套模板全部 13 字段序列化/反序列化与校验
        for ov_type in (
            OverlayType.STARRAIL,
            OverlayType.GENSHIN,
            OverlayType.ZZZ,
            OverlayType.WUWA,
            OverlayType.BANGDREAM,
            OverlayType.MANOSABA,
            OverlayType.DANGANRONPA_V3,
            OverlayType.EVA,
        ):
            prof = PassProfileOverlayOptions(
                appear_time=150000,
                name="流萤",
                alias="FIREFLY",
                group="星核猎手",
                role="毁灭 · 火",
                tag="SAM",
                code="SH-04",
                quote="我将，点燃星海！",
                detail="格拉默铁骑",
                rating=5,
                color="#FF6B4A",
                icon="my_icon.png",
                logo="my_logo.png",
            )
            cfg_p = EPConfig(
                overlay=Overlay(type=ov_type, profile_options=prof),
            )
            cfg_p.loop.file = "loop.mp4"
            raw = cfg_p.to_dict(normalize_paths=False)
            norm = cfg_p.to_dict(normalize_paths=True)
            self.assertEqual(raw["overlay"]["type"], ov_type.value)
            self.assertEqual(norm["overlay"]["options"]["icon"], "pass_icon.png")
            self.assertEqual(norm["overlay"]["options"]["logo"], "pass_logo.png")
            rt = EPConfig.from_dict(raw)
            self.assertEqual(rt.overlay.type, ov_type)
            self.assertEqual(rt.overlay.profile_options, prof)
            v = EPConfigValidator()
            v.validate_config(rt)
            self.assertFalse(v.has_errors(), [str(e) for e in v.get_errors()])

        # 5. bluearchive 复用 image_options
        cfg_ba = EPConfig(
            overlay=Overlay(
                type=OverlayType.BLUEARCHIVE,
                image_options=ImageOverlayOptions(appear_time=120000, duration=0, image="ba.png"),
            )
        )
        cfg_ba.loop.file = "loop.mp4"
        ba_rt = EPConfig.from_dict(cfg_ba.to_dict())
        self.assertEqual(ba_rt.overlay.type, OverlayType.BLUEARCHIVE)
        self.assertEqual(ba_rt.overlay.image_options.image, "ba.png")

    def test_config_panel_fluent2_sections_persistent_bar_and_12_templates(self):
        from config.epconfig import (
            ArknightsOverlayOptions,
            EPConfig,
            Overlay,
            OverlayType,
        )
        from gui.widgets.config_panel import ConfigPanel

        panel = ConfigPanel()
        try:
            panel.show()
            cfg = EPConfig()
            panel.set_config(cfg, "")

            # 1. 4 项 SegmentedWidget 模拟传 bool 参数切换，且底部常驻操作栏在所有 4 页均可见
            for idx, key in enumerate(("basic", "video", "transition", "overlay")):
                panel.section_seg.items[key].itemClicked.emit(True)
                self.assertEqual(panel.section_stack.currentIndex(), idx)
                self.assertFalse(panel.actions_bar.isHidden())
                self.assertFalse(panel.btn_validate.isHidden())
                self.assertFalse(panel.btn_export.isHidden())
                self.assertFalse(panel.btn_remote_upload.isHidden())

            # 2. 模板切换联动与异格双输入框写回
            self.assertEqual(panel.combo_overlay_type.count(), 13)

            idx_ak = panel.combo_overlay_type.findData("arknights")
            panel.combo_overlay_type.setCurrentIndex(idx_ak)
            self.assertEqual(panel.overlay_stack.currentIndex(), 1)
            self.assertTrue(panel.chk_ark_opaque_panel.isHidden())

            panel.edit_ark_name.setText("LAPPLAND")
            panel.edit_ark_epithet.setText("THE DECADENZA")
            panel.edit_ark_code.setText("ARKNIGHTS - SR04")
            panel.btn_sync_barcode.click()
            self.assertEqual(panel.edit_ark_barcode.text(), "ARKNIGHTS - SR04")
            self.assertEqual(cfg.overlay.arknights_options.operator_name, "LAPPLAND THE DECADENZA")
            self.assertEqual(cfg.overlay.arknights_options.barcode_text, "ARKNIGHTS - SR04")

            panel.edit_ark_name.setText("SPECTER")
            panel.edit_ark_epithet.setText("UNCHAINED")
            self.assertEqual(cfg.overlay.arknights_options.operator_name, "SPECTER|UNCHAINED")

            # 3. 切到 endfield 显示 opaque_panel 开关并写回
            idx_ef = panel.combo_overlay_type.findData("endfield")
            panel.combo_overlay_type.setCurrentIndex(idx_ef)
            self.assertEqual(panel.overlay_stack.currentIndex(), 1)
            self.assertFalse(panel.chk_ark_opaque_panel.isHidden())
            panel.chk_ark_opaque_panel.setChecked(True)
            self.assertTrue(cfg.overlay.arknights_options.opaque_panel)

            # 4. 切到 starrail 展示 13 字段通用通行证表单并写回
            idx_sr = panel.combo_overlay_type.findData("starrail")
            panel.combo_overlay_type.setCurrentIndex(idx_sr)
            self.assertEqual(panel.overlay_stack.currentIndex(), 3)
            self.assertTrue(panel.chk_ark_opaque_panel.isHidden())
            panel.edit_prof_name.setText("黄泉")
            panel.edit_prof_alias.setText("ACHERON")
            panel.edit_prof_group.setText("巡海游侠")
            panel.edit_prof_role.setText("虚无 · 雷")
            panel.edit_prof_tag.setText("雷电忘川守")
            panel.edit_prof_code.setText("SR-21")
            panel.edit_prof_quote.setText("我为逝者哀哭")
            panel.edit_prof_detail.setPlainText("自灭者")
            panel.spin_prof_rating.setValue(5)
            panel.edit_prof_color.setText("#8B5CF6")
            self.assertEqual(cfg.overlay.type, OverlayType.STARRAIL)
            self.assertEqual(cfg.overlay.profile_options.name, "黄泉")
            self.assertEqual(cfg.overlay.profile_options.alias, "ACHERON")
            self.assertEqual(cfg.overlay.profile_options.rating, 5)
            self.assertEqual(cfg.overlay.profile_options.color, "#8B5CF6")

            # 5. 切到 image / bluearchive / none
            panel.combo_overlay_type.setCurrentIndex(panel.combo_overlay_type.findData("image"))
            self.assertEqual(panel.overlay_stack.currentIndex(), 2)
            panel.combo_overlay_type.setCurrentIndex(panel.combo_overlay_type.findData("bluearchive"))
            self.assertEqual(panel.overlay_stack.currentIndex(), 2)
            panel.combo_overlay_type.setCurrentIndex(panel.combo_overlay_type.findData("none"))
            self.assertEqual(panel.overlay_stack.currentIndex(), 0)
            self.assertTrue(panel.overlay_stack.isHidden())

            # 6. 加载已含异格名称的配置时自动拆填双输入框
            cfg2 = EPConfig(
                overlay=Overlay(
                    type=OverlayType.ARKNIGHTS,
                    arknights_options=ArknightsOverlayOptions(operator_name="LAPPLAND|THE DECADENZA"),
                )
            )
            panel.set_config(cfg2, "")
            self.assertEqual(panel.edit_ark_name.text(), "LAPPLAND")
            self.assertEqual(panel.edit_ark_epithet.text(), "THE DECADENZA")
        finally:
            panel.close()

    def test_extract_operator_zip_to_workdir_nested_and_zipslip(self):
        from core.operator_compat import extract_operator_zip_to_workdir

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. 嵌套子目录 + __MACOSX 噪声
            nested_zip = root / "nested.zip"
            with zipfile.ZipFile(nested_zip, "w") as zf:
                zf.writestr("__MACOSX/pack/._epconfig.json", b"noise")
                zf.writestr("community_pkg/lappland/epconfig.json", '{"version": 2, "name": "荒芜拉普兰德"}')
                zf.writestr("community_pkg/lappland/loop.mp4", b"fake-mp4")

            op_dir = extract_operator_zip_to_workdir(nested_zip, root / "work_nested")
            self.assertEqual(op_dir.name, "lappland")
            self.assertTrue((op_dir / "epconfig.json").is_file())
            self.assertTrue((op_dir / "loop.mp4").is_file())

            # 2. 根目录直接放 epconfig.json
            flat_zip = root / "flat.zip"
            with zipfile.ZipFile(flat_zip, "w") as zf:
                zf.writestr("epconfig.json", '{"version": 2, "name": "阿米娅"}')
            op_dir_flat = extract_operator_zip_to_workdir(flat_zip, root / "work_flat")
            self.assertEqual(op_dir_flat, (root / "work_flat").resolve())

            # 3. Zip Slip 路径穿越必须拒绝
            evil_zip = root / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "bad")
            with self.assertRaises(ValueError):
                extract_operator_zip_to_workdir(evil_zip, root / "work_evil")


class MainWindowV3NavigationTests(unittest.TestCase):
    def test_main_window_5_pages_flash_alignment_and_dual_view_file_manager(self):
        from PyQt6.QtWidgets import QPushButton
        from qfluentwidgets import CheckBox, ComboBox, ProgressBar, PushButton, SwitchButton, TableWidget

        from gui.main_window import MainWindow
        from gui.pages import SettingsPage

        apply_app_theme("prts")
        win = MainWindow()
        try:
            self.assertEqual(win._active_theme_id, "prts")
            self.assertEqual(len(win._nav_buttons), 5)
            self.assertIsInstance(win._settings_page, SettingsPage)
            self.assertEqual(win.page_stack.count(), 5)
            self.assertEqual(win.page_stack.currentWidget(), win._device_hub_page)
            self.assertEqual(win.header_bar.height(), 44)
            self.assertEqual(win.sidebar.width(), 208)

            # 01 设备中心：多设备下拉列表与 Flash 进度条
            self.assertFalse(hasattr(win._device_hub_page, "lbl_canvas"))
            self.assertIsInstance(win._device_hub_page.cmb_devices, ComboBox)
            self.assertIsInstance(win._device_hub_page.bar_flash, ProgressBar)

            rich_st = SidecarStatus(
                running=True,
                is_admin=False,
                epm_connected=True,
                epm_serial="EP-0203-1D1D0A10",
                epm_devices=(
                    {"id": "dev1", "serial": "EP-0203-1D1D0A10", "active": True},
                    {"id": "dev2", "serial": "EP-0203-2222BBBB", "active": False},
                ),
                adb_connected=True,
                adb_count=1,
                adb_banner="suniv-android-adb",
                fel_connected=True,
                fel_soc_name="Allwinner F1C200s",
                fel_nand_info="W25N01GV 128MiB",
                active_slot="A",
                ota_confirmed=True,
                fw_version="ArkEPass-RTOS v1.3.1",
                flash_free_mb=40.0,
                flash_total_mb=100.0,
                sd_mounted=True,
                has_fw=True,
                fw_summary="epass-universal.epu (v1.3.1)",
                bundle_active_variant="standard",
                bundle_variants=(
                    {"id": "standard", "label": "标准手持版", "version": "v1.3.1"},
                    {"id": "b01", "label": "B0.1 大屏版", "version": "v1.3.1"},
                ),
                zadig_ok=True,
                has_sd_img=True,
                sd_summary="epass-sdcard.img (52 MiB)",
                busy=True,
                progress_pct=55,
                progress_stage="推送干员素材...",
                batch_running=True,
                batch_ok=12,
                batch_fail=1,
                batch_status="等待下一台 FEL 设备...",
            )
            win._device_hub_page._apply_status(rich_st)
            self.assertEqual(win._device_hub_page.cmb_devices.count(), 2)
            self.assertEqual(win._device_hub_page.bar_flash.value(), 60)
            self.assertIn("2 台 EPM", win.pill_epm.text())

            # 03 固件与刷机：验证 5 板型、5 屏幕 + swap_br 自动联动、3 启动落点、主题索引映射、变体条、ADB/Zadig/SD 提权
            win._on_sidebar_firmware()
            fp = win._firmware_flash_page
            self.assertEqual(fp.mode_stack.count(), 4)
            self.assertEqual([fp.cmb_board.itemData(i) for i in range(fp.cmb_board.count())], [3, 2, 1, 0, 4])
            self.assertEqual([fp.cmb_screen.itemData(i) for i in range(fp.cmb_screen.count())], [0, 1, 2, 5, 6])
            self.assertEqual([fp.cmb_boot.itemData(i) for i in range(fp.cmb_boot.count())], [1, 0, 2])
            self.assertTrue(default_swap_br_for_screen(0))
            self.assertTrue(default_swap_br_for_screen(6))
            self.assertFalse(default_swap_br_for_screen(1))
            self.assertFalse(default_swap_br_for_screen(2))
            self.assertFalse(default_swap_br_for_screen(5))

            # 默认老五屏 (0) 应自动勾选 swap_br
            self.assertTrue(fp.chk_swap_br.isChecked())
            # 切到 HSD 屏 (1) 自动取消 swap_br
            fp.cmb_screen.setCurrentIndex(1)
            self.assertFalse(fp.chk_swap_br.isChecked())
            # 切到 B0.1 (rev=4) 自动切换屏幕为 lcd10 (6) 且自动勾选 swap_br
            fp.cmb_board.setCurrentIndex(4)
            self.assertEqual(fp.cmb_screen.currentData(), 6)
            self.assertTrue(fp.chk_swap_br.isChecked())

            # 验证 6 套主题索引严格对齐 client.ts
            theme_idx_in_ui = {fp.cmb_theme.itemData(i)[0]: fp.cmb_theme.itemData(i)[1] for i in range(fp.cmb_theme.count())}
            self.assertEqual(theme_idx_in_ui, OFFICIAL_THEME_INDEX_MAP)

            # 动态加载含自定义主题的列表并自动选中
            fp._apply_theme_list(
                [
                    {"id": "prts", "index": 1, "name": "明日方舟 PRTS", "builtin": True, "ready": True},
                    {"id": "my_custom", "index": 99, "name": "我的定制主题", "is_custom": True, "ready": True},
                ],
                "my_custom",
            )
            self.assertEqual(fp.cmb_theme.currentData()[0], "my_custom")
            self.assertIn("[自定义]", fp.cmb_theme.currentText())

            # 验证变体条、FEL 硬件信息、ADB 胶囊与非管理员提权按钮显示
            self.assertFalse(fp.variant_bar_host.isHidden())
            self.assertIn("Allwinner F1C200s", fp.lbl_fel_detail.text())
            self.assertIn("W25N01GV", fp.lbl_fel_detail.text())
            self.assertIn("suniv-android-adb", fp.lbl_adb_status.text())
            self.assertFalse(fp.btn_sd_elevate.isHidden())
            self.assertIn("epass-sdcard.img", fp.lbl_sd_summary.text())

            # 管理员状态下隐藏提权按钮
            fp.apply_sidecar_status(SidecarStatus(running=True, is_admin=True))
            self.assertTrue(fp.btn_sd_elevate.isHidden())

            # 验证模式切换条第 2 项标题明确包含 ADB，以及双固件与双 TF 镜像下载按钮参数
            self.assertEqual(fp.mode_seg.items["fel"].text(), "USB FEL / ADB 烧录")
            self.assertIn("ADB", fp.mode_seg.items["fel"].text())
            self.assertTrue(hasattr(fp, "btn_download_b01"))
            self.assertTrue(hasattr(fp, "btn_dl_sd"))
            self.assertTrue(hasattr(fp, "btn_dl_sd_b01"))
            self.assertEqual(fp.btn_check_upd.height(), 32)
            self.assertEqual(fp.btn_download_b01.height(), 32)
            self.assertEqual(fp.btn_pick_fw.height(), 32)

            dl_calls: list[tuple[str, str]] = []
            with mock.patch.object(fp._sidecar, "check_firmware_update", return_value={"ok": True}):
                with mock.patch.object(
                    fp._sidecar,
                    "download_cloud_firmware",
                    side_effect=lambda variant="standard", part="epu": dl_calls.append((variant, part)) or {"ok": True},
                ):
                    with mock.patch.object(fp, "_run_bg", side_effect=lambda fn, busy_btn=None: fn()):
                        fp._on_download_cloud_fw("standard")
                        fp._on_download_cloud_fw("lite")
                        fp._on_download_sd_img("standard")
                        fp._on_download_sd_img("lite")
            self.assertEqual(
                dl_calls,
                [
                    ("standard", "epu"),
                    ("lite", "epu"),
                    ("standard", "sdcard"),
                    ("lite", "sdcard"),
                ],
            )

            # 刷机终端日志隔离：本地操作日志不被 apply_sidecar_status 冲掉，且过滤无关系统日志
            fp._on_action_done("已发送 ADB reboot:efex", "info", True)
            fp.apply_sidecar_status(
                SidecarStatus(
                    running=True,
                    logs=(
                        "[拓竹云] 自动同步跳过",
                        "[云端干员库] 索引 215 条",
                        "[MTP] 扫描完成",
                        "[FEL] 检测到 Allwinner F1C200s",
                        "[自动校时] UTC+8 完成",
                    ),
                )
            )
            log_text = fp.txt_log.toPlainText()
            self.assertIn("[FEL] 检测到 Allwinner F1C200s", log_text)
            self.assertIn("[info] 已发送 ADB reboot:efex", log_text)
            self.assertNotIn("拓竹", log_text)
            self.assertNotIn("云端干员", log_text)
            self.assertNotIn("[MTP]", log_text)
            self.assertNotIn("自动校时", log_text)
            fp._on_clear_log()
            self.assertEqual(fp._local_logs, [])
            self.assertEqual(fp.txt_log.toPlainText(), fp._DEFAULT_FLASH_LOG_HINT)

            # 设备中心诊断日志控制按钮检查（全接口探测 / 清空日志）
            self.assertEqual(win._device_hub_page.btn_probe_all.height(), 28)
            self.assertEqual(win._device_hub_page.btn_clear_logs.height(), 28)

            # 02 资源与文件：验证默认路径 1:/、5 快捷书签、网格/列表双视图切换与受保护项禁删
            win._on_sidebar_store()
            sp = win._store_files_page
            self.assertEqual(sp._file_dir, "1:/")
            self.assertEqual(set(sp._bookmark_btns.keys()), {"", "assets", "apps", "themes", "dispimg"})
            sp.tab_seg.items["files"].itemClicked.emit(True)
            self.assertEqual(sp._active_tab, "files")
            self.assertIsInstance(sp.file_table, TableWidget)

            sample_entries = [
                {
                    "name": "epass_cfg_a.bin",
                    "path": "1:/epass_cfg_a.bin",
                    "is_dir": False,
                    "size": 4096,
                    "protected": True,
                    "display_name": "系统配置 A",
                    "subtitle": "RFJ1 系统区",
                    "kind": "file",
                },
                {
                    "name": "amiya",
                    "path": "1:/assets/amiya",
                    "is_dir": True,
                    "size": 0,
                    "protected": False,
                    "display_name": "阿米娅",
                    "subtitle": "罗德岛领袖",
                    "kind": "operator",
                    "thumb_url": "/api/files/thumb?path=1:/assets/amiya",
                },
            ]
            self.assertEqual(entry_kind_tag(sample_entries[1]), "OP")
            self.assertEqual(entry_subtitle_text(sample_entries[1]), "罗德岛领袖")

            sp._on_page_loaded(
                "files",
                {"drive": "1:", "path": "1:/", "sd_mounted": True, "entries": sample_entries},
                "",
            )
            # 网格视图：校验卡片渲染与 protected 删除按钮禁用
            self.assertEqual(sp.view_stack.currentIndex(), 0)
            self.assertEqual(sp.grid.count(), 2)
            prot_card = sp.grid.itemAt(0).widget()
            prot_del_btns = [b for b in prot_card.findChildren(PushButton) if "删除" in b.text()]
            self.assertEqual(len(prot_del_btns), 1)
            self.assertFalse(prot_del_btns[0].isEnabled())

            normal_card = sp.grid.itemAt(1).widget()
            normal_del_btns = [b for b in normal_card.findChildren(PushButton) if "删除" in b.text()]
            self.assertTrue(normal_del_btns[0].isEnabled())

            # 切换列表视图（模拟点击 SegmentedWidget 传 bool 参数）
            sp.file_view_seg.items["list"].itemClicked.emit(True)
            self.assertEqual(sp._file_view_mode, "list")
            self.assertEqual(sp.view_stack.currentIndex(), 1)
            self.assertEqual(sp.file_table.rowCount(), 2)
            row0_actions = sp.file_table.cellWidget(0, 2)
            row0_del = [b for b in row0_actions.findChildren(PushButton) if "删除" in b.text()]
            self.assertFalse(row0_del[0].isEnabled())
            row1_actions = sp.file_table.cellWidget(1, 2)
            row1_del = [b for b in row1_actions.findChildren(PushButton) if "删除" in b.text()]
            self.assertTrue(row1_del[0].isEnabled())

            # 切回网格视图
            sp.file_view_seg.items["grid"].itemClicked.emit(True)
            self.assertEqual(sp._file_view_mode, "grid")
            self.assertEqual(sp.view_stack.currentIndex(), 0)

            # 干员库卡片即使 installed_flash=True 也不渲染「已装」徽标；应用库仍正常渲染「已装」
            from PyQt6.QtWidgets import QLabel as _QLabel
            from gui.widgets.operator_transfer_dialog import OperatorTransferDialog

            sp._active_tab = "operators"
            op_card = sp._build_item_card(
                {"id": "op_amiya", "name": "阿米娅", "installed_flash": True}
            )
            op_badges = [lbl.text() for lbl in op_card.findChildren(_QLabel) if lbl.text() == "已装"]
            self.assertEqual(op_badges, [])

            sp._active_tab = "apps"
            app_card = sp._build_item_card(
                {"slug": "demo_app", "name": "时钟应用", "installed_flash": True}
            )
            app_badges = [lbl.text() for lbl in app_card.findChildren(_QLabel) if lbl.text() == "已装"]
            self.assertEqual(app_badges, ["已装"])

            # 干员推送完成后不调用 reload_active_tab()，弹窗保持可见等待点击「完成」
            dlg_done = OperatorTransferDialog(item={"id": "op_amiya", "name": "阿米娅"}, to_sd=False, parent=win)
            try:
                sp._op_transfer_inflight = 1
                with mock.patch.object(sp, "reload_active_tab") as mock_reload:
                    sp._on_op_transfer_done(dlg_done, True, "已推送干员「阿米娅」")
                mock_reload.assert_not_called()
                self.assertEqual(sp._op_transfer_inflight, 0)
                self.assertTrue(dlg_done.isVisible())
                self.assertTrue(dlg_done.btn_done.isVisible())
                dlg_done.btn_done.click()
                self.assertFalse(dlg_done.isVisible())
            finally:
                dlg_done.close()

            # 04 素材工坊 & 05 系统设置回归
            win._on_sidebar_material()
            self.assertEqual(win.page_stack.currentWidget(), win._studio_container)
            self.assertEqual(win._studio_header.height(), 64)
            self.assertTrue(win.vs_script_panel.isHidden())

            t_set = time.perf_counter()
            win._on_sidebar_settings()
            self.assertLess((time.perf_counter() - t_set) * 1000.0, 200.0)
            self.assertIsInstance(win._settings_page.chk_status_bar, SwitchButton)
            self.assertIn("Rafael-Ikaros", win._settings_page.lbl_about_author.text())

            # 校验 05 系统设置「存储与缓存管理」卡片、统计刷新与一键清理回调
            setp = win._settings_page
            self.assertTrue(hasattr(setp, "cache_card"))
            self.assertTrue(hasattr(setp, "btn_refresh_cache"))
            self.assertTrue(hasattr(setp, "btn_clear_all_cache"))
            setp._on_cache_stats_ready(
                {
                    "operators": 2 * 1024 * 1024,
                    "firmware": 5 * 1024 * 1024,
                    "misc": 1 * 1024 * 1024,
                    "total": 8 * 1024 * 1024,
                }
            )
            self.assertEqual(setp.lbl_cache_ops.text(), "2.0 MB")
            self.assertEqual(setp.lbl_cache_fw.text(), "5.0 MB")
            self.assertEqual(setp.lbl_cache_misc.text(), "1.0 MB")
            self.assertIn("8.0 MB", setp.lbl_cache_total.text())

            # 验证一键清理全部缓存触发补帧/缩略图信号并清空模拟缓存目录
            with tempfile.TemporaryDirectory() as cache_tmp:
                croot = Path(cache_tmp)
                fake_dirs = {
                    "operators": croot / "store_operators",
                    "firmware": croot / "firmware",
                    "updates": croot / "updates",
                    "apps": croot / "store_apps",
                }
                for d in fake_dirs.values():
                    d.mkdir(parents=True, exist_ok=True)
                    (d / "dummy.bin").write_bytes(b"0" * 4096)

                rife_hits: list[bool] = []
                thumb_hits: list[bool] = []
                setp.clear_rife_cache_requested.connect(lambda: rife_hits.append(True))
                setp.clear_thumb_cache_requested.connect(lambda: thumb_hits.append(True))
                done_evt = []
                setp._cache_clean_done.connect(lambda ok, msg: done_evt.append((ok, msg)))

                with mock.patch("gui.pages.settings_page.resolve_sidecar_cache_dirs", return_value=fake_dirs):
                    with mock.patch.object(setp, "_local_misc_cache_dirs", return_value=[fake_dirs["apps"]]):
                        setp._on_clear_cache("all")
                        deadline = time.monotonic() + 5.0
                        from PyQt6.QtWidgets import QApplication
                        while not done_evt and time.monotonic() < deadline:
                            QApplication.processEvents()
                            time.sleep(0.02)

                self.assertTrue(rife_hits)
                self.assertTrue(thumb_hits)
                self.assertTrue(done_evt and done_evt[0][0])
                for d in fake_dirs.values():
                    self.assertEqual(list(d.iterdir()), [])

            for b in (win.btn_minimize, win.btn_maximize, win.btn_close):
                self.assertIs(type(b), QPushButton)
                self.assertEqual((b.width(), b.height()), (34, 28))
        finally:
            win._is_modified = False
            win._shutdown_runtime_resources()
            win.close()


if __name__ == "__main__":
    unittest.main()
