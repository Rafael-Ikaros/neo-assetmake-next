"""两套内置模板的最终内容缩放，支持 RAVU、Hermite 和等尺寸直通。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys
import threading
from typing import Any, Callable

SHADER_SHA256 = "eb0c3744af3615c99281a6ff74d1276a5cc7527a30a0bd54984aeb43d0cb2eea"
SHADER_WHEN = "//!WHEN HOOKED.w OUTPUT.w < HOOKED.h OUTPUT.h < *"
MAX_COLOUR_VARIANTS = 8
# libplacebo pl_color_system: BT.601=1, BT.709=2; not VS matrix enum values.
_MATRIX = {1: 2, 5: 1, 6: 1}
# Explicit libplacebo transfer enums, never pass VS codes through unchanged.
_TRANSFER = {1: 1, 6: 1, 13: 2, 14: 1, 15: 1}


class FinalResizeError(RuntimeError):
    """可辨认的 RAVU 依赖、能力或出帧错误，不触发其他算法回退。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ResizePlan:
    kind: str
    width: int
    height: int


def plan_resize(source_width: int, source_height: int,
                width: int, height: int) -> ResizePlan:
    for value in (source_width, source_height, width, height):
        if type(value) is not int or value <= 0:
            raise ValueError("源尺寸和目标尺寸必须为正整数")
    if (source_width, source_height) == (width, height):
        return ResizePlan("identity", width, height)
    if width <= source_width and height <= source_height:
        return ResizePlan("downscale", width, height)
    if width >= source_width and height >= source_height:
        return ResizePlan("ravu", width, height)
    return ResizePlan("mixed", width, height)


def shader_path(filename: str = "ravu-zoom-ar-r3.hook") -> Path:
    # cx_Freeze 将 Python 模块放在 lib，shader 随应用根的 resources 分发。
    if getattr(sys, "frozen", False):
        vs_resources = Path(sys.executable).resolve().parent / "resources" / "vapoursynth"
    else:
        vs_resources = Path(__file__).resolve().parents[2]
    return vs_resources / "shaders" / "ravu" / filename


def shader_source(*, single_axis: bool = False, profile: str = "luma", primaries: int = 1) -> str:
    """核对原始版权/权重文件；单轴时仅移除原版双轴 WHEN。

    Python 分流已保证每轴不缩小、至少一轴放大。训练权重及计算代码不变。
    该派生路径仍待真实像素验收，不能据静态测试声称单轴 RAVU 已可用。
    """
    if profile == "rgb":
        from .ravu_float import rgb_shader_source
        return rgb_shader_source(single_axis=single_axis,primaries=primaries)
    if profile != "luma":
        raise ValueError("profile must be luma or rgb")
    path = shader_path()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise FinalResizeError("ravu.shader_missing", f"RAVU shader 缺失: {path}") from exc
    if hashlib.sha256(raw).hexdigest() != SHADER_SHA256:
        raise FinalResizeError("ravu.shader_hash", "RAVU shader/权重与锁定版本不一致")
    source = raw.decode("utf-8")
    if source.count(SHADER_WHEN) != 1:
        raise FinalResizeError("ravu.shader_contract", "RAVU WHEN 声明与锁定版本不符")
    return source.replace(SHADER_WHEN, "// AssetMaker: single-axis gate is enforced by final_resize.py", 1) if single_axis else source


def _colour_key(props: Any) -> tuple[int, int, int, int, int]:
    values = []
    for name in ("_Matrix", "_Range", "_Transfer", "_Primaries", "_ChromaLocation"):
        value = props.get(name, 0 if name in ("_Matrix", "_ChromaLocation") else None)
        if not isinstance(value, int) or isinstance(value, bool):
            raise FinalResizeError("ravu.colour", f"RAVU 要求明确的整数颜色属性 {name}")
        values.append(int(value))
    matrix, range_code, transfer, primaries, chroma = values
    if matrix not in (0, 1, 5, 6, 9) or range_code not in (0, 1) or chroma not in range(6):
        raise FinalResizeError("ravu.colour", "要求RGB/601/709/2020NC矩阵及合法 _Range/色度位置")
    if transfer not in (1,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18) or primaries not in (1,5,6,9,12):
        raise FinalResizeError("ravu.colour", "不支持或未标记的transfer/primaries；不隐式转换颜色空间")
    return tuple(values)


def _check_placebo_format(vs: Any, clip: Any) -> None:
    fmt = clip.format
    if fmt.sample_type != vs.INTEGER or fmt.color_family != vs.YUV or fmt.bits_per_sample > 16:
        raise FinalResizeError(
            "ravu.precision", "现成 placebo.Shader 仅接受 YUV16 工作域；RGB/GRAY/RGBS/HDR 尚未验收。"
            "不会隐式量化；需先实现保精度后端，不能切换默认 RIFE 至此后端。")


def _placebo_backend(vs: Any, clip: Any, width: int, height: int,
                     colour: tuple[int, ...], source: str) -> Any:
    from .ravu_float import reconstruct_float
    return reconstruct_float(vs,clip,width,height,colour,source)


def _legacy_yuv16_backend(vs: Any, clip: Any, width: int, height: int,
                          colour: tuple[int, ...], source: str) -> Any:
    """Upstream-only diagnostic/reference, never an automatic production fallback."""
    _check_placebo_format(vs, clip)
    fmt = clip.format
    shader = getattr(getattr(vs.core, "placebo", None), "Shader", None)
    if not callable(shader):
        raise FinalResizeError(
            "ravu.plugin_missing", "缺少经审核的 placebo.Shader；须通过受校验的插件安装流程配置 native_plugin_dirs。"
            "候选路径不提供旧成品缩放模式，也不会自动回退。")
    core = vs.core
    matrix, range_code, transfer, primaries, chroma = colour
    # Plugin caches its first _Range read. Each colour-key gets its own graph;
    # make that graph's properties constant without rewriting the input/editor.
    stable = core.std.SetFrameProps(clip, _Matrix=matrix, _Range=range_code,
                                    _Transfer=transfer, _Primaries=primaries,
                                    _ChromaLocation=chroma)
    work_format = core.query_video_format(vs.YUV, vs.INTEGER, 16,
                                          fmt.subsampling_w, fmt.subsampling_h)
    work = core.resize.Point(stable, format=work_format.id, dither_type="none")
    # Lypheo 2.0.5 Shader has a hardcoded list: Mitchell is supported,
    # Hermite is NOT (unlike Resample's registry). An unknown Shader filter
    # silently selects ewa_lanczos, so never reuse Resample's filter name here.
    processed = shader(work, width=width, height=height, shader_s=source,
                       matrix=_MATRIX[matrix], chroma_loc=chroma + 1,
                       trc=_TRANSFER[transfer], linearize=False,
                       sigmoidize=False, filter="mitchell")
    # Shader returns YUV444P16. Restore native sample depth/chroma on output 0;
    # this is format/chroma conversion, not an additional spatial luma resize.
    restored = core.resize.Lanczos(processed, format=fmt.id,
                                    chromaloc=chroma, dither_type="error_diffusion")
    restored = core.std.CopyFrameProps(restored, clip)
    return core.std.SetFrameProps(restored, _AssetMakerFinalResizer="ravu-zoom-ar-r3")


def chroma_sample_offsets(chroma: int, subsampling_w: int, subsampling_h: int,
                          scale_x: float, scale_y: float) -> tuple[float, float]:
    """保持同一 chroma siting 的物理中心映射，返回 GRAY plane 的 sx/sy。

    plane center p maps to sx + (p + 0.5) * source_plane_size / target_plane_size.
    Offset is (origin / step - 0.5) * (source_luma_size / target_luma_size - 1).
    VS locations: LEFT, CENTER, TOP_LEFT, TOP, BOTTOM_LEFT, BOTTOM.
    """
    if type(chroma) is not int or chroma not in range(6):
        raise FinalResizeError("resize.chroma", "无效的 _ChromaLocation")
    step_x, step_y = 1 << subsampling_w, 1 << subsampling_h
    origin_x = 0.5 if chroma in (0, 2, 4) else step_x / 2
    origin_y = (step_y / 2 if chroma in (0, 1)
                else 0.5 if chroma in (2, 3) else step_y - 0.5)
    return ((origin_x / step_x - 0.5) * (scale_x - 1),
            (origin_y / step_y - 0.5) * (scale_y - 1))


def _hermite_backend(vs: Any, clip: Any, width: int, height: int, chroma: int,
                     *, field: int | None = None) -> Any:
    """逐 GRAY 平面 Hermite，绕开候选 Resample 固定 YUV 色度偏移。

    Lypheo 2.0.5 sets no_widening=false; libplacebo widens the kernel by
    max(src/dst,1). Explicitly disable transfer/sigmoid transformations so the
    FLOAT32 path never normalizes or clips signed/over-one RGBS values.
    Actual GPU precision remains an acceptance gate, not proved by this glue.
    """
    from .ravu_float import require_native
    core = vs.core
    resample = getattr(require_native(vs,"hermite"), "Resample", None)
    if not callable(resample):
        raise FinalResizeError("hermite.plugin_missing", "缺少经审核的 placebo.Resample；"
                               "须配置校验过的 native plugin，绝不改用其他成品缩小算法。")
    fmt = clip.format
    if not ((fmt.sample_type == vs.INTEGER and 8 <= fmt.bits_per_sample <= 16)
            or (fmt.sample_type == vs.FLOAT and fmt.bits_per_sample in (16,32))):
        raise FinalResizeError("hermite.precision", "Hermite 支持整数8-16bit和float16/32；half先精确拓宽")
    dx, dy = chroma_sample_offsets(chroma, fmt.subsampling_w, fmt.subsampling_h,
                                   clip.width / width, clip.height / height)
    vertical_field_shift = field_sample_shift(clip.height, height, field)
    planes = []
    for index in range(fmt.num_planes):
        is_chroma = fmt.color_family == vs.YUV and index > 0
        sw, sh = (fmt.subsampling_w, fmt.subsampling_h) if is_chroma else (0, 0)
        plane = core.std.ShufflePlanes(clip, planes=index, colorfamily=vs.GRAY)
        # Native plugin rejects 10/12/14-bit. Avoid its invalid-bitdepth path;
        # promote all integers to 16-bit, never convert FLOAT32 to UNORM.
        if fmt.sample_type == vs.INTEGER:
            plane = core.resize.Point(plane, format=vs.GRAY16, dither_type="none")
        elif fmt.bits_per_sample == 16:
            plane = core.resize.Point(plane, format=vs.GRAYS, dither_type="none")
        if field is not None and is_chroma and sh > 1:
            raise FinalResizeError("resize.interlaced_geometry","分场仅验证垂直色度子采样0/1")
        phase_y = (dy if is_chroma else 0.0)
        if field is not None:
            phase_y = vertical_field_shift + (dy / 2 if is_chroma else 0.0)
        scaled = resample(plane, width=width >> sw, height=height >> sh,
                           filter="hermite", src_width=float(plane.width),
                           src_height=float(plane.height), sx=dx if is_chroma else 0.0,
                           sy=phase_y,
                           linearize=False,
                           sigmoidize=False, antiring=0.0)
        planes.append(scaled)
    joined = core.std.ShufflePlanes(planes, planes=[0] * len(planes),
                                    colorfamily=fmt.color_family)
    restored = core.resize.Point(joined, format=fmt.id,
        dither_type="none" if fmt.sample_type==vs.FLOAT else "error_diffusion")
    restored = core.std.CopyFrameProps(restored, clip)
    # Source custom/colour props are preserved, but SAR must reflect geometry;
    # keep Resample's explicit SAR recalculation from the full-resolution plane.
    restored = core.std.RemoveFrameProps(restored, props=["_SARNum", "_SARDen"])
    restored = core.std.CopyFrameProps(restored, planes[0], props=["_SARNum", "_SARDen"])
    return core.std.SetFrameProps(restored, _AssetMakerFinalResizer="hermite")


def field_sample_shift(source_height: int, height: int, field: int | None) -> float:
    """Full-frame pixel-centre alignment expressed in separated-field pixels.

    _Field=1 is top and 0 is bottom in R79. Their physical full-frame origins
    differ by half a field pixel; keep that phase when the vertical scale moves.
    """
    if field is None:
        return 0.0
    if type(field) is not int or field not in (0, 1):
        raise FinalResizeError("resize.field", "分场节点 _Field 必须为0或1")
    return (0.25 if field == 0 else -0.25) * (source_height / height - 1)


def _field_shader(source: str, shift: float) -> str:
    if shift == 0:
        return source
    position = "vec2 pos = HOOKED_pos * HOOKED_size;"
    if source.count(position) != 1:
        raise FinalResizeError("ravu.shader_contract", "RAVU 像素中心声明与锁定版本不符")
    literal = format(shift, ".12g")
    if "." not in literal and "e" not in literal:
        literal += ".0"
    return source.replace(position, position[:-1] + f" + vec2(0.0, {literal});", 1)


def _resize_interlaced(vs: Any, clip: Any, width: int, height: int,
                       backend: Callable[..., Any] | None,
                       hermite_backend: Callable[..., Any] | None) -> Any:
    # R79 requires every plane to contain an even number of rows. For 420,
    # source AND target luma heights must therefore be divisible by four.
    if clip.format.subsampling_h > 1:
        raise FinalResizeError("resize.interlaced_geometry","分场仅支持垂直子采样0/1")
    step = 1 << (clip.format.subsampling_h + 1)
    if clip.height % step or height % step:
        raise FinalResizeError("resize.interlaced_geometry",
                               "分场要求源和目标每个平面的高度均为偶数（420高度须4对齐）")
    if clip.num_frames > (2**31 - 1) // 2:
        raise FinalResizeError("resize.interlaced_geometry", "分场后的帧数超过R79上限")
    core = vs.core
    # Both duration switches are deliberately False: keep VFR duration/timestamp
    # exactly. _FieldBased per frame overrides tff, so BFF/TFF changes work.
    fields = core.std.SeparateFields(clip, tff=True, modify_duration=False)
    scaled = resize_final(fields, width=width, height=height // 2,
                           backend=backend, hermite_backend=hermite_backend)
    woven = core.std.DoubleWeave(scaled, tff=True)
    # DoubleWeave n,n+1 is overlapping: select 0,2,... to pair ONLY 2n/2n+1
    # from the same original frame. Never weave adjacent original frames.
    result = core.std.SelectEvery(woven, cycle=2, offsets=[0], modify_duration=False)
    _check_backend_result(clip, result, width, height)
    return core.std.SetFrameProps(result, _AssetMakerFieldResize="same-frame-fields")


def _source_sar(props: Any) -> tuple[Fraction,bool]:
    present=("_SARNum" in props,"_SARDen" in props)
    if present==(False,False):return Fraction(1),True
    num,den=props.get("_SARNum"),props.get("_SARDen")
    # Existing FFmpeg/lsmas assets use 0:1 for unspecified SAR; like absent
    # metadata this has no declared non-square geometry. Keep that common
    # decoder convention compatible, but do not accept a zero denominator.
    if present==(True,True) and type(num) is int and type(den) is int and (num,den)==(0,1):
        return Fraction(1),True
    if present!=(True,True) or any(not isinstance(value,int) or isinstance(value,bool) or value<=0 for value in (num,den)):
        raise FinalResizeError("resize.sar","SAR必须完整且有效；仅缺失或解码器0:1未指定约定可按1:1处理")
    return Fraction(num,den),bool(props.get("_AssetMakerAssumedSourceSAR",0))


def _sar_values(props: Any, source_width: int, source_height: int,
                width: int, height: int) -> tuple[int, int]:
    sar,_=_source_sar(props)
    value = sar * Fraction(source_width * height,source_height * width)
    if max(value.numerator, value.denominator) > 2**63 - 1:
        raise FinalResizeError("resize.sar", "缩放后 SAR 超出帧属性整数范围")
    return value.numerator, value.denominator


def _restore_final_sar(core: Any, result: Any, original: Any) -> Any:
    # Per-frame metadata, independent of the colour-key GPU graph cache. Never
    # keep RAVU's copied old SAR or Hermite's mixed intermediate dimensions.
    def update(n: int, f: Any) -> Any:
        out = f[0].copy()
        sar = _sar_values(f[1].props, original.width, original.height,
                          result.width, result.height)
        for name in ("_SARNum", "_SARDen"):
            if name in out.props:
                del out.props[name]
        if sar is not None:
            out.props["_SARNum"], out.props["_SARDen"] = sar
        for key in ("_AssetMakerSourceSARNum","_AssetMakerSourceSARDen"):
            if key in out.props:
                del out.props[key]
        source_sar,assumed=_source_sar(f[1].props)
        out.props["_AssetMakerSourceSARNum"],out.props["_AssetMakerSourceSARDen"] = source_sar.numerator,source_sar.denominator
        out.props["_AssetMakerAssumedSourceSAR"] = int(assumed)
        return out
    return core.std.ModifyFrame(result, clips=[result, original], selector=update)


def _check_backend_result(source: Any, result: Any, width: int, height: int) -> None:
    if ((result.width, result.height) != (width, height)
            or result.format.id != source.format.id
            or result.num_frames != source.num_frames
            or (result.fps_num, result.fps_den) != (source.fps_num, source.fps_den)):
        raise FinalResizeError("ravu.backend_contract", "RAVU backend 改变了尺寸/格式/位深/时间轴契约")


def resize_final(clip: Any, *, width: int, height: int,
                 backend: Callable[..., Any] | None = None,
                 hermite_backend: Callable[..., Any] | None = None) -> Any:
    """候选 RAVU 放大 / Hermite 缩小 / mixed 先下降轴后上升轴，无回退。

    backend / hermite_backend 注入只用于契约测试，不证明真实 GPU 算法。
    所有 GPU 动作惰性执行，所以图构建不阻断仅请求 output 1/2 的编辑。
    """
    plan = plan_resize(clip.width, clip.height, width, height)
    if plan.kind == "identity":
        return clip
    if clip.format is None:
        raise FinalResizeError("ravu.variable_format", "最终缩放要求固定格式")
    fmt = clip.format
    if width % (1 << fmt.subsampling_w) or height % (1 << fmt.subsampling_h):
        raise ValueError("目标尺寸不符合源格式的色度采样网格")
    import vapoursynth as vs
    core = vs.core
    if fmt.sample_type==vs.FLOAT and fmt.bits_per_sample==16:
        # Every finite IEEE half is exactly representable in float32. Widen
        # once for the WHOLE pipeline, including both mixed stages/fields;
        # restore once at the boundary, not between Hermite and RAVU.
        work_format=core.query_video_format(fmt.color_family,vs.FLOAT,32,
                                            fmt.subsampling_w,fmt.subsampling_h)
        work=core.resize.Point(clip,format=work_format.id,dither_type="none")
        processed=resize_final(work,width=width,height=height,backend=backend,
                                hermite_backend=hermite_backend)
        restored=core.resize.Point(processed,format=fmt.id,dither_type="none")
        _check_backend_result(clip,restored,width,height)
        return restored
    template = core.std.BlankClip(clip, width=width, height=height, keep=True)
    lock = threading.RLock()
    variants: dict[tuple[int, ...], Any] = {}
    shader_texts: dict[int, str] = {}
    interlaced_result: Any = None
    selected_ravu = backend if backend is not None else _placebo_backend
    selected_hermite = hermite_backend if hermite_backend is not None else _hermite_backend

    def evaluate(n: int, f: Any) -> Any:
        nonlocal interlaced_result
        # Route each full source frame before graph-cache lookup; separated
        # fields have _Field, not _FieldBased, and use the progressive branch.
        field_based = f.props.get("_FieldBased", 0)
        if (not isinstance(field_based, int) or isinstance(field_based, bool)
                or int(field_based) not in (0, 1, 2)):
            raise FinalResizeError("resize.field_based", "无效的 _FieldBased，不能推断逐行/隔行语义")
        if int(field_based) in (1, 2):
            with lock:
                if interlaced_result is None:
                    interlaced_result = _resize_interlaced(vs, clip, width, height,
                                                           backend, hermite_backend)
                return interlaced_result
        field = f.props.get("_Field")
        if field is not None:
            if not isinstance(field, int) or isinstance(field, bool) or int(field) not in (0, 1):
                raise FinalResizeError("resize.field", "无效的 _Field")
            field = int(field)
        # RAVU Shader caches range; raw Hermite Resample does not. Only phase
        # creates variants for Hermite, so per-frame HDR/range tags stay intact.
        chroma = f.props.get("_ChromaLocation", 0) if fmt.color_family == vs.YUV else 0
        if not isinstance(chroma, int) or isinstance(chroma, bool) or int(chroma) not in range(6):
            raise FinalResizeError("resize.chroma", "无效的 _ChromaLocation")
        chroma = int(chroma)
        if plan.kind == "downscale":
            colour = (chroma,)
        else:
            colour = _colour_key(f.props)
        key = colour + (-1 if field is None else field,)
        def hermite_stage(node: Any, w: int, h: int) -> Any:
            options = {} if field is None else {"field": field}
            return selected_hermite(vs, node, w, h, chroma, **options)
        with lock:
            if key not in variants:
                if len(variants) >= MAX_COLOUR_VARIANTS:
                    raise FinalResizeError("ravu.colour_variants", "颜色属性变体过多，拒绝无界 GPU 图缓存")
                try:
                    if plan.kind == "downscale":
                        result = hermite_stage(clip, width, height)
                    else:
                        current = clip
                        if plan.kind == "mixed":
                            iw, ih = min(width, clip.width), min(height, clip.height)
                            current = hermite_stage(clip, iw, ih)
                            _check_backend_result(clip, current, iw, ih)
                        primaries = colour[3]
                        if primaries not in shader_texts:
                            shader_texts[primaries] = shader_source(
                                single_axis=width == current.width or height == current.height,
                                profile="rgb",primaries=primaries)
                        text = _field_shader(shader_texts[primaries],
                                             field_sample_shift(current.height, height, field))
                        result = selected_ravu(vs, current, width, height, colour, text)
                    _check_backend_result(clip, result, width, height)
                    stages = {"downscale": "hermite", "ravu": "ravu-zoom-ar-r3",
                              "mixed": "hermite,ravu-zoom-ar-r3"}[plan.kind]
                    result = core.std.SetFrameProps(result, _AssetMakerFinalResizeStages=stages)
                except FinalResizeError:
                    raise
                except Exception as exc:
                    raise FinalResizeError("resize.backend", "候选图初始化失败；检查插件/GPU/驱动，未回退: " + str(exc)) from exc
                variants[key] = result
            return variants[key]

    selected = core.std.FrameEval(template, eval=evaluate, prop_src=clip, clip_src=[clip])
    return _restore_final_sar(core, selected, clip)


def rotate_candidate_source(clip: Any, degrees: int) -> Any:
    """R79 Transpose不倒置SAR；候选在90/270逐帧补正，不假装隔行旋转已支持。"""
    if degrees==0:return clip
    if degrees not in (90,180,270):raise ValueError("rotation must be 0/90/180/270")
    import vapoursynth as vs
    core=vs.core
    clip=guard_candidate_source(clip,rotation=degrees)
    if degrees in (90,270):
        def invert(n: int, f: Any) -> Any:
            out=f.copy()
            sar,assumed=_source_sar(f.props)
            out.props['_SARNum'],out.props['_SARDen']=sar.denominator,sar.numerator
            out.props['_AssetMakerAssumedSourceSAR']=int(assumed)
            return out
        clip=core.std.ModifyFrame(clip,clips=clip,selector=invert)
    if degrees==90:return core.std.FlipHorizontal(core.std.Transpose(clip))
    if degrees==180:return core.std.Turn180(clip)
    return core.std.FlipVertical(core.std.Transpose(clip))


def guard_candidate_source(clip: Any, *, rotation: int) -> Any:
    """只保护即将应用的旋转；裁剪尚未发生，不检查用户尝试的裁剪参数。"""
    if rotation == 0:
        return clip
    import vapoursynth as vs
    def validate(n: int, f: Any) -> Any:
        if f.props.get("_FieldBased",0) in (1,2):
            raise FinalResizeError("resize.upstream_interlaced","候选模板不支持隔行源先旋转；需先按场处理")
        return clip
    return vs.core.std.FrameEval(clip,eval=validate,prop_src=clip,clip_src=[clip])


def guard_candidate_crop(clip: Any, *, top: int, height: int) -> Any:
    """只在output0真正CropAbs前调用，使用已限幅/对齐/取整的最终参数。"""
    import vapoursynth as vs
    def validate(n: int, f: Any) -> Any:
        if f.props.get("_FieldBased",0) in (1,2):
            sh = clip.format.subsampling_h
            step = 1 << (sh+1)
            # R79 CropAbs flips _FieldBased for odd luma top. With no vertical
            # chroma subsampling that is correct for ALL planes, not an error.
            if sh>1 or height % step or (sh==1 and top%4):
                raise FinalResizeError("resize.upstream_interlaced",
                    "实际隔行裁剪要求完整场高度；420的top/height须4对齐")
        return clip
    return vs.core.std.FrameEval(clip,eval=validate,prop_src=clip,clip_src=[clip])


def rife_source_indices(n: int, *, source_fps: Fraction, target_fps: Fraction,
                        output_count: int, source_count: int) -> tuple[int,int]:
    """r9_mod_v33 RIFE/plugin.cpp:79–85,95：尾段重复src0，不无条件ceil。

    第二端仅在有余数且n < output_count - floor(target/source)时请求。
    若启用scene/PSNR，插件也会先请求这一端点，故guard覆盖其请求上界。
    """
    factor = target_fps/source_fps
    if type(n) is not int or not 0 <= n < output_count or factor <= 0:
        raise ValueError("无效RIFE输出索引或帧率")
    first,remainder = divmod(n*factor.denominator,factor.numerator)
    second = first+int(bool(remainder) and n < output_count-factor.numerator//factor.denominator)
    if not 0 <= first <= second < source_count:
        raise FinalResizeError("resize.rife_timeline","RIFE端点超出固定源时间轴")
    return first,second


def guard_rife_sources(result: Any, source: Any) -> Any:
    """即使RIFE磁盘缓存命中，也以原始两端源帧元数据拒绝隔行补帧。

    只保护当前未实现的RIFE分场插帧边界；resize_final本身可处理合法隔行帧。
    不改cache identity、不重建推理、不信任旧缓存可能丢失的_FieldBased标签。
    """
    import vapoursynth as vs
    core = vs.core
    source_fps = Fraction(source.fps_num,source.fps_den)
    target_fps = Fraction(result.fps_num,result.fps_den)
    template = core.std.BlankClip(source,length=result.num_frames,fpsnum=result.fps_num,
                                  fpsden=result.fps_den,keep=True)
    def project(ceiling: bool) -> Any:
        def select(n: int) -> Any:
            indices = rife_source_indices(n,source_fps=source_fps,target_fps=target_fps,
                output_count=result.num_frames,source_count=source.num_frames)
            index = indices[int(ceiling)]
            return core.std.Loop(source[index:index+1],times=result.num_frames)
        return core.std.FrameEval(template,eval=select,clip_src=[source])
    endpoints = [project(False),project(True)]
    def validate(n: int, f: Any) -> Any:
        if any(frame.props.get("_FieldBased",0) in (1,2) for frame in f):
            raise FinalResizeError("resize.upstream_rife_interlaced",
                                   "候选RIFE不支持隔行补帧；关闭RIFE或先显式去隔行，不复用不安全旧缓存")
        return result
    return core.std.FrameEval(result,eval=validate,prop_src=endpoints,clip_src=[result,*endpoints])


__all__ = ["FinalResizeError", "ResizePlan", "plan_resize", "resize_final", "chroma_sample_offsets",
           "rotate_candidate_source", "guard_candidate_source", "guard_candidate_crop", "guard_rife_sources", "rife_source_indices"]
