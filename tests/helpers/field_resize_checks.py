"""现有R79 + 显式zimg测试替身；不加载候选原生DLL。

验证真实SeparateFields/DoubleWeave/SelectEvery、所有平面及VFR元数据。
测试替身只用于空间/时序协议，不能据此声称RAVU/GPU已经验收。
"""
from array import array
from fractions import Fraction
from types import SimpleNamespace


def run_checks(vs):
    from assetmaker_vs.final_resize import _hermite_backend,resize_final
    core = vs.core
    caps = dict(abi=1,strict_dispatch=1,float32_textures=1,renderer_bypass=1,hermite_widening=1,raw_signal=1)
    def raw_hermite(plane,**kw):
        assert kw["filter"]=="hermite" and not kw["linearize"] and not kw["sigmoidize"]
        # Native Resample ignores _Field. Strip it ONLY in this test double,
        # so zimg cannot silently add field phase on top of explicit sx/sy.
        plane = core.std.RemoveFrameProps(plane,props=["_Field"])
        return core.resize.Bicubic(plane,width=kw["width"],height=kw["height"],
            src_left=kw["sx"],src_top=kw["sy"],src_width=kw["src_width"],src_height=kw["src_height"],
            filter_param_a=0,filter_param_b=0)
    proxy = SimpleNamespace(INTEGER=vs.INTEGER,FLOAT=vs.FLOAT,YUV=vs.YUV,GRAY=vs.GRAY,GRAY16=vs.GRAY16,
        core=SimpleNamespace(std=core.std,resize=core.resize,
            assetmaker_placebo=SimpleNamespace(Capabilities=lambda:caps,Resample=raw_hermite)))
    def hermite(vs,clip,width,height,chroma,**options):
        return _hermite_backend(proxy,clip,width,height,chroma,**options)
    def spatial_ravu_double(vs,clip,width,height,colour,shader):
        # This is NOT RAVU; zimg honors _Field so it is an independent field
        # geometry reference for the orchestration of the up/mixed branches.
        return core.resize.Bicubic(clip,width=width,height=height,filter_param_a=0,filter_param_b=0)

    durations = [(1,100),(1,50),(3,100),(1,25)]
    timestamps = [0.,0.01,0.03,0.06]
    formats = (vs.YUV444P16,vs.YUV420P16,vs.RGBS)
    orders = ((2,2,2,2),(1,1,1,1),(2,1,2,1))
    targets = ((32,36),(96,96),(32,96),(96,36),(96,64),(64,96))
    records = []
    for format_id in formats:
        for sequence in orders:
            base = core.std.BlankClip(width=64,height=64,length=4,format=format_id,
                                      fpsnum=30000,fpsden=1001)
            def expected(plane,n,parity,floating):
                if floating:
                    return ([1.5,-0.25,0.125][plane]+n*0.05 if parity==0
                            else [0.25,1.25,-0.5][plane]-n*0.03)
                return ([10000,15000,22000][plane]+n*500 if parity==0
                        else [50000,45000,56000][plane]-n*500)
            def draw(n,f,sequence=sequence):
                out=f.copy()
                floating=out.format.sample_type==vs.FLOAT
                for plane in range(out.format.num_planes):
                    h,w=out[plane].shape
                    for y in range(h):
                        value=expected(plane,n,y%2,floating)
                        for x in range(w): out[plane][y,x]=value
                out.props["_FieldBased"]=sequence[n]
                out.props["_Range"]=1
                out.props["_Matrix"]=0 if out.format.color_family==vs.RGB else 1
                out.props["_Transfer"]=1;out.props["_Primaries"]=1;out.props["_ChromaLocation"]=0
                out.props["_SARNum"],out.props["_SARDen"]=4,3
                out.props["_DurationNum"],out.props["_DurationDen"]=durations[n]
                out.props["_AbsoluteTime"]=timestamps[n]
                out.props["FieldProbeMarker"]=n
                return out
            source=core.std.ModifyFrame(base,clips=base,selector=draw)
            assert resize_final(source,width=64,height=64) is source
            for width,height in targets:
                output=resize_final(source,width=width,height=height,
                                     backend=spatial_ravu_double,hermite_backend=hermite)
                assert output.num_frames==4
                assert (output.fps_num,output.fps_den)==(30000,1001)
                sar=Fraction(4*64*height,3*64*width)
                maximum=0.
                for n in (3,0,2,1):
                    with output.get_frame(n) as frame:
                        assert frame.format.id==format_id
                        assert frame.props["_FieldBased"]==sequence[n]
                        assert "_Field" not in frame.props
                        assert frame.props["FieldProbeMarker"]==n
                        assert (frame.props["_DurationNum"],frame.props["_DurationDen"])==durations[n]
                        assert frame.props["_AbsoluteTime"]==timestamps[n]
                        assert (frame.props["_SARNum"],frame.props["_SARDen"])==(sar.numerator,sar.denominator)
                        floating=frame.format.sample_type==vs.FLOAT
                        for plane in range(frame.format.num_planes):
                            ph,pw=frame[plane].shape
                            for y in range(ph):
                                value=expected(plane,n,y%2,floating)
                                for x in range(pw):
                                    maximum=max(maximum,abs(float(frame[plane][y,x])-value))
                assert maximum <= (2e-6 if format_id==vs.RGBS else 1.0),maximum
                records.append({"format":source.format.name,"order":list(sequence),
                    "target":[width,height],"frames_read":[3,0,2,1],"max_field_error":maximum,
                    "fps":[output.fps_num,output.fps_den],"sar":[sar.numerator,sar.denominator]})

    # Non-flat float 420 reference catches a half-chroma-field phase error
    # that alternating field constants cannot detect.
    phase=[]
    for location in range(6):
        base=core.std.BlankClip(width=64,height=64,length=1,format=vs.YUV420PS)
        def ramp(n,f,location=location):
            out=f.copy()
            for p in range(3):
                h,w=out[p].shape
                for y in range(h):
                    for x in range(w): out[p][y,x]=(0.1 if p==0 else -0.2)+y*0.005+x*0.001
            for k,v in dict(_FieldBased=2,_ChromaLocation=location,_Matrix=1,_Transfer=1,_Primaries=1,_Range=1).items():
                out.props[k]=v
            return out
        source=core.std.ModifyFrame(base,clips=base,selector=ramp)
        output=resize_final(source,width=32,height=36,hermite_backend=hermite)
        reference=core.resize.Bicubic(source,width=32,height=36,filter_param_a=0,filter_param_b=0,
                                      chromaloc=location)
        deltas=[]
        with output.get_frame(0) as a,reference.get_frame(0) as b:
            for p in range(3):
                av,bv=array("f",bytes(a[p])),array("f",bytes(b[p]))
                deltas.append(max(abs(x-y) for x,y in zip(av,bv)))
        assert max(deltas)<2e-6,(location,deltas)
        phase.append({"chroma":location,"max_YUV_delta":deltas})
    return {"status":"passed_test_doubles_NOT_GPU","cases":records,"420_phase_ramps":phase,
            "native_gpu_executed":False}
