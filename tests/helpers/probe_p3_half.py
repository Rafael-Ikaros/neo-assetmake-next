"""真实R79 + 实际RAVU权重CPU参考：P3-D65与RGBH协议/数值验证。

Native接口是明确的CPU替身，不加载任何候选DLL；不能据此称GPU已验收。
"""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_ravu_probe import ROOT,load_runtime
from ravu_reference import reconstruct


def checks(vs):
    from assetmaker_vs.final_resize import resize_final,_hermite_backend
    from assetmaker_vs.ravu_float import reconstruct_float
    core=vs.core;calls=[]
    caps=dict(abi=1,strict_dispatch=1,float32_textures=1,renderer_bypass=1,hermite_widening=1,raw_signal=1)
    def reference_ravu(clip,*,width,height,shader_s):
        assert clip.format.sample_type==vs.FLOAT and clip.format.bits_per_sample==32
        primary=tuple(map(float,re.search(r'color_primary = vec3\(([^)]+)\)',shader_s)[1].split(',')))
        calls.append(dict(stage='RAVU_CPU_REFERENCE',format=clip.format.name,size=[clip.width,clip.height],primary=primary))
        template=core.std.BlankClip(clip,width=width,height=height)
        def render(n,f):
            out=f[0].copy();src=f[1]
            source=np.stack([np.asarray(src[p],dtype=np.float32) for p in range(3)],axis=2)
            assert src.props.get('_FieldBased',0) not in (1,2),'native input was not separated'
            shift=re.search(r'HOOKED_size \+ vec2\(0\.0, ([^)]+)\)',shader_s)
            result,_=reconstruct(source,width,height,primary=primary,shift_y=float(shift[1]) if shift else 0.0)
            for p in range(3):
                for y in range(height):
                    for x in range(width):out[p][y,x]=float(result[y,x,p])
            for key,value in src.props.items():out.props[key]=value
            out.props['_AssetMakerNativeABI']=1;out.props['_AssetMakerHookDispatches']=1
            return out
        return core.std.ModifyFrame(template,clips=[template,clip],selector=render)
    def reference_resample(plane,**kw):
        assert kw['filter']=='hermite'
        assert plane.format.sample_type==vs.FLOAT and plane.format.bits_per_sample==32
        calls.append(dict(stage='HERMITE_ZIMG_DOUBLE',format=plane.format.name,size=[plane.width,plane.height]))
        plane=core.std.RemoveFrameProps(plane,props=['_Field'])
        return core.resize.Bicubic(plane,width=kw['width'],height=kw['height'],
            src_left=kw['sx'],src_top=kw['sy'],src_width=kw['src_width'],src_height=kw['src_height'],
            filter_param_a=0,filter_param_b=0)
    proxy=SimpleNamespace(INTEGER=vs.INTEGER,FLOAT=vs.FLOAT,RGB=vs.RGB,YUV=vs.YUV,GRAY=vs.GRAY,
        RGBS=vs.RGBS,GRAYS=vs.GRAYS,GRAY16=vs.GRAY16,
        core=SimpleNamespace(std=core.std,resize=core.resize,
            assetmaker_placebo=SimpleNamespace(Capabilities=lambda:caps,RavuFloat=reference_ravu,Resample=reference_resample)))
    def ravu(vs,clip,width,height,colour,shader):return reconstruct_float(proxy,clip,width,height,colour,shader)
    def hermite(vs,clip,width,height,chroma,**kw):return _hermite_backend(proxy,clip,width,height,chroma,**kw)
    base=core.std.BlankClip(width=16,height=12,length=3,format=vs.RGBS,fpsnum=24000,fpsden=1001)
    def pattern(n,f):
        out=f.copy()
        for y in range(12):
            for x in range(16):
                out[0][y,x]=1.25 if x>y else -0.125
                out[1][y,x]=0.25+x*0.015625+n*0.03125
                out[2][y,x]=y*0.03125-0.25
        out.props['_SARNum']=1;out.props['_SARDen']=1
        out.props['CompatibilityMarker']=n
        return out
    base=core.std.ModifyFrame(base,clips=base,selector=pattern)
    records=[]
    for name,format_id,prim,field in [('P3_RGBS',vs.RGBS,12,0),('P3_RGBH',vs.RGBH,12,0),
        ('709_RGBH',vs.RGBH,1,0),('P3_RGBH_TFF',vs.RGBH,12,2),('P3_RGBH_BFF',vs.RGBH,12,1)]:
        source=core.resize.Point(base,format=format_id,dither_type='none')
        source=core.std.SetFrameProps(source,_Matrix=0,_Range=1,_Transfer=13,_Primaries=prim,_FieldBased=field)
        assert resize_final(source,width=16,height=12) is source
        work=core.resize.Point(source,format=vs.RGBS,dither_type='none')
        if format_id==vs.RGBH:
            with source.get_frame(0) as h,work.get_frame(0) as s:
                for p in range(3):
                    original=np.frombuffer(bytes(h[p]),dtype='<f2').astype(np.float32).reshape(12,16)
                    np.testing.assert_array_equal(original,np.asarray(s[p]))
        for width,height in [(28,20),(12,8),(12,20),(28,8)]:
            calls_before=len(calls)
            output=resize_final(source,width=width,height=height,backend=ravu,hermite_backend=hermite)
            assert output.format.id==format_id and output.num_frames==3
            assert (output.fps_num,output.fps_den)==(24000,1001)
            sar=Fraction(16*height,12*width)
            maximum_range=[float('inf'),-float('inf')]
            for n in (2,0):
                with output.get_frame(n) as frame:
                    assert frame.format.id==format_id
                    assert frame.props.get('_FieldBased',0)==field
                    assert '_Field' not in frame.props
                    for key,value in dict(_Matrix=0,_Range=1,_Transfer=13,_Primaries=prim,CompatibilityMarker=n,
                        _SARNum=sar.numerator,_SARDen=sar.denominator).items():assert frame.props[key]==value,(key,frame.props[key])
                    for p in range(3):
                        data=np.frombuffer(bytes(frame[p]),dtype='<f2' if format_id==vs.RGBH else '<f4')
                        assert np.isfinite(data).all()
                        maximum_range[0]=min(maximum_range[0],float(data.min()))
                        maximum_range[1]=max(maximum_range[1],float(data.max()))
            stage_calls=calls[calls_before:]
            assert all(c['format'] in ('RGBS','GrayS') for c in stage_calls),stage_calls
            assert maximum_range[0]<0 and maximum_range[1]>1,maximum_range
            records.append(dict(case=name,target=[width,height],format=output.format.name,
                primaries=prim,transfer=13,range='full',field_based=field,sar=[sar.numerator,sar.denominator],
                signed_range=maximum_range,stages=stage_calls))
    return dict(status='passed_CPU_REFERENCE_NOT_GPU',cases=records,
        finite_half_widening_exact=True,identity_same_object=True,native_candidate_DLL_executed=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-dir',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    vs,handles=load_runtime(args.app_dir)
    report=checks(vs)
    (args.output/'result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'cases':len(report['cases'])}))
