"""RAVU ZIP数据取包/安装回归，不运行下载代码、DLL或Actions。"""
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from native.assetmaker_placebo import bundle_archive as tool
from tests.test_native_bundle import make_bundle

ROOT = Path(__file__).resolve().parents[1]


class NativeBundleArchiveTests(unittest.TestCase):
    def fixture(self, directory):
        root = Path(directory)
        source = root/'source-app'
        bundle = source/'tools/vs-ravu'
        make_bundle(bundle)
        app = root/'target-app';app.mkdir()
        lock = app/'resources/packaging/vs-ravu.json';lock.parent.mkdir(parents=True)
        shutil.copy2(source/'resources/packaging/vs-ravu.json', lock)
        archive = root/'approved.zip'
        digest = tool.create_archive(bundle, source, archive)
        return source, bundle, app, archive, digest

    def test_same_payload_zip_installs_with_three_levels_of_hash_validation(self):
        with TemporaryDirectory() as directory:
            source, bundle, app, archive, digest = self.fixture(directory)
            installed = tool.install_archive(archive, app, digest.upper())
            data, files = tool.validate_required_bundle(app)
            for path in (installed/'manifest.json', *files):
                self.assertEqual(path.read_bytes(), (bundle/path.relative_to(installed)).read_bytes())
            self.assertEqual(data['entrypoint'], 'plugins/assetmaker_placebo.dll')
            self.assertFalse(list(app.glob('.ravu-unpack-*')))
            # Source package and the first ZIP are immutable; a second deterministic ZIP matches.
            second = Path(directory)/'second.zip'
            self.assertEqual(tool.create_archive(bundle, source, second), digest)
            with self.assertRaises(FileExistsError):tool.create_archive(bundle, source, archive)
            with self.assertRaises(tool.NativeBundleError):tool.install_archive(archive, app, digest)

    def test_wrong_zip_hash_fails_before_zip_reader_or_extraction(self):
        with TemporaryDirectory() as directory:
            _, _, app, archive, _ = self.fixture(directory)
            with patch.object(tool, 'ZipFile') as reader:
                with self.assertRaisesRegex(tool.NativeBundleError, 'native.archive_hash'):
                    tool.install_archive(archive, app, '0'*64)
                reader.assert_not_called()
            self.assertFalse((app/'tools/vs-ravu').exists())
            self.assertFalse(list(app.glob('.ravu-unpack-*')))

    def test_changed_payload_or_manifest_is_rejected_even_with_matching_zip_hash(self):
        for name in ('deps/libplacebo-387.dll', 'manifest.json'):
            with self.subTest(name=name), TemporaryDirectory() as directory:
                _, _, app, archive, _ = self.fixture(directory)
                changed = Path(directory)/'changed.zip'
                with ZipFile(archive) as source, ZipFile(changed, 'w') as output:
                    for member in source.infolist():
                        raw = source.read(member)
                        if member.filename == name:raw += b'changed'
                        output.writestr(member, raw)
                with self.assertRaises((tool.NativeBundleError, ValueError)):
                    tool.install_archive(changed, app, tool.sha256(changed))
                self.assertFalse((app/'tools/vs-ravu').exists())
                self.assertFalse(list(app.glob('.ravu-unpack-*')))

    def test_archive_path_symlink_and_duplicate_rejected_without_activation(self):
        for name in ('../escaped.txt', 'deps/link.dll', 'MANIFEST.JSON'):
            with self.subTest(name=name), TemporaryDirectory() as directory:
                _, _, app, archive, _ = self.fixture(directory)
                with ZipFile(archive, 'a') as output:
                    member = ZipInfo(name)
                    if name == 'deps/link.dll':member.external_attr = (stat.S_IFLNK | 0o777) << 16
                    output.writestr(member, b'not executable')
                with self.assertRaises(tool.NativeBundleError):
                    tool.install_archive(archive, app, tool.sha256(archive))
                self.assertFalse((app/'tools/vs-ravu').exists())
                self.assertFalse((app/'escaped.txt').exists())

    def test_frozen_and_portable_verification_match_source_lock(self):
        with TemporaryDirectory() as directory:
            source, _, app, archive, digest = self.fixture(directory)
            tool.install_archive(archive, app, digest)
            with patch.object(tool, 'ROOT', source):
                tool.verify_tree(app)
                (app/'tools/vs-ravu/deps/libplacebo-387.dll').unlink()
                with self.assertRaises(tool.NativeBundleError):tool.verify_tree(app)

    def test_shared_actions_path_covers_ci_release_and_ordered_static_checks(self):
        workflow = (ROOT/'.github/workflows/build-app.yml').read_text(encoding='utf-8')
        for token in ('ravu_bundle_url:', 'ravu_bundle_sha256:', 'vars.RAVU_BUNDLE_URL',
                      'vars.RAVU_BUNDLE_SHA256', "$parsedUrl.Scheme -eq 'https'",
                      "hashFiles('resources/packaging/vs-ravu.json')", 'python -I native/assetmaker_placebo/bundle_archive.py install'):
            self.assertIn(token, workflow)
        self.assertLess(workflow.index('- name: Extract media tools'), workflow.index('- name: Verify ZIP and install locked RAVU bundle'))
        self.assertLess(workflow.index('- name: Verify ZIP and install locked RAVU bundle'), workflow.index('- name: Build with cx_Freeze'))
        self.assertEqual(workflow.count('bundle_archive.py verify-tree --app-dir'), 2)
        for caller in ('build.yml', 'release.yml'):
            self.assertIn('uses: ./.github/workflows/build-app.yml', (ROOT/'.github/workflows'/caller).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
