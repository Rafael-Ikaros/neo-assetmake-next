"""严格 FLOAT32 RAVU 适配；不使用上游 YUV16 Shader 作为浮点回退。

RGB variant uses one luma classifier and shared adaptive weights for R/G/B.
Native upload/classification/36-tap reconstruction use RAW FLOAT32. Only the
16-sample AR neighborhood gets a local reversible mapping, with lo/hi restored
to the original domain. No remote extremum can alter another pixel's class.
Transfer/gamut are not changed, linearized or tone-mapped by the RAVU stage.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from typing import Any

RGB_SHA256 = "3262afa5a27ff7ee7c95c34f86ffeea69de8526c70de593bcb8d4bb09e0e919f"
_PRIMARIES = {1:(0.2126,0.7152,0.0722), 5:(0.299,0.587,0.114),
              6:(0.299,0.587,0.114), 9:(0.2627,0.6780,0.0593),
              # H.273 code12 / SMPTE ST432-1 Display P3, D65 white.
              # Y row from RGB xy -> XYZ with D65, not BT.709 coefficients.
              12:(0.2289745640697488,0.6917385218365064,0.079286914093745)}


def require_native(vs: Any, operation: str) -> Any:
    from .final_resize import FinalResizeError
    plugin = getattr(vs.core,"assetmaker_placebo",None)
    function = getattr(plugin,"Capabilities",None)
    code = "hermite.plugin_missing" if operation == "hermite" else "ravu.plugin_missing"
    if not callable(function):
        raise FinalResizeError(code,"缺少默认 RAVU/Hermite 所需的 assetmaker_placebo ABI1；"
            "请将经清单校验的完整原生包安装至应用/源码根的 tools/vs-ravu，"
            "参见 docs/ravu-testing.md。旧 placebo DLL 或 Lanczos 不是回退。")
    values = function()
    keys = ("abi","strict_dispatch","float32_textures","renderer_bypass","hermite_widening")
    if operation == "ravu":
        keys += ("raw_signal",)
    for key in keys:
        if type(values.get(key)) is not int or values[key] != 1:
            raise FinalResizeError("resize.native_abi",f"原生后端能力不符: {key}")
    return plugin


def rgb_shader_source(*, single_axis: bool, primaries: int) -> str:
    from .final_resize import FinalResizeError, SHADER_WHEN
    root = Path(__file__).resolve().parents[2]/"shaders/ravu"
    try:
        raw = (root/"ravu-zoom-ar-r3-rgb.hook").read_bytes()
    except OSError as exc:
        raise FinalResizeError("ravu.shader_missing","缺少锁定的 RGB RAVU shader") from exc
    if hashlib.sha256(raw).hexdigest() != RGB_SHA256:
        raise FinalResizeError("ravu.shader_hash","RGB RAVU 权重与锁定版本不符")
    source = raw.decode("utf-8")
    # Vulkan formats.c distinguishes rgba16f (float32 host / fp16 GPU) from
    # rgba16hf (half host). Preserve upstream LUT semantics; signal textures
    # are independently required to be FLOAT32 by the native adapter.
    if source.count("//!FORMAT rgba16f") != 2:
        raise FinalResizeError("ravu.shader_contract","RGB LUT format declarations changed")
    if primaries not in _PRIMARIES:
        raise FinalResizeError("ravu.primaries","当前分类器支持709、601系、2020与P3-D65 primaries")
    old = "const vec3 color_primary = vec3(0.2126, 0.7152, 0.0722);"
    if source.count(old) != 1 or source.count(SHADER_WHEN) != 1:
        raise FinalResizeError("ravu.shader_contract","RGB shader 声明发生变化")
    values = ", ".join(format(v,".8f") for v in _PRIMARIES[primaries])
    source = source.replace(old,f"const vec3 color_primary = vec3({values});",1)
    eigen = "float sqrtL1 = sqrt(L1), sqrtL2 = sqrt(L2);"
    if source.count(eigen) != 1:
        raise FinalResizeError("ravu.shader_contract","RGB 特征值声明发生变化")
    source = source.replace(eigen,
        "float sqrtL1 = sqrt(max(L1, 0.0)), sqrtL2 = sqrt(max(L2, 0.0));",1)
    if single_axis:
        source = source.replace(SHADER_WHEN,"// AssetMaker: non-decreasing host geometry gate",1)
    # Keep classifier and all 36 learned-tap operations in the raw domain.
    # Only AR powers need a bounded local domain; include [0,1] so ordinary
    # source neighborhoods are unchanged. Each channel has its own local span.
    ar = "w = texture(ravu_zoom_lut3_ar,"
    if len(re.findall(r"(?m)^res \+= sample\d+ \* w\[[0-3]\];$",source)) != 36 or ar not in source:
        raise FinalResizeError("ravu.shader_contract","RGB RAVU 36-tap 声明发生变化")
    prefix,tail = source.split(ar,1)
    tail = ar+tail
    indices = (7,8,9,10,13,14,15,16,19,20,21,22,25,26,27,28)
    local = ["vec3 ar_lo = vec3(0.0);", "vec3 ar_hi = vec3(1.0);"]
    for i in indices:
        local += [f"ar_lo = min(ar_lo, sample{i});",f"ar_hi = max(ar_hi, sample{i});"]
    local.append("vec3 ar_span = ar_hi - ar_lo;")
    for i in indices:
        local.append(f"vec3 ar_sample{i} = (sample{i} - ar_lo) / ar_span;")
    tail = re.sub(r"\bsample(\d+)\b",lambda m:"ar_"+m[0] if int(m[1]) in indices else m[0],tail)
    restore = "lo = 1.1 - lo2 / lo;"
    if tail.count(restore) != 1:
        raise FinalResizeError("ravu.shader_contract","RGB AR 边界声明发生变化")
    tail = tail.replace(restore,restore+"\nhi = hi * ar_span + ar_lo;\nlo = lo * ar_span + ar_lo;",1)
    return prefix+"\n".join(local)+"\n"+tail


def reconstruct_float(vs: Any, clip: Any, width: int, height: int,
                      colour: tuple[int,...], shader: str) -> Any:
    from .final_resize import FinalResizeError
    native = require_native(vs,"ravu")
    function = getattr(native,"RavuFloat",None)
    if not callable(function):
        raise FinalResizeError("resize.native_abi","严格浮点 RAVU 函数缺失")
    fmt,core = clip.format,vs.core
    if not ((fmt.sample_type == vs.FLOAT and fmt.bits_per_sample in (16,32))
            or (fmt.sample_type == vs.INTEGER and 8 <= fmt.bits_per_sample <= 16)):
        raise FinalResizeError("ravu.precision","RAVU 支持8-16位整数或float16/32，half仅精确拓宽后处理")
    if fmt.color_family not in (vs.RGB,vs.YUV,vs.GRAY):
        raise FinalResizeError("ravu.format","不支持的颜色家族")
    matrix,range_code,transfer,primaries,chroma = colour
    work_id = vs.GRAYS if fmt.color_family == vs.GRAY else vs.RGBS
    if fmt.id == work_id and range_code == 1:
        work = clip
    else:
        # No width/height: only matrix/range/chroma/depth conversion. R79 zimg
        # handles _Field chroma geometry for separated fields here.
        work = core.resize.Lanczos(clip,format=work_id,range_s="full",dither_type="none")
    rendered = function(work,width=width,height=height,shader_s=shader)
    if fmt.id == work_id and range_code == 1:
        restored = rendered
    else:
        options = dict(format=fmt.id,range_s="full" if range_code else "limited",
                       dither_type="none" if fmt.sample_type==vs.FLOAT else "error_diffusion")
        if fmt.color_family == vs.YUV:
            options.update(matrix=matrix,chromaloc=chroma)
        restored = core.resize.Lanczos(rendered,**options)
    restored = core.std.CopyFrameProps(restored,clip)
    restored = core.std.CopyFrameProps(restored,rendered,
        props=["_AssetMakerNativeABI","_AssetMakerHookDispatches"])
    return core.std.SetFrameProps(restored,_AssetMakerFinalResizer="ravu-zoom-ar-r3",
                                  _AssetMakerRavuProfile="rgb-float32-local-ar")
