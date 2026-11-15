"""真实worker与固定VSPipe runner入口；只用已有R79，绝不加载候选DLL。

要求隔离副本tools/media/runtime已只复制已有发行R79。测试父进程不导入VS，
实际worker/load和runner验证output0，缺原生包时必须失败而非宣称编辑成功。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from config.vs_runtime import VSRuntimeConfig
from core.media_pipeline import build_vspipe_render_env
from core.vs_runtime.session import RenderSession,ScriptSelection,compute_script_bundle_hash,compute_job_sha256
from core.vs_runtime.script_header import parse_script_header
from core.vs_runtime.vs_loader import compute_runtime_fingerprint
from core.vs_runtime.worker_process import SyncVSWorkerProcess,WorkerRequestError


def script_text(width,height,*,candidate,field=0,sar=(1,1),safe_double=False):
    return f'''# assetmaker-api: 1
# assetmaker-mode: compatible
# assetmaker-capabilities: source
# assetmaker-requires:
# assetmaker-editor-output: 1
import vapoursynth as vs
from assetmaker_vs.final_resize import resize_final
core=vs.core
base=core.std.BlankClip(width={width},height={height},length=3,fpsnum=30000,fpsden=1001,format=vs.RGBS,color=[0.4,0.2,0.7])
base=core.std.SetFrameProps(base,_Matrix=0,_Transfer=1,_Primaries=1,_Range=1,_FieldBased={field},_SARNum={sar[0]},_SARDen={sar[1]})
base.set_output(1)
base.set_output(2)
def explicit_test_double(vs,clip,w,h,chroma,**options):
    return core.resize.Bicubic(clip,width=w,height=h,filter_param_a=0,filter_param_b=0)
options={{'hermite_backend':explicit_test_double}} if {safe_double!r} else {{}}
clip=resize_final(base,width=360,height=640,**options) if {candidate!r} else core.resize.Lanczos(base,width=360,height=640)
if {candidate!r}: clip=core.std.SetFrameProps(clip,_AssetMakerGeometryCandidate=1)
clip.set_output(0)
'''


def run(output):
    output.mkdir(parents=True,exist_ok=False)
    raw_dir=output.with_name(output.name+'-raw')
    raw_dir.mkdir(parents=True,exist_ok=False)
    job=output/'job.json'
    payload={"api_version":1,"track":"loop","epoch":3,"project_root":str(output),
        "source":{"kind":"video","path":str(output/'unused.mp4'),"virtual_frame_count":None},
        "timeline":{"start_frame":0,"end_frame":3,"fps":{"numerator":30000,"denominator":1001}},
        "transform":{"rotation":0,"crop":{"coordinate_space":"post_rotation_source_pixels","x":0,"y":0,"width":0,"height":0}},
        "output":{"profile":"360x640","display_width":360,"display_height":640,"coded_width":360,"coded_height":640,
            "pixel_format":"YUV420P8","matrix":"170m","transfer":"170m","primaries":"170m","range":"limited","final_rotate_180":False},
        "paths":{"cache_dir":str(output/'cache')}}
    job.write_text(json.dumps(payload),encoding='utf-8')
    runtime=VSRuntimeConfig()
    fingerprint=compute_runtime_fingerprint(ROOT,runtime)
    environment=dict(os.environ,ASSETMAKER_VS_USER_CONFIG_DIR=str(output/'user-config'),
        ASSETMAKER_VS_GENERATION_STAGING_ROOT=str(output/'staging'))
    client=SyncVSWorkerProcess(app_dir=ROOT,env=environment)
    runner=ROOT/'resources/vapoursynth/assetmaker_runner.vpy'
    vspipe=ROOT/'tools/media/runtime/Lib/site-packages/vapoursynth/vspipe.exe'
    env=build_vspipe_render_env(str(vspipe),app_dir=str(ROOT),runtime=runtime,expected_fingerprint=fingerprint)
    records=[]
    cases=[('baseline',64,48,False,0,(1,1),False,None),
           ('candidate_missing',64,48,True,0,(1,1),False,'ravu.plugin_missing'),
           ('candidate_identity',360,640,True,0,(1,1),False,None),
           ('candidate_interlaced_export',360,640,True,2,(1,1),False,None),
           ('candidate_sar_export',360,640,True,0,(4,3),False,None),
           ('square_rounding_test_double',362,640,True,0,(1,1),True,None),
           ('nonsquare_rounding_test_double',362,640,True,0,(4,3),True,None),
           ('compat_p3_missing',16,12,True,0,(1,1),False,'ravu.plugin_missing'),
           ('compat_p3_half_missing',16,12,True,0,(1,1),False,'ravu.plugin_missing'),
           ('compat_p3_identity',360,640,True,0,(1,1),False,None),
           ('compat_p3_half_identity',360,640,True,0,(1,1),False,None),
           ('builtin_default_missing',64,48,True,0,(1,1),False,'assetmaker_placebo.Capabilities'),
           ('builtin_default_identity_missing',360,640,True,0,(1,1),False,'assetmaker_placebo.Capabilities')]
    try:
        client.start(timeout_ms=20000)
        for name,w,h,candidate,field,sar,safe_double,expected in cases:
            script=output/(name+'.vpy')
            if name.startswith('builtin_default_'):
                from PIL import Image
                image=output/(name+'.png')
                Image.new('RGB',(w,h),(100,50,180)).save(image)
                payload['source']=dict(kind='image',path=str(image),virtual_frame_count=3)
                text=(ROOT/'resources/vapoursynth/default_pipeline.vpy').read_text(encoding='utf-8')
                assert 'FINAL_RESIZER = resize_final' in text
                assert 'CANDIDATE_FINAL_GEOMETRY' not in text
            else:
                payload['source']=dict(kind='video',path=str(output/'unused.mp4'),virtual_frame_count=None)
                text=script_text(w,h,candidate=candidate,field=field,sar=sar,safe_double=safe_double)
                if name.startswith('compat_p3_'):
                    text=text.replace('_Primaries=1,','_Primaries=12,')
                    if 'half' in name:
                        text=text.replace('base=core.std.SetFrameProps(',
                            'base=core.resize.Point(base,format=vs.RGBH,dither_type="none")\nbase=core.std.SetFrameProps(',1)
            job.write_text(json.dumps(payload),encoding='utf-8')
            script.write_text(text,encoding='utf-8')
            header=parse_script_header(script)
            session=RenderSession(epoch=3,track='loop',selection=ScriptSelection.from_header(script,header,compute_script_bundle_hash(script)),
                job_path=str(job.resolve()),job_sha256=compute_job_sha256(job),runtime_fingerprint=fingerprint)
            # Normal GUI always validates output0 even if the requested surface
            # would later be editor. Do NOT omit that validation for candidates.
            preview_error=None
            try:
                metadata=client.load(session,timeout_ms=30000)
                editor=client.request_frame(epoch=3,index=0,surface='editor',viewport=(64,64),zoom_factor=1.0,
                    pan=(0.5,0.5),timeout_ms=15000)
                assert metadata.editor is not None and editor.size>0
                if expected=='ravu.plugin_missing': raise AssertionError('GUI accepted unvalidated output0')
            except WorkerRequestError as exc:
                preview_error=str(exc.response)
                assert expected=='ravu.plugin_missing' and 'ravu.plugin_missing' in preview_error,preview_error
            export_preflight_error=None
            worker_digest=None
            try:
                client.load(session,for_export=True,timeout_ms=30000)
                assert expected is None,'worker export preflight accepted invalid encoding'
                worker_digest=client.request_plane_digest(epoch=3,index=0,timeout_ms=15000)
            except WorkerRequestError as exc:
                export_preflight_error=str(exc.response)
                assert expected and expected in export_preflight_error,export_preflight_error
            # Fixed runner goes through canonical runtime/job fingerprint and
            # validate_encoding_outputs; --info still evaluates real sentinels.
            command=[str(vspipe),'--info','--arg',f'assetmaker_job={job}',
                '--arg',f'expected_job_sha256={hashlib.sha256(job.read_bytes()).hexdigest()}',
                '--arg',f'assetmaker_script={script}','--arg','assetmaker_api=1',
                '--arg','assetmaker_mode=compatible',str(runner),'-']
            result=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60)
            if expected: assert result.returncode!=0 and expected in result.stderr,(name,result.stderr)
            else: assert result.returncode==0,(name,result.stderr)
            runner_digest=None
            if not expected:
                raw_path=raw_dir/(name+'.yuv')
                render=[str(vspipe),'--start','0','--end','0',*command[2:-1],str(raw_path)]
                rendered=subprocess.run(render,cwd=ROOT,env=env,capture_output=True,text=True,
                    encoding='utf-8',errors='replace',timeout=60)
                assert rendered.returncode==0,(name,rendered.stderr)
                raw=raw_path.read_bytes();y=360*640;c=y//4
                assert len(raw)==y+2*c,(name,len(raw))
                runner_digest={plane:hashlib.sha256(data).hexdigest() for plane,data in
                    [('Y',raw[:y]),('U',raw[y:y+c]),('V',raw[y+c:])]}
                assert runner_digest==worker_digest,(name,runner_digest,worker_digest)
            records.append({'case':name,'uses_test_double_NOT_GPU':safe_double,
                'preview':'rejected' if preview_error else 'loaded_editor_frame',
                'preview_error':preview_error,'export_preflight_error':export_preflight_error,
                'vspipe_returncode':result.returncode,'expected_export_error':expected,
                'worker_encoded_digest':worker_digest,'vspipe_encoded_digest':runner_digest,
                'encoded_pixels_match':runner_digest==worker_digest if not expected else None,
                'vspipe_stderr':result.stderr})
    finally:
        client.close()
    assert 'vapoursynth' not in sys.modules,'parent process imported VS'
    report={'status':'passed','native_candidate_DLL_executed':False,'preview_policy':'strict_output0_validation_before_editor',
            'cases':records,'runtime_fingerprint':fingerprint}
    (output/'result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    raise SystemExit(run(parser.parse_args().output.resolve()))
