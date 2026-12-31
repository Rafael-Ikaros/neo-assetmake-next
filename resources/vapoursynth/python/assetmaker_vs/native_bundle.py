"""严格原生运行包的无执行校验；布局/worker/VSPipe共同使用。

只读取JSON、文件hash及PE机器类型，不import/LoadLibrary任何包内二进制。
"""
import hashlib
import json
from pathlib import Path,PurePosixPath
import struct


class NativeBundleError(RuntimeError):pass


def sha256(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def _inside(root,name):
    if type(name) is not str or not name or '\\' in name or ':' in name:
        raise NativeBundleError('native.bundle_path: invalid relative path')
    path=PurePosixPath(name)
    if path.is_absolute() or path.as_posix()!=name or any(part in ('..','.','') for part in name.split('/')):
        raise NativeBundleError('native.bundle_path: unsafe relative path')
    target=root.joinpath(*path.parts)
    current=target
    while current!=root:
        if current.is_symlink() or (hasattr(current,'is_junction') and current.is_junction()):
            raise NativeBundleError('native.bundle_path: reparse point is not allowed')
        current=current.parent
    if not target.resolve().is_relative_to(root.resolve()):raise NativeBundleError('native.bundle_path: escaped root')
    return target


def pe_x64_dll(path):
    with path.open('rb') as stream:
        dos=stream.read(64)
        if len(dos)<64 or dos[:2]!=b'MZ':return False
        offset=struct.unpack_from('<I',dos,60)[0]
        stream.seek(offset)
        header=stream.read(26)
    return (len(header)==26 and header[:4]==b'PE\0\0' and
        struct.unpack_from('<H',header,4)[0]==0x8664 and
        struct.unpack_from('<H',header,22)[0]&0x2000 and
        struct.unpack_from('<H',header,24)[0]==0x20b)


def validate_bundle(root,*,base_runtime=None):
    root=Path(root).absolute()
    if root.is_symlink() or (hasattr(root,'is_junction') and root.is_junction()):
        raise NativeBundleError('native.bundle_path: bundle root is a reparse point')
    manifest=_inside(root,'manifest.json')
    try:data=json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError,ValueError) as exc:raise NativeBundleError('native.bundle_manifest: missing or invalid manifest') from exc
    if type(data) is not dict:
        raise NativeBundleError('native.bundle_manifest: expected object')
    if (type(data.get('schema_version')) is not int or type(data.get('abi')) is not int or
        data.get('schema_version')!=1 or data.get('abi')!=1 or data.get('target')!='windows-x86_64' or
        data.get('entrypoint')!='plugins/assetmaker_placebo.dll'):
        raise NativeBundleError('native.bundle_manifest: unrecognized ABI/target/entrypoint')
    records=data.get('files')
    if type(records) is not list or not records:raise NativeBundleError('native.bundle_manifest: no payload')
    seen=set();paths=[]
    for record in records:
        if type(record) is not dict:raise NativeBundleError('native.bundle_manifest: invalid record')
        name=record.get('path');path=_inside(root,name)
        key=name.casefold()
        if key in seen or key=='manifest.json':raise NativeBundleError('native.bundle_manifest: duplicate/self payload')
        seen.add(key)
        digest=record.get('sha256');size=record.get('size')
        if (type(digest) is not str or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest)
            or type(size) is not int or size<0):raise NativeBundleError('native.bundle_manifest: invalid size/hash')
        if not path.is_file() or path.stat().st_size!=size or sha256(path)!=digest:
            raise NativeBundleError('native.bundle_hash: missing or changed '+name)
        if path.suffix.lower()=='.dll':
            if not (name=='plugins/assetmaker_placebo.dll' or name.startswith('deps/')):
                raise NativeBundleError('native.bundle_manifest: DLL outside plugin/dependency directories')
            if not pe_x64_dll(path):raise NativeBundleError('native.bundle_arch: not an AMD64 PE32+ DLL: '+name)
        paths.append(path)
    if 'plugins/assetmaker_placebo.dll' not in seen:raise NativeBundleError('native.bundle_manifest: entrypoint missing')
    # Entire installed payload is immutable, not just DLLs; do not distribute
    # unlisted source/license files or follow a link outside the package.
    for folder in ('plugins','deps'):
        if not _inside(root,folder).is_dir():
            raise NativeBundleError('native.bundle_manifest: missing directory '+folder)
    for path in root.rglob('*'):
        if path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction()):
            raise NativeBundleError('native.bundle_path: unexpected reparse point')
        name=path.relative_to(root).as_posix().casefold()
        if path.is_file() and name!='manifest.json' and name not in seen:
            raise NativeBundleError('native.bundle_manifest: unlisted payload')
    requirements=data.get('base_runtime_requirements',[])
    if type(requirements) is not list:raise NativeBundleError('native.bundle_base: invalid requirements')
    for record in requirements:
        if type(record) is not dict or type(record.get('sha256')) is not str or len(record['sha256'])!=64:
            raise NativeBundleError('native.bundle_base: invalid requirement record')
        name=record.get('path')
        path=_inside(Path(base_runtime).absolute() if base_runtime is not None else root,name)
        if base_runtime is not None and (not path.is_file() or sha256(path)!=record['sha256']):
            raise NativeBundleError('native.bundle_base: incompatible/missing base runtime '+name)
    return data,tuple(paths)


def read_required_bundle_lock(app_root):
    """读取既有必需包锁，供取包与源码/冻结校验共同使用。"""
    app_root = Path(app_root).resolve()
    lock = app_root / 'resources/packaging/vs-ravu.json'
    try:
        expected = json.loads(lock.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise NativeBundleError('native.bundle_lock: 缺少或损坏必需包清单 ' + str(lock)) from exc
    if (type(expected) is not dict or type(expected.get('schema_version')) is not int
            or expected.get('schema_version') != 1 or expected.get('bundle_path') != 'tools/vs-ravu'):
        raise NativeBundleError('native.bundle_lock: 不支持的 RAVU/Hermite 包清单')
    for key in ('manifest_sha256', 'plugin_sha256'):
        value = expected.get(key)
        if type(value) is not str or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise NativeBundleError('native.bundle_lock: 无效的 ' + key)
    return expected


def validate_required_bundle(app_root):
    """源码/冻结构建共用的必需包校验；只读数据，不安装或加载DLL。"""
    app_root = Path(app_root).resolve()
    expected = read_required_bundle_lock(app_root)
    root = app_root / 'tools/vs-ravu'
    if not root.exists():
        raise NativeBundleError('native.bundle_required: 缺少默认 RAVU/Hermite 必需包 ' + str(root)
            + '；请用 native/assetmaker_placebo/install_bundle.py 将经验证的完整包安装到应用/源码根目录，'
            '并指定清单中的 manifest SHA256。不会下载或回退 Lanczos。')
    # Validate reparse/path constraints before trusting the manifest or payload.
    data, files = validate_bundle(root, base_runtime=app_root / 'tools/media/runtime')
    if sha256(root / 'manifest.json') != expected['manifest_sha256']:
        raise NativeBundleError('native.bundle_pin: 已安装 manifest 与 RAVU/Hermite 必需包清单不符')
    if sha256(root / data['entrypoint']) != expected['plugin_sha256']:
        raise NativeBundleError('native.bundle_pin: 已安装 DLL 与 RAVU/Hermite 必需包清单不符')
    return data, files
