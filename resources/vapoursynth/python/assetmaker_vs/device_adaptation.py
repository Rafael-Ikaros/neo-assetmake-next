"""候选设备边界：原帧率首场空间去隔行、方形像素、按DAR留边。

不改变脚本output0或普通旧编码路径。只使用随R79交付的算子，不加载GPU包。
第一场bob重建是明确的原帧率取舍：不混合相邻原帧、不伪装完整双场运动信息。
"""
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
import threading
from typing import Any


@dataclass(frozen=True)
class CanvasLayout:
    width: int
    height: int
    left: int
    right: int
    top: int
    bottom: int


def canvas_layout(source_width:int,source_height:int,canvas_width:int,canvas_height:int,
                  sar_num:int=1,sar_den:int=1)->CanvasLayout:
    for value in (source_width,source_height,canvas_width,canvas_height,sar_num,sar_den):
        if type(value) is not int or value<=0:
            raise ValueError('设备画布/SAR必须为正整数')
    if canvas_width%2 or canvas_height%2:
        raise ValueError('候选设备YUV420显示画布须为偶数尺寸')
    dar=Fraction(source_width*sar_num,source_height*sar_den)
    if dar>=Fraction(canvas_width,canvas_height):
        width=canvas_width
        ideal=Fraction(width,1)/dar
        if ideal<2:raise ValueError('resize.device_aspect: DAR超出设备偶数像素网格的可表示范围')
        height=min(canvas_height,2*round(ideal/2))
    else:
        height=canvas_height
        ideal=Fraction(height,1)*dar
        if ideal<2:raise ValueError('resize.device_aspect: DAR超出设备偶数像素网格的可表示范围')
        width=min(canvas_width,2*round(ideal/2))
    # YUV420 border offsets must preserve chroma phase (even); if a two-pixel
    # remainder cannot be centred exactly, put it on bottom/right explicitly.
    dx,dy=canvas_width-width,canvas_height-height
    left,top=(dx//2)//2*2,(dy//2)//2*2
    return CanvasLayout(width,height,left,dx-left,top,dy-top)


def adapt_candidate_encoding(vs:Any,source:Any,legacy_encoded:Any,output:dict[str,Any])->Any:
    """Return fixed coded-size YUV420, selecting policy from each source frame.

    Legacy pixels are returned unchanged when the candidate marker is absent.
    Candidate geometry is bounded by an LRU of small CPU graphs, not one graph
    retained for every distinct SAR in a long video. Dynamic field order uses
    Bob's per-frame _FieldBased, never the first frame's assumed order.
    """
    core=vs.core
    lock=threading.RLock()
    variants=OrderedDict()
    bobbed=None
    working=source
    if source.format.sample_type==vs.FLOAT and source.format.bits_per_sample==16:
        wide=core.query_video_format(source.format.color_family,vs.FLOAT,32,
                                     source.format.subsampling_w,source.format.subsampling_h)
        working=core.resize.Point(source,format=wide.id,dither_type='none')
    width,height=output['display_width'],output['display_height']
    black=[16 if output['range']=='limited' else 0,128,128]
    colors=dict(format=vs.YUV420P8,chromaloc=0,matrix_s=output['matrix'],
        transfer_s={'709':'709','170m':'601'}[output['transfer']],
        primaries_s=output['primaries'],range_s=output['range'],dither_type='error_diffusion')

    def choose(n:int,f:Any)->Any:
        nonlocal bobbed
        if f.props.get('_AssetMakerGeometryCandidate',0)!=1:
            return legacy_encoded
        field=f.props.get('_FieldBased',0)
        if not isinstance(field,int) or isinstance(field,bool) or int(field) not in (0,1,2):
            raise RuntimeError('resize.device_field: 无效的整帧场序')
        field=int(field)
        if '_Field' in f.props and field==0:
            raise RuntimeError('resize.device_field: output0必须是完整帧，不是孤立场流')
        from .final_resize import _source_sar
        sar,_=_source_sar(f.props)
        layout=canvas_layout(source.width,source.height,width,height,sar.numerator,sar.denominator)
        key=(bool(field),layout)
        with lock:
            if key in variants:
                variants.move_to_end(key)
                return variants[key]
            node=working
            if field:
                if source.format.subsampling_h>1 or source.height%(1<<(source.format.subsampling_h+1)):
                    raise RuntimeError('resize.device_field_geometry: 每个源场平面须有完整偶数行')
                if bobbed is None:
                    # Bob internally SeparateFields(modify_duration=True),
                    # reconstructs each field with the correct parity. Keep
                    # field 2n (actual temporal first field), then the default
                    # SelectEvery duration adjustment restores N/fps/VFR.
                    double=core.resize.Bob(working,tff=True,filter='bicubic')
                    bobbed=core.std.SelectEvery(double,cycle=2,offsets=[0],modify_duration=True)
                    if (bobbed.num_frames!=source.num_frames or
                        bobbed.fps_num*source.fps_den!=source.fps_num*bobbed.fps_den):
                        raise RuntimeError('resize.device_timeline: Bob/SelectEvery改变了原帧时间轴')
                node=bobbed
            # Only after actual deinterlacing is it legitimate to mark the
            # image progressive. The original script surface is never relabelled.
            node=core.std.RemoveFrameProps(node,props=['_Field'])
            node=core.std.SetFrameProps(node,_FieldBased=0)
            if (layout.width,layout.height)!=(source.width,source.height):
                # Device DAR fit only shrinks the already final display clip;
                # R79 Bicubic B=C=0 is Hermite with anti-alias widening. This is
                # not a replacement/fallback for the script RAVU stage.
                # The active rectangle belongs to the destination 420 grid,
                # not the source 411/410/etc grid. Expand chroma to a full-plane
                # FLOAT32 workspace before spatial shrink, so e.g. width270 is
                # legal for a 411 source and no intermediate quantization occurs.
                full=core.query_video_format(node.format.color_family,vs.FLOAT,32,0,0)
                node=core.resize.Bicubic(node,format=full.id,dither_type='none',
                    filter_param_a=0,filter_param_b=0)
                node=core.resize.Bicubic(node,width=layout.width,height=layout.height,
                    filter_param_a=0,filter_param_b=0)
            node=core.resize.Lanczos(node,**colors) # format/colour only, no W/H
            if layout.left or layout.right or layout.top or layout.bottom:
                node=core.std.AddBorders(node,left=layout.left,right=layout.right,
                    top=layout.top,bottom=layout.bottom,color=black)
            right=output['coded_width']-width
            bottom=output['coded_height']-height
            if right or bottom:
                node=core.std.AddBorders(node,right=right,bottom=bottom,color=black)
            if output['final_rotate_180']:
                node=core.std.Turn180(node)
            node=core.std.SetFrameProps(node,_SARNum=1,_SARDen=1,_FieldBased=0,
                _AssetMakerEncodedSARPolicy='square-letterbox-preserve-DAR',
                _AssetMakerDeviceDeinterlace='bob-first-field-original-fps' if field else 'progressive',
                _AssetMakerActiveWidth=layout.width,_AssetMakerActiveHeight=layout.height,
                _AssetMakerCanvasLeft=layout.left,_AssetMakerCanvasTop=layout.top)
            variants[key]=node
            while len(variants)>8:variants.popitem(last=False)
            return node
    selected=core.std.FrameEval(legacy_encoded,eval=choose,prop_src=source,clip_src=[source,legacy_encoded])
    # Preserve exact per-frame original durations/timestamps/markers. Geometry
    # and genuine progressive/SAR fields come from the selected encoded node.
    def timing(n:int,f:Any)->Any:
        if f[1].props.get('_AssetMakerGeometryCandidate',0)!=1:return f[0]
        out=f[0].copy()
        for key in ('_DurationNum','_DurationDen','_AbsoluteTime'):
            if key in f[1].props:out.props[key]=f[1].props[key]
            elif key in out.props:del out.props[key]
        return out
    return core.std.ModifyFrame(selected,clips=[selected,source],selector=timing)
