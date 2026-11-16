"""原生安装包的纯数据/路径/指纹回归；PE为结构替身，绝不LoadPlugin。"""
import json
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from resources.vapoursynth.python.assetmaker_vs import native_bundle as bundle
from resources.vapoursynth.python.assetmaker_vs.runtime_layout import resolve_runtime_layout,sanitize_runtime_process_environment
from resources.vapoursynth.python.assetmaker_vs.runtime_fingerprint import compute_runtime_fingerprint
from config.vs_runtime import VSRuntimeConfig
from tests.test_vs_runtime_layout import _build_r79_fixture
from native.assetmaker_placebo.install_bundle import install


def pe(machine=0x8664):
    raw=bytearray(256);raw[:2]=b'MZ';struct.pack_into('<I',raw,60,128)
    raw[128:132]=b'PE\0\0';struct.pack_into('<H',raw,132,machine)
    struct.pack_into('<H',raw,150,0x2000);struct.pack_into('<H',raw,152,0x20b)
    return bytes(raw)


def make_bundle(root):
    (root/'plugins').mkdir(parents=True);(root/'deps').mkdir();(root/'licenses').mkdir()
    (root/'plugins/assetmaker_placebo.dll').write_bytes(pe())
    (root/'deps/libplacebo-387.dll').write_bytes(pe()+b'library')
    (root/'licenses/LICENSE').write_text('test license fixture',encoding='utf-8')
    files=[dict(path=p.relative_to(root).as_posix(),size=p.stat().st_size,sha256=bundle.sha256(p))
           for p in sorted(root.rglob('*')) if p.is_file()]
    data=dict(schema_version=1,abi=1,target='windows-x86_64',entrypoint='plugins/assetmaker_placebo.dll',
              files=files,base_runtime_requirements=[])
    (root/'manifest.json').write_text(json.dumps(data),encoding='utf-8')
    if root.name == 'vs-ravu' and root.parent.name == 'tools':
        write_required_lock(root.parent.parent)
    return data


def write_required_lock(app):
    native = app/'tools/vs-ravu'
    lock = app/'resources/packaging/vs-ravu.json'
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps(dict(schema_version=1, bundle_path='tools/vs-ravu',
        manifest_sha256=bundle.sha256(native/'manifest.json'),
        plugin_sha256=bundle.sha256(native/'plugins/assetmaker_placebo.dll'))), encoding='utf-8')


def rewrite(root,data):
    (root/'manifest.json').write_text(json.dumps(data),encoding='utf-8')


class NativeBundleTests(unittest.TestCase):
    def test_valid_bundle_is_checked_as_data_without_importing_dll(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)/'bundle';make_bundle(root)
            data,files=bundle.validate_bundle(root)
            self.assertEqual(data['abi'],1)
            self.assertEqual(len(files),3)
            self.assertTrue(bundle.pe_x64_dll(root/'plugins/assetmaker_placebo.dll'))

    def test_tamper_missing_unlisted_and_wrong_machine_are_rejected(self):
        for failure in ('tamper','missing','stray','x86'):
            with self.subTest(failure=failure),TemporaryDirectory() as directory:
                root=Path(directory)/'bundle';data=make_bundle(root)
                dep=root/'deps/libplacebo-387.dll'
                if failure=='tamper':dep.write_bytes(b'changed')
                if failure=='missing':dep.unlink()
                if failure=='stray':(root/'source.txt').write_text('not in manifest',encoding='utf-8')
                if failure=='x86':
                    dep.write_bytes(pe(0x14c))
                    record=next(r for r in data['files'] if r['path'].startswith('deps/'))
                    record.update(size=dep.stat().st_size,sha256=bundle.sha256(dep));rewrite(root,data)
                with self.assertRaises(bundle.NativeBundleError):bundle.validate_bundle(root)

    def test_unsafe_paths_aliases_and_boolean_schema_are_rejected(self):
        for name in ('../outside','C:/outside','deps//alias.dll','deps/./alias.dll','deps\\alias.dll'):
            with self.subTest(name=name),TemporaryDirectory() as directory:
                root=Path(directory)/'bundle';data=make_bundle(root)
                data['files'][0]['path']=name;rewrite(root,data)
                with self.assertRaises(bundle.NativeBundleError):bundle.validate_bundle(root)
        with TemporaryDirectory() as directory:
            root=Path(directory)/'bundle';data=make_bundle(root);data['abi']=True;rewrite(root,data)
            with self.assertRaises(bundle.NativeBundleError):bundle.validate_bundle(root)

    def test_layout_separates_autoload_entry_from_dependency_search_path(self):
        with TemporaryDirectory() as directory:
            app=Path(directory).resolve()/'app';_build_r79_fixture(app)
            native=app/'tools/vs-ravu';make_bundle(native)
            layout=resolve_runtime_layout(app)
            self.assertIn(native/'plugins',layout.bundled_native_plugin_dirs)
            self.assertNotIn(native/'deps',layout.bundled_native_plugin_dirs)
            self.assertEqual(layout.native_dependency_dirs,(native/'deps',))
            self.assertEqual(layout.strict_native_bundle,native)
            env=sanitize_runtime_process_environment({},layout)
            self.assertIn(str(native/'deps'),env['PATH'])
            # No load_vapoursynth, DLL directory handle or child app is started.

    def test_fingerprint_binds_manifest_and_dependency_and_matches_frozen_copy(self):
        with TemporaryDirectory() as directory:
            app=Path(directory)/'app';_build_r79_fixture(app)
            helper=app/'resources/vapoursynth/python/assetmaker_vs';helper.mkdir(parents=True,exist_ok=True)
            (helper/'__init__.py').write_text('',encoding='utf-8')
            native=app/'tools/vs-ravu';data=make_bundle(native)
            runtime=VSRuntimeConfig().to_dict();before=compute_runtime_fingerprint(app,runtime)
            frozen=Path(directory)/'frozen';shutil.copytree(app,frozen)
            self.assertEqual(compute_runtime_fingerprint(frozen,runtime),before)
            dep=native/'deps/libplacebo-387.dll';dep.write_bytes(pe()+b'updated-library')
            record=next(r for r in data['files'] if r['path'].startswith('deps/'))
            record.update(size=dep.stat().st_size,sha256=bundle.sha256(dep));rewrite(native,data)
            with self.assertRaisesRegex(RuntimeError, 'native.bundle_pin'):
                compute_runtime_fingerprint(app,runtime)
            write_required_lock(app)  # explicitly approve a replacement in this data-only fixture
            self.assertNotEqual(compute_runtime_fingerprint(app,runtime),before)

    def test_install_checks_explicit_manifest_hash_and_never_overwrites(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';make_bundle(source)
            app=root/'app';app.mkdir()
            with self.assertRaises(RuntimeError):install(source,app,'0'*64)
            digest=bundle.sha256(source/'manifest.json')
            with patch('builtins.print'):
                installed=install(source,app,digest)
            self.assertEqual(installed,app/'tools/vs-ravu')
            self.assertEqual(bundle.sha256(installed/'manifest.json'),digest)
            bundle.validate_bundle(installed)
            with self.assertRaises(RuntimeError):install(source,app,digest)

    def test_frozen_collection_contains_full_valid_bundle_but_not_arbitrary_addons(self):
        from build import _collect_vs_plugin_include_files
        with TemporaryDirectory() as directory:
            app=Path(directory)/'app';app.mkdir()
            with self.assertRaisesRegex(bundle.NativeBundleError, 'native.bundle_lock'):
                _collect_vs_plugin_include_files(app)
            lock=app/'resources/packaging/vs-ravu.json';lock.parent.mkdir(parents=True)
            lock.write_text(json.dumps(dict(schema_version=1,bundle_path='tools/vs-ravu',
                manifest_sha256='0'*64,plugin_sha256='0'*64)),encoding='utf-8')
            with self.assertRaisesRegex(bundle.NativeBundleError, 'native.bundle_required.*tools'):
                _collect_vs_plugin_include_files(app)
            native=app/'tools/vs-ravu';make_bundle(native)
            entries=_collect_vs_plugin_include_files(app)
            targets={target for _,target in entries}
            self.assertIn('tools/vs-ravu/manifest.json',targets)
            self.assertIn('tools/vs-ravu/plugins/assetmaker_placebo.dll',targets)
            self.assertIn('tools/vs-ravu/deps/libplacebo-387.dll',targets)
            self.assertIn('tools/vs-ravu/licenses/LICENSE',targets)

    def test_frozen_postcheck_requires_same_approved_payload_and_lock(self):
        from build import _verify_frozen_native_bundle
        with TemporaryDirectory() as directory:
            app=Path(directory)/'app';make_bundle(app/'tools/vs-ravu')
            frozen=Path(directory)/'frozen';shutil.copytree(app,frozen)
            _verify_frozen_native_bundle(frozen,app)
            (frozen/'tools/vs-ravu/deps/libplacebo-387.dll').unlink()
            with self.assertRaises(bundle.NativeBundleError):_verify_frozen_native_bundle(frozen,app)

    def test_required_bundle_rejects_unapproved_manifest_or_plugin_and_invalid_lock(self):
        for failure in ('manifest', 'plugin', 'schema', 'missing_file'):
            with self.subTest(failure=failure), TemporaryDirectory() as directory:
                app=Path(directory)/'app';native=app/'tools/vs-ravu';make_bundle(native)
                lock=app/'resources/packaging/vs-ravu.json'
                data=json.loads(lock.read_text(encoding='utf-8'))
                if failure=='manifest':data['manifest_sha256']='0'*64
                if failure=='plugin':data['plugin_sha256']='0'*64
                if failure=='schema':data['schema_version']=True
                lock.write_text(json.dumps(data),encoding='utf-8')
                if failure=='missing_file':(native/'deps/libplacebo-387.dll').unlink()
                with self.assertRaises(bundle.NativeBundleError):bundle.validate_required_bundle(app)

    def test_build_collects_required_lock_and_aborts_before_cxfreeze_when_bundle_missing(self):
        import build
        self.assertIn('resources/packaging/vs-ravu.json', build.VS_WORKER_SUPPORT_FILES)
        with patch.object(build, 'BUILD_DIR', 'unused-test-output'), \
                patch.object(build.os.path, 'lexists', return_value=False), \
                patch.object(build, '_collect_vs_contract_include_files', return_value=[]), \
                patch.object(build, '_collect_vs_worker_support_files', return_value=[]), \
                patch.object(build, '_collect_media_tool_include_files', return_value=[]), \
                patch.object(build, '_collect_vs_plugin_include_files', side_effect=bundle.NativeBundleError('native.bundle_required')), \
                patch('builtins.print') as output:
            self.assertFalse(build.run_cxfreeze(skip_flasher=True))
        self.assertTrue(any('native.bundle_required' in str(call) for call in output.call_args_list))


if __name__=='__main__':unittest.main()
