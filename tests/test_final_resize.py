"""RAVU 候选控制层契约；fake backend 不代表 GPU/HOOK 验收通过。"""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from resources.vapoursynth.python.assetmaker_vs import final_resize as resize

PROPS = {"_Matrix": 1, "_Range": 1, "_Transfer": 1,
         "_Primaries": 1, "_ChromaLocation": 0}


def clip(width=64, height=48, *, sample_type=0, family=1, subsampling=0):
    return SimpleNamespace(width=width, height=height, num_frames=40,
        fps_num=24000, fps_den=1001,
        format=SimpleNamespace(id=100, sample_type=sample_type, color_family=family,
                               bits_per_sample=32 if sample_type==1 else 16, num_planes=3, subsampling_w=subsampling,
                               subsampling_h=subsampling))


def resized(source, width, height):
    result = clip(width, height)
    result.format = source.format
    return result


class FakeCore:
    def __init__(self):
        self.resize = SimpleNamespace(Lanczos=Mock(side_effect=lambda source, **kw:
            resized(source, kw.get("width", source.width), kw.get("height", source.height))))
        self.std = SimpleNamespace(
            BlankClip=Mock(side_effect=lambda source, **kw: resized(source, kw["width"], kw["height"])),
            FrameEval=Mock(side_effect=self.frame_eval),
            SetFrameProps=Mock(side_effect=lambda source,**kw: source),
            ModifyFrame=Mock(side_effect=lambda source,**kw: source))

    def frame_eval(self, template, *, eval, prop_src, clip_src):
        template.evaluate = lambda props=PROPS: eval(0, SimpleNamespace(props=props))
        return template


class FinalResizeTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.vs = SimpleNamespace(core=self.core, INTEGER=0, FLOAT=1, YUV=1, GRAY=3)
        self.vs_patch = patch.dict("sys.modules", {"vapoursynth": self.vs})
        self.vs_patch.start()
        self.addCleanup(self.vs_patch.stop)
        self.source_patch = patch.object(resize, "shader_source", return_value="fake shader")
        self.source_mock = self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        self.backend = Mock(side_effect=lambda vs, source, w, h, colour, text: resized(source, w, h))

    def test_four_size_strategies_and_noninteger_targets(self):
        cases = [(64,48,"identity"), (32,24,"downscale"),
                 (97,73,"ravu"), (97,48,"ravu"),
                 (32,73,"mixed"), (97,24,"mixed")]
        for w,h,kind in cases:
            with self.subTest(target=(w,h)):
                self.assertEqual(resize.plan_resize(64,48,w,h).kind,kind)
        for bad in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                resize.plan_resize(64,48,bad,73)

    def test_identity_does_not_import_or_initialize_backend(self):
        source = clip(sample_type=1, family=2)
        self.assertIs(resize.resize_final(source,width=64,height=48), source)
        self.core.std.FrameEval.assert_not_called()
        self.source_mock.assert_not_called()

    def test_downscale_uses_lazy_hermite_including_float_without_ravu(self):
        source = clip(sample_type=1, family=2)
        hermite = Mock(side_effect=lambda vs,source,w,h,chroma: resized(source,w,h))
        pending = resize.resize_final(source,width=32,height=24,hermite_backend=hermite)
        hermite.assert_not_called()
        pending.evaluate(dict(PROPS,_Matrix=0,_Transfer=16))
        hermite.assert_called_once_with(self.vs,source,32,24,0)
        self.core.resize.Lanczos.assert_not_called()
        self.source_mock.assert_not_called()
        with self.assertRaises(TypeError):
            resize.resize_final(source,width=97,height=73,mode="lanczos")

    def test_mixed_runs_only_decreasing_axis_hermite_before_single_axis_ravu(self):
        source = clip()
        hermite = Mock(side_effect=lambda vs,source,w,h,chroma: resized(source,w,h))
        pending = resize.resize_final(source,width=32,height=73,backend=self.backend,
                                       hermite_backend=hermite)
        pending.evaluate()
        hermite.assert_called_once_with(self.vs,source,32,48,0)
        intermediate = self.backend.call_args.args[1]
        self.assertEqual((intermediate.width,intermediate.height),(32,48))
        self.assertEqual(self.backend.call_args.args[2:4],(32,73))
        self.source_mock.assert_called_once_with(single_axis=True,profile="rgb",primaries=1)
        self.core.resize.Lanczos.assert_not_called()
        self.assertEqual(self.core.std.SetFrameProps.call_args.kwargs,
                         {"_AssetMakerFinalResizeStages":"hermite,ravu-zoom-ar-r3"})

    def test_upscale_is_lazy_and_passes_exact_noninteger_target_once(self):
        source = clip()
        result = resize.resize_final(source,width=97,height=73,backend=self.backend)
        self.backend.assert_not_called()
        self.source_mock.assert_not_called()
        first = result.evaluate()
        self.assertIs(first,result.evaluate())
        self.backend.assert_called_once_with(self.vs,source,97,73,(1,1,1,1,0),"fake shader")
        self.source_mock.assert_called_once_with(single_axis=False,profile="rgb",primaries=1)
        self.core.resize.Lanczos.assert_not_called()

    def test_single_axis_uses_adapted_shader_without_hidden_spatial_resizer(self):
        source = clip()
        result = resize.resize_final(source,width=64,height=73,backend=self.backend)
        result.evaluate()
        self.assertIs(self.backend.call_args.args[1],source)
        self.assertEqual(self.backend.call_args.args[2:4],(64,73))
        self.source_mock.assert_called_once_with(single_axis=True,profile="rgb",primaries=1)
        self.core.resize.Lanczos.assert_not_called()

    def test_missing_plugin_does_not_block_graph_or_editor_but_fails_on_output(self):
        result = resize.resize_final(clip(),width=97,height=73)
        with self.assertRaises(resize.FinalResizeError) as raised:
            result.evaluate()
        self.assertEqual(raised.exception.code,"ravu.plugin_missing")
        self.core.resize.Lanczos.assert_not_called()

    def test_float_input_is_never_converted_to_integer_working_domain(self):
        result = resize.resize_final(clip(sample_type=1),width=97,height=73)
        with self.assertRaises(resize.FinalResizeError) as raised:
            result.evaluate()
        self.assertEqual(raised.exception.code,"ravu.plugin_missing")
        self.core.resize.Lanczos.assert_not_called()

    def test_per_frame_range_gets_distinct_bounded_graphs(self):
        result = resize.resize_final(clip(),width=97,height=73,backend=self.backend)
        full = result.evaluate()
        limited = result.evaluate(dict(PROPS,_Range=0))
        self.assertIsNot(full,limited)
        self.assertIs(full,result.evaluate())
        self.assertEqual(self.backend.call_count,2)
        # Vary known primaries/chroma combinations to exceed the graph budget.
        for primaries,chroma in [(1,1),(1,2),(1,3),(1,4),(1,5),(5,0)]:
            result.evaluate(dict(PROPS,_Primaries=primaries,_ChromaLocation=chroma))
        with self.assertRaisesRegex(resize.FinalResizeError,"ravu.colour_variants"):
            result.evaluate(dict(PROPS,_Primaries=5,_ChromaLocation=1))
        self.assertEqual(self.backend.call_count,resize.MAX_COLOUR_VARIANTS)

    def test_invalid_colour_hdr_or_grid_is_not_silently_reinterpreted(self):
        result = resize.resize_final(clip(),width=97,height=73,backend=self.backend)
        for props in [dict(PROPS,_Range=True),dict(PROPS,_Range=2),
                      dict(PROPS,_Matrix=2),dict(PROPS,_Transfer=2),{}]:
            with self.subTest(props=props), self.assertRaises(resize.FinalResizeError):
                result.evaluate(props)
        self.backend.assert_not_called()
        with self.assertRaises(ValueError):
            resize.resize_final(clip(subsampling=1),width=97,height=73)

    def test_interlaced_nonidentity_routes_to_same_frame_field_graph(self):
        hermite = Mock()
        with patch.object(resize,"_resize_interlaced",side_effect=
                          lambda vs,node,w,h,backend,hermite: resized(node,w,h)) as split:
            for field in (1,2):
                for width,height in ((96,72),(96,48),(64,72),(32,24),(32,72),(96,24)):
                    source = clip()
                    pending = resize.resize_final(source,width=width,height=height,
                        backend=self.backend,hermite_backend=hermite)
                    result = pending.evaluate(dict(PROPS,_FieldBased=field))
                    self.assertEqual((result.width,result.height),(width,height))
                    self.assertIs(split.call_args.args[1],source)
        hermite.assert_not_called()
        self.backend.assert_not_called()
        self.source_mock.assert_not_called()

    def test_interlaced_identity_never_reads_frames_or_removes_labels(self):
        for field in (1,2):
            source = clip()
            source.props = dict(PROPS,_FieldBased=field)
            source.get_frame = Mock(side_effect=AssertionError("identity must not read frames"))
            self.assertIs(resize.resize_final(source,width=64,height=48),source)
            self.assertEqual(source.props["_FieldBased"],field)
            source.get_frame.assert_not_called()
        self.core.std.FrameEval.assert_not_called()

    def test_field_order_change_never_reuses_cached_progressive_graph(self):
        source = clip()
        pending = resize.resize_final(source,width=96,height=72,backend=self.backend)
        progressive = pending.evaluate(dict(PROPS,_FieldBased=0))
        woven = resized(source,96,72)
        with patch.object(resize,"_resize_interlaced",return_value=woven) as split:
            for field in (1,2,1):
                self.assertIs(pending.evaluate(dict(PROPS,_FieldBased=field)),woven)
            split.assert_called_once()
        self.assertIs(pending.evaluate(dict(PROPS,_FieldBased=0)),progressive)
        self.assertEqual(self.backend.call_count,1)
        for invalid in (True,3,"2"):
            with self.assertRaisesRegex(resize.FinalResizeError,"resize.field_based"):
                pending.evaluate(dict(PROPS,_FieldBased=invalid))

    def test_field_geometry_and_sample_origin_boundaries(self):
        source = clip(subsampling=1)
        for height in (23,26,74):
            with self.assertRaisesRegex(resize.FinalResizeError,"resize.interlaced_geometry"):
                resize._resize_interlaced(self.vs,source,32,height,None,None)
        source.height = 50
        with self.assertRaisesRegex(resize.FinalResizeError,"resize.interlaced_geometry"):
            resize._resize_interlaced(self.vs,source,32,24,None,None)
        self.assertEqual(resize.field_sample_shift(24,12,1),-0.25)
        self.assertEqual(resize.field_sample_shift(24,12,0),0.25)
        shader = "vec2 pos = HOOKED_pos * HOOKED_size;\nrest"
        self.assertIn("vec2(0.0, -0.25)",resize._field_shader(shader,-0.25))
        self.assertIs(resize._field_shader(shader,0),shader)

    def test_chroma_offsets_follow_physical_centers_for_all_sitings(self):
        for chroma in range(6):
            for sw,sh in [(1,1),(1,0),(2,1)]:
                stepx,stepy = 1<<sw,1<<sh
                ox = 0.5 if chroma in (0,2,4) else stepx/2
                oy = stepy/2 if chroma in (0,1) else 0.5 if chroma in (2,3) else stepy-0.5
                dx,dy = resize.chroma_sample_offsets(chroma,sw,sh,1.75,2.2)
                for j in (0,1,7):
                    self.assertAlmostEqual(dx+(j+0.5)*1.75,
                        ((j*stepx+ox)*1.75-ox)/stepx+0.5,places=12)
                    self.assertAlmostEqual(dy+(j+0.5)*2.2,
                        ((j*stepy+oy)*2.2-oy)/stepy+0.5,places=12)
        self.assertEqual(resize.chroma_sample_offsets(1,1,1,2,3),(0.0,0.0))

    def test_sar_uses_original_to_final_geometry_not_mixed_intermediate(self):
        props = {"_SARNum":1,"_SARDen":1}
        self.assertEqual(resize._sar_values(props,64,48,97,73),(292,291))
        self.assertEqual(resize._sar_values(props,64,48,32,73),(73,24))
        self.assertEqual(resize._sar_values({},64,48,32,73),(73,24))
        self.assertEqual(resize._sar_values({'_SARNum':0,'_SARDen':1},64,48,32,73),(73,24))
        for props in ({"_SARNum":0,"_SARDen":0},{"_SARNum":True,"_SARDen":1},
                      {"_SARNum":1},{"_SARDen":1}):
            with self.assertRaisesRegex(resize.FinalResizeError,'resize.sar'):
                resize._sar_values(props,64,48,32,73)

    def test_missing_hermite_is_lazy_without_shader_loading(self):
        pending = resize.resize_final(clip(),width=32,height=24)
        self.source_mock.assert_not_called()
        with self.assertRaisesRegex(resize.FinalResizeError,"hermite.plugin_missing"):
            pending.evaluate()
        self.source_mock.assert_not_called()
        self.core.resize.Lanczos.assert_not_called()

    def test_backend_restores_nonleft_chroma_and_maps_transfer_explicitly(self):
        source = clip(subsampling=1)
        work = clip()
        processed = clip(98,74)
        restored = resized(source,98,74)
        shader = Mock(return_value=processed)
        point = Mock(return_value=work)
        restore = Mock(return_value=restored)
        core = SimpleNamespace(
            query_video_format=Mock(return_value=SimpleNamespace(id=200)),
            placebo=SimpleNamespace(Shader=shader),
            resize=SimpleNamespace(Point=point,Lanczos=restore),
            std=SimpleNamespace(SetFrameProps=Mock(side_effect=lambda node,**kw: node),
                                CopyFrameProps=Mock(side_effect=lambda node,original: node)))
        vs = SimpleNamespace(core=core,INTEGER=0,YUV=1)
        resize._legacy_yuv16_backend(vs,source,98,74,(6,0,13,6,3),"shader")
        self.assertEqual(shader.call_args.kwargs["matrix"],1)
        self.assertEqual(shader.call_args.kwargs["chroma_loc"],4)
        self.assertEqual(shader.call_args.kwargs["trc"],2)
        self.assertEqual(shader.call_args.kwargs["filter"],"mitchell")
        self.assertFalse(shader.call_args.kwargs["linearize"])
        self.assertFalse(shader.call_args.kwargs["sigmoidize"])
        restore.assert_called_once_with(processed,format=source.format.id,
                                        chromaloc=3,dither_type="error_diffusion")

    def test_backend_failure_or_contract_violation_is_not_fallback(self):
        for backend in [Mock(side_effect=RuntimeError("driver unavailable")),
                        Mock(return_value=clip(96,72))]:
            with self.subTest(backend=backend):
                result = resize.resize_final(clip(),width=97,height=73,backend=backend)
                with self.assertRaises(resize.FinalResizeError):
                    result.evaluate()
        self.core.resize.Lanczos.assert_not_called()


class RavuResourceTests(unittest.TestCase):
    def test_original_bytes_and_single_axis_patch_keep_weights_unchanged(self):
        original = resize.shader_source()
        adapted = resize.shader_source(single_axis=True)
        self.assertIn(resize.SHADER_WHEN,original)
        self.assertNotIn(resize.SHADER_WHEN,adapted)
        self.assertEqual(original.replace(resize.SHADER_WHEN,
            "// AssetMaker: single-axis gate is enforced by final_resize.py",1),adapted)
        root = resize.shader_path().parent
        manifest = json.loads((root/"upstream.json").read_text(encoding="utf-8"))
        for filename,digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256((root/filename).read_bytes()).hexdigest(),digest)
        self.assertIn("LGPL", manifest["license"])

    def test_frozen_loads_both_shaders_from_application_resources(self):
        names = ("ravu-zoom-ar-r3.hook", "ravu-zoom-ar-r3-rgb.hook")
        originals = {name: resize.shader_path(name).read_bytes() for name in names}
        expected = {profile: resize.shader_source(profile=profile) for profile in ("luma", "rgb")}
        with TemporaryDirectory() as directory:
            app = Path(directory)
            shader_dir = app / "resources" / "vapoursynth" / "shaders" / "ravu"
            shader_dir.mkdir(parents=True)
            for name, contents in originals.items():
                (shader_dir / name).write_bytes(contents)
            with patch("sys.frozen", True, create=True), patch("sys.executable", str(app / "vs_worker.exe")):
                for profile, source in expected.items():
                    self.assertEqual(resize.shader_source(profile=profile), source)

    def test_missing_or_tampered_shader_fails_explicitly(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/"test.hook"
            with patch.object(resize,"shader_path",return_value=path):
                with self.assertRaisesRegex(resize.FinalResizeError,"ravu.shader_missing"):
                    resize.shader_source()
                path.write_bytes(b"wrong weights")
                with self.assertRaisesRegex(resize.FinalResizeError,"ravu.shader_hash"):
                    resize.shader_source()


if __name__ == "__main__":
    unittest.main()
