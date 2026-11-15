"""FLOAT32生产适配协议与实际训练权重CPU参考，不加载候选DLL。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import numpy as np

from resources.vapoursynth.python.assetmaker_vs import final_resize as resize
from resources.vapoursynth.python.assetmaker_vs import ravu_float as floating
from tests.helpers.ravu_reference import reconstruct

CAPS = dict(abi=1,strict_dispatch=1,float32_textures=1,renderer_bypass=1,hermite_widening=1,raw_signal=1)


def fake_vs():
    vs = SimpleNamespace(INTEGER=0,FLOAT=1,RGB=1,YUV=2,GRAY=3,RGBS=1000,GRAYS=1001)
    def node(format_id):
        family = vs.GRAY if format_id in (400,1001) else vs.YUV if format_id==300 else vs.RGB
        return SimpleNamespace(width=64,height=48,format=SimpleNamespace(id=format_id,
            color_family=family,sample_type=vs.FLOAT if format_id>=1000 else vs.INTEGER,
            bits_per_sample=32 if format_id>=1000 else 10 if format_id==300 else 8))
    native = SimpleNamespace(Capabilities=Mock(return_value=CAPS),
        RavuFloat=Mock(side_effect=lambda clip,**kw: node(clip.format.id)))
    vs.core = SimpleNamespace(assetmaker_placebo=native,
        resize=SimpleNamespace(Lanczos=Mock(side_effect=lambda clip,**kw: node(kw["format"]))),
        std=SimpleNamespace(CopyFrameProps=Mock(side_effect=lambda clip,*a,**kw:clip),
                            SetFrameProps=Mock(side_effect=lambda clip,**kw:clip)))
    return vs,node


class FloatAdapterTests(unittest.TestCase):
    def test_rgbs_hdr_passes_directly_without_unorm_or_transfer_conversion(self):
        vs,node = fake_vs()
        source = node(vs.RGBS)
        result = floating.reconstruct_float(vs,source,97,73,(0,1,16,9,0),"MAIN float")
        vs.core.resize.Lanczos.assert_not_called()
        vs.core.assetmaker_placebo.RavuFloat.assert_called_once_with(source,width=97,height=73,shader_s="MAIN float")
        self.assertEqual(result.format.id,vs.RGBS)
        self.assertIs(vs.core.std.CopyFrameProps.call_args_list[0].args[1],source)

    def test_common_rgb_integer_uses_float_backend_then_original_depth(self):
        vs,node = fake_vs()
        source = node(200)
        floating.reconstruct_float(vs,source,97,73,(0,1,13,1,0),"RGB RAVU")
        calls = vs.core.resize.Lanczos.call_args_list
        self.assertEqual(calls[0].kwargs,{"format":vs.RGBS,"range_s":"full","dither_type":"none"})
        self.assertEqual(calls[1].kwargs,{"format":200,"range_s":"full","dither_type":"error_diffusion"})
        self.assertEqual(vs.core.assetmaker_placebo.RavuFloat.call_args.args[0].format.id,vs.RGBS)
        self.assertTrue(all("width" not in call.kwargs and "height" not in call.kwargs for call in calls))

    def test_yuv_hdr_matrix_range_chroma_restore_has_no_geometric_resize(self):
        vs,node = fake_vs()
        source = node(300)
        floating.reconstruct_float(vs,source,98,74,(9,0,16,9,3),"RGB2020 RAVU")
        calls = vs.core.resize.Lanczos.call_args_list
        self.assertEqual(calls[0].kwargs["format"],vs.RGBS)
        self.assertEqual(calls[1].kwargs,{"format":300,"range_s":"limited",
            "dither_type":"error_diffusion","matrix":9,"chromaloc":3})
        self.assertTrue(all("width" not in call.kwargs for call in calls))

    def test_gray_float_does_not_convert_to_rgb_or_integer(self):
        vs,node = fake_vs()
        source = node(vs.GRAYS)
        floating.reconstruct_float(vs,source,97,73,(0,1,8,1,0),"MAIN gray")
        vs.core.resize.Lanczos.assert_not_called()
        self.assertEqual(vs.core.assetmaker_placebo.RavuFloat.call_args.args[0].format.id,vs.GRAYS)

    def test_missing_strict_native_never_uses_unsafe_upstream_shader(self):
        unsafe = Mock()
        vs = SimpleNamespace(core=SimpleNamespace(placebo=SimpleNamespace(Shader=unsafe)))
        with self.assertRaisesRegex(resize.FinalResizeError,"ravu.plugin_missing"):
            floating.require_native(vs,"ravu")
        unsafe.assert_not_called()
        vs.core.assetmaker_placebo = SimpleNamespace(Capabilities=lambda:dict(CAPS,float32_textures=0))
        with self.assertRaisesRegex(resize.FinalResizeError,"resize.native_abi"):
            floating.require_native(vs,"ravu")

    def test_derived_rgb_shader_keeps_weights_and_limits_mapping_to_local_ar(self):
        both = floating.rgb_shader_source(single_axis=False,primaries=1)
        single = floating.rgb_shader_source(single_axis=True,primaries=9)
        self.assertIn("//!HOOK MAIN",both)
        self.assertIn(resize.SHADER_WHEN,both)
        self.assertNotIn(resize.SHADER_WHEN,single)
        self.assertEqual(both.count("res += sample"),36)
        self.assertNotIn("dc_sum",both)
        self.assertEqual(both.count("//!FORMAT rgba16f"),2)
        self.assertIn("ar_sample7 = (sample7 - ar_lo) / ar_span",both)
        self.assertIn("hi = hi * ar_span + ar_lo",both)
        self.assertIn("sqrt(max(L2, 0.0))",both)
        self.assertIn("vec3(0.26270000, 0.67800000, 0.05930000)",single)
        self.assertEqual(both[both.index("//!TEXTURE"):],single[single.index("//!TEXTURE"):])

    def test_p3_d65_classifier_uses_declared_primary_coordinates_not_709(self):
        # libplacebo v7.387 colorspace.c DISPLAY_P3 xy + D65. Solve RGB->XYZ
        # scale so white maps to XYZ(D65); its Y row is the luma classifier.
        xy=np.array([[0.680,0.320],[0.265,0.690],[0.150,0.060]])
        matrix=np.stack([xy[:,0]/xy[:,1],np.ones(3),
                         (1-xy[:,0]-xy[:,1])/xy[:,1]])
        xw,yw=0.3127,0.3290
        white=np.array([xw/yw,1,(1-xw-yw)/yw])
        expected=np.linalg.solve(matrix,white)
        np.testing.assert_allclose(floating._PRIMARIES[12],expected,atol=1e-14)
        shader=floating.rgb_shader_source(single_axis=False,primaries=12)
        self.assertIn('vec3(0.22897456, 0.69173852, 0.07928691)',shader)
        self.assertEqual(resize._colour_key(dict(_Matrix=0,_Range=1,_Transfer=13,_Primaries=12)),(0,1,13,12,0))

    def test_invalid_profile_or_primaries_is_explicit(self):
        with self.assertRaises(ValueError):
            resize.shader_source(profile="unknown")
        with self.assertRaisesRegex(resize.FinalResizeError,"ravu.primaries"):
            floating.rgb_shader_source(single_axis=False,primaries=2)


class HalfFormatTests(unittest.TestCase):
    def test_every_finite_ieee_half_has_exact_float32_representation(self):
        bits=np.arange(65536,dtype=np.uint16)
        half=bits.view(np.float16)
        finite=np.isfinite(half)
        widened=half[finite].astype(np.float32)
        np.testing.assert_array_equal(widened.astype(np.float16).view(np.uint16),bits[finite])
        self.assertTrue(np.isfinite(widened).all())


class LearnedWeightReferenceTests(unittest.TestCase):
    def test_signed_over_one_flat_is_preserved_by_real_learned_weights(self):
        source = np.empty((5,7,3),np.float32); source[:]=[1.5,-0.25,0.125]
        result,classes = reconstruct(source,11,8)
        np.testing.assert_allclose(result,np.broadcast_to(source[0,0],result.shape),atol=1e-4)
        self.assertGreater(float(result.max()),1)
        self.assertLess(float(result.min()),0)
        self.assertEqual(len(np.unique(classes)),1)

    def test_adaptive_classification_and_weight_lookup_actually_change_pixels(self):
        y,x = np.indices((8,8))
        edge = (x>y)[:,:,None]
        source = np.where(edge,np.array([1.,0.2,0.7]),np.array([0.,0.6,0.05])).astype(np.float32)
        adaptive,classes = reconstruct(source,13,11)
        ablated,_ = reconstruct(source,13,11,force_class=0)
        self.assertGreater(len(np.unique(classes)),1)
        self.assertGreater(float(np.max(np.abs(adaptive-ablated))),1e-4)

    def test_default_domain_ar_is_equivalent_to_locked_upstream_equations(self):
        y,x = np.indices((6,8))
        source = np.stack([x/7,y/5,((x+y)%2)],axis=2).astype(np.float32)
        adapted,classes = reconstruct(source,13,10)
        upstream,upstream_classes = reconstruct(source,13,10,local_ar=False)
        np.testing.assert_array_equal(adapted,upstream)
        np.testing.assert_array_equal(classes,upstream_classes)

    def test_remote_outlier_cannot_change_another_neighborhood_class_or_pixels(self):
        y,x = np.indices((16,16))
        base = np.repeat((0.2+x*0.001+y*0.002)[:,:,None],3,axis=2).astype(np.float32)
        original,classes = reconstruct(base,24,24)
        changed = base.copy(); changed[-1,-1]=[1000,-1000,500]
        actual,actual_classes = reconstruct(changed,24,24)
        np.testing.assert_array_equal(actual[:8,:8],original[:8,:8])
        np.testing.assert_array_equal(actual_classes[:8,:8],classes[:8,:8])

    def test_sub_half_precision_signal_is_not_quantized_on_input(self):
        source = np.full((5,8,3),0.5,np.float32)
        flat,_ = reconstruct(source,13,9)
        source += np.arange(8,dtype=np.float32)[None,:,None]*1e-5
        actual,_ = reconstruct(source,13,9)
        self.assertGreater(float(np.max(np.abs(actual-flat))),5e-5)

    def test_reference_rejects_nonfinite_and_downscale(self):
        source = np.zeros((4,4,3),np.float32)
        with self.assertRaises(ValueError):
            reconstruct(source,3,8)
        source[0,0,0]=np.inf
        with self.assertRaises(ValueError):
            reconstruct(source,8,8)


if __name__ == "__main__":
    unittest.main()
