"""
ArkEPass Studio 增量扩展组件（DLC）管理模块

核心素材渲染引擎（VapourSynth R79 + x264-7mod + MP4Box）随主程序直接内置，
仅将重型 AI 补帧插件（RIFE AI 补帧加速包）作为唯一按需 DLC 管理，
基于 SHA-256 校验与安全解包安装至 tools/vs-rife。
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib import request as urlrequest

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DlcComponent:
    dlc_id: str
    title: str
    subtitle: str
    version: str
    approx_size_mb: int
    installed: bool
    install_dir: str
    manifest_path: str
    detail: str
    required_for_studio: bool = False


class DlcManager:
    """检查与管理素材工坊渲染引擎 DLC 与 RIFE AI 补帧 DLC。"""

    DLC_STUDIO_MEDIA = "studio-media-r79"
    DLC_RIFE_INTERP = "vs-rife"

    def __init__(self, app_dir: str | Path):
        self._app_dir = Path(app_dir).resolve()

    @property
    def app_dir(self) -> Path:
        return self._app_dir

    def is_studio_media_installed(self) -> bool:
        runtime_dir = self._app_dir / "tools" / "media" / "runtime"
        vs_pkg = runtime_dir / "Lib" / "site-packages" / "vapoursynth"
        return runtime_dir.is_dir() and vs_pkg.is_dir()

    def is_rife_installed(self) -> bool:
        rife_dir = self._app_dir / "tools" / "vs-rife"
        return rife_dir.is_dir() and any(rife_dir.iterdir())

    def list_components(self, include_builtin: bool = False) -> list[DlcComponent]:
        """返回可选增量 DLC 列表（默认仅返回唯一 DLC：RIFE AI 补帧加速包）。"""
        rife_ok = self.is_rife_installed()
        items = [
            DlcComponent(
                dlc_id=self.DLC_RIFE_INTERP,
                title="RIFE AI 补帧加速包",
                subtitle="基于 rife_dlc.py 清单校验 · 将 24/30 FPS 动态立绘补帧至 60 FPS",
                version="vs-rife",
                approx_size_mb=85,
                installed=rife_ok,
                install_dir=str(self._app_dir / "tools" / "vs-rife"),
                manifest_path=str(self._app_dir / "resources" / "packaging" / "vs-rife.json"),
                detail=(
                    "唯一可选增量扩展包，使用既有 plugin_distribution.py 校验契约安装至 tools/vs-rife；核心素材工坊已随主程序内置。"
                ),
                required_for_studio=False,
            )
        ]
        if include_builtin:
            media_ok = self.is_studio_media_installed()
            items.insert(
                0,
                DlcComponent(
                    dlc_id=self.DLC_STUDIO_MEDIA,
                    title="内置素材渲染引擎",
                    subtitle="VapourSynth R79 + vs_worker + x264-7mod + MP4Box（已内置）",
                    version="r79-v1",
                    approx_size_mb=145,
                    installed=media_ok,
                    install_dir=str(self._app_dir / "tools" / "media"),
                    manifest_path=str(self._app_dir / "resources" / "packaging" / "media-tools-r79-v1.json"),
                    detail="核心素材编辑与编码引擎，已直接随主程序内置。",
                    required_for_studio=True,
                ),
            )
        return items

    def install_archive_file(
        self,
        dlc_id: str,
        archive_path: str | Path,
        expected_sha256: str = "",
    ) -> Path:
        """从本地或刚下载的 ZIP 归档安全校验并解包安装指定 DLC。"""
        zip_file = Path(archive_path).resolve()
        if not zip_file.is_file():
            raise FileNotFoundError(f"增量包文件不存在: {zip_file}")

        if expected_sha256:
            h = hashlib.sha256()
            with zip_file.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            got = h.hexdigest().lower()
            if got != expected_sha256.strip().lower():
                raise ValueError(f"SHA-256 校验失败: got={got}, want={expected_sha256}")

        if dlc_id == self.DLC_STUDIO_MEDIA:
            from media_distribution import extract_archive, load_manifest

            manifest_path = self._app_dir / "resources" / "packaging" / "media-tools-r79-v1.json"
            if manifest_path.is_file():
                manifest = load_manifest(manifest_path)
                extract_archive(zip_file, self._app_dir, manifest)
                return self._app_dir / "tools" / "media"

        # 通用安全解包（防路径穿越）
        with zipfile.ZipFile(zip_file, "r") as zf:
            for member in zf.infolist():
                target = (self._app_dir / member.filename).resolve()
                target.relative_to(self._app_dir)
            zf.extractall(self._app_dir)
        return self._app_dir / ("tools/media" if dlc_id == self.DLC_STUDIO_MEDIA else "tools/vs-rife")

    def download_and_install(
        self,
        dlc_id: str,
        url: str,
        expected_sha256: str = "",
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """从镜像站或 GitHub Release 下载 DLC 归档并校验安装。"""
        req = urlrequest.Request(url, headers={"User-Agent": "ArkEPass-Studio/3.0"})
        with tempfile.NamedTemporaryFile(prefix=f"dlc_{dlc_id}_", suffix=".zip", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            try:
                with urlrequest.urlopen(req, timeout=60) as resp:
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    while True:
                        buf = resp.read(256 * 1024)
                        if not buf:
                            break
                        tmp.write(buf)
                        done += len(buf)
                        if progress_cb:
                            progress_cb(done, total)
                tmp.flush()
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

        try:
            return self.install_archive_file(dlc_id, tmp_path, expected_sha256=expected_sha256)
        finally:
            tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _file_sha256(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest().lower()

    def load_rife_manifest(self) -> dict:
        manifest_path = self._app_dir / "resources" / "packaging" / "vs-rife.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"未找到 RIFE 清单文件: {manifest_path}")
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    def download_rife_from_manifest(
        self,
        progress_cb: Optional[Callable[[int, str], None]] = None,
        use_mirror: bool = True,
    ) -> Path:
        """按 resources/packaging/vs-rife.json 逐文件在线下载、校验 SHA-256 并安装 RIFE DLC。"""
        manifest = self.load_rife_manifest()
        install_root = Path(str(manifest.get("install_root") or "tools/vs-rife"))
        target_root = (self._app_dir / install_root).resolve()
        target_root.relative_to(self._app_dir)
        packages = list(manifest.get("packages") or [])
        if not packages:
            raise ValueError("vs-rife.json 清单中未定义任何可下载包")

        total_pkgs = len(packages)
        if progress_cb:
            progress_cb(0, f"已加载清单（共 {total_pkgs} 个文件），准备下载...")

        for idx, pkg in enumerate(packages):
            files = list(pkg.get("files") or [])
            if not files:
                continue
            rel_path = str(files[0].get("path") or "").strip()
            if not rel_path:
                continue
            dest = (target_root / rel_path).resolve()
            dest.relative_to(target_root)
            expected_sha = str(pkg.get("archive_sha256") or files[0].get("sha256") or "").strip().lower()
            src_url = str(pkg.get("url") or "").strip()
            label = Path(rel_path).name

            base_pct = int((idx / total_pkgs) * 100)
            span_pct = max(1, int(100 / total_pkgs))

            if dest.is_file() and expected_sha and self._file_sha256(dest) == expected_sha:
                if progress_cb:
                    progress_cb(min(99, base_pct + span_pct), f"[{idx + 1}/{total_pkgs}] {label} 已就绪（校验通过）")
                continue

            if not src_url:
                raise ValueError(f"包 {pkg.get('id')} 缺少下载 URL")

            urls = [f"https://gh-proxy.com/{src_url}", src_url] if use_mirror else [src_url]
            last_err: Optional[Exception] = None
            downloaded_tmp: Optional[Path] = None

            for u_idx, candidate_url in enumerate(urls):
                via = "镜像源" if (use_mirror and u_idx == 0) else "GitHub 直连"
                if progress_cb:
                    progress_cb(base_pct, f"[{idx + 1}/{total_pkgs}] 正在下载 {label}（{via}）...")
                req = urlrequest.Request(candidate_url, headers={"User-Agent": "ArkEPass-Studio/3.0"})
                with tempfile.NamedTemporaryFile(prefix="rife_dl_", suffix=".part", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                try:
                    h = hashlib.sha256()
                    with urlrequest.urlopen(req, timeout=60) as resp, tmp_path.open("wb") as out_fh:
                        content_len = int(resp.headers.get("Content-Length") or 0)
                        got_bytes = 0
                        while True:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            out_fh.write(chunk)
                            h.update(chunk)
                            got_bytes += len(chunk)
                            if progress_cb and content_len > 0:
                                frac = min(1.0, got_bytes / content_len)
                                pct = min(99, base_pct + int(frac * span_pct))
                                progress_cb(pct, f"[{idx + 1}/{total_pkgs}] 下载 {label} ({got_bytes // 1024} KB / {content_len // 1024} KB)")
                    got_sha = h.hexdigest().lower()
                    if expected_sha and got_sha != expected_sha:
                        raise ValueError(f"{label} SHA-256 校验失败: got={got_sha}, want={expected_sha}")
                    downloaded_tmp = tmp_path
                    break
                except Exception as exc:
                    last_err = exc
                    logger.warning("下载 %s 失败 (%s): %s", label, candidate_url, exc)
                    tmp_path.unlink(missing_ok=True)

            if downloaded_tmp is None:
                raise RuntimeError(f"下载 {label} 失败: {last_err}")

            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(downloaded_tmp), str(dest))
            if progress_cb:
                progress_cb(min(99, base_pct + span_pct), f"[{idx + 1}/{total_pkgs}] {label} 校验并安装完成")

        if progress_cb:
            progress_cb(100, "RIFE AI 补帧加速包全部文件安装并校验完成")
        return target_root
