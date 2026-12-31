"""探针本身的回归；全部为纯字节/替身，不加载第三方 DLL。"""
import array
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from resources.vapoursynth.python import assetmaker_vs as package
from resources.vapoursynth.python.assetmaker_vs import final_resize as resize
from tests.helpers import run_ravu_probe as probe


class ProbeControlTests(unittest.TestCase):
    def test_disabling_original_or_single_axis_changes_only_hook_gate(self):
        body = "//!HOOK LUMA\n//!BIND HOOKED\n" + resize.SHADER_WHEN + "\nWEIGHTS_AND_CODE\n"
        single = body.replace(resize.SHADER_WHEN, "// single-axis host gate")
        for text in (body, single):
            result = probe.disabled_ravu_shader(text)
            self.assertEqual(result.count("//!WHEN"), 1)
            self.assertIn("//!WHEN 0\n", result)
            self.assertIn("WEIGHTS_AND_CODE", result)
            self.assertNotIn(resize.SHADER_WHEN, result)
            self.assertEqual(
                [line for line in result.splitlines() if not line.startswith("//!WHEN")],
                [line for line in text.splitlines() if not line.startswith("//!WHEN")])

    def test_disabling_requires_exactly_one_luma_pass(self):
        for text in ("//!HOOK MAIN\n", "//!HOOK LUMA\n//!HOOK LUMA\n", "no hook"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                probe.disabled_ravu_shader(text)

    def _run_contrasts(self, output, *, chroma_only=False):
        calls, shrinks = [], []
        source = SimpleNamespace(width=64, height=48, style="source")
        def fake_hermite(vs, node, width, height, chroma):
            result = SimpleNamespace(width=width, height=height, style="hermite")
            shrinks.append((node, width, height, chroma, result))
            return result
        def fake_product_ravu(vs, node, width, height, colour, shader):
            disabled = "//!WHEN 0\n" in shader
            calls.append((node, width, height, disabled, shader))
            return SimpleNamespace(width=width, height=height,
                                   style="disabled" if disabled else "enabled")
        def fake_resize(node, *, width, height, backend, hermite_backend):
            current = node
            if width < node.width or height < node.height:
                current = hermite_backend(None, node, min(width, node.width),
                                          min(height, node.height), 0)
            text = "//!HOOK LUMA\n//!BIND HOOKED\nWEIGHTS\n"
            if width > current.width and height > current.height:
                text += resize.SHADER_WHEN + "\n"
            return backend(None, current, width, height, (1,1,1,1,0), text)
        def fake_frame(node):
            enabled = node.style == "enabled"
            values = [20000 + (x+y)%17 + (23 if enabled and not chroma_only else 0)
                      for y in range(node.height) for x in range(node.width)]
            luma = array.array("H", values).tobytes()
            # In the negative regression whole-frame hashes differ through UV,
            # while luma is identical: the probe must still reject the pair.
            uv = array.array("H", [32768 + int(enabled)]*(node.width*node.height)).tobytes()
            planes = [luma, uv, uv]
            return {"width":node.width,"height":node.height,"format":"YUV444P16",
                    "sha256":hashlib.sha256(b"".join(planes)).hexdigest(),
                    "props":{"_AssetMakerFinalResizer":"ravu-zoom-ar-r3"}}, planes
        aliases = {"assetmaker_vs":package,"assetmaker_vs.final_resize":resize}
        with patch.dict(sys.modules, aliases), \
             patch.object(resize,"resize_final",side_effect=fake_resize), \
             patch.object(resize,"_placebo_backend",side_effect=fake_product_ravu), \
             patch.object(resize,"_hermite_backend",side_effect=fake_hermite), \
             patch.object(probe,"read_frame",side_effect=fake_frame):
            result = probe.ravu_contrasts(None, source, output)
        return result,calls,shrinks

    def test_all_five_contrasts_share_product_path_and_identical_upstream(self):
        with TemporaryDirectory() as directory:
            result,calls,shrinks = self._run_contrasts(Path(directory))
            self.assertEqual(len(list(Path(directory).glob("*.yuv444p16le"))),10)
        self.assertEqual(list(result),[name for name,_,_ in probe.RAVU_CONTRAST_TARGETS])
        self.assertEqual(len(calls),10)
        self.assertEqual(len(shrinks),2)
        expected_inputs = [(64,48),(64,48),(64,48),(32,48),(64,24)]
        for index,(name,w,h) in enumerate(probe.RAVU_CONTRAST_TARGETS):
            left,right = calls[2*index:2*index+2]
            self.assertIs(left[0],right[0])
            self.assertEqual(left[1:4],(w,h,False))
            self.assertEqual(right[1:4],(w,h,True))
            self.assertEqual((left[0].width,left[0].height),expected_inputs[index])
            self.assertGreater(result[name]["luma_difference"]["changed_samples"],0)
        self.assertIs(calls[6][0],shrinks[0][4])
        self.assertIs(calls[8][0],shrinks[1][4])

    def test_uv_or_stage_label_difference_is_not_ravu_luma_evidence(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(AssertionError,"RAVU did not change luma"):
                self._run_contrasts(Path(directory),chroma_only=True)

    def test_native_antialias_metric_accepts_dc_preserving_suppression(self):
        width,height = 31,23
        control = array.array("H",[65535*((x+y)%2)
            for y in range(height) for x in range(width)]).tobytes()
        filtered = array.array("H",[32768]*(width*height)).tobytes()
        result = probe.hermite_antialias_metrics(filtered,control,width,height)
        self.assertEqual(result["hermite_variance"],0)
        self.assertGreater(result["point_variance"],0.1)

    def test_antialias_metric_rejects_alias_brightness_loss_and_bad_control(self):
        width,height = 31,23
        control = array.array("H",[65535*((x+y)%2)
            for y in range(height) for x in range(width)]).tobytes()
        zero = bytes(width*height*2)
        for filtered,point in ((control,control),(zero,control),(zero,zero)):
            with self.subTest(filtered=filtered[:4],point=point[:4]), self.assertRaises(AssertionError):
                probe.hermite_antialias_metrics(filtered,point,width,height)
        with self.assertRaises(ValueError):
            probe.hermite_antialias_metrics(b"",b"",width,height)

    def test_existing_mode_reports_gpu_checks_prepared_but_never_executed(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)/"new-output"
            vs = SimpleNamespace(__version__="R79",core=SimpleNamespace(api_version="R4.2"))
            with patch.object(probe,"load_runtime",return_value=(vs,[])), \
                 patch.object(probe,"draw_source",return_value=object()), \
                 patch.object(probe,"existing_cases",return_value={"ravu_verified":False}), \
                 patch.object(probe,"gpu_cases",side_effect=AssertionError("must not execute")) as gpu, \
                 patch("builtins.print"):
                status = probe.main(["--app-dir",directory,"--output",str(output),"--frames","2"])
            self.assertEqual(status,0)
            gpu.assert_not_called()
            report = json.loads((output/"result.json").read_text(encoding="utf-8"))
            self.assertEqual(report["gpu_checks_status"],"not_run")
            self.assertEqual(report["gpu_checks_prepared"],probe.GPU_CHECKS_PREPARED)
            self.assertFalse(report["default_switch_accepted"])


if __name__ == "__main__":
    unittest.main()
