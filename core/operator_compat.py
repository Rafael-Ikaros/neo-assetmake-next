"""
云端干员 MP4 编码体检与全志 F1C200s H.264 8-bit 自动转码适配模块

背景：全志 F1C200s 的 Cedrus 硬件解码器仅支持 8-bit H.264 (avc1/avc3, yuv420p)，
云端社区干员素材中可能混有 HEVC (H.265 / hvc1 / hev1) 或 10-bit 视频，直接推送
会被板端 mediaplayer_rtos.c 拒绝。本模块在推送前自动检测 ZIP 内所有 MP4 编码：
- 优先使用 ffprobe；无 ffprobe 或调用失败时自动回退纯 Python MP4 stsd/box 字节流解析；
- 若检测到不兼容编码，调用 ffmpeg 仅转码不兼容的 MP4 为 F1C200s 兼容 H.264 8-bit，
  保留原 ZIP 中全部其他文件与目录层级并原子覆盖 pack.zip。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_COMPATIBLE_CODECS = frozenset({"h264", "avc1", "avc3"})
_CONTAINER_BOXES = frozenset({"moov", "trak", "mdia", "minf", "stbl", "edts", "dinf"})
_KNOWN_VIDEO_FOURCCS = frozenset(
    {"avc1", "avc3", "hvc1", "hev1", "av01", "vp09", "vp08", "mp4v", "mjpg", "jpeg"}
)
_FOURCC_TO_CODEC = {
    "avc1": "h264",
    "avc3": "h264",
    "hvc1": "hevc",
    "hev1": "hevc",
    "av01": "av1",
    "vp09": "vp9",
    "vp08": "vp8",
    "mp4v": "mpeg4",
    "mjpg": "mjpeg",
}
# H.264 High 10 / High 4:2:2 / High 4:4:4 profile_idc (> 8-bit)
_H264_HIGH10_PROFILES = frozenset({110, 122, 244})


@dataclass(frozen=True)
class VideoCodecInfo:
    entry_name: str
    codec: str
    width: int = 0
    height: int = 0
    pix_fmt: str = ""
    compatible: bool = False
    reason: str = ""


@dataclass(frozen=True)
class OperatorCodecReport:
    videos: list[VideoCodecInfo] = field(default_factory=list)
    all_compatible: bool = True
    summary: str = ""
    needs_transcode: bool = False


def sanitize_op_id(op_id: str) -> str:
    """精确对齐 Go Sidecar `sanitizePathSegment` 规则。"""
    s = str(op_id or "").strip()
    s = s.replace("\\", "_").replace("/", "_").replace("..", "_")
    return s or "unknown"


def _user_cache_base() -> Path:
    """精确对齐 Go `os.UserCacheDir()`：Windows 优先 LOCALAPPDATA，非 Windows 兼容 XDG_CACHE_HOME。"""
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data)
        return Path.home() / "AppData" / "Local"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg)
    return Path.home() / ".cache"


def resolve_sidecar_cache_dirs() -> dict[str, Path]:
    """返回 Go Sidecar 四个本地缓存目录：operators / firmware / updates / apps。"""
    root = _user_cache_base() / "ArkEPassToolbox"
    return {
        "operators": root / "store_operators",
        "firmware": root / "firmware",
        "updates": root / "updates",
        "apps": root / "store_apps",
    }


def resolve_operator_cache_zip(op_id: str) -> Path:
    """返回指定干员素材在 Sidecar 本地的缓存 pack.zip 绝对路径。"""
    return resolve_sidecar_cache_dirs()["operators"] / sanitize_op_id(op_id) / "pack.zip"


def dir_size_bytes(path: Path) -> int:
    """安全统计目录内所有文件总字节数（不存在时返回 0）。"""
    p = Path(path)
    if not p.exists():
        return 0
    if p.is_file():
        try:
            return p.stat().st_size
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(p):
        for fname in files:
            try:
                total += (Path(root) / fname).stat().st_size
            except OSError:
                continue
    return total


def clear_directory_contents(path: Path) -> int:
    """安全清空目录内容（保留目录本身），返回估算释放的字节数。"""
    p = Path(path)
    if not p.is_dir():
        return 0
    before = dir_size_bytes(p)
    for child in list(p.iterdir()):
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("清理缓存项跳过 %s: %s", child, exc)
    after = dir_size_bytes(p)
    return max(0, before - after)


def find_ffmpeg_binaries(app_dir: Optional[str | Path] = None) -> tuple[str, str]:
    """依次在 app_dir/tools/media、app_dir/tools、app_dir/bin 与系统 PATH 查找 ffmpeg 与 ffprobe。"""
    search_dirs: list[Path] = []
    if app_dir is not None:
        base = Path(app_dir).resolve()
        search_dirs.extend([base / "tools" / "media", base / "tools", base / "bin"])
    else:
        repo_root = Path(__file__).resolve().parent.parent
        search_dirs.extend([repo_root / "tools" / "media", repo_root / "tools", repo_root / "bin"])

    def _locate(stem: str) -> str:
        names = (f"{stem}.exe", stem) if sys.platform == "win32" else (stem, f"{stem}.exe")
        for d in search_dirs:
            for name in names:
                cand = d / name
                if cand.is_file():
                    return str(cand)
        found = shutil.which(stem)
        return found or ""

    return _locate("ffmpeg"), _locate("ffprobe")


def _is_codec_compatible(codec: str, pix_fmt: str) -> tuple[bool, str]:
    c = (codec or "").strip().lower()
    pf = (pix_fmt or "").strip().lower()
    if not c or c == "unknown":
        return False, "未能识别视频编码"
    if c not in _COMPATIBLE_CODECS:
        return False, f"不支持的编码 {c.upper()}（F1C200s 仅支持 8-bit H.264）"
    if "10" in pf:
        return False, f"不支持 10-bit 像素格式 {pix_fmt}（F1C200s 仅支持 8-bit yuv420p）"
    return True, "H.264 8-bit 原生兼容"


def _iter_mp4_boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, btype_raw = struct.unpack_from(">I4s", data, pos)
        hdr = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            break
        btype = btype_raw.decode("latin1", errors="ignore")
        yield btype, pos + hdr, pos + size
        pos += size


def _parse_stsd_payload(data: bytes, start: int, end: int) -> Optional[tuple[str, int, int, str]]:
    """解析 MP4 `stsd` fullbox，提取视频 sample entry fourcc、宽高与 10-bit 标记。"""
    if start + 8 > end:
        return None
    entry_count = struct.unpack_from(">I", data, start + 4)[0]
    pos = start + 8
    for _ in range(min(entry_count, 32)):
        if pos + 8 > end:
            break
        esize, efcc_raw = struct.unpack_from(">I4s", data, pos)
        if esize < 8 or pos + esize > end:
            break
        fcc = efcc_raw.decode("latin1", errors="ignore").lower()
        if fcc in _KNOWN_VIDEO_FOURCCS:
            width = 0
            height = 0
            pix_fmt = "yuv420p"
            if pos + 36 <= pos + esize:
                width, height = struct.unpack_from(">HH", data, pos + 32)
            # 检查 avcC 内的 profile_idc 是否为 10-bit (High 10 / 422 / 444)
            if fcc in ("avc1", "avc3") and pos + 86 <= pos + esize:
                for sub_type, sub_s, sub_e in _iter_mp4_boxes(data, pos + 86, pos + esize):
                    if sub_type == "avcC" and sub_s + 2 <= sub_e:
                        profile_idc = data[sub_s + 1]
                        if profile_idc in _H264_HIGH10_PROFILES:
                            pix_fmt = "yuv420p10le"
                        break
            return fcc, width, height, pix_fmt
        pos += esize
    return None


def _probe_mp4_bytes_pure_python(data: bytes) -> tuple[str, int, int, str]:
    """零外部依赖纯 Python MP4 box 解析器，精准区分 avc1/avc3 与 hvc1/hev1/av01/vp09。"""
    def _walk(start: int, end: int) -> Optional[tuple[str, int, int, str]]:
        for btype, payload_s, payload_e in _iter_mp4_boxes(data, start, end):
            if btype == "stsd":
                found = _parse_stsd_payload(data, payload_s, payload_e)
                if found is not None:
                    return found
            elif btype in _CONTAINER_BOXES:
                found = _walk(payload_s, payload_e)
                if found is not None:
                    return found
        return None

    res = _walk(0, len(data))
    if res is not None:
        return res

    # 兜底：若存在非标准封装结构，按 stsd 锚点向后扫描已知视频 fourcc
    stsd_idx = data.find(b"stsd")
    if stsd_idx >= 4:
        window = data[stsd_idx : min(len(data), stsd_idx + 512)]
        for fcc in ("hvc1", "hev1", "av01", "vp09", "avc1", "avc3", "mp4v"):
            if fcc.encode("ascii") in window:
                return fcc, 0, 0, "yuv420p"
    return "unknown", 0, 0, ""


def _probe_mp4_with_ffprobe(mp4_path: Path, ffprobe_path: str) -> Optional[tuple[str, int, int, str]]:
    if not ffprobe_path:
        return None
    cmd = [
        ffprobe_path,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,codec_tag_string,width,height,pix_fmt",
        "-of",
        "json",
        str(mp4_path),
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=creationflags,
        )
    except Exception as exc:
        logger.debug("ffprobe 调用失败，回退纯 Python MP4 解析: %s", exc)
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        parsed = json.loads(proc.stdout)
        streams = parsed.get("streams") or []
        if not streams:
            return None
        s0 = streams[0]
        codec = str(s0.get("codec_name") or s0.get("codec_tag_string") or "").strip().lower()
        width = int(s0.get("width") or 0)
        height = int(s0.get("height") or 0)
        pix_fmt = str(s0.get("pix_fmt") or "").strip()
        if not codec:
            return None
        return codec, width, height, pix_fmt
    except Exception as exc:
        logger.debug("ffprobe JSON 解析失败，回退纯 Python MP4 解析: %s", exc)
        return None


def inspect_operator_zip_codecs(
    zip_path: Path | str, ffprobe_path: str = ""
) -> OperatorCodecReport:
    """检测干员素材 ZIP 内全部 .mp4 的视频编码与 F1C200s 兼容性。"""
    zpath = Path(zip_path)
    if not zpath.is_file():
        raise FileNotFoundError(f"干员素材压缩包不存在: {zpath}")

    videos: list[VideoCodecInfo] = []
    with zipfile.ZipFile(zpath, "r") as zf:
        mp4_members = [
            info
            for info in zf.infolist()
            if not info.is_dir()
            and not info.filename.startswith("__MACOSX/")
            and info.filename.lower().endswith(".mp4")
        ]
        if not mp4_members:
            return OperatorCodecReport(
                videos=[],
                all_compatible=True,
                summary="无 MP4 视频（无需转码）",
                needs_transcode=False,
            )

        with tempfile.TemporaryDirectory(prefix="ep_probe_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            for idx, info in enumerate(mp4_members):
                raw = zf.read(info.filename)
                probed: Optional[tuple[str, int, int, str]] = None
                if ffprobe_path:
                    tmp_mp4 = tmp_root / f"v_{idx}.mp4"
                    tmp_mp4.write_bytes(raw)
                    probed = _probe_mp4_with_ffprobe(tmp_mp4, ffprobe_path)
                if probed is None:
                    probed = _probe_mp4_bytes_pure_python(raw)

                codec, width, height, pix_fmt = probed
                compat, reason = _is_codec_compatible(codec, pix_fmt)
                videos.append(
                    VideoCodecInfo(
                        entry_name=info.filename,
                        codec=codec,
                        width=width,
                        height=height,
                        pix_fmt=pix_fmt,
                        compatible=compat,
                        reason=reason,
                    )
                )

    all_ok = all(v.compatible for v in videos)
    if all_ok:
        summary = "H.264 原生兼容"
    else:
        bad_tags: list[str] = []
        for v in videos:
            if not v.compatible:
                tag = _FOURCC_TO_CODEC.get(v.codec.lower(), v.codec.lower()).upper()
                if tag not in bad_tags:
                    bad_tags.append(tag)
        summary = f"检测到不兼容编码 ({', '.join(bad_tags)})，需自动转码 H.264"

    return OperatorCodecReport(
        videos=videos,
        all_compatible=all_ok,
        summary=summary,
        needs_transcode=not all_ok,
    )


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> list[str]:
    """安全解压 ZIP（防 Zip Slip 路径穿越），返回全部原始文件成员名（保持顺序）。"""
    root = dest_dir.resolve()
    file_entries: list[str] = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        raw_name = info.filename.replace("\\", "/")
        if raw_name.startswith("/") or raw_name.startswith("__MACOSX/"):
            continue
        parts = [p for p in raw_name.split("/") if p]
        if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
            raise ValueError(f"压缩包包含非法路径条目: {info.filename}")
        rel = "/".join(parts)
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"压缩包存在路径穿越风险: {info.filename}") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
            shutil.copyfileobj(src_fh, dst_fh)
        file_entries.append(rel)
    return file_entries


def extract_operator_zip_to_workdir(
    zip_path: Path | str, dest_root: Path | str
) -> Path:
    """安全解包干员 pack.zip 到工作目录，并自动定位包含 epconfig.json 的真实目录。

    兼容：
    - 根目录直接放 epconfig.json 的标准包；
    - 社区包常见多包一层子目录（如 `lappland_alter/epconfig.json`）。
    防止 Zip Slip 路径穿越；若未找到 epconfig.json 抛出 FileNotFoundError。
    """
    zpath = Path(zip_path).resolve()
    if not zpath.is_file():
        raise FileNotFoundError(f"干员素材压缩包不存在: {zpath}")

    target_root = Path(dest_root).resolve()
    if target_root.exists():
        clear_directory_contents(target_root)
    target_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zpath, "r") as zf:
        _safe_extract_zip(zf, target_root)

    candidates: list[tuple[int, Path]] = []
    for root_dir, dirs, files in os.walk(target_root):
        dirs[:] = [d for d in dirs if d != "__MACOSX"]
        for fname in files:
            if fname.lower() == "epconfig.json":
                p = (Path(root_dir) / fname).resolve()
                rel_parts = p.relative_to(target_root).parts
                candidates.append((len(rel_parts), p.parent))
    if not candidates:
        raise FileNotFoundError(f"干员素材包内未找到 epconfig.json: {zpath}")

    candidates.sort(key=lambda item: (item[0], str(item[1])))
    return candidates[0][1]


def ensure_f1c_compatible_operator_zip(
    zip_path: Path | str,
    app_dir: Optional[str | Path] = None,
    on_progress: Optional[Callable[[int, str], None]] = None,
) -> tuple[bool, OperatorCodecReport, str]:
    """确保本地缓存的干员 pack.zip 内全部视频均为 F1C200s 兼容的 8-bit H.264。

    返回 `(was_transcoded, report, message)`。
    """
    zpath = Path(zip_path).resolve()
    ffmpeg_bin, ffprobe_bin = find_ffmpeg_binaries(app_dir)

    if on_progress:
        on_progress(10, "正在体检干员素材 MP4 编码...")
    report = inspect_operator_zip_codecs(zpath, ffprobe_path=ffprobe_bin)
    if report.all_compatible or not report.needs_transcode:
        if on_progress:
            on_progress(100, "H.264 已原生兼容")
        return False, report, "H.264 已原生兼容"

    if not ffmpeg_bin:
        raise RuntimeError(
            "检测到云端素材包含 F1C200s 不支持的视频编码（如 HEVC/H.265），且本机未找到 ffmpeg，无法自动转码适配"
        )

    bad_videos = [v for v in report.videos if not v.compatible]
    total_bad = max(1, len(bad_videos))
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    with tempfile.TemporaryDirectory(prefix="ep_transcode_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        extract_dir = tmp_root / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zpath, "r") as zf:
            entries = _safe_extract_zip(zf, extract_dir)

        for idx, vid in enumerate(bad_videos):
            rel = vid.entry_name.replace("\\", "/").lstrip("/")
            src_mp4 = (extract_dir / rel).resolve()
            src_mp4.relative_to(extract_dir.resolve())
            dst_mp4 = tmp_root / f"transcoded_{idx}.mp4"
            fname = Path(rel).name
            codec_lbl = _FOURCC_TO_CODEC.get(vid.codec.lower(), vid.codec.lower()).upper()

            pct = 15 + int((idx / total_bad) * 70)
            if on_progress:
                on_progress(pct, f"正在将 {fname} ({codec_lbl}) 转码为 H.264 ({idx + 1}/{total_bad})...")

            cmd = [
                ffmpeg_bin,
                "-y",
                "-i",
                str(src_mp4),
                "-an",
                "-c:v",
                "libx264",
                "-profile:v",
                "high",
                "-level",
                "4.1",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "scale='min(360,iw)':-2:force_original_aspect_ratio=decrease",
                "-crf",
                "20",
                "-preset",
                "fast",
                "-movflags",
                "+faststart",
                str(dst_mp4),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                creationflags=creationflags,
            )
            if proc.returncode != 0 or not dst_mp4.is_file() or dst_mp4.stat().st_size == 0:
                err_tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                detail = err_tail[-1] if err_tail else f"exit={proc.returncode}"
                raise RuntimeError(f"转码 {fname} 失败: {detail}")

            shutil.move(str(dst_mp4), str(src_mp4))

        if on_progress:
            on_progress(90, "正在重新打包 H.264 适配后的干员素材包...")

        tmp_zip = zpath.parent / f"{zpath.stem}.tmp.zip"
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as out_zf:
                for rel in entries:
                    disk_file = (extract_dir / rel).resolve()
                    if disk_file.is_file():
                        out_zf.write(disk_file, arcname=rel)
            os.replace(tmp_zip, zpath)
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise

    if on_progress:
        on_progress(100, "已自动转码为 H.264 8-bit 适配 F1C200s")
    return True, report, "已自动转码为 H.264 8-bit 适配 F1C200s"
