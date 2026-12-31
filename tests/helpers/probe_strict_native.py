"""严格assetmaker_placebo ABI1的待执行MAIN探针；与旧Lypheo wheel实验隔离。

本文件不会因import/--help加载DLL；必须显式--strict-dll与实际构建SHA。
当前执行授权仍阻止候选DLL，不要把代码覆盖或替身结果当原生实测。
"""
from array import array
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_ravu_probe import load_runtime,read_frame,draw_source,hermite_gpu_checks


def main_shader(body,*,condition=None,missing_bind=False):
    lines=['//!HOOK MAIN','//!BIND HOOKED','//!WIDTH OUTPUT.w','//!HEIGHT OUTPUT.h']
    if condition is not None: lines.append('//!WHEN '+condition)
    if missing_bind: lines.append('//!BIND ASSETMAKER_INTENTIONALLY_MISSING')
    lines.append('vec4 hook() { '+body+' }')
    return '\n'.join(lines)


def expect_native_error(factory,expected):
    # Some errors occur at parser/create, others at actual get_frame dispatch.
    # Merely constructing a node is never accepted as the failure test.
    try:
        node=factory()
        with node.get_frame(0): pass
    except Exception as exc:
        message=str(exc)
        if expected not in message:
            raise AssertionError(f'wrong error; expected {expected!r}: {message}') from exc
        return message
    raise AssertionError('strict native incorrectly returned pixels for a failed/skipped hook')


def strict_checks(vs,output):
    from assetmaker_vs.ravu_float import require_native
    from assetmaker_vs.final_resize import resize_final
    core=vs.core;native=require_native(vs,'ravu')
    # Raw passthrough independently verifies transport (not learned RAVU) with
    # negative/over-one and sub-half precision values in an exact FLOAT32 target.
    base=core.std.BlankClip(width=16,height=12,length=3,format=vs.RGBS,color=[1.5,-0.25,0.50001])
    base=core.std.SetFrameProps(base,_Matrix=0,_Transfer=1,_Primaries=1,_Range=1,_FieldBased=0)
    identity=main_shader('return HOOKED_tex(HOOKED_pos);')
    direct=native.RavuFloat(base,width=25,height=19,shader_s=identity)
    identity_record,planes=read_frame(direct)
    for raw,value in zip(planes,[1.5,-0.25,0.50001]):
        assert max(abs(x-value) for x in array('f',raw))<2e-7,'FLOAT32 transport lost signed/over-one/sub-half precision'
    identity_record['purpose']='raw transport only; not learned RAVU evidence'
    errors={}
    for name,text,expected in [
        ('when_false',main_shader('return HOOKED_tex(HOOKED_pos);',condition='0'),'did not execute'),
        ('missing_bind',main_shader('return HOOKED_tex(HOOKED_pos);',missing_bind=True),'did not execute'),
        ('invalid_glsl',main_shader('THIS IS NOT VALID GLSL;'),'RAVU hook failed'),
        ('parser_no_main','//!HOOK LUMA\nvec4 hook(){return vec4(1.0);}','MAIN-only texture hook parse/contract failed')]:
        errors[name]=expect_native_error(lambda text=text:native.RavuFloat(base,width=25,height=19,shader_s=text),expected)
    # Nonuniform original-domain learned-weight cases, both mixed directions.
    def pattern(n,f):
        out=f.copy()
        for y in range(12):
            for x in range(16):
                out[0][y,x]=1.2 if (x+y)%3 else -0.1
                out[1][y,x]=x*0.03
                out[2][y,x]=y*0.04
        return out
    source=core.std.ModifyFrame(base,clips=base,selector=pattern)
    cases={}
    for name,width,height in [('both',25,19),('width',25,12),('height',16,19),
                               ('mixed_width_down',8,19),('mixed_height_down',25,6)]:
        actual=resize_final(source,width=width,height=height)
        record,pixels=read_frame(actual)
        flat=core.resize.Point(source,width=width,height=height)
        _,control=read_frame(flat)
        actual_channels=[array('f',plane) for plane in pixels]
        control_channels=[array('f',plane) for plane in control]
        actual_luma=[0.2126*r+0.7152*g+0.0722*b for r,g,b in zip(*actual_channels)]
        control_luma=[0.2126*r+0.7152*g+0.0722*b for r,g,b in zip(*control_channels)]
        delta=max(abs(x-y) for x,y in zip(actual_luma,control_luma))
        assert delta>1e-5,f'{name}: learned luma reconstruction indistinguishable from Point control'
        assert record['format']=='RGBS'
        assert any(x<0 or x>1 for channel in actual_channels for x in channel),'raw range unexpectedly clipped'
        record['max_luma_delta_vs_point']=delta
        record['comparison']='non-RAVU Point is an independent control; skipped RAVU must error, not return it'
        cases[name]=record
    yuv_source=draw_source(vs,4)
    hermite=hermite_gpu_checks(vs,yuv_source,output)
    return dict(status='completed',transport=identity_record,negative_controls=errors,
        learned_cases=cases,hermite=hermite,default_switch_accepted=False,
        remaining=['GPU fault injection/cleanup stress','actual worker/export parity','production binary packaging'])


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-dir',type=Path,required=True)
    parser.add_argument('--strict-dll',type=Path,required=True)
    parser.add_argument('--dll-sha256',required=True)
    parser.add_argument('--bundle-manifest-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    expected=args.dll_sha256
    if len(expected)!=64 or any(c not in '0123456789abcdef' for c in expected):
        parser.error('dll-sha256 must be the actual locally built DLL SHA-256, not an invented placeholder')
    dll=args.strict_dll.resolve()
    if hashlib.sha256(dll.read_bytes()).hexdigest()!=expected:
        parser.error('strict DLL hash mismatch')
    helper=Path(__file__).resolve().parents[2]/'resources/vapoursynth/python'
    sys.path.insert(0,str(helper))
    from assetmaker_vs.native_bundle import validate_bundle,sha256
    bundle=dll.parent.parent
    if sha256(bundle/'manifest.json')!=args.bundle_manifest_sha256:
        parser.error('strict bundle manifest hash mismatch')
    data,_=validate_bundle(bundle,base_runtime=args.app_dir.resolve()/'tools/media/runtime')
    if (bundle/data['entrypoint']).resolve()!=dll:
        parser.error('DLL must be the verified bundle entrypoint')
    args.output.mkdir(parents=True,exist_ok=False)
    report=dict(mode='strict-MAIN-native',gpu_checks_status='attempted_not_completed',dll=str(dll),dll_sha256=expected,
                default_switch_accepted=False)
    try:
        vs,handles=load_runtime(args.app_dir.resolve())
        handles.append(__import__('os').add_dll_directory(str(dll.parent)))
        handles.append(__import__('os').add_dll_directory(str(bundle/'deps')))
        # EXTERNAL DLL EXECUTION: prepared only; NOT executed in this session.
        vs.core.std.LoadPlugin(path=str(dll))
        report['checks']=strict_checks(vs,args.output)
        report['gpu_checks_status']='completed'
    except Exception as exc:
        report.update(error=str(exc))
    (args.output/'result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))
    return 0 if report['gpu_checks_status']=='completed' else 1


if __name__=='__main__': raise SystemExit(main())
