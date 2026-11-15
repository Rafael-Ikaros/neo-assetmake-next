"""已验收RAVU包的ZIP创建/静态安装；从不加载DLL或执行归档内代码。

下载由Actions处理。本工具以-I从源码根运行，归档只作数据；每次解包使用新的
临时目录，安装复用install_bundle，固定manifest/DLL及全payload仍由既有helper校验。
"""
import argparse
import hashlib
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # 仅本项目脚本目录，不是下载/解包目录。
from install_bundle import ROOT, install
from assetmaker_vs.native_bundle import (
    NativeBundleError, _inside, read_required_bundle_lock, sha256,
    validate_bundle, validate_required_bundle,
)


def _locked_source(bundle, app, lock):
    data, files = validate_bundle(bundle, base_runtime=app/'tools/media/runtime')
    if sha256(bundle/'manifest.json') != lock['manifest_sha256']:
        raise NativeBundleError('native.bundle_pin: archive manifest is not the approved bundle')
    if sha256(bundle/data['entrypoint']) != lock['plugin_sha256']:
        raise NativeBundleError('native.bundle_pin: archive DLL is not the approved plugin')
    return files


def create_archive(bundle, app, output):
    """原样打包完整已验证包，独占新输出；不修改包内manifest或任何文件。"""
    bundle, app, output = Path(bundle).resolve(), Path(app).resolve(), Path(output).absolute()
    if output.is_relative_to(bundle):
        raise NativeBundleError('archive output must be outside the immutable bundle')
    files = _locked_source(bundle, app, read_required_bundle_lock(app))
    with output.open('xb') as stream, ZipFile(stream, 'w', compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for source in sorted((bundle/'manifest.json', *files)):
            member = ZipInfo(source.relative_to(bundle).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            member.external_attr = (stat.S_IFREG | 0o644) << 16
            with source.open('rb') as reader, archive.open(member, 'w') as writer:
                shutil.copyfileobj(reader, writer)
    return sha256(output)


def install_archive(archive_path, app, expected_sha256):
    """先核ZIP SHA，再临时解包、核固定包、调用已有安装器；无网络或DLL执行。"""
    archive_path, app = Path(archive_path).resolve(), Path(app).resolve()
    if (type(expected_sha256) is not str or len(expected_sha256) != 64
            or any(c not in '0123456789abcdef' for c in expected_sha256.lower())):
        raise NativeBundleError('native.archive_hash: expected ZIP SHA256 must have 64 hex digits')
    lock = read_required_bundle_lock(app)
    with archive_path.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != expected_sha256.lower():
            raise NativeBundleError('native.archive_hash: ZIP SHA256 mismatch')
        stream.seek(0)
        # Use the same verified stream, not a second open of the downloaded path.
        with tempfile.TemporaryDirectory(prefix='.ravu-unpack-', dir=app) as directory, ZipFile(stream) as archive:
            staging = Path(directory)
            names = set()
            for member in archive.infolist():
                if member.is_dir() or stat.S_IFMT(member.external_attr >> 16) == stat.S_IFLNK:
                    raise NativeBundleError('native.archive_path: directories/symlinks are not bundle members')
                target = _inside(staging, member.filename)  # reuse existing bundle path rules
                key = member.filename.casefold()
                if key in names:
                    raise NativeBundleError('native.archive_path: duplicate bundle member')
                names.add(key)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as reader, target.open('xb') as writer:
                    shutil.copyfileobj(reader, writer)
            _locked_source(staging, app, lock)
            target = install(staging, app, lock['manifest_sha256'])
    validate_required_bundle(app)
    return target


def verify_tree(app):
    """冻结/解压便携包须携带同一份仓库锁，随后核全部payload和基线CRT。"""
    app = Path(app).resolve()
    relative = 'resources/packaging/vs-ravu.json'
    if sha256(app/relative) != sha256(ROOT/relative):
        raise NativeBundleError('native.bundle_pin: application lock differs from source lock')
    return validate_required_bundle(app)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create')
    create.add_argument('--bundle', type=Path, required=True)
    create.add_argument('--app-dir', type=Path, required=True)
    create.add_argument('--output', type=Path, required=True)
    installer = commands.add_parser('install')
    installer.add_argument('--archive', type=Path, required=True)
    installer.add_argument('--app-dir', type=Path, required=True)
    installer.add_argument('--sha256', required=True)
    verify = commands.add_parser('verify-tree')
    verify.add_argument('--app-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'create':
        digest = create_archive(args.bundle, args.app_dir, args.output)
        print('ZIP SHA256: ' + digest)
    elif args.command == 'install':
        install_archive(args.archive, args.app_dir, args.sha256)
    else:
        _, files = verify_tree(args.app_dir)
        print(f'RAVU/Hermite static bundle verified: {len(files) + 1} files; no DLL loaded')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
