"""实际R79：裁剪/旋转/RIFE端点/SAR编码边界。不加载候选DLL。"""
import argparse
import ast
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_ravu_probe import ROOT,load_runtime


def checks(vs):
    from assetmaker_vs.final_resize import (guard_candidate_source,guard_candidate_crop,
        guard_rife_sources,rife_source_indices,resize_final)
    core=vs.core
    report={}
    crop_functions=[]
    for name in ('default_pipeline.vpy','rife_pipeline.vpy'):
        path=ROOT/'resources/vapoursynth'/name
        tree=ast.parse(path.read_text(encoding='utf-8'))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='crop_safely')
        namespace=dict(core=core,CANDIDATE_FINAL_GEOMETRY=True,guard_candidate_crop=guard_candidate_crop)
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)
        crop_functions.append((name,namespace['crop_safely']))
    crop_records=[]
    for name,crop in crop_functions:
        source=core.std.BlankClip(width=64,height=64,length=3,format=vs.YUV420P16)
        source=core.std.SetFrameProps(source,_FieldBased=2)
        editor=guard_candidate_source(source,rotation=0)
        assert editor is source
        skipped=crop(editor,dict(x=0,y=2,width=1,height=1),1,1)
        assert skipped is editor
        with skipped.get_frame(0) as f: assert f.props['_FieldBased']==2
        bad=crop(editor,dict(x=0,y=2,width=32,height=32),32,32)
        with editor.get_frame(0) as f: assert f.height==64 # no crop guard on editor
        try: bad.get_frame(0)
        except Exception as exc: assert 'resize.upstream_interlaced' in str(exc)
        else: raise AssertionError('misaligned actual 420 crop was accepted')
        for format_id in (vs.RGBS,vs.YUV444P16,vs.YUV422P16):
            raw=core.std.BlankClip(width=64,height=64,length=1,format=format_id)
            raw=core.std.SetFrameProps(raw,_FieldBased=2)
            actual=crop(raw,dict(x=0,y=1,width=64,height=60),64,60)
            with actual.get_frame(0) as f:
                assert f.height==60 and f.props['_FieldBased']==1
            crop_records.append(dict(template=name,format=raw.format.name,odd_top=1,result_field=1))
    report['crop_output0_only']=crop_records
    endpoints=[rife_source_indices(n,source_fps=Fraction(24),target_fps=Fraction(41),
                                  output_count=6,source_count=4) for n in range(6)]
    assert endpoints==[(0,0),(0,1),(1,2),(1,2),(2,3),(2,2)],endpoints
    source_reads=[];result_reads=[]
    base=core.std.BlankClip(width=8,height=8,length=4,format=vs.RGBS,fpsnum=24,fpsden=1)
    def source_frame(n,f):
        source_reads.append(n)
        out=f.copy();out.props['_FieldBased']=2 if n==3 else 0
        return out
    source=core.std.ModifyFrame(base,clips=base,selector=source_frame)
    result_base=core.std.BlankClip(base,length=6,fpsnum=41,fpsden=1)
    def result_frame(n,f):
        result_reads.append(n)
        return f
    result=core.std.ModifyFrame(result_base,clips=result_base,selector=result_frame)
    guarded=guard_rife_sources(result,source)
    with guarded.get_frame(5) as f: assert f.width==8
    assert set(source_reads)=={2},source_reads
    assert result_reads==[5],result_reads
    try: guarded.get_frame(4)
    except Exception as exc: assert 'resize.upstream_rife_interlaced' in str(exc),str(exc)
    else: raise AssertionError('actual second endpoint interlaced source was accepted')
    assert 4 not in result_reads,result_reads
    report['rife_tail']={'endpoints':endpoints,'source_reads':source_reads,'result_reads':result_reads,
                         'tail_unused_interlaced_not_requested':True,'actual_interlaced_rejected_before_result':True}
    # Exercise both directions and rates against the pinned rational contract,
    # including integral phase and last frames, not just the single regression.
    for target in (30,41,48,60):
        count=4*target//24
        for n in reversed(range(count)):
            first,second=rife_source_indices(n,source_fps=Fraction(24),target_fps=Fraction(target),
                                             output_count=count,source_count=4)
            assert first==n*24//target
            assert second==first+int(bool(n*24%target) and n<count-target//24)
    report['native_candidate_DLL_executed']=False
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    vs,handles=load_runtime(args.app_dir)
    try:
        report=dict(status='passed',checks=checks(vs))
    except Exception as exc:
        report=dict(status='failed',error=str(exc));raise
    finally:
        if 'report' in locals():
            (args.output/'result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
            print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__': main()
