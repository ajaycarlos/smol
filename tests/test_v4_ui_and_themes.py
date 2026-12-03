"""Tests for SMOL v4.0.0 desktop UI redesign, Light/Dark theme consistency, and polish."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, Qt, QUrl
from PyQt5.QtGui import QColor, QDragEnterEvent, QDropEvent, QMouseEvent, QPalette
from PyQt5.QtWidgets import QApplication

from smol import __version__
from smol.app_controller import AppController
from smol.config.store import ConfigStore
from smol.core.models import CompressionJob, FileType, JobStatus
from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.ui.onboarding_view import OnboardingView
from smol.ui.theme import (
    ACCENT_PRESETS,
    DARK_PALETTE,
    LIGHT_PALETTE,
    apply_app_theme,
    build_qpalette,
    build_stylesheet,
    get_theme_palette,
)
from smol.utils.autostart import get_linux_autostart_path, is_autostart_enabled, set_autostart_enabled


class _NoHookPlatformHooks(PlatformHooksBase):
    """Avoid spawning real OS pynput X11/Win32 hook threads during UI/theme unit tests."""

    def get_cursor_position(self):
        return (120, 100)

    def is_wayland(self) -> bool:
        return False

    def is_left_mouse_pressed(self) -> bool:
        return False

    def get_capabilities(self) -> PlatformCapabilities:
        return PlatformCapabilities(
            platform_name="Headless UI Test",
            is_wayland=False,
            global_hooks_supported=False,
            transparency_supported=False,
            status_summary="Headless UI test hooks",
            detail_note="Global OS hooks disabled during UI tests.",
        )


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    return app  # type: ignore[return-value]


def _relative_luminance(hex_color: str) -> float:
    c = QColor(hex_color)
    channels = []
    for raw in (c.redF(), c.greenF(), c.blueF()):
        if raw <= 0.03928:
            channels.append(raw / 12.92)
        else:
            channels.append(((raw + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


class TestV4UIAndThemes(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _get_qapp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self._tmp.cleanup()

    def _register_controller_cleanup(self, controller: AppController) -> None:
        controller.donut.set_enable_sounds(False)

        def _cleanup() -> None:
            controller.stop()
            self.app.processEvents()
            controller.main_window.close()
            controller.main_window.deleteLater()
            controller.donut.close()
            controller.donut.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()

        self.addCleanup(_cleanup)

    def test_dark_and_light_palettes_meet_contrast_requirements(self) -> None:
        for base_mode in ("dark", "light"):
            for preset_id, _label, dark_hex, _light_hex in ACCENT_PRESETS:
                p = get_theme_palette(base_mode, accent_color=dark_hex)
                self.assertEqual(p.mode, base_mode)

                # Primary and secondary text must be crisp (>= 7.0:1) across all surfaces
                for bg in (p.window_bg, p.sidebar_bg, p.card_bg, p.card_alt_bg, p.input_bg):
                    self.assertGreaterEqual(
                        _contrast_ratio(p.text_primary, bg),
                        7.0,
                        f"Low primary contrast in {base_mode}/{preset_id} on {bg}",
                    )
                    self.assertGreaterEqual(
                        _contrast_ratio(p.text_secondary, bg),
                        5.0,
                        f"Low secondary contrast in {base_mode}/{preset_id} on {bg}",
                    )
                    self.assertGreaterEqual(
                        _contrast_ratio(p.text_muted, bg),
                        4.2,
                        f"Low muted contrast in {base_mode}/{preset_id} on {bg}",
                    )

                # Semantic pills & badges must remain legible in both Dark and Light modes
                for fg, bg in (
                    (p.success, p.success_bg),
                    (p.info, p.info_bg),
                    (p.warning, p.warning_bg),
                    (p.error, p.error_bg),
                    (p.text_on_accent, p.accent),
                    (p.text_primary, p.accent_soft),
                ):
                    self.assertGreaterEqual(
                        _contrast_ratio(fg, bg),
                        4.5,
                        f"Low semantic contrast in {base_mode}/{preset_id}: {fg} on {bg}",
                    )

    def test_qpalette_and_stylesheet_cover_popups_menus_and_controls(self) -> None:
        for mode, expected_pal in (("dark", DARK_PALETTE), ("light", LIGHT_PALETTE)):
            qpal = build_qpalette(mode)
            self.assertEqual(qpal.color(QPalette.Window).name(), QColor(expected_pal.window_bg).name())
            self.assertEqual(qpal.color(QPalette.WindowText).name(), QColor(expected_pal.text_primary).name())
            self.assertEqual(qpal.color(QPalette.Base).name(), QColor(expected_pal.card_bg).name())
            self.assertEqual(qpal.color(QPalette.Text).name(), QColor(expected_pal.text_primary).name())
            self.assertEqual(qpal.color(QPalette.ToolTipText).name(), QColor(expected_pal.text_primary).name())

            qss = build_stylesheet(mode)
            for selector in (
                "QComboBox QAbstractItemView",
                "QMenu::item",
                "QToolTip",
                "QCheckBox::indicator",
                "QRadioButton::indicator",
                "QPushButton#NavButton",
                "QFrame#HomeDropCard",
                "QScrollBar:vertical",
            ):
                self.assertIn(selector, qss)

    def test_live_theme_and_accent_switching_updates_all_widgets(self) -> None:
        self.addCleanup(lambda: apply_app_theme(self.app, "dark"))
        store = ConfigStore(self.root / "theme_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        mw = controller.main_window
        sample_img = self.root / "pic.png"
        from PIL import Image
        Image.new("RGB", (32, 32), (80, 120, 220)).save(str(sample_img), "PNG")
        sample_job = CompressionJob(
            source_path=sample_img,
            output_path=sample_img,
            file_type=FileType.IMAGE,
            original_size=40000,
            compressed_size=12000,
            status=JobStatus.SUCCESS,
            metadata={"replaced_original": True},
        )
        mw.results_view.add_results([sample_job])
        mw.queue_view.set_jobs([sample_job])

        # Switch Dark -> Light with Emerald accent, then back to Dark
        mw._select_theme_mode("light")
        mw._select_accent("#10b981")
        self.app.processEvents()
        self.assertEqual(controller.config["theme"], "light")
        self.assertEqual(controller.config["accent_color"], "#10b981")
        self.assertEqual(mw._palette.mode, "light")
        self.assertEqual(mw.results_view._palette.mode, "light")
        self.assertEqual(mw.queue_view._palette.mode, "light")
        self.assertEqual(mw.about_engine_health._palette.mode, "light")
        self.assertEqual(mw.theme_preview_donut._palette.mode, "light")

        # Repaint all pages in Light mode offscreen cleanly
        for idx in range(mw.stack.count()):
            mw._nav_buttons[idx].click()
            self.app.processEvents()
            mw.grab()

        # Verify OnboardingView renders cleanly in Light mode as well
        onboarding = OnboardingView(controller.config)
        self.addCleanup(onboarding.deleteLater)
        self.addCleanup(onboarding.close)
        self.addCleanup(onboarding._stop_all_animations)
        self.assertEqual(onboarding._palette.mode, "light")
        onboarding.grab()
        onboarding.get_started_btn.click()
        onboarding.grab()

        # Switch back to Dark + Indigo
        mw._select_theme_mode("dark")
        mw._select_accent("#6366f1")
        self.app.processEvents()
        self.assertEqual(mw._palette.mode, "dark")
        self.assertEqual(mw.results_view._palette.mode, "dark")

    def test_reduce_animations_and_general_settings_roundtrip(self) -> None:
        store = ConfigStore(self.root / "general_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        mw = controller.main_window
        mw.reduce_animations_chk.setChecked(True)
        self.assertTrue(controller.config["reduce_animations"])
        self.assertTrue(mw._reduce_animations)
        self.assertTrue(mw.stack._reduce_animations)
        self.assertTrue(mw.results_view._reduce_animations)
        self.assertTrue(controller.donut._reduce_animations)

        # Toggle launch_on_login -> invokes autostart helper only on change
        with patch("smol.app_controller.set_autostart_enabled") as mock_auto:
            mw.launch_login_switch.setChecked(True)
            mock_auto.assert_called_once_with(True)

        # History limit & clear syncs with tray recent menu
        mw.history_limit_spin.setValue(25)
        self.assertEqual(controller.config["history_limit"], 25)

        sample = self.root / "hist.png"
        from PIL import Image
        Image.new("RGB", (16, 16), (40, 160, 120)).save(str(sample), "PNG")
        job = CompressionJob(
            source_path=sample,
            output_path=sample,
            file_type=FileType.IMAGE,
            original_size=5000,
            compressed_size=2000,
            status=JobStatus.SUCCESS,
        )
        controller._recent_jobs.appendleft(job)
        mw.results_view.add_results([job])
        self.assertEqual(mw.results_view.item_count, 1)
        mw.results_view.clear_btn.click()
        self.assertEqual(mw.results_view.item_count, 0)
        self.assertEqual(len(controller._recent_jobs), 0)

        # Close behavior = "quit" emits quit_requested instead of hiding to tray
        mw.set_hide_on_close(True)
        idx_quit = mw.close_behavior_combo.findData("quit")
        mw.close_behavior_combo.setCurrentIndex(idx_quit)
        quit_calls = []
        mw.quit_requested.connect(lambda: quit_calls.append(True))
        with patch.object(self.app, "quit") as mock_quit:
            mw.show()
            mw.close()
            mock_quit.assert_called_once()
        self.assertEqual(quit_calls, [True])

    def test_home_drop_card_accepts_supported_and_rejects_unsupported(self) -> None:
        store = ConfigStore(self.root / "home_drop.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        card = controller.main_window.home_drop_card
        controller.main_window.files_dropped.disconnect(controller.enqueue_files)
        dropped = []
        card.files_dropped.connect(lambda paths: dropped.extend(paths))

        bad_txt = self.root / "note.txt"
        bad_txt.write_text("hello", encoding="utf-8")
        bad_mime = QMimeData()
        bad_mime.setUrls([QUrl.fromLocalFile(str(bad_txt))])
        bad_enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, bad_mime, Qt.LeftButton, Qt.NoModifier)
        card.dragEnterEvent(bad_enter)
        self.assertFalse(bad_enter.isAccepted())

        good_png = self.root / "photo.png"
        good_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        good_mime = QMimeData()
        good_mime.setUrls([QUrl.fromLocalFile(str(good_png))])
        good_enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, good_mime, Qt.LeftButton, Qt.NoModifier)
        card.dragEnterEvent(good_enter)
        self.assertTrue(good_enter.isAccepted())

        good_drop = QDropEvent(QPoint(20, 20), Qt.CopyAction, good_mime, Qt.LeftButton, Qt.NoModifier)
        card.dropEvent(good_drop)
        self.assertTrue(good_drop.isAccepted())
        self.assertEqual(dropped, [good_png])

    def test_about_page_owner_website_and_autostart_helper(self) -> None:
        from PyQt5.QtWidgets import QLabel, QPushButton

        store = ConfigStore(self.root / "about_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        mw = controller.main_window
        self.assertEqual(mw.windowTitle(), "SMOL")
        self.assertEqual(mw.sidebar_github_btn.text(), "GitHub")
        self.assertEqual(mw.sidebar_coffee_btn.text(), "Buy Me a Coffee")
        self.assertEqual(mw.advanced_toggle_btn.text(), "Advanced Maintenance ▸")
        mw.advanced_toggle_btn.click()
        self.assertEqual(mw.advanced_toggle_btn.text(), "Advanced Maintenance ▾")

        about_texts = " ".join(lbl.text() for lbl in mw.about_page.findChildren(QLabel))
        about_btn_texts = " ".join(btn.text() for btn in mw.about_page.findChildren(QPushButton))
        self.assertIn("ajaycarlos", about_texts)
        self.assertIn("buymeacoffee.com/ajaycarlos", about_texts)
        self.assertNotIn("ajaycarlos.is-a.dev", about_texts)
        self.assertIn("GitHub Repository", about_btn_texts)
        self.assertIn("Buy Me a Coffee", about_btn_texts)
        self.assertIn(f"v{__version__}", about_texts)

        if os.name == "posix":
            cfg_home = self.root / "xdg_cfg"
            self.assertFalse(is_autostart_enabled(cfg_home))
            self.assertTrue(set_autostart_enabled(True, cfg_home))
            desktop_file = get_linux_autostart_path(cfg_home)
            self.assertTrue(desktop_file.is_file())
            self.assertIn("SMOL", desktop_file.read_text(encoding="utf-8"))
            self.assertTrue(is_autostart_enabled(cfg_home))
            self.assertTrue(set_autostart_enabled(False, cfg_home))
            self.assertFalse(desktop_file.exists())

    def test_scroll_containers_do_not_cascade_transparent_bg_and_presets_stay_readable(self) -> None:
        store = ConfigStore(self.root / "contrast_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        mw = controller.main_window

        for page in (mw.general_page, mw.presets_page, mw.trigger_page, mw.theme_page, mw.about_page):
            widget = page.widget() if hasattr(page, "widget") else page
            self.assertEqual(widget.styleSheet(), "")
            self.assertEqual(widget.objectName(), "ScrollContent")

        for mode in ("dark", "light"):
            mw._select_theme_mode(mode)
            for _pid, _label, dark_hex, _light_hex in ACCENT_PRESETS:
                mw._select_accent(dark_hex)
                self.app.processEvents()
                p = get_theme_palette(mode, accent_color=dark_hex)
                qss = build_stylesheet(mode, accent_color=dark_hex)
                self.assertIn("QPushButton#SegmentedButton:checked", qss)
                self.assertIn("QPushButton#PrimaryButton:checked", qss)
                self.assertGreaterEqual(_contrast_ratio(p.text_on_accent, p.accent), 4.5)
                self.assertGreaterEqual(_contrast_ratio(p.text_primary, p.accent_soft), 4.5)
                # Presets segmented tabs stay legible on every tab
                for idx in range(len(mw._preset_tab_buttons)):
                    mw._select_preset_tab(idx)
                    self.assertTrue(mw._preset_tab_buttons[idx].isChecked())
                mw.grab()

    def test_choose_files_opens_radial_donut_and_clicks_target_to_compress(self) -> None:
        import math
        import random
        from PIL import Image, ImageDraw
        from smol.ui.donut_overlay import DonutState

        sample = self.root / "choose_photo.jpg"
        rng = random.Random(7)
        im = Image.new("RGB", (900, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(250):
            x0, y0 = rng.randint(0, 800), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 80, 170))
        im.save(str(sample), "JPEG", quality=96)

        store = ConfigStore(self.root / "choose_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        mw = controller.main_window

        with patch("smol.ui.main_window.QFileDialog.getOpenFileNames", return_value=([str(sample)], "All Files (*)")) as mock_picker:
            mw.home_drop_card.choose_files_btn.click()

        mock_picker.assert_called_once()
        picker_options = mock_picker.call_args.kwargs.get("options")
        if picker_options is not None:
            from PyQt5.QtWidgets import QFileDialog
            self.assertFalse(bool(picker_options & QFileDialog.DontUseNativeDialog))

        self.app.processEvents()
        self.assertTrue(controller.donut.is_file_selection_active)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertTrue(controller.donut.is_overlay_visible)

        # Esc cancels before testing clicking the "Drop files here" zone directly
        mw.cancel_donut_selection_requested.emit()
        self.app.processEvents()
        self.assertFalse(controller.donut.is_file_selection_active)

        # Clicking the "Drop files here" zone (card surface + non-text-selectable child labels) also opens the native dialog & radial donut
        self.assertFalse(bool(mw.home_drop_card.title_lbl.textInteractionFlags() & Qt.TextSelectableByMouse))
        self.assertFalse(bool(mw.home_drop_card.subtitle_lbl.textInteractionFlags() & Qt.TextSelectableByMouse))
        self.assertFalse(bool(mw.home_drop_card.action_hint_lbl.textInteractionFlags() & Qt.TextSelectableByMouse))
        click_pos = mw.home_drop_card.rect().center()
        with patch("smol.ui.main_window.QFileDialog.getOpenFileNames", return_value=([str(sample)], "All Files (*)")) as mock_zone_picker:
            mw.home_drop_card.mouseReleaseEvent(
                QMouseEvent(QEvent.MouseButtonRelease, click_pos, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
            )
        mock_zone_picker.assert_called_once()
        zone_options = mock_zone_picker.call_args.kwargs.get("options")
        if zone_options is not None:
            from PyQt5.QtWidgets import QFileDialog
            self.assertFalse(bool(zone_options & QFileDialog.DontUseNativeDialog))
        self.app.processEvents()
        self.assertTrue(controller.donut.is_file_selection_active)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertTrue(controller.donut.is_overlay_visible)

        # Hover & click first radial petal ("50 KB")
        cx = controller.donut.width() / 2.0
        cy = controller.donut.height() / 2.0
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        click_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        jobs = []

        def _sync_start() -> None:
            if not controller._pending_batches:
                return
            paths, target_override = controller._pending_batches.popleft()
            controller._active_jobs = [
                CompressionJob(source_path=p, target_override=target_override)
                for p in paths
            ]
            controller.main_window.queue_view.set_jobs(controller._active_jobs)
            controller.main_window.switch_to_queue_tab()
            controller.donut.set_compressing(
                5,
                f"{len(paths)} file" if len(paths) == 1 else f"{len(paths)} files",
            )
            controller.pipeline.process_jobs(
                controller._active_jobs,
                max_workers=1,
                on_job_progress=controller._on_job_progress,
                on_job_finished=controller._on_job_finished,
            )
            controller._on_batch_finished(controller._active_jobs)

        controller.batch_completed.connect(jobs.extend)
        controller._start_next_batch = _sync_start  # type: ignore[method-assign]

        controller.donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, click_pt, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        controller.donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, click_pt, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.app.processEvents()

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, JobStatus.SUCCESS)
        self.assertIsNotNone(jobs[0].output_path)
        self.assertTrue(jobs[0].output_path.exists())
        self.assertEqual(controller.donut.state, DonutState.SUCCESS)
        self.assertEqual(controller.donut._status_title, "")

        # Recent compressions Open and Folder buttons invoke file_ops on the compressed file
        row = mw.results_view._rows[0]
        self.assertIsNotNone(row.open_btn)
        self.assertIsNotNone(row.folder_btn)
        with patch("smol.ui.results_view.open_file_default", return_value=True) as mock_open, patch(
            "smol.ui.results_view.reveal_in_file_manager", return_value=True
        ) as mock_reveal:
            row.open_btn.click()  # type: ignore[union-attr]
            mock_open.assert_called_once_with(jobs[0].output_path)
            row.folder_btn.click()  # type: ignore[union-attr]
            mock_reveal.assert_called_once_with(jobs[0].output_path)

        # Esc cancels Choose Files selection donut cleanly
        with patch("smol.ui.main_window.QFileDialog.getOpenFileNames", return_value=([str(sample)], "All Files (*)")):
            mw.home_drop_card.choose_files_btn.click()
        self.app.processEvents()
        self.assertTrue(controller.donut.is_file_selection_active)
        mw.cancel_donut_selection_requested.emit()
        self.app.processEvents()
        self.assertFalse(controller.donut.is_file_selection_active)
        self.assertEqual(controller.donut.state, DonutState.IDLE)

    def test_about_recheck_engines_updates_status_and_prompts_when_missing(self) -> None:
        store = ConfigStore(self.root / "recheck_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        mw = controller.main_window

        with patch("smol.ui.engine_health.get_ghostscript_info", return_value=(None, None)), patch(
            "smol.ui.engine_health.get_ffmpeg_info", return_value=(None, None)
        ), patch("smol.ui.main_window.get_ghostscript_info", return_value=(None, None)), patch(
            "smol.ui.main_window.get_ffmpeg_info", return_value=(None, None)
        ), patch("smol.ui.engine_health.EngineQuickFixDialog.exec_", return_value=1) as mock_exec:
            mw.recheck_engines_btn.click()
            mock_exec.assert_called_once()
            self.assertIn("Not detected", mw.about_engine_body.text())
            self.assertIn("Missing local engine", mw.about_engine_feedback.text())
            self.assertTrue(mw.about_engine_health._gs_missing)
            self.assertTrue(mw.about_engine_health._ff_missing)

        with patch("smol.ui.engine_health.get_ghostscript_info", return_value=(Path("/usr/bin/gs"), "10.02")), patch(
            "smol.ui.engine_health.get_ffmpeg_info", return_value=(Path("/usr/bin/ffmpeg"), "6.1")
        ), patch("smol.ui.main_window.get_ghostscript_info", return_value=(Path("/usr/bin/gs"), "10.02")), patch(
            "smol.ui.main_window.get_ffmpeg_info", return_value=(Path("/usr/bin/ffmpeg"), "6.1")
        ), patch("smol.ui.engine_health.EngineQuickFixDialog.exec_") as mock_exec_ok:
            mw.recheck_engines_btn.click()
            mock_exec_ok.assert_not_called()
            self.assertIn("Ready (10.02)", mw.about_engine_body.text())
            self.assertIn("Ready (6.1)", mw.about_engine_body.text())
            self.assertIn("ready", mw.about_engine_feedback.text().lower())

    def test_system_theme_detection_on_onboarding_and_startup(self) -> None:
        from smol.ui.theme import clear_system_theme_cache, resolve_theme_mode

        clear_system_theme_cache()
        self.addCleanup(clear_system_theme_cache)
        self.addCleanup(lambda: apply_app_theme(self.app, "dark"))

        cfg_auto = ConfigStore(self.root / "auto_theme.json").load()
        self.assertEqual(cfg_auto["theme"], "auto")

        with patch("smol.ui.theme._detect_os_theme_mode_uncached", return_value="dark"):
            clear_system_theme_cache()
            self.assertEqual(resolve_theme_mode("auto"), "dark")
            onboarding_dark = OnboardingView(cfg_auto)
            self._register_onboarding_cleanup(onboarding_dark)
            self.assertEqual(onboarding_dark._palette.mode, "dark")
            self.assertEqual(onboarding_dark._palette.window_bg, DARK_PALETTE.window_bg)

        with patch("smol.ui.theme._detect_os_theme_mode_uncached", return_value="light"):
            clear_system_theme_cache()
            self.assertEqual(resolve_theme_mode("auto"), "light")
            onboarding_light = OnboardingView(cfg_auto)
            self._register_onboarding_cleanup(onboarding_light)
            self.assertEqual(onboarding_light._palette.mode, "light")
            self.assertEqual(onboarding_light._palette.window_bg, LIGHT_PALETTE.window_bg)

        # Linux Mint / portal gsettings & gdbus probe parsing
        if os.name == "posix":
            from smol.ui.theme import _detect_linux_theme_mode

            with patch.dict(
                "os.environ",
                {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/bus"},
                clear=True,
            ), patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), patch(
                "smol.ui.theme._run_theme_query",
                return_value=(0, "'prefer-dark'", ""),
            ):
                self.assertEqual(_detect_linux_theme_mode(), "dark")

            with patch.dict(
                "os.environ",
                {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/bus"},
                clear=True,
            ), patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), patch(
                "smol.ui.theme._run_theme_query",
                side_effect=[
                    (1, "", ""),
                    (1, "", ""),
                    (0, "(<<uint32 1>>,)", ""),
                ],
            ):
                self.assertEqual(_detect_linux_theme_mode(), "dark")

    def _register_onboarding_cleanup(self, onboarding: OnboardingView) -> None:
        self.addCleanup(onboarding.deleteLater)
        self.addCleanup(onboarding.close)
        self.addCleanup(onboarding._stop_all_animations)

    def test_uninstall_dialog_checkbox_draws_visible_checkmark_in_light_and_dark_themes(self) -> None:
        from PyQt5.QtWidgets import QStyle, QStyleOptionButton
        from smol.ui.widgets import CheckmarkCheckBox
        from smol.utils.uninstaller import collect_uninstall_targets

        self.addCleanup(lambda: apply_app_theme(self.app, "dark"))
        store = ConfigStore(self.root / "uninstall_cb.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        mw = controller.main_window
        plan = collect_uninstall_targets(config_file=store.path)

        for mode in ("dark", "light"):
            mw._select_theme_mode(mode)
            self.app.processEvents()
            dlg = mw._build_uninstall_dialog(plan)
            self.addCleanup(dlg.deleteLater)
            self.addCleanup(dlg.close)

            cb = dlg.remove_cfg_cb  # type: ignore[attr-defined]
            self.assertIsInstance(cb, CheckmarkCheckBox)
            self.assertEqual(cb.text(), "Also remove saved preferences and config.json")
            self.assertTrue(cb.isChecked())

            dlg.show()
            self.app.processEvents()
            img = cb.grab().toImage()
            opt = QStyleOptionButton()
            cb.initStyleOption(opt)
            ind_rect = cb.style().subElementRect(QStyle.SE_CheckBoxIndicator, opt, cb)
            self.assertTrue(ind_rect.isValid())

            colors = {
                QColor(img.pixel(x, y)).name()
                for x in range(ind_rect.x(), ind_rect.x() + ind_rect.width())
                for y in range(ind_rect.y(), ind_rect.y() + ind_rect.height())
            }
            expected_pal = get_theme_palette(mode, accent_color=controller.config.get("accent_color"))
            self.assertIn(QColor(expected_pal.text_on_accent).name(), colors)
            self.assertGreater(_contrast_ratio(expected_pal.text_on_accent, expected_pal.accent), 4.5)
            dlg.close()


if __name__ == "__main__":
    unittest.main()
