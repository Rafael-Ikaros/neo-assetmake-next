"""静态打包/校验严格原生DLL及实际PE依赖闭包；从不加载或执行目标DLL。

候选bundle为私有staging，不宣称已运行或完成发行法务审计。仅入口放plugins，
传递依赖单列deps，防止LoadAllPlugins把依赖库误当VS插件。
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

NATIVE_SOURCE=Path(__file__).resolve().parent
ROOT=next((p for p in (NATIVE_SOURCE,*NATIVE_SOURCE.parents)
    if (p/'resources/vapoursynth/python/assetmaker_vs/native_bundle.py').is_file()),None)
if ROOT is None:raise RuntimeError('packaging tool requires a project/app tree with portable native_bundle helper')
sys.path.insert(0,str(ROOT/'resources/vapoursynth/python'))
from assetmaker_vs.native_bundle import pe_x64_dll,sha256,validate_bundle

_SYSTEM={n+'.dll' for n in ('advapi32','bcrypt','bcryptprimitives','cfgmgr32','comdlg32','crypt32','d3d11','d3dcompiler_47',
    'dbghelp','dwmapi','dxgi','gdi32','imm32','iphlpapi','kernel32','msvcrt','normaliz','ntdll','ole32','oleaut32',
    'powrprof','psapi','rpcrt4','secur32','setupapi','shell32','shlwapi','ucrtbase','user32','userenv','version',
    'winmm','winspool','ws2_32','wtsapi32')}


def inspect(path,llvm):
    if not pe_x64_dll(path):raise RuntimeError('not AMD64 PE32+ DLL: '+str(path))
    result=subprocess.run([llvm,'--file-headers','--coff-imports',str(path)],capture_output=True,
        text=True,encoding='utf-8',errors='strict',check=True,timeout=60)
    imports=re.findall(r'^\s+Name: ([^\r\n]+)',result.stdout,re.M)
    if any(not re.fullmatch(r'[A-Za-z0-9_+.-]+\.dll',name,re.I) for name in imports):raise RuntimeError('unsafe import name')
    exports=subprocess.run([llvm,'--coff-exports',str(path)],capture_output=True,text=True,
        encoding='utf-8',errors='strict',check=True,timeout=60).stdout
    symbols=set(re.findall(r'^\s+Name: ([^\r\n]+)',exports,re.M))
    required={}
    for block in re.findall(r'(?:Delay)?Import \{(.*?)^\}',result.stdout,re.M|re.S):
        match=re.search(r'^\s+Name: ([^\r\n]+)',block,re.M)
        if not match:continue
        names=[]
        for line in block.splitlines():
            entry=re.search(r'Symbol: (.*?) \([^)]*\)$',line)
            if entry and entry[1].strip():names.append(entry[1].strip())
        required.setdefault(match[1],[]).extend(names)
    return sorted(set(imports),key=str.casefold),symbols,required


def static_libplacebo_version(path,llvm):
    # GCC release SDK returns a direct RIP-relative literal. Refuse to execute
    # the function if a different code shape appears; no ctypes/LoadLibrary.
    text=subprocess.check_output([llvm,'--coff-exports',str(path)],text=True,encoding='utf-8')
    block=next(x for x in text.split('Export {') if re.search(r'Name: pl_version\s',x))
    rva=int(re.search(r'RVA: (0x[0-9A-Fa-f]+)',block)[1],16)
    data=path.read_bytes();pe=struct.unpack_from('<I',data,60)[0]
    count=struct.unpack_from('<H',data,pe+6)[0];size=struct.unpack_from('<H',data,pe+20)[0]
    sections=[struct.unpack_from('<IIII',data,pe+24+size+40*i+8) for i in range(count)]
    def offset(value):return next(raw+value-va for vs,va,rs,raw in sections if va<=value<va+max(vs,rs))
    code=data[offset(rva):offset(rva)+32]
    index=code.index(b'\x48\x8d\x05')
    target=rva+index+7+struct.unpack_from('<i',code,index+3)[0]
    start=offset(target);end=data.index(0,start)
    if end-start>100:raise RuntimeError('unrecognized version literal')
    version=data[start:end].decode('ascii')
    if version not in ('v7.387.0','7.387.0','v7.387.0 (v7.387.0)'):raise RuntimeError('SDK version mismatch: '+version)
    return version


def pack(plugin,sdk,base_runtime,lock,output,llvm):
    if output.exists():raise RuntimeError('new output directory required')
    if output.is_relative_to(NATIVE_SOURCE) or output.is_relative_to(sdk):
        raise RuntimeError('bundle output must not be nested inside input source/SDK trees')
    sdk_provenance=json.loads((sdk/'sdk-provenance.json').read_text(encoding='utf-8'))
    if sdk_provenance.get('packages')!=json.loads(lock.read_text(encoding='utf-8'))['packages']:
        raise RuntimeError('SDK provenance does not match the pinned package lock')
    if not sdk_provenance.get('files'):raise RuntimeError('SDK requires a fresh archive-derived file inventory')
    for item in sdk_provenance['files']:
        path=(sdk/item['path']).resolve()
        if not path.is_relative_to(sdk.resolve()) or not path.is_file() or path.stat().st_size!=item['size'] or sha256(path)!=item['sha256']:
            raise RuntimeError('SDK payload was changed after archive verification: '+item['path'])
    infos={};checked_hashes={}
    def checked(path):
        if path not in infos:
            checked_hashes[path]=sha256(path)
            infos[path]=inspect(path,llvm)
            if sha256(path)!=checked_hashes[path]:raise RuntimeError('DLL changed during static inspection')
        return infos[path]
    imports,exports,_=checked(plugin)
    symbol_checks=[]
    if exports!={'VapourSynthPluginInit2'}:raise RuntimeError('unexpected VS plugin export surface')
    candidates={p.name.casefold():p for p in (sdk/'bin').glob('*.dll')}
    provided={p.name.casefold():p for p in base_runtime.glob('*.dll')}
    queue=[plugin];visited={};base={};systems=set();graph={}
    while queue:
        path=queue.pop(0);name=path.name.casefold()
        if name in visited:continue
        deps,_,required=checked(path);visited[name]=path;graph[path.name]=deps
        for imported in deps:
            key=imported.casefold()
            if key in _SYSTEM or key.startswith(('api-ms-win-','ext-ms-win-')):
                systems.add(imported);continue
            if key in candidates:
                target=candidates[key];queue.append(target)
            elif key in provided:
                target=provided[key];base[key]=target
            else:raise RuntimeError('unresolved non-system import '+imported+' required by '+path.name)
            _,available,_=checked(target)
            missing=set(required.get(imported,()))-available
            if missing:raise RuntimeError('missing imported symbols from '+imported+': '+str(sorted(missing)))
            symbol_checks.append(dict(consumer=path.name,dependency=target.name,
                required_named_symbols=len(required.get(imported,())),status='exports_satisfied'))
    library=candidates.get('libplacebo-387.dll')
    if library is None:raise RuntimeError('missing API387 library')
    version=static_libplacebo_version(library,llvm)
    _,lib_exports,_=checked(library)
    if 'pl_log_create_387' not in lib_exports:raise RuntimeError('missing API387 link symbol')
    output.mkdir(parents=True)
    (output/'plugins').mkdir();(output/'deps').mkdir()
    for name,path in visited.items():
        dest=output/('plugins/assetmaker_placebo.dll' if path==plugin else 'deps/'+path.name)
        shutil.copy2(path,dest)
        if sha256(dest)!=checked_hashes[path]:raise RuntimeError('DLL changed while staging')
    # Include actual package-supplied license texts (not just license labels),
    # plus all own rebuild sources and pinned archive records.
    if not (sdk/'share/licenses').is_dir():raise RuntimeError('SDK license payload missing')
    shutil.copytree(sdk/'share/licenses',output/'licenses/SDK')
    shutil.copytree(NATIVE_SOURCE,output/'source',
        ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for name in ('LICENSE','COPYING.GPL3'):
        shutil.copy2(ROOT/'resources/vapoursynth/shaders/ravu'/name,output/'source'/name)
    shutil.copy2(lock,output/'source/msys-sdk-lock.json')
    provenance=json.loads((sdk/'sdk-provenance.json').read_text(encoding='utf-8'))
    provenance.pop('sdk',None) # no private local build path in the bundle
    (output/'source/sdk-provenance.json').write_text(json.dumps(provenance,ensure_ascii=True,indent=2),encoding='utf-8')
    records=[]
    for path in sorted(output.rglob('*')):
        if path.is_file():records.append(dict(path=path.relative_to(output).as_posix(),size=path.stat().st_size,sha256=sha256(path)))
    manifest=dict(schema_version=1,abi=1,target='windows-x86_64',entrypoint='plugins/assetmaker_placebo.dll',
        libplacebo_version_static=version,files=records,imports=graph,import_symbol_checks=symbol_checks,external_system_dlls=sorted(systems,key=str.casefold),
        base_runtime_requirements=[dict(path=p.name,sha256=sha256(p)) for p in sorted(base.values())],
        source_packages=provenance['packages'],build={'compiler':'MSVC19.50 x64 / C17','sdk':'official pinned MSYS2 UCRT data'},
        validation={'static_PE_only':True,'DLL_loaded':False,'GPU_verified':False,'release_ready':False},
        notices=['Only actual PE runtime closure is shipped, not SDK executables/utilities.',
            'SDK static third-party license texts are included; full source-offer/redistribution audit remains a release gate.',
            'Base-runtime CRT is supplied by the app R79 distribution; Windows API-set DLLs are OS-provided.',
            'Staging package only: do not start an app with this bundle before separate DLL execution authorization.'])
    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=True,indent=2),encoding='utf-8')
    validate_bundle(output,base_runtime=base_runtime)
    print(json.dumps(dict(status='staged_static_verified_NOT_executed',bundle=str(output),
        plugin_sha256=sha256(output/'plugins/assetmaker_placebo.dll'),
        DLLs=[p.name for p in visited.values()],manifest_sha256=sha256(output/'manifest.json')),ensure_ascii=True))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--plugin',type=Path,required=True)
    parser.add_argument('--sdk',type=Path,required=True);parser.add_argument('--base-runtime',type=Path,required=True)
    parser.add_argument('--lock',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--llvm-readobj',default='llvm-readobj')
    a=parser.parse_args();pack(a.plugin.resolve(),a.sdk.resolve(),a.base_runtime.resolve(),a.lock.resolve(),a.output.resolve(),a.llvm_readobj)
