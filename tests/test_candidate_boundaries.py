"""候选入口/固定RIFE端点/strict MAIN探针契约；无候选DLL执行。"""
from fractions import Fraction
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from resources.vapoursynth.python.assetmaker_vs import final_resize as resize
from resources.vapoursynth.python.assetmaker_vs.device_adaptation import canvas_layout
from tests.helpers import run_ravu_probe,probe_strict_native


class CandidateBoundaryTests(unittest.TestCase):
    def test_rife_24_to_41_last_frame_reuses_only_source2(self):
        pairs=[resize.rife_source_indices(n,source_fps=Fraction(24),target_fps=Fraction(41),
            output_count=6,source_count=4) for n in range(6)]
        self.assertEqual(pairs,[(0,0),(0,1),(1,2),(1,2),(2,3),(2,2)])

    def test_rife_locked_plugin_endpoint_condition_across_rates_and_tail(self):
        for sfps in (Fraction(24),Fraction(24000,1001),Fraction(25)):
            for tfps in (Fraction(30),Fraction(41),Fraction(60)):
                factor=tfps/sfps
                count=int(4*factor)
                for n in range(count):
                    first,remainder=divmod(n*factor.denominator,factor.numerator)
                    second=first+int(bool(remainder) and n<count-factor.numerator//factor.denominator)
                    self.assertEqual(resize.rife_source_indices(n,source_fps=sfps,target_fps=tfps,
                        output_count=count,source_count=4),(first,second))

    def test_encoding_square_rounding_and_native_nonsquare_fit_by_dar(self):
        square=canvas_layout(360,640,360,640,181,180)
        self.assertEqual((square.width,square.height,square.top,square.bottom),(360,636,2,2))
        non_square=canvas_layout(360,640,360,640,4,3)
        self.assertEqual((non_square.width,non_square.height,non_square.top,non_square.bottom),(360,480,80,80))
        vertical=canvas_layout(360,640,360,640,3,4)
        self.assertEqual((vertical.width,vertical.height),(270,640))
        self.assertTrue(all(value%2==0 for value in (vertical.left,vertical.right,vertical.top,vertical.bottom)))

    def test_encoding_layout_rejects_invalid_geometry_or_ratio(self):
        for args in ((360,640,361,640,1,1),(360,640,360,640,0,1),(360,640,360,640,True,1),
                     (360,640,360,640,1000000,1),(360,640,360,640,1,1000000)):
            with self.subTest(args=args),self.assertRaises(ValueError):canvas_layout(*args)
        same=canvas_layout(360,640,360,640)
        self.assertEqual((same.width,same.height,same.left,same.right,same.top,same.bottom),(360,640,0,0,0,0))

    def test_strict_negative_probe_calls_get_frame_and_rejects_returned_pixels(self):
        node=SimpleNamespace(get_frame=Mock(side_effect=RuntimeError('RAVU hook failed or did not execute')))
        message=probe_strict_native.expect_native_error(lambda:node,'did not execute')
        self.assertIn('did not execute',message)
        node.get_frame.assert_called_once_with(0)
        good=Mock();good.get_frame.return_value.__enter__=Mock();good.get_frame.return_value.__exit__=Mock()
        with self.assertRaisesRegex(AssertionError,'incorrectly returned pixels'):
            probe_strict_native.expect_native_error(lambda:good,'did not execute')
        with self.assertRaisesRegex(AssertionError,'wrong error'):
            probe_strict_native.expect_native_error(lambda:node,'parser failure')

    def test_strict_probe_uses_main_and_explicit_skip_missingbind_controls(self):
        shader=probe_strict_native.main_shader('return HOOKED_tex(HOOKED_pos);',condition='0',missing_bind=True)
        self.assertIn('//!HOOK MAIN',shader)
        self.assertNotIn('//!HOOK LUMA',shader)
        self.assertIn('//!WHEN 0',shader)
        self.assertIn('//!BIND ASSETMAKER_INTENTIONALLY_MISSING',shader)

    def test_legacy_dll_probe_cannot_load_the_old_wheel(self):
        with patch('sys.stderr',new=io.StringIO()),self.assertRaises(SystemExit):
            run_ravu_probe.main(['--app-dir','.','--output','unused','--dll','unused.dll'])
        with self.assertRaisesRegex(RuntimeError,'retired'):
            run_ravu_probe.gpu_cases(None)

    def test_templates_use_strict_default_and_crops_guard_actual_branch(self):
        root=Path(__file__).resolve().parents[1]/'resources/vapoursynth'
        for name in ('default_pipeline.vpy','rife_pipeline.vpy'):
            text=(root/name).read_text(encoding='utf-8')
            self.assertIn('FINAL_RESIZER = resize_final',text)
            self.assertNotIn('CANDIDATE_FINAL_GEOMETRY',text)
            self.assertNotIn('rotation=transform["rotation"], crop=',text)
            self.assertIn('guard_candidate_crop(clip, top=top, height=height)',text)
            self.assertLess(text.index('if width < x_step or height < y_step:'),
                            text.index('guard_candidate_crop(clip, top=top, height=height)'))


if __name__=='__main__':unittest.main()
