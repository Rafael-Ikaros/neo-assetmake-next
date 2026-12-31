"""内置模板的锁定原生来源；仅数据/替身测试，不导入或运行DLL。"""
import ast
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from config.vs_runtime import VSRuntimeConfig
from resources.vapoursynth.python.assetmaker_vs import native_plugins as policy
from tests.test_native_bundle import make_bundle

ROOT = Path(__file__).resolve().parents[1]
REQUIRES = ('assetmaker_placebo.Capabilities', 'assetmaker_placebo.RavuFloat',
            'assetmaker_placebo.Resample')
TEMPLATES = ('default_pipeline.vpy', 'rife_pipeline.vpy')


def registered(path, directory):
    plugin = SimpleNamespace(namespace='assetmaker_placebo', plugin_path=None if path is None else str(path),
        Capabilities=Mock(), RavuFloat=Mock(), Resample=Mock())
    core = SimpleNamespace(plugins=lambda: (plugin,))
    state = policy.NativePluginState((directory,), (), {'assetmaker_placebo': path})
    return core, state, plugin


class BuiltinNativeSourceTests(unittest.TestCase):
    def test_both_builtins_reject_missing_package_even_with_configured_old_abi(self):
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve()
            lock = app/'resources/packaging/vs-ravu.json'
            lock.parent.mkdir(parents=True)
            shutil.copy2(ROOT/'resources/packaging/vs-ravu.json', lock)
            core, state, plugin = registered(app/'legacy/assetmaker_placebo.dll', app/'legacy')
            for name in TEMPLATES:
                with self.subTest(name=name), self.assertRaisesRegex(
                        policy.NativePluginPolicyError, 'native.bundle_required.*tools'):
                    policy.verify_native_plugin_requirements(core, state, REQUIRES,
                        app_dir=app, script_path=app/'resources/vapoursynth'/name)
            plugin.Capabilities.assert_not_called()

    def test_valid_bundle_does_not_allow_configured_old_dll_or_unknown_source(self):
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve();make_bundle(app/'tools/vs-ravu')
            for name in TEMPLATES:
                for source in (app/'legacy/assetmaker_placebo.dll', None):
                    core, state, plugin = registered(source, app/'legacy')
                    with self.subTest(name=name, source=source), self.assertRaisesRegex(
                            policy.NativePluginPolicyError, 'native_plugin.source_mismatch'):
                        policy.verify_native_plugin_requirements(core, state, REQUIRES,
                            app_dir=app, script_path=app/'resources/vapoursynth'/name)
                    plugin.Capabilities.assert_not_called()

    def test_both_builtins_accept_exact_entrypoint_from_validated_package(self):
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve();make_bundle(app/'tools/vs-ravu')
            path = app/'tools/vs-ravu/plugins/assetmaker_placebo.dll'
            core, state, _ = registered(path, path.parent)
            for name in TEMPLATES:
                with self.subTest(name=name):
                    policy.verify_native_plugin_requirements(core, state, REQUIRES,
                        app_dir=app, script_path=app/'resources/vapoursynth'/name)

    def test_builtin_rejects_changed_payload_even_when_source_matches(self):
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve();make_bundle(app/'tools/vs-ravu')
            path = app/'tools/vs-ravu/plugins/assetmaker_placebo.dll'
            path.write_bytes(b'tampered data, never loaded')
            core, state, _ = registered(path, path.parent)
            with self.assertRaisesRegex(policy.NativePluginPolicyError, 'native.bundle_hash'):
                policy.verify_native_plugin_requirements(core, state, REQUIRES,
                    app_dir=app, script_path=app/'resources/vapoursynth/default_pipeline.vpy')

    def test_custom_scripts_including_same_basename_keep_configured_directory_rules(self):
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve()
            core, state, _ = registered(app/'legacy/assetmaker_placebo.dll', app/'legacy')
            for name in ('custom.vpy', *TEMPLATES):
                with self.subTest(name=name):
                    policy.verify_native_plugin_requirements(core, state, REQUIRES,
                        app_dir=app, script_path=app/'project'/name)
            # Existing standalone policy callers without built-in invocation context.
            policy.verify_native_plugin_requirements(core, state, REQUIRES)

    def test_worker_loader_forwards_application_root_and_selected_script(self):
        from core.vs_runtime import vs_loader
        with TemporaryDirectory() as directory:
            app = Path(directory).resolve()
            script = app/'resources/vapoursynth/default_pipeline.vpy'
            core, state, _ = registered(app/'legacy/plugin.dll', app/'legacy')
            state = policy.NativePluginState((), (), state.plugin_sources)
            with patch.object(vs_loader, '_native_plugin_state', state), \
                    patch.object(vs_loader, '_loaded_layout', SimpleNamespace(app_dir=app, bundled_native_plugin_dirs=())), \
                    patch.object(policy, 'activate_rife_plugin', return_value=(state, None)), \
                    patch.object(policy, 'verify_native_plugin_requirements') as verify:
                vs_loader.verify_vapoursynth_native_plugins(SimpleNamespace(core=core),
                    VSRuntimeConfig(), list(REQUIRES), script_path=script)
            verify.assert_called_once_with(core, state, list(REQUIRES), app_dir=app, script_path=script)

    def test_worker_and_runner_supply_canonical_script_context_to_common_check(self):
        for filename, function in (
                ('core/vs_runtime/worker_main.py', 'verify_vapoursynth_native_plugins'),
                ('resources/vapoursynth/assetmaker_runner.vpy', 'verify_native_plugin_requirements')):
            with self.subTest(filename=filename):
                tree = ast.parse((ROOT/filename).read_text(encoding='utf-8'))
                calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                         and isinstance(node.func, ast.Name) and node.func.id == function]
                self.assertEqual(len(calls), 1)
                keywords = {entry.arg: ast.unparse(entry.value) for entry in calls[0].keywords}
                self.assertEqual(keywords['script_path'], 'script_path' if function.startswith('verify_vapoursynth') else 'assetmaker_script')
                if function == 'verify_native_plugin_requirements':
                    self.assertEqual(keywords['app_dir'], 'verified_runtime.layout.app_dir')


if __name__ == '__main__':
    unittest.main()
