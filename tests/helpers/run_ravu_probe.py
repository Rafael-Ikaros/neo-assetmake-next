"""R79 候选缩放探针；默认只用现有 runtime，不执行下载代码。

--dll 会显式加载第三方 DLL，必须先取得本会话所需的执行许可。本文件的
存在/--help/语法通过不代表许可已出现或已批准，也不代表 RAVU 验收完成。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
DLL_SHA256 = "4f33469d51e14b182fabfc8d6c129562f7d7a131295bc2e2ec17c2323dc59259"


def load_runtime(app_dir: Path):
    runtime = app_dir / "tools/media/runtime"
    package = runtime / "Lib/site-packages/vapoursynth"
    for name in ("VAPOURSYNTH_PLUGIN_PATH", "VAPOURSYNTH_PYTHON_PATH",
                 "VAPOURSYNTH_CONF_PATH", "PYTHONHOME", "PYTHONPATH"):
        os.environ.pop(name, None)
    os.environ["VAPOURSYNTH_EXTRA_PLUGIN_PATH"] = ""
    handles = [os.add_dll_directory(str(path)) for path in (runtime, package)]
    spec = importlib.util.spec_from_file_location("vapoursynth", package / "__init__.py",
                                                submodule_search_locations=[str(package)])
    vs = importlib.util.module_from_spec(spec)
    sys.modules["vapoursynth"] = vs
    spec.loader.exec_module(vs)
    sys.path.insert(0, str(ROOT / "resources/vapoursynth/python"))
    sys.path.insert(0, str(ROOT))
    return vs, handles


def draw_source(vs, frames: int):
    base = vs.core.std.BlankClip(width=64, height=48, length=frames,
                                 format=vs.YUV444P16, fpsnum=24, fpsden=1)
    def draw(n, f):
        out = f.copy()
        for y in range(48):
            for x in range(64):
                out[0][y, x] = 56000 if ((x//4+y//4+n)%2 or x == y) else 8000
                out[1][y, x] = 20000 + ((x+n)%64)*300
                out[2][y, x] = 20000 + ((y+n)%48)*450
        return out
    source = vs.core.std.ModifyFrame(base, clips=base, selector=draw)
    return vs.core.std.SetFrameProps(source, _Range=1, _Matrix=1, _Transfer=1,
                                     _Primaries=1, _ChromaLocation=0, ProbeMarker="kept")


def read_frame(node, n=0):
    with node.get_frame(n) as frame:
        planes = [bytes(frame[index]) for index in range(frame.format.num_planes)]
        return {"width": frame.width, "height": frame.height, "format": frame.format.name,
                "sha256": hashlib.sha256(b"".join(planes)).hexdigest(),
                "plane_sha256": [hashlib.sha256(plane).hexdigest() for plane in planes],
                "props": {name: str(value) for name, value in frame.props.items()}}, planes


def existing_cases(vs, source, output: Path | None = None):
    from assetmaker_vs.final_resize import _hermite_backend, _legacy_yuv16_backend, resize_final
    core = vs.core
    if any(plugin.namespace == "placebo" for plugin in core.plugins()):
        raise RuntimeError("existing-only probe refuses a preloaded placebo plugin")
    result = {}
    identity = resize_final(source, width=64, height=48)
    assert identity is source
    result["identity"], _ = read_frame(identity)
    for name,width,height in [("downscale",32,24),("mixed",32,73)]:
        pending_geometry = resize_final(source,width=width,height=height)
        read_frame(source)  # editor still works before candidate output request
        try:
            pending_geometry.get_frame(0)
        except Exception as exc:
            assert "hermite.plugin_missing" in str(exc), str(exc)
            result[name+"_missing_plugin"] = str(exc)
        else:
            raise AssertionError("missing Hermite silently used another scaler")
    # Candidate output is constructed but never requested: editor stays usable.
    pending = resize_final(source, width=97, height=73)
    result["editor_after_construct"], _ = read_frame(source)
    try:
        pending.get_frame(0)
    except Exception as exc:
        assert "ravu.plugin_missing" in str(exc), str(exc)
        result["missing_plugin_error"] = str(exc)
    else:
        raise AssertionError("missing plugin was silently accepted")
    def fake_backend(vs, clip, width, height, colour, shader):
        return vs.core.resize.Bicubic(clip, width=width, height=height,
                                      filter_param_a=1/3,filter_param_b=1/3)
    fake = resize_final(source, width=97, height=73, backend=fake_backend)
    result["fake_backend_Mitchell_NOT_RAVU"], _ = read_frame(fake)
    assert result["fake_backend_Mitchell_NOT_RAVU"]["sha256"] == read_frame(core.resize.Bicubic(source, width=97, height=73, filter_param_a=1/3, filter_param_b=1/3))[0]["sha256"]
    # Real zimg phase regression through the real format-restoration helper,
    # with a self-written traditional scaler in place of the unapproved DLL.
    subsampled = core.resize.Lanczos(source, format=vs.YUV420P16, chromaloc=1)
    subsampled = core.std.SetFrameProps(subsampled, _ChromaLocation=1)
    captured = {}
    def fake_shader(clip, **kwargs):
        assert kwargs["chroma_loc"] == 2
        assert kwargs["trc"] == 1
        assert kwargs["filter"] == "mitchell"  # Shader list != Resample registry.
        output = core.resize.Bicubic(clip, width=98, height=74, format=vs.YUV444P16,
                                     filter_param_a=1/3,filter_param_b=1/3)
        captured["output"] = output
        return output
    proxy = SimpleNamespace(INTEGER=vs.INTEGER, YUV=vs.YUV, core=SimpleNamespace(
        std=core.std, resize=core.resize, query_video_format=core.query_video_format,
        placebo=SimpleNamespace(Shader=fake_shader)))
    restored = _legacy_yuv16_backend(proxy, subsampled, 98, 74, (1,1,1,1,1), "not executed")
    result["center_chroma_restore_fake_backend"], _ = read_frame(restored)
    explicit = core.resize.Lanczos(captured["output"], format=vs.YUV420P16,
                                   chromaloc=1, dither_type="error_diffusion")
    implicit = core.resize.Lanczos(captured["output"], format=vs.YUV420P16,
                                   dither_type="error_diffusion")
    result["center_explicit"], _ = read_frame(explicit)
    result["implicit_left_control"], _ = read_frame(implicit)
    assert result["center_chroma_restore_fake_backend"]["sha256"] == result["center_explicit"]["sha256"]
    assert result["center_explicit"]["plane_sha256"][1:] != result["implicit_left_control"]["plane_sha256"][1:]
    # Float source output remains available to editor; no integer conversion.
    rgb = core.resize.Lanczos(source, format=vs.RGBS, range_s="full")
    pending_float = resize_final(rgb, width=97, height=73)
    result["float_editor"], _ = read_frame(rgb)
    try:
        pending_float.get_frame(0)
    except Exception as exc:
        assert "ravu.plugin_missing" in str(exc), str(exc)
        result["float_pending_strict_native"] = str(exc)
    else:
        raise AssertionError("float source was silently quantized")
    # Evaluate a possible future non-Lanczos downscaler independently of the
    # candidate path. This is evidence, not a product algorithm selection.
    extended_rgb = core.std.Expr(rgb,expr=["1.5","-0.25","0.125"])
    mitchell_rgb = core.resize.Bicubic(extended_rgb,width=21,height=17,
                                      filter_param_a=1/3,filter_param_b=1/3)
    record, _ = read_frame(mitchell_rgb)
    with mitchell_rgb.get_frame(0) as frame:
        values = [float(frame[index][8,10]) for index in range(3)]
    assert all(abs(value-expected)<1e-5 for value,expected in zip(values,[1.5,-0.25,0.125])),values
    record["center_values"] = values
    result["Mitchell_downscale_RGBS_evaluation_NOT_product_selection"] = record
    gray = core.std.BlankClip(source,format=vs.GRAYS)
    def checker(n,f):
        dst = f.copy()
        for y in range(48):
            for x in range(64):
                dst[0][y,x] = float((x+y)%2)
        return dst
    gray = core.std.ModifyFrame(gray,clips=gray,selector=checker)
    filtered = core.resize.Bicubic(gray,width=21,height=17,
                                   filter_param_a=1/3,filter_param_b=1/3)
    point = core.resize.Point(gray,width=21,height=17)
    import statistics
    def interior_variance(node):
        with node.get_frame(0) as frame:
            return statistics.pvariance(float(frame[0][y,x])
                for y in range(2,15) for x in range(2,19))
    filtered_variance, point_variance = interior_variance(filtered),interior_variance(point)
    assert filtered_variance < point_variance*0.1,(filtered_variance,point_variance)
    result["Mitchell_antialias_evaluation_NOT_product_selection"] = {
        "filtered_variance": filtered_variance,"point_control_variance": point_variance,
        "kernel": "zimg Bicubic B=C=1/3", "size": [21,17]}
    # Exercise the real plane/phase/bitdepth/SAR glue on existing R79, replacing
    # only GPU Resample with a self-written zimg Hermite test double.
    gpu_calls = []
    def fake_resample(plane, **kw):
        assert kw["filter"] == "hermite" and not kw["linearize"] and not kw["sigmoidize"]
        assert kw["antiring"] == 0
        assert ((plane.format.sample_type == vs.INTEGER and plane.format.bits_per_sample == 16)
                or (plane.format.sample_type == vs.FLOAT and plane.format.bits_per_sample == 32))
        gpu_calls.append({"format":plane.format.name,"width":kw["width"],"height":kw["height"],
                          "sx":kw["sx"],"sy":kw["sy"]})
        raw_plane = core.std.RemoveFrameProps(plane,props=["_Field"])
        return core.resize.Bicubic(raw_plane,width=kw["width"],height=kw["height"],
            src_left=kw["sx"],src_top=kw["sy"],src_width=kw["src_width"],src_height=kw["src_height"],
            filter_param_a=0,filter_param_b=0)
    hermite_proxy = SimpleNamespace(INTEGER=vs.INTEGER,FLOAT=vs.FLOAT,YUV=vs.YUV,
        GRAY=vs.GRAY,GRAY16=vs.GRAY16,core=SimpleNamespace(std=core.std,resize=core.resize,
            assetmaker_placebo=SimpleNamespace(Resample=fake_resample,
                Capabilities=lambda: dict(abi=1,strict_dispatch=1,float32_textures=1,
                                          renderer_bypass=1,hermite_widening=1))))
    def fake_hermite(vs,clip,width,height,chroma,**options):
        return _hermite_backend(hermite_proxy,clip,width,height,chroma,**options)
    def sar_tags(n,f):
        out = f.copy()
        out.props["_SARNum"],out.props["_SARDen"] = n+1,1
        return out
    tagged = core.std.ModifyFrame(source,clips=source,selector=sar_tags)
    ten = core.resize.Point(tagged,format=vs.YUV420P10,dither_type="none")
    phase_records = []
    import array
    for location in range(6):
        located = core.std.SetFrameProps(ten,_ChromaLocation=location)
        down = resize_final(located,width=32,height=20,hermite_backend=fake_hermite)
        actual,planes = read_frame(down)
        second,_ = read_frame(down,1)
        assert actual["format"] == "YUV420P10"
        assert (actual["props"]["_SARNum"],actual["props"]["_SARDen"]) == ("5","6")
        assert (second["props"]["_SARNum"],second["props"]["_SARDen"]) == ("5","3")
        assert actual["props"]["_ChromaLocation"] == str(location)
        work = core.resize.Point(located,format=vs.YUV420P16,dither_type="none")
        expected = core.resize.Bicubic(work,width=32,height=20,chromaloc_in=location,
            chromaloc=location,filter_param_a=0,filter_param_b=0)
        expected = core.resize.Point(expected,format=vs.YUV420P10,dither_type="error_diffusion")
        _,expected_planes = read_frame(expected)
        maximum = max(abs(a-b) for raw,ref in zip(planes,expected_planes)
                      for a,b in zip(array.array("H",raw),array.array("H",ref)))
        assert maximum <= 2,(location,maximum)
        phase_records.append({"chroma":location,"max_delta_vs_zimg_hermite":maximum,
                              "sha256":actual["sha256"]})
    result["Hermite_plane_phase_10bit_fake_backend_NOT_GPU"] = phase_records
    float_down = resize_final(extended_rgb,width=21,height=17,hermite_backend=fake_hermite)
    result["Hermite_RGBS_fake_backend_NOT_GPU"],_ = read_frame(float_down)
    with float_down.get_frame(0) as frame:
        actual_values = [float(frame[i][8,10]) for i in range(3)]
    assert all(abs(a-b)<1e-5 for a,b in zip(actual_values,[1.5,-0.25,0.125]))
    result["Hermite_RGBS_fake_backend_NOT_GPU"]["center_values"] = actual_values
    mixed = resize_final(ten,width=32,height=74,backend=fake_backend,
                          hermite_backend=fake_hermite)
    result["mixed_Hermite_RAVU_test_doubles_NOT_GPU"],_ = read_frame(mixed)
    mixed_props = result["mixed_Hermite_RAVU_test_doubles_NOT_GPU"]["props"]
    assert (mixed_props["_SARNum"],mixed_props["_SARDen"]) == ("37","12")
    assert mixed_props["_AssetMakerFinalResizeStages"] == "hermite,ravu-zoom-ar-r3"
    if output is not None:
        result["new_checker_flat_ramp_test_double_NOT_GPU"] = hermite_gpu_checks(
            vs, source, output, hermite_backend=fake_hermite)
    def draw_fields(n, f):
        out = f.copy()
        for y in range(48):
            for x in range(64):
                out[0][y,x] = 10000 if y%2 == 0 else 50000
        return out
    fields = core.std.ModifyFrame(source,clips=source,selector=draw_fields)
    field_results = []
    for field_based in (1,2):
        tagged_fields = core.std.SetFrameProps(fields,_FieldBased=field_based)
        assert resize_final(tagged_fields,width=64,height=48) is tagged_fields
        old = core.resize.Lanczos(tagged_fields,width=64,height=24)
        _,old_planes = read_frame(old)
        rows = array.array("H",old_planes[0])[::64]
        assert list(rows) == [10000 if y%2 == 0 else 50000 for y in range(24)]
        resized_targets = []
        for width,height in ((64,24),(96,72),(32,72),(96,24)):
            pending = resize_final(tagged_fields,width=width,height=height,
                                   backend=fake_backend,hermite_backend=fake_hermite)
            record,planes = read_frame(pending)
            actual_rows = array.array("H",planes[0])[::width]
            assert list(actual_rows) == [10000 if y%2 == 0 else 50000 for y in range(height)]
            assert record["props"]["_FieldBased"] == str(field_based)
            assert "_Field" not in record["props"]
            assert pending.num_frames == tagged_fields.num_frames
            assert (pending.fps_num,pending.fps_den) == (tagged_fields.fps_num,tagged_fields.fps_den)
            resized_targets.append([width,height])
        try:
            resize_final(tagged_fields,width=97,height=73,backend=fake_backend,
                          hermite_backend=fake_hermite).get_frame(0)
        except Exception as exc:
            assert "resize.interlaced_geometry" in str(exc),str(exc)
        else:
            raise AssertionError("odd interlaced target height was silently accepted")
        field_results.append({"field_based":field_based,"identity_same_object":True,
                              "r79_reference_field_values":list(rows),"resized_targets":resized_targets,
                              "odd_target_rejected":True})
    result["interlaced_BFF_TFF_fields"] = field_results
    from tests.helpers.field_resize_checks import run_checks as field_checks
    result["field_resize_vfr_YUV_RGB_test_doubles"] = field_checks(vs)
    result["fake_Resample_calls"] = gpu_calls
    result["ravu_verified"] = False
    result["hermite_gpu_verified"] = False
    return result


RAVU_CONTRAST_TARGETS = (
    ("dual_axis", 97, 73),
    ("width_only", 97, 48),
    ("height_only", 64, 73),
    ("mixed_width_down", 32, 73),
    ("mixed_height_down", 97, 24),
)
GPU_CHECKS_PREPARED = [name for name, _, _ in RAVU_CONTRAST_TARGETS] + [
    "sentinel", "hermite_checker_antialias", "hermite_flat", "hermite_ramp"]


def disabled_ravu_shader(source: str) -> str:
    """Disable the sole LUMA pass even when its single-axis WHEN was removed.

    Keep every weight and arithmetic line. Do not change a scale, filter or
    colour parameter to make the negative control different from the product.
    """
    lines = source.splitlines(keepends=True)
    hooks = [line.strip() for line in lines if line.startswith("//!HOOK")]
    if hooks != ["//!HOOK LUMA"]:
        raise ValueError("negative control requires exactly one LUMA hook")
    result = []
    for line in lines:
        if line.startswith("//!WHEN"):
            continue
        result.append(line)
        if line.startswith("//!HOOK LUMA"):
            if not line.endswith("\n"):
                result.append("\n")
            result.append("//!WHEN 0\n")
    return "".join(result)


def luma_difference(enabled: bytes, disabled: bytes) -> dict:
    import array
    if not enabled or len(enabled) != len(disabled) or len(enabled) % 2:
        raise ValueError("expected equal nonempty uint16 luma planes")
    left, right = array.array("H", enabled), array.array("H", disabled)
    deltas = [abs(a-b) for a, b in zip(left, right)]
    return {"changed_samples": sum(delta != 0 for delta in deltas),
            "max_code_delta": max(deltas),
            "mean_abs_code_delta": sum(deltas)/len(deltas)}


def ravu_contrasts(vs, source, output: Path) -> dict:
    from assetmaker_vs.final_resize import _hermite_backend, _placebo_backend, resize_final
    # Both members of a mixed contrast share the *same* Hermite VideoNode,
    # not merely nominally equal dimensions/options or algorithm labels.
    intermediates = {}
    def shared_hermite(vs, clip, width, height, chroma):
        key = (id(clip), width, height, chroma)
        if key not in intermediates:
            intermediates[key] = _hermite_backend(vs, clip, width, height, chroma)
        return intermediates[key]

    result = {}
    for name, width, height in RAVU_CONTRAST_TARGETS:
        inputs = {}
        def enabled_backend(vs, clip, w, h, colour, shader):
            inputs["enabled"] = clip
            return _placebo_backend(vs, clip, w, h, colour, shader)
        def disabled_backend(vs, clip, w, h, colour, shader):
            inputs["disabled"] = clip
            return _placebo_backend(vs, clip, w, h, colour, disabled_ravu_shader(shader))

        records, pixels = {}, {}
        for label, backend in (("enabled", enabled_backend), ("disabled", disabled_backend)):
            start = time.perf_counter()
            node = resize_final(source, width=width, height=height, backend=backend,
                                 hermite_backend=shared_hermite)
            records[label], planes = read_frame(node)
            records[label]["construction_and_first_frame_seconds"] = time.perf_counter()-start
            pixels[label] = planes[0]
            (output/f"{name}-{label}.yuv444p16le").write_bytes(b"".join(planes))
        assert inputs["enabled"] is inputs["disabled"], f"{name}: different upstream nodes"
        assert ((records["enabled"]["width"], records["enabled"]["height"])
                == (records["disabled"]["width"], records["disabled"]["height"])
                == (width, height)), f"{name}: output dimensions differ"
        assert records["enabled"]["format"] == records["disabled"]["format"] == "YUV444P16"
        metrics = luma_difference(pixels["enabled"], pixels["disabled"])
        assert metrics["changed_samples"] > 0, f"{name}: RAVU did not change luma pixels"
        records["luma_difference"] = metrics
        records["shared_upscale_input"] = {
            "width": inputs["enabled"].width, "height": inputs["enabled"].height}
        result[name] = records
    return result


def hermite_antialias_metrics(filtered: bytes, point: bytes, width: int, height: int) -> dict:
    import array
    import statistics
    if width < 8 or height < 8 or len(filtered) != width*height*2 or len(point) != len(filtered):
        raise ValueError("expected tightly packed uint16 planes at least 8x8")
    def interior(raw):
        data = array.array("H", raw)
        return [data[y*width+x]/65535 for y in range(2, height-2) for x in range(2, width-2)]
    actual, control = interior(filtered), interior(point)
    actual_variance, control_variance = statistics.pvariance(actual), statistics.pvariance(control)
    mean = statistics.mean(actual)
    assert control_variance > 0.1, "Point negative control does not expose checker aliasing"
    assert actual_variance < control_variance*0.05, "Hermite failed to suppress checker aliasing"
    assert abs(mean-0.5) < 0.02, "Hermite destroyed checker DC/brightness"
    return {"hermite_variance": actual_variance, "point_variance": control_variance,
            "hermite_mean": mean, "interior_border": 2,
            "maximum_variance_ratio": 0.05}


def hermite_gpu_checks(vs, source, output: Path, *, hermite_backend=None) -> dict:
    """Native Hermite vs independent Point, flat and analytic ramp controls.

    With no injection this exercises the native GPU path. Existing-runtime
    mode explicitly injects its zimg test double and labels that result NOT_GPU.
    No RAVU stage or stage-property string is used as antialias evidence.
    """
    from assetmaker_vs.final_resize import resize_final
    core = vs.core
    base = core.std.BlankClip(source, width=128, height=96, format=vs.YUV444P16,
                              color=[0, 32768, 32768])
    def checker(n, f):
        dst = f.copy()
        for y in range(96):
            for x in range(128):
                dst[0][y, x] = 65535*((x+y)%2)
        return dst
    def ramp(n, f):
        dst = f.copy()
        for y in range(96):
            for x in range(128):
                dst[0][y, x] = round(65535*(x+0.5)/128)
        return dst
    def tagged(node):
        return core.std.SetFrameProps(node, _Range=1, _Matrix=1, _Transfer=1,
                                      _Primaries=1, _ChromaLocation=0)
    pattern = tagged(core.std.ModifyFrame(base, clips=base, selector=checker))
    width, height = 31, 23  # Both non-integer shrink factors, not a 2x special case.
    filtered = resize_final(pattern, width=width, height=height, hermite_backend=hermite_backend)
    point = core.resize.Point(pattern, width=width, height=height)
    filtered_record, filtered_planes = read_frame(filtered)
    point_record, point_planes = read_frame(point)
    metrics = hermite_antialias_metrics(filtered_planes[0], point_planes[0], width, height)
    for name, planes in (("hermite-checker", filtered_planes), ("point-checker", point_planes)):
        (output/f"{name}.yuv444p16le").write_bytes(b"".join(planes))

    import array
    flat = tagged(core.std.BlankClip(base, color=[16384, 32768, 32768]))
    flat_record, flat_planes = read_frame(resize_final(flat, width=width, height=height,
                                                       hermite_backend=hermite_backend))
    flat_error = max(abs(value-16384) for value in array.array("H", flat_planes[0]))
    assert flat_error <= 8, "Hermite failed flat/DC preservation"
    gradient = tagged(core.std.ModifyFrame(base, clips=base, selector=ramp))
    ramp_record, ramp_planes = read_frame(resize_final(gradient, width=width, height=height,
                                                       hermite_backend=hermite_backend))
    values = array.array("H", ramp_planes[0])
    ramp_error = max(abs(values[y*width+x]-65535*(x+0.5)/width)
                     for y in range(2, height-2) for x in range(2, width-2))
    assert ramp_error < 65535*0.01, "Hermite lost the low-frequency gradient"
    return {"source_size": [128,96], "target_size": [width,height],
            "hermite": filtered_record, "point_control": point_record,
            "checker_metrics": metrics, "flat": flat_record, "flat_max_code_error": flat_error,
            "ramp": ramp_record, "ramp_max_code_error": ramp_error}


def gpu_cases(*args, **kwargs):
    """Retired Lypheo/LUMA experiment, intentionally cannot load any DLL.

    Strict MAIN uses different contracts: WHEN=false/missing BIND MUST fail.
    It is prepared separately in probe_strict_native.py with an actual build
    hash, never silently substituted into the old wheel experiment.
    """
    raise RuntimeError("legacy Lypheo/LUMA probe retired; use probe_strict_native.py after authorization")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dll", type=Path, help="EXPLICIT external DLL load; requires execution permission")
    parser.add_argument("--frames", type=int, default=30)
    args = parser.parse_args(argv)
    if args.dll:
        parser.error("--dll旧Lypheo/LUMA实验已停用；严格MAIN协议请使用probe_strict_native.py及实际构建SHA，仍须执行授权")
    if args.frames < 2 or args.frames > 300:
        parser.error("frames must be between 2 and 300")
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"python": sys.version, "executable": sys.executable,
              "mode": "external-dll" if args.dll else "existing-runtime-only",
              "gpu_checks_prepared": list(GPU_CHECKS_PREPARED),
              "gpu_checks_status": "not_run", "default_switch_accepted": False}
    try:
        vs, handles = load_runtime(args.app_dir.resolve())
        report.update(vs=str(vs.__version__), api=str(vs.core.api_version))
        source = draw_source(vs,args.frames)
        if args.dll:
            report["gpu_checks_status"] = "attempted_not_completed"
            report["cases"] = gpu_cases(vs,source,args.dll.resolve(),args.output,args.frames)
            report["gpu_checks_status"] = "completed"
        else:
            report["cases"] = existing_cases(vs,source,args.output)
        report["status"] = "passed"
    except Exception as exc:
        report.update(status="failed", error=str(exc))
    (args.output/"result.json").write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=True,indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
