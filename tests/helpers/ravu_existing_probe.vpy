"""只用现有 R79 的 VSPipe 控制层探针，绝不加载第三方插件。

默认 output 0 使用自写 Mitchell 替身（不是 RAVU）。probe_mode=missing 时
output 0 明确缺插件，仍应能单独输出 output 1 编辑面。
"""
from pathlib import Path
import sys
import vapoursynth as vs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_ravu_probe import ROOT, draw_source
sys.path.insert(0, str(ROOT / "resources/vapoursynth/python"))
from assetmaker_vs.final_resize import resize_final

if any(plugin.namespace == "placebo" for plugin in vs.core.plugins()):
    raise RuntimeError("Existing-runtime test refuses a preloaded placebo plugin")

source = draw_source(vs, 4)
source.set_output(1)

def fake_backend(vs, clip, width, height, colour, shader):
    return vs.core.resize.Bicubic(clip, width=width, height=height,
                                  filter_param_a=1/3, filter_param_b=1/3)

backend = None if globals().get("probe_mode") == "missing" else fake_backend
resize_final(source, width=97, height=73, backend=backend).set_output(0)
