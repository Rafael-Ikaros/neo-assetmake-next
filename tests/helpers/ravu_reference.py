"""固定RGB RAVU的离线数值参考，仅测试；依赖已有venv NumPy，不用于VSPipe部署。

LGPL-3.0-or-later; equations/weights from bjin/mpv-prescalers commit
b3f0a59d68f33b7162051ea5970a5169558f0ea2. Never executes its generator/shader.
FLOAT32 signal / fp16 LUT storage, float64 reference arithmetic (not bit-exact
GPU emulation). Classifier/main taps use raw values; only AR is locally remapped.
"""
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
RGB_HASH = "3262afa5a27ff7ee7c95c34f86ffeea69de8526c70de593bcb8d4bb09e0e919f"


@lru_cache(maxsize=1)
def weights():
    raw = (ROOT/"resources/vapoursynth/shaders/ravu/ravu-zoom-ar-r3-rgb.hook").read_bytes()
    if hashlib.sha256(raw).hexdigest() != RGB_HASH:
        raise ValueError("reference weights hash mismatch")
    source = raw.decode("ascii")
    tables = []
    for name,groups in (("ravu_zoom_lut3",5),("ravu_zoom_lut3_ar",2)):
        segment = source.split("//!TEXTURE "+name+"\n",1)[1].split("//!TEXTURE",1)[0]
        payload = "".join(line.strip() for line in segment.splitlines()
                          if re.fullmatch("[a-fA-F0-9]+",line.strip()))
        table = np.frombuffer(bytes.fromhex(payload),dtype="<f4").astype(np.float16).astype(np.float64)
        table = table.reshape(288,9,groups,9,4)
        table.setflags(write=False)
        tables.append(table)
    return tuple(tables)


def _classifier(samples, primary):
    luminance = [sample@primary for sample in samples]
    a = np.zeros(len(samples[0])); b = a.copy(); d = a.copy()
    for x in range(1,5):
        for y in range(1,5):
            def at(xx,yy):
                return luminance[xx*6+yy]
            gx = ((at(x+1,y)-at(x-1,y))/2 if x in (1,4) else
                  (-at(x+2,y)+8*at(x+1,y)-8*at(x-1,y)+at(x-2,y))/12)
            gy = ((at(x,y+1)-at(x,y-1))/2 if y in (1,4) else
                  (-at(x,y+2)+8*at(x,y+1)-8*at(x,y-1)+at(x,y-2))/12)
            outer = int(x in (1,4))+int(y in (1,4))
            weight = (0.07901060453704994,0.06153352068439959,0.04792235409415088)[outer]
            a += gx*gx*weight; b += gx*gy*weight; d += gy*gy*weight
    trace = a+d
    delta = np.sqrt(np.maximum(trace*trace/4-(a*d-b*b),0))
    l1 = np.sqrt(np.maximum(trace/2+delta,0)); l2 = np.sqrt(np.maximum(trace/2-delta,0))
    theta = np.where(np.abs(b)<1.192092896e-7,0,
                      np.mod(np.arctan2(trace/2+delta-a,b)+np.pi,np.pi))
    angle = np.minimum(np.floor(theta*24/np.pi).astype(int),23)
    strength = (l1>=0.004).astype(int)+(l1>=0.016)+(l1>=0.05)
    coherence = np.divide(l1-l2,l1+l2,out=np.zeros_like(l1),where=l1+l2>=1.192092896e-7)
    coherence = (coherence>=0.25).astype(int)+(coherence>=0.5)
    return ((angle*4+strength)*3+coherence).astype(int)


def _lut(table, classes, group, px, py):
    x,y = px*8,py*8
    x0,y0 = np.floor(x).astype(int),np.floor(y).astype(int)
    x1,y1 = np.minimum(x0+1,8),np.minimum(y0+1,8)
    fx,fy = (x-x0)[:,None],(y-y0)[:,None]
    return ((1-fx)*(1-fy)*table[classes,y0,group,x0]
            +fx*(1-fy)*table[classes,y0,group,x1]
            +(1-fx)*fy*table[classes,y1,group,x0]
            +fx*fy*table[classes,y1,group,x1])


def reconstruct(source, width, height, *, primary=(0.2126,0.7152,0.0722),
                shift_y=0.0, force_class=None, local_ar=True):
    source = np.asarray(source,dtype=np.float32)
    if source.ndim == 2:
        source = np.repeat(source[:,:,None],3,axis=2)
    if source.ndim != 3 or source.shape[2] != 3 or not np.isfinite(source).all():
        raise ValueError("reference expects finite RGB/GRAY")
    h,w,_ = source.shape
    if width<w or height<h:
        raise ValueError("upstream RAVU reconstruction is not a downscaler")
    if np.max(np.abs(source)) > 1e8:
        raise ValueError("source exceeds certified RAVU classifier magnitude")
    raw_signal = source.astype(np.float64)
    xx,yy = np.meshgrid((np.arange(width)+0.5)*w/width,
                         (np.arange(height)+0.5)*h/height+shift_y)
    bx,by = np.floor(xx.ravel()-0.5).astype(int),np.floor(yy.ravel()-0.5).astype(int)
    px,py = xx.ravel()-0.5-bx,yy.ravel()-0.5-by
    samples = [raw_signal[np.clip(by+i%6-2,0,h-1),np.clip(bx+i//6-2,0,w-1)] for i in range(36)]
    classes = _classifier(samples,np.asarray(primary))
    if force_class is not None:
        classes[:] = force_class
    main,ar = weights()
    result = np.zeros((width*height,3))
    for inverse in (False,True):
        x,y = (1-px,1-py) if inverse else (px,py)
        for group in range(5):
            coefficients = _lut(main,classes,group,x,y)
            for c in range(4):
                index = group*4+c
                if index>=18:
                    continue
                sample = samples[35-index if inverse else index]
                result += sample*coefficients[:,c,None]
    center = [samples[i] for i in (7,8,9,10,13,14,15,16,19,20,21,22,25,26,27,28)]
    ar_lower = np.minimum(0,np.minimum.reduce(center)) if local_ar else np.zeros_like(result)
    ar_upper = np.maximum(1,np.maximum.reduce(center)) if local_ar else np.ones_like(result)
    ar_span = ar_upper-ar_lower
    hi = np.zeros_like(result); hi2 = hi.copy(); lo = hi.copy(); lo2 = hi.copy()
    for inverse in (False,True):
        x,y = (1-px,1-py) if inverse else (px,py)
        indices = ((28,27,26,25),(22,21,20,19)) if inverse else ((7,8,9,10),(13,14,15,16))
        for group in range(2):
            coefficients = _lut(ar,classes,group,x,y)
            for c,index in enumerate(indices[group]):
                sample = (samples[index]-ar_lower)/ar_span
                weight = coefficients[:,c,None]
                high,low = 0.1+sample,1.1-sample
                hi += high**32*weight; hi2 += high**33*weight
                lo += low**32*weight; lo2 += low**33*weight
    high = (hi2/hi-0.1)*ar_span+ar_lower
    low = (1.1-lo2/lo)*ar_span+ar_lower
    result = 0.2*result+0.8*np.maximum(low,np.minimum(result,high))
    result = result.astype(np.float32).reshape(height,width,3)
    if not np.isfinite(result).all():
        raise ValueError("nonfinite reference output")
    return result,classes.reshape(height,width)
