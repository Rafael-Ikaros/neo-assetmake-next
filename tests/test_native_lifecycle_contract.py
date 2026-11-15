"""共享owner源码契约检查；不是DLL/GPU或真实并发执行证明。"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native/assetmaker_placebo'


class NativeLifecycleSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.owner = (NATIVE / 'shared_gpu.c').read_text(encoding='utf-8')
        cls.adapter = (NATIVE / 'assetmaker_placebo.c').read_text(encoding='utf-8')

    def test_only_shared_owner_creates_vulkan(self):
        self.assertNotIn('pl_vulkan_create(', self.adapter)
        self.assertEqual(self.owner.count('pl_vulkan_create('), 1)
        self.assertIn('static SRWLOCK gate = SRWLOCK_INIT;', self.owner)
        self.assertIn('++shared.references', self.owner)
        self.assertIn('if (--shared.references) return 1;', self.owner)

    def test_log_does_not_capture_filter_or_core(self):
        callback = self.owner.split('static void owner_log', 1)[1].split('AssetmakerSharedGPU *assetmaker', 1)[0]
        self.assertNotRegex(callback, r'\b(?:VSCore|Filter)\s*\*')
        self.assertNotIn('logMessage(', callback)
        self.assertNotIn('assetmaker_gpu_lock(', callback)
        self.assertNotIn('.log_priv = d', self.owner + self.adapter)

    def test_gpu_resources_are_released_before_owner_and_node_outside_lock(self):
        destroy = self.adapter.split('static void destroy(', 1)[1].split('static bool allocate_texture', 1)[0]
        self.assertLess(destroy.index('assetmaker_gpu_lock()'), destroy.index('pl_mpv_user_shader_destroy'))
        self.assertLess(destroy.index('pl_dispatch_destroy'), destroy.index('assetmaker_gpu_release_locked'))
        self.assertLess(destroy.index('assetmaker_gpu_unlock()'), destroy.index('d->api->freeNode'))
        release = self.owner.split('int assetmaker_gpu_release_locked', 1)[1]
        self.assertLess(release.index('pl_gpu_finish'), release.index('pl_vulkan_destroy'))
        self.assertLess(release.index('pl_vulkan_destroy'), release.index('pl_log_destroy'))

    def test_frames_lock_after_request_and_unlock_before_source_release(self):
        frame = self.adapter.split('static const VSFrame *VS_CC get_frame', 1)[1].split('static void VS_CC free_filter', 1)[0]
        self.assertLess(frame.index('api->getFrameFilter'), frame.index('assetmaker_gpu_lock()'))
        self.assertLess(frame.index('assetmaker_gpu_lock()'), frame.index('pl_dispatch_reset_frame'))
        self.assertLess(frame.index('download_frame'), frame.index('assetmaker_gpu_unlock()'))
        self.assertIn('assetmaker_gpu_unlock();\n    api->freeFrame(source);', frame)

    def test_failed_creation_unlocks_before_unified_destroy(self):
        self.assertIn('fail:\n    if (gpu_locked) assetmaker_gpu_unlock();', self.adapter)
        self.assertIn('d->owner = assetmaker_gpu_acquire_locked(&d->error);', self.adapter)
        self.assertIn('d->dispatch = pl_dispatch_create(d->owner->log, d->gpu);', self.adapter)

    def test_build_install_and_syntax_include_owner_sources(self):
        cmake = (NATIVE / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertIn('SHARED assetmaker_placebo.c shared_gpu.c)', cmake)
        self.assertIn('install(FILES assetmaker_placebo.c shared_gpu.c shared_gpu.h', cmake)
        self.assertIn('source.with_name("shared_gpu.c")', (NATIVE / 'check_native.py').read_text(encoding='utf-8'))

    def test_both_templates_use_strict_default_without_legacy_toggle(self):
        for name in ('default_pipeline.vpy', 'rife_pipeline.vpy'):
            text = (ROOT / 'resources/vapoursynth' / name).read_text(encoding='utf-8')
            self.assertIn('FINAL_RESIZER = resize_final', text)
            self.assertNotIn('CANDIDATE_FINAL_GEOMETRY', text)
            self.assertNotIn('FINAL_RESIZER = core.resize.Lanczos', text)


if __name__ == '__main__':
    unittest.main()
