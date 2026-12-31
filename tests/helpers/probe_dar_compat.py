"""实际R79：411/410目标网格、候选旋转SAR与缺省SAR/DAR兼容。无候选DLL。"""
import argparse
import ast
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_ravu_probe import ROOT,load_runtime


def checks(vs):
    from assetmaker_vs.encoding import prepare_encoding_clip
    from assetmaker_vs.final_resize import resize_final,rotate_candidate_source
    core=vs.core
    output=dict(display_width=360,display_height=640,coded_width=360,coded_height=640,
        matrix='170m',transfer='170m',primaries='170m',range='limited',final_rotate_180=False)
    job=dict(output=output)
    grid=[]
    for fmt,sar in [(vs.YUV411P8,(3,4)),(vs.YUV410P8,(101,100)),(vs.YUV420P8,(3,4)),(vs.YUV444P16,(101,100))]:
        high=65535 if core.query_video_format(vs.YUV,vs.INTEGER,16,0,0).id==fmt else 255
        color=[int(high*0.4),int(high*0.45),int(high*0.55)]
        raw=core.std.BlankClip(width=360,height=640,length=1,format=fmt,color=color)
        raw=core.std.SetFrameProps(raw,_Matrix=1,_Transfer=1,_Primaries=1,_Range=0,_FieldBased=0,_SARNum=sar[0],_SARDen=sar[1])
        old=prepare_encoding_clip(vs,raw,job)
        new=prepare_encoding_clip(vs,core.std.SetFrameProps(raw,_AssetMakerGeometryCandidate=1),job)
        with old.get_frame(0) as a,new.get_frame(0) as b:
            assert b.format.id==vs.YUV420P8 and b.width==360 and b.height==640
            assert b.props['_SARNum']==b.props['_SARDen']==1
            assert b.props['_ChromaLocation']==0
            assert max(abs(int(a[p][a[p].shape[0]//2,a[p].shape[1]//2])-int(b[p][b[p].shape[0]//2,b[p].shape[1]//2])) for p in range(3))<=1
            active=[b.props['_AssetMakerActiveWidth'],b.props['_AssetMakerActiveHeight']]
            assert active==([270,640] if sar==(3,4) else [360,634]),active
            grid.append(dict(format=raw.format.name,input_sar=sar,active=active,encoded_format=b.format.name))
    def spatial(vs,clip,w,h,*args,**kwargs):
        return core.resize.Bicubic(clip,width=w,height=h,filter_param_a=0,filter_param_b=0)
    # The entire non-square raw image must keep its DAR whether metadata is
    # absent, explicitly square, or the decoder's legacy unspecified 0:1.
    base=core.std.BlankClip(width=400,height=200,length=1,format=vs.RGBS,color=[0.25,0.5,0.75])
    base=core.std.SetFrameProps(base,_Matrix=0,_Transfer=13,_Primaries=1,_Range=1)
    absent=core.std.RemoveFrameProps(base,props=['_SARNum','_SARDen'])
    coded=[];default_records=[]
    for kind,source in [('absent',absent),('square',core.std.SetFrameProps(base,_SARNum=1,_SARDen=1)),
                        ('decoder_unspecified',core.std.SetFrameProps(base,_SARNum=0,_SARDen=1))]:
        assert resize_final(source,width=400,height=200) is source
        final=resize_final(source,width=360,height=640,backend=spatial,hermite_backend=spatial)
        with final.get_frame(0) as f:assert (f.props['_SARNum'],f.props['_SARDen'])==(32,9)
        encoded=prepare_encoding_clip(vs,core.std.SetFrameProps(final,_AssetMakerGeometryCandidate=1),job)
        with encoded.get_frame(0) as f:
            assert (f.props['_AssetMakerActiveWidth'],f.props['_AssetMakerActiveHeight'])==(360,180)
            coded.append([bytes(f[p]) for p in range(3)])
            default_records.append(dict(kind=kind,script_sar=[32,9],active=[360,180]))
    assert coded[0]==coded[1]==coded[2]
    rotations=[]
    for name in ('default_pipeline.vpy','rife_pipeline.vpy'):
        path=ROOT/'resources/vapoursynth'/name
        tree=ast.parse(path.read_text(encoding='utf-8'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='rotate')
        namespace=dict(core=core,CANDIDATE_FINAL_GEOMETRY=True,rotate_candidate_source=rotate_candidate_source)
        exec(compile(ast.Module(body=[fn],type_ignores=[]),str(path),'exec'),namespace)
        source=core.std.BlankClip(width=720,height=480,length=2,format=vs.YUV420P8,color=[100,100,140])
        def tags(n,f):
            out=f.copy()
            for key,value in dict(_SARNum=8 if n==0 else 4,_SARDen=9 if n==0 else 3,
                _Matrix=6,_Transfer=6,_Primaries=6,_Range=0,_FieldBased=0).items():out.props[key]=value
            return out
        source=core.std.ModifyFrame(source,clips=source,selector=tags)
        for degrees in (0,90,180,270):
            rotated=namespace['rotate'](source,degrees)
            for n in (1,0):
                original=Fraction(8,9) if n==0 else Fraction(4,3)
                expected=1/original if degrees in (90,270) else original
                with rotated.get_frame(n) as f:
                    assert Fraction(f.props['_SARNum'],f.props['_SARDen'])==expected
            final=resize_final(rotated,width=360,height=640,backend=spatial,hermite_backend=spatial)
            coded_node=prepare_encoding_clip(vs,core.std.SetFrameProps(final,_AssetMakerGeometryCandidate=1),job)
            with coded_node.get_frame(0) as f:
                active=[f.props['_AssetMakerActiveWidth'],f.props['_AssetMakerActiveHeight']]
                assert active==([360,480] if degrees in (90,270) else [360,270]),(degrees,active)
                rotations.append(dict(template=name,degrees=degrees,frame0_rotated_sar=[9,8] if degrees in (90,270) else [8,9],active=active))
    return dict(status='passed_existing_R79_with_spatial_test_doubles_NOT_GPU',
                source_grids=grid,missing_SAR=default_records,rotations=rotations,candidate_DLL_executed=False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--app-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False);vs,handles=load_runtime(a.app_dir)
    result=checks(vs);(a.output/'result.json').write_text(json.dumps(result,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],grids=len(result['source_grids']),rotations=len(result['rotations']))))
