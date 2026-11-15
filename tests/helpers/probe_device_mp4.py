"""正常MediaEncoder VSPipe→既有x264→既有muxer，验证新设备政策的真实MP4。

只用既有可信媒体工具与R79，不加载候选DLL。合成TFF/BFF帧，输出逐行方形留边。
"""
import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))


def run(output,media_app):
    from config.vs_runtime import VSRuntimeConfig
    from core.media_tools import MediaToolchain
    from core.media_pipeline import MediaEncoder,VSPipeRenderRequest
    from core.vs_runtime.job import RationalFPS
    from core.vs_runtime.session import RenderSession,ScriptSelection,compute_script_bundle_hash,compute_job_sha256
    from core.vs_runtime.script_header import parse_script_header
    from core.vs_runtime.vs_loader import compute_runtime_fingerprint
    from core.vs_runtime.worker_process import SyncVSWorkerProcess
    from resources.vapoursynth.python.assetmaker_vs.contract import X264Vui
    output.mkdir(parents=True,exist_ok=False)
    job_data=dict(api_version=1,track='loop',epoch=3,project_root=str(output),
        source=dict(kind='video',path=str(output/'synthetic-unused.mp4'),virtual_frame_count=None),
        timeline=dict(start_frame=0,end_frame=4,fps=dict(numerator=30000,denominator=1001)),
        transform=dict(rotation=0,crop=dict(coordinate_space='post_rotation_source_pixels',x=0,y=0,width=0,height=0)),
        output=dict(profile='360x640',display_width=360,display_height=640,coded_width=360,coded_height=640,
            pixel_format='YUV420P8',matrix='170m',transfer='170m',primaries='170m',range='limited',final_rotate_180=False),
        paths=dict(cache_dir=str(output/'cache')))
    job=output/'job.json';job.write_text(json.dumps(job_data),encoding='utf-8')
    script=output/'pipeline.vpy'
    script.write_text('''# assetmaker-api: 1
# assetmaker-mode: compatible
# assetmaker-capabilities: source
# assetmaker-requires:
# assetmaker-editor-output: 1
import vapoursynth as vs
core=vs.core
base=core.std.BlankClip(width=360,height=640,length=4,format=vs.YUV420P8,fpsnum=30000,fpsden=1001)
def draw(n,f):
    out=f.copy()
    for p in range(3):
        h,w=out[p].shape
        for y in range(h):
            value=([80,90,140][p] if y%2==0 else [160,130,110][p])
            for x in range(w):out[p][y,x]=value
    for k,v in dict(_Matrix=6,_Transfer=6,_Primaries=6,_Range=0,_FieldBased=2 if n%2==0 else 1,_SARNum=4,_SARDen=3).items():out.props[k]=v
    return out
clip=core.std.ModifyFrame(base,clips=base,selector=draw)
clip.set_output(1)
clip=core.std.SetFrameProps(clip,_AssetMakerGeometryCandidate=1)
clip.set_output(0)
''',encoding='utf-8')
    runtime=VSRuntimeConfig();fingerprint=compute_runtime_fingerprint(ROOT,runtime)
    header=parse_script_header(script)
    session=RenderSession(epoch=3,track='loop',selection=ScriptSelection.from_header(script,header,compute_script_bundle_hash(script)),
        job_path=str(job),job_sha256=compute_job_sha256(job),runtime_fingerprint=fingerprint)
    env=dict(os.environ,ASSETMAKER_VS_USER_CONFIG_DIR=str(output/'user-config'))
    client=SyncVSWorkerProcess(app_dir=ROOT,env=env)
    try:
        client.start(timeout_ms=20000);client.load(session,for_export=True,timeout_ms=30000)
        expected=client.request_plane_digest(epoch=3,index=0,timeout_ms=15000)
    finally:client.close()
    tools=MediaToolchain.discover(str(media_app))
    tools=replace(tools,vspipe_path=str(ROOT/'tools/media/runtime/Lib/site-packages/vapoursynth/vspipe.exe'),vspipe_error='')
    request=VSPipeRenderRequest(runner_path=str(ROOT/'resources/vapoursynth/assetmaker_runner.vpy'),script_path=str(script),
        job_path=str(job),expected_job_sha256=compute_job_sha256(job),api_version=1,mode='compatible',app_dir=str(ROOT),
        runtime=runtime,runtime_fingerprint=fingerprint)
    target=output/'device-progressive-square.mp4'
    # GPAC temporaries remain in the isolated output directory, never mainline.
    old_cwd=Path.cwd()
    try:
        os.chdir(output)
        MediaEncoder(tools).encode_vpy_to_mp4(request,str(target),RationalFPS(30000,1001),
            vui=X264Vui(colormatrix='smpte170m',colorprim='smpte170m',transfer='smpte170m',range_='tv'))
    finally:os.chdir(old_cwd)
    assert target.is_file() and target.stat().st_size>0
    # Inspect actual decoded H.264/MP4 using the existing R79 lsmas, not a
    # candidate plugin. Lossy encode tolerances are distinct from raw equality.
    inspect='''import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from run_ravu_probe import load_runtime
root=Path(sys.argv[2]);vs,handles=load_runtime(root)
vs.core.std.LoadPlugin(path=str(root/'tools/media/runtime/native-plugins/01-lsmas/LSMASHSource.dll'))
clip=vs.core.lsmas.LWLibavSource(sys.argv[3],cache=0)
assert clip.num_frames==4 and clip.fps_num*1001==30000*clip.fps_den
records=[]
for n in range(4):
    with clip.get_frame(n) as f:
        assert f.width==360 and f.height==640
        assert f.props.get('_FieldBased',0)==0
        assert f.props.get('_SARNum',1)==f.props.get('_SARDen',1)
        center=int(f[0][320,180]);black=int(f[0][0,180])
        assert abs(center-(80 if n%2==0 else 160))<=4,(n,center)
        assert abs(black-16)<=4,black
        records.append(dict(n=n,center=center,black=black,props={k:str(v) for k,v in f.props.items()}))
print(json.dumps(dict(frames=clip.num_frames,fps=[clip.fps_num,clip.fps_den],decoded=records)))
'''
    completed=subprocess.run([sys.executable,'-I','-B','-c',inspect,str(ROOT/'tests/helpers'),str(ROOT),str(target)],
        cwd=output,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90)
    assert completed.returncode==0,completed.stderr or completed.stdout
    decoded=json.loads(completed.stdout)
    report=dict(status='passed_actual_stock_encoder_NOT_candidate_DLL',output=str(target),
        size=target.stat().st_size,sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        worker_first_frame_digest=expected,decoded=decoded,
        policy='original-fps first-field deinterlace; square-pixel DAR letterbox',
        native_candidate_DLL_executed=False,physical_device_playback_verified=False)
    (output/'result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--media-app',type=Path,required=True)
    args=p.parse_args();run(args.output.resolve(),args.media_app.resolve())
