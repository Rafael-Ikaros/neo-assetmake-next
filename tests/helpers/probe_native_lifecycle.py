"""待审核方在已获授权、已加载并核hash的原生进程内调用；本模块不加载DLL。

这是完整 strict_checks 之外的额外回归，不替换、不拆散原严格探针。
本会话只准备该文件，未运行其 GPU 检查。
"""
from array import array
from concurrent.futures import ThreadPoolExecutor
import gc


def lifecycle_checks(vs, count=24):
    if count < 11:
        raise ValueError('retain regression requires at least 11 nodes')
    core = vs.core
    native = core.assetmaker_placebo
    baseline = native.Capabilities()
    assert baseline['shared_gpu'] == 1
    start_refs = baseline['gpu_references']
    source = core.std.BlankClip(width=32, height=24, length=3,
                                format=vs.GRAYS, color=[0.5])
    source = core.std.SetFrameProps(source, _FieldBased=0)
    nodes = []
    snapshots = []
    for index in range(count):
        nodes.append(native.Resample(source, width=16, height=12, filter='hermite'))
        stats = native.Capabilities()
        assert stats['gpu_references'] == start_refs + index + 1, stats
        assert stats['gpu_creations'] == baseline['gpu_creations'] + (not start_refs), stats
        snapshots.append(stats)

    def read(index):
        with nodes[index].get_frame(index % 3) as frame:
            # VS supplies a 2-D memoryview; iteration over subviews is not
            # supported by CPython. tobytes() packs only logical plane pixels.
            delta = max(abs(value - 0.5) for value in array('f', frame[0].tobytes()))
            assert delta < 2e-6, (index, delta)
            return delta

    # Different nodes have independent buffers/dispatch but contend on the gate.
    with ThreadPoolExecutor(max_workers=8) as pool:
        deltas = list(pool.map(read, range(count)))
    nodes.clear()
    gc.collect()
    released = native.Capabilities()
    assert released['gpu_references'] == start_refs, released
    assert released['gpu_destructions'] == baseline['gpu_destructions'] + (not start_refs), released

    # An invalid MAIN contract fails after owner acquisition and must release it.
    try:
        invalid = native.RavuFloat(source, width=48, height=36,
            shader_s='//!HOOK LUMA\nvec4 hook(){return vec4(1.0);}')
    except Exception as exc:
        assert 'MAIN-only texture hook parse/contract failed' in str(exc), str(exc)
    else:
        del invalid
        raise AssertionError('invalid hook contract unexpectedly accepted')
    gc.collect()
    failed = native.Capabilities()
    assert failed['gpu_references'] == start_refs, failed
    assert failed['gpu_creations'] - released['gpu_creations'] == (not start_refs), failed
    assert failed['gpu_destructions'] - released['gpu_destructions'] == (not start_refs), failed

    # Only outer owns inner after del: freeNode must be outside the gate to
    # permit synchronous upstream free_filter without recursive-lock deadlock.
    inner = native.Resample(source, width=24, height=18, filter='hermite')
    outer = native.Resample(inner, width=16, height=12, filter='hermite')
    del inner
    with outer.get_frame(0) as frame:
        assert abs(float(frame[0][0, 0]) - 0.5) < 2e-6
    del outer
    gc.collect()
    final = native.Capabilities()
    assert final['gpu_references'] == start_refs, final
    assert final['gpu_creations'] - failed['gpu_creations'] == (not start_refs), final
    assert final['gpu_destructions'] - failed['gpu_destructions'] == (not start_refs), final
    return dict(status='completed', count=count, baseline=baseline,
        retained=snapshots, concurrent_max_error=max(deltas), released=released,
        invalid_create_released=failed, cascade_released=final)
