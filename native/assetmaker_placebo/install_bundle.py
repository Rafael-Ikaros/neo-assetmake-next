"""无DLL执行的严格原生bundle安装/校验；默认不替换已存在包。

安装位置为app/tools/vs-ravu。下一次正常VS启动会显式加载plugins入口并把deps
只加入DLL搜索目录；因此本会话只能在独立、不会启动的staging app上演示安装，
不能在当前运行app/主线/将被启动的冻结包上激活候选来绕过执行禁令。
"""
import argparse
from pathlib import Path
import shutil
import sys
import uuid

HERE=Path(__file__).resolve().parent
ROOT=next((p for p in (HERE,*HERE.parents)
    if (p/'resources/vapoursynth/python/assetmaker_vs/native_bundle.py').is_file()),None)
if ROOT is None:raise RuntimeError('installer requires a project/app tree with portable native_bundle helper')
sys.path.insert(0,str(ROOT/'resources/vapoursynth/python'))
from assetmaker_vs.native_bundle import sha256,validate_bundle,NativeBundleError


def install(bundle,app,expected):
    if not app.is_dir():raise NativeBundleError('app root must already exist')
    if app.is_symlink() or (hasattr(app,'is_junction') and app.is_junction()):raise NativeBundleError('app root reparse point')
    if sha256(bundle/'manifest.json')!=expected:raise NativeBundleError('manifest does not match explicitly supplied build hash')
    _,files=validate_bundle(bundle,base_runtime=app/'tools/media/runtime')
    tools=app/'tools'
    if tools.is_symlink() or (hasattr(tools,'is_junction') and tools.is_junction()):raise NativeBundleError('tools reparse point')
    tools.mkdir(exist_ok=True)
    target=tools/'vs-ravu'
    if target.exists():raise NativeBundleError('native bundle already exists; no implicit overwrite/upgrade')
    temporary=tools/('.vs-ravu-install-'+uuid.uuid4().hex)
    temporary.mkdir()
    try:
        for source in (bundle/'manifest.json',*files):
            destination=temporary/source.relative_to(bundle)
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(source,destination)
        validate_bundle(temporary,base_runtime=app/'tools/media/runtime')
        if sha256(temporary/'manifest.json')!=expected:raise NativeBundleError('manifest changed while installing')
        temporary.replace(target)
    except BaseException:
        shutil.rmtree(temporary,ignore_errors=True)
        raise
    print('Installed data only, no DLL loaded: '+str(target))
    return target


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--app-dir',type=Path,required=True)
    p.add_argument('--expected-manifest-sha256',required=True)
    a=p.parse_args();install(a.bundle.absolute(),a.app_dir.absolute(),a.expected_manifest_sha256)
