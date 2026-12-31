"""Small offscreen checks for settings loading and preview zoom display."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from tests.qt_harness import ensure_app


class SettingsAndZoomUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_app()

    def test_settings_page_syncs_cleanly_with_empty_and_populated_settings(self):
        import tempfile
        from core.dlc_manager import DlcManager
        from core.sidecar_client import SidecarClient
        from gui.pages.settings_page import SettingsPage

        with tempfile.TemporaryDirectory() as tmp:
            page = SettingsPage(SidecarClient(tmp), DlcManager(tmp))
            page.sync_from_settings({})
            self.assertTrue(page.chk_status_bar.isChecked())
            self.assertTrue(page.chk_auto_save.isChecked())

            page.sync_from_settings({"show_status_bar": False, "auto_save_enabled": False})
            self.assertFalse(page.chk_status_bar.isChecked())
            self.assertFalse(page.chk_auto_save.isChecked())

    def test_vs_zoomed_out_frame_keeps_worker_size(self):
        from gui.widgets.video_preview import VideoPreviewWidget

        preview = VideoPreviewWidget()
        preview.video_label.resize(400, 300)
        preview._vs_active = True
        preview._zoom_factor = 0.5
        preview._display_frame(np.zeros((100, 200, 3), dtype=np.uint8))

        pixmap = preview.video_label.pixmap()
        self.assertIsNotNone(pixmap)
        self.assertEqual(pixmap.width(), 200)
        self.assertEqual(pixmap.height(), 100)
        self.assertFalse(preview._crop_interaction_enabled())


if __name__ == "__main__":
    unittest.main()
