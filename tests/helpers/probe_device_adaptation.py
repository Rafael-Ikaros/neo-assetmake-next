"""实际R79设备编码适配像素/场序/VFR/留边回归；不加载候选DLL。"""
from array import array
import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_ravu_probe import ROOT,load_runtime


def checks(vs):
    from assetmaker_vs.encoding import prepare_encoding_clip
    from assetmaker_vs.device_adaptation import canvas_layout
    core=vs.core;records=[]
    # Variable durations with a total exactly equal to four nominal frames;
    # this checks realistic VFR metadata, not an inconsistent toy timebase.
    durations=[(1001,60000),(1001,20000),(1001,40000),(1001,24000)]
    times=[0.,float(Fraction(1001,60000)),float(Fraction(1001,15000)),float(Fraction(11011,120000))]
    assert sum((Fraction(*v) for v in durations),Fraction())==4*Fraction(1001,30000)
    sequence=[2,1,0,2]
    sars=[(4,3),(1,1),(4,3),(181,180)]
    for range_name in ('limited','full'):
        for rotate in (False,True):
            output=dict(display_width=360,display_height=640,coded_width=384,coded_height=640,
                        matrix='170m',transfer='170m',primaries='170m',range=range_name,final_rotate_180=rotate)
            base=core.std.BlankClip(width=360,height=640,length=4,format=vs.YUV420P8,
                                    fpsnum=30000,fpsden=1001)
            def signal(plane,n,parity):
                if sequence[n]==0:return [120,100,140][plane]+n
                return ([80,70,110][plane] if parity==0 else [160,150,180][plane])+n
            def draw(n,f):
                out=f.copy()
                for p in range(3):
                    h,w=out[p].shape
                    for y in range(h):
                        value=signal(p,n,y%2)
                        for x in range(w):out[p][y,x]=value
                for key,value in dict(_Matrix=6,_Transfer=6,_Primaries=6,
                    _Range=0 if range_name=='limited' else 1,_FieldBased=sequence[n],
                    _SARNum=sars[n][0],_SARDen=sars[n][1],_AssetMakerGeometryCandidate=1,
                    DeviceFrameMarker=n,_AbsoluteTime=times[n],_DurationNum=durations[n][0],
                    _DurationDen=durations[n][1]).items():out.props[key]=value
                return out
            source=core.std.ModifyFrame(base,clips=base,selector=draw)
            encoded=prepare_encoding_clip(vs,source,dict(output=output))
            assert (encoded.width,encoded.height,encoded.num_frames)==(384,640,4)
            assert (encoded.fps_num,encoded.fps_den)==(30000,1001)
            frames=[]
            for n in (3,0,2,1):
                layout=canvas_layout(360,640,360,640,*sars[n])
                x0,y0=layout.left,layout.top
                if rotate:x0,y0=384-x0-layout.width,640-y0-layout.height
                parity=0 if sequence[n]==2 else 1
                with encoded.get_frame(n) as f,source.get_frame(n) as original:
                    assert f.props['_FieldBased']==0 and '_Field' not in f.props
                    assert (f.props['_SARNum'],f.props['_SARDen'])==(1,1)
                    assert f.props['_Range']==(0 if range_name=='limited' else 1)
                    assert f.props['_DurationNum']==durations[n][0] and f.props['_DurationDen']==durations[n][1]
                    assert f.props['_AbsoluteTime']==times[n] and f.props['DeviceFrameMarker']==n
                    assert original.props['_FieldBased']==sequence[n]
                    assert (original.props['_SARNum'],original.props['_SARDen'])==sars[n]
                    maximum=0;bar_count=0
                    for p in range(3):
                        step=1 if p==0 else 2
                        ph,pw=f[p].shape
                        left,top=x0//step,y0//step
                        right,bottom=(x0+layout.width)//step,(y0+layout.height)//step
                        expected=signal(p,n,parity)
                        black=(16 if range_name=='limited' else 0) if p==0 else 128
                        for y in range(ph):
                            for x in range(pw):
                                actual=f[p][y,x]
                                if left<=x<right and top<=y<bottom:
                                    maximum=max(maximum,abs(actual-expected))
                                else:
                                    assert actual==black,(range_name,rotate,n,p,x,y,actual,black)
                                    bar_count+=1
                    assert maximum<=1,(n,maximum)
                    assert bar_count>0 # coded padding exists even for SAR1
                    frames.append(dict(index=n,input_field=sequence[n],input_sar=sars[n],
                        active=[layout.width,layout.height],encoded_rect=[x0,y0,layout.width,layout.height],
                        pixel_error=maximum,black_samples=bar_count))
            records.append(dict(range=range_name,rotate=rotate,frames=frames))
    # Normal progressive square candidate must keep the old visible/encoded
    # pixels exactly when no DAR fit/coded border/orientation is needed.
    square=core.std.BlankClip(width=360,height=640,length=1,format=vs.YUV420P8,color=[100,90,150])
    square=core.std.SetFrameProps(square,_Matrix=6,_Transfer=6,_Primaries=6,_Range=0,_FieldBased=0,_SARNum=1,_SARDen=1)
    out=dict(display_width=360,display_height=640,coded_width=360,coded_height=640,
        matrix='170m',transfer='170m',primaries='170m',range='limited',final_rotate_180=False)
    old=prepare_encoding_clip(vs,square,dict(output=out))
    candidate=prepare_encoding_clip(vs,core.std.SetFrameProps(square,_AssetMakerGeometryCandidate=1),dict(output=out))
    with old.get_frame(0) as a,candidate.get_frame(0) as b:
        assert all(bytes(a[p])==bytes(b[p]) for p in range(3))
    physical_shapes=[]
    for sar,rw,rh in [((4,3),120,160),((3,4),160,120)]:
        raw=core.std.BlankClip(width=360,height=640,length=1,format=vs.YUV420P8,color=[16,128,128])
        def rectangle(n,f,rw=rw,rh=rh):
            frame=f.copy()
            for y in range((640-rh)//2,(640+rh)//2):
                for x in range((360-rw)//2,(360+rw)//2):frame[0][y,x]=235
            return frame
        raw=core.std.ModifyFrame(raw,clips=raw,selector=rectangle)
        raw=core.std.SetFrameProps(raw,_Matrix=6,_Transfer=6,_Primaries=6,_Range=0,_FieldBased=0,
            _SARNum=sar[0],_SARDen=sar[1],_AssetMakerGeometryCandidate=1)
        fitted=prepare_encoding_clip(vs,raw,dict(output=out))
        with fitted.get_frame(0) as frame:
            points=[(x,y) for y in range(640) for x in range(360) if frame[0][y,x]>128]
            xs,ys=zip(*points)
            bw,bh=max(xs)-min(xs)+1,max(ys)-min(ys)+1
            assert abs(bw-120)<=2 and abs(bh-120)<=2,(sar,bw,bh)
            physical_shapes.append(dict(source_sar=sar,source_rect=[rw,rh],
                encoded_rect=[min(xs),min(ys),bw,bh],physical_square_preserved=True))
    return dict(status='passed_existing_R79_NOT_candidate_DLL',cases=records,
                progressive_square_legacy_pixels_identical=True,physical_shape_checks=physical_shapes,
                native_candidate_DLL_executed=False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--app-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    vs,handles=load_runtime(args.app_dir)
    result=checks(vs)
    (args.output/'result.json').write_text(json.dumps(result,ensure_ascii=True,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],cases=len(result['cases'])),ensure_ascii=True))
