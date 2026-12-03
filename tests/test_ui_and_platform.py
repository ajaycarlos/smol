"""Smoke and behavioral tests for platform hooks, anti-lasso dwell guard, and UI."""

import math
import os
from pathlib import Path
import random
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from PyQt5.QtCore import QCoreApplication, QEvent, QEventLoop, QMimeData, QPoint, QPointF, QRectF, QTimer, Qt, QUrl
from PyQt5.QtGui import (
    QCursor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
)
from PyQt5.QtWidgets import QApplication, QSystemTrayIcon, QWidget

from smol.app_controller import AppController
from smol.config.store import ConfigStore
from smol.core.models import CompressionMode
from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.platform.key_listener import KeyHoldListener
from smol.platform.linux_hooks import LinuxHooks
from smol.ui.donut_overlay import DonutOverlay, DonutState
from smol.ui.onboarding_view import OnboardingView
from smol.ui.preferences_view import PreferencesView


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    return app  # type: ignore[return-value]


class _FakeKey:
    def __init__(self, name: str = "", char: str = "", vk: int = 0) -> None:
        if name:
            self.name = name
        if char:
            self.char = char
        if vk:
            self.vk = vk


class _FakeButton:
    def __init__(self, name: str = "left") -> None:
        self.name = name


class _NoHookPlatformHooks(PlatformHooksBase):
    """Avoid spawning live OS pynput X11/Win32 hook threads in headless UI tests."""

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
            detail_note="Global OS hooks disabled during headless tests.",
        )


class TestUIAndPlatform(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _get_qapp()
        try:
            from PyQt5.QtGui import QCursor
            QCursor.setPos(QPoint(120, 100))
        except Exception:
            pass
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self._tmp.cleanup()

    def _register_widget_cleanup(self, widget: QWidget) -> None:
        def _cleanup() -> None:
            try:
                widget.close()
                widget.deleteLater()
            except Exception:
                pass
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()

        self.addCleanup(_cleanup)

    def _register_controller_cleanup(self, controller: AppController) -> None:
        controller.donut.set_enable_sounds(False)

        def _cleanup() -> None:
            controller.stop()
            self.app.processEvents()
            for widget in (getattr(controller, "main_window", None), getattr(controller, "donut", None)):
                if widget is None:
                    continue
                try:
                    widget.close()
                    widget.deleteLater()
                except Exception:
                    pass
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()

        self.addCleanup(_cleanup)

    @staticmethod
    def _attach_sync_batch(controller: AppController, collected: list) -> None:
        from smol.core.models import CompressionJob

        controller.batch_completed.connect(collected.extend)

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

        controller._start_next_batch = _sync_start  # type: ignore[method-assign]

    def test_linux_wayland_detection_and_capabilities(self) -> None:
        hooks = LinuxHooks()
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}, clear=False):
            self.assertTrue(hooks.is_wayland())
            caps = hooks.get_capabilities()
            self.assertFalse(caps.global_hooks_supported)
            self.assertIn("wayland", caps.status_summary.lower())

    def test_key_only_press_never_summons_donut(self) -> None:
        events = []
        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=80,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
            on_cancel=lambda: events.append("cancel"),
        )
        listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.14)
        self.assertTrue(listener.is_key_held)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, [])

        listener._handle_release(_FakeKey("ctrl_l"))
        self.assertFalse(listener.is_key_held)
        self.assertEqual(events, [])

    def test_anti_lasso_dwell_threshold_blocks_short_drag_and_allows_sustained_drag(self) -> None:
        events = []
        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=300,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
            on_cancel=lambda: events.append("cancel"),
        )

        # Short Ctrl + drag (< 300ms): release mouse at ~80ms -> must NOT trigger
        listener._handle_press(_FakeKey("ctrl_l"))
        listener.set_mouse_pressed(True)
        time.sleep(0.08)
        listener.set_mouse_pressed(False)
        listener._handle_release(_FakeKey("ctrl_l"))
        time.sleep(0.28)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, [])

        # Sustained Ctrl + drag (>= 300ms): triggers cleanly
        listener.set_mouse_pressed(True)
        listener._handle_press(_FakeKey("ctrl_r"))
        time.sleep(0.38)
        self.assertTrue(listener.is_holding)
        self.assertEqual(events, ["start"])

        # Releasing mouse outside drop target ends hold cleanly
        listener.set_mouse_pressed(False)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, ["start", "end"])
        listener._handle_release(_FakeKey("ctrl_r"))

        # Esc cancels sustained hold cleanly
        listener.set_mouse_pressed(True)
        listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.38)
        self.assertTrue(listener.is_holding)
        listener._handle_press(_FakeKey("esc"))
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, ["start", "end", "start", "cancel"])
        listener.stop()

    def test_custom_trigger_key_updates_listener_without_stale_state(self) -> None:
        events = []
        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=40,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
        )

        listener.set_mouse_pressed(True)
        listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.08)
        self.assertTrue(listener.is_holding)

        # Switch trigger key to alt while ctrl was held -> resets cleanly & fires end
        listener.set_target_key("alt")
        self.assertFalse(listener.is_holding)
        self.assertFalse(listener.is_key_held)
        self.assertEqual(events, ["start", "end"])

        # Old ctrl key no longer triggers
        listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.08)
        self.assertFalse(listener.is_holding)

        # New alt key triggers cleanly
        listener._handle_press(_FakeKey("alt_r"))
        time.sleep(0.08)
        self.assertTrue(listener.is_holding)
        self.assertEqual(events, ["start", "end", "start"])

        # Custom function key f8
        listener.set_target_key("f8")
        self.assertFalse(listener.is_holding)
        listener._handle_press(_FakeKey("f8"))
        time.sleep(0.08)
        self.assertTrue(listener.is_holding)
        listener.stop()

    def test_donut_overlay_state_transitions_and_radial_segments(self) -> None:
        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        self.assertEqual(donut.state, DonutState.IDLE)
        self.assertFalse(donut._anim_timer.isActive())

        donut.summon()
        self.assertEqual(donut.state, DonutState.SUMMONED)
        self.assertTrue(donut.isVisible())
        self.assertTrue(donut._anim_timer.isActive())

        # Hit-test radial segments around center (152, 152) at radius ~100px
        cx = donut.width() / 2.0
        cy = donut.height() / 2.0
        n = len(donut.segments)
        self.assertGreaterEqual(n, 6)

        # Center point hits no radial segment (center cancel zone)
        self.assertIsNone(donut.select_segment_at(cx, cy))
        self.assertTrue(donut.is_center_cancel_at(cx, cy))
        self.assertTrue(donut.center_cancel_hovered)

        # Midpoint of each radial petal selects the corresponding segment
        step = 360.0 / float(n)
        for idx, expected_seg in enumerate(donut.segments):
            mid_deg = idx * step + step / 2.0
            rad = math.radians(mid_deg - 90.0)
            px = cx + 100.0 * math.cos(rad)
            py = cy + 100.0 * math.sin(rad)
            picked = donut.select_segment_at(px, py)
            self.assertIsNotNone(picked)
            self.assertEqual(picked.key, expected_seg.key)  # type: ignore[union-attr]

        donut.set_compressing(45, "1 item")
        self.assertEqual(donut.state, DonutState.COMPRESSING)

        donut.show_outcome(DonutState.SUCCESS, "-42%", "100 KB saved", auto_hide_ms=0)
        self.assertEqual(donut.state, DonutState.SUCCESS)

        donut.hide_overlay()
        self.assertEqual(donut.state, DonutState.IDLE)
        self.assertFalse(donut.isVisible())
        self.assertFalse(donut._anim_timer.isActive())

    def test_donut_radial_drop_emits_override_and_leaves_defaults_intact(self) -> None:
        sample = self.root / "radial_photo.jpg"
        rng = random.Random(3)
        im = Image.new("RGB", (900, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(250):
            x0, y0 = rng.randint(0, 800), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 80, 170))
        im.save(str(sample), "JPEG", quality=96)

        store = ConfigStore(self.root / "config.json")
        cfg = store.load()
        self.assertEqual(cfg["image"]["target_bytes"], 200 * 1000)

        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        controller.donut.summon(manual_pinned=True)

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])

        # Coordinates inside the first radial segment ("50 KB" at top-right sector)
        cx = controller.donut.width() / 2.0
        cy = controller.donut.height() / 2.0
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        drop_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        enter_ev = QDragEnterEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        controller.donut.dragEnterEvent(enter_ev)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)

        move_ev = QDragMoveEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        controller.donut.dragMoveEvent(move_ev)
        self.assertIsNotNone(controller.donut.hovered_segment)
        self.assertEqual(controller.donut.hovered_segment.label, "50 KB")  # type: ignore[union-attr]

        received = []
        self._attach_sync_batch(controller, received)
        drop_ev = QDropEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        controller.donut.dropEvent(drop_ev)
        self.app.processEvents()

        self.assertEqual(len(received), 1)
        self.assertIsNotNone(received[0].output_path)
        self.assertEqual(received[0].output_path.name, "radial_photo_50KB.jpg")
        self.assertTrue(received[0].output_path.exists())
        self.assertTrue(sample.exists())
        # Default 200 KB preference was NOT altered by the one-off 50 KB radial drop
        self.assertEqual(controller.config["image"]["target_bytes"], 200 * 1000)
        controller.stop()

    def test_onboarding_and_preferences_views_with_custom_trigger_key(self) -> None:
        store = ConfigStore(self.root / "config.json")
        cfg = store.load()

        onboarding = OnboardingView(cfg)
        self._register_widget_cleanup(onboarding)
        updated = onboarding.updated_config()
        self.assertTrue(updated["first_run_completed"])
        self.assertEqual(updated["trigger_key"], "ctrl")

        prefs = PreferencesView(cfg)
        self._register_widget_cleanup(prefs)
        custom_idx = prefs.key_combo.findData("custom")
        prefs.key_combo.setCurrentIndex(custom_idx)
        prefs.custom_key_edit.setText("F9")
        prefs.dwell_spin.setValue(450)
        prefs_cfg = prefs.updated_config()
        self.assertEqual(prefs_cfg["trigger_key"], "f9")
        self.assertEqual(prefs_cfg["dwell_ms"], 450)
        self.assertIn("image", prefs_cfg)
        self.assertIn("pdf", prefs_cfg)

    def test_onboarding_guided_stages_and_interactive_tutorial_flow(self) -> None:
        store = ConfigStore(self.root / "config.json")
        cfg = store.load()

        onboarding = OnboardingView(cfg)
        self._register_widget_cleanup(onboarding)

        # Stage 0: Clean Entry Screen
        self.assertEqual(onboarding.current_page_index, 0)
        self.assertEqual(onboarding.get_started_btn.text(), "Get Started")
        self.assertNotIn("→", onboarding.get_started_btn.text())
        self.assertIsNotNone(onboarding.entry_donut)
        self.assertIsNotNone(onboarding.entry_wordmark)

        from PyQt5.QtWidgets import QFrame, QLabel
        pills = onboarding.entry_page.findChildren(QFrame, "FeaturePill")
        self.assertEqual(len(pills), 3)
        pill_texts = []
        for pill in pills:
            self.assertIn("border-radius: 16px", pill.styleSheet())
            # No status dot child QFrames inside pills (QLabel inherits QFrame, so check exact type)
            self.assertEqual([c for c in pill.findChildren(QFrame) if type(c) is QFrame], [])
            pill_texts.extend(lbl.text() for lbl in pill.findChildren(QLabel))
        self.assertNotIn("Radial Size Donut", pill_texts)
        self.assertEqual(
            pill_texts,
            ["Offline & Private", "Batch & Preset Limits", "Originals Untouched"],
        )

        # Transition to Stage 1: Clean Interactive Sandbox Tutorial
        onboarding.get_started_btn.click()
        self.assertEqual(onboarding.current_page_index, 1)
        arena = onboarding.arena
        self.assertEqual(arena.stage_title_lbl.text(), "Try SMOL here")
        self.assertNotIn("no ctrl needed", arena.hint_status.text().lower())
        self.assertNotEqual(arena.hint_status.text().strip().lower(), "hold ctrl and drag onto the stage")
        self.assertEqual(set(arena.sample_tiles.keys()), {"image", "pdf", "video", "archive"})
        self.assertEqual(arena.sample_tiles["image"].filename, "photo.jpg")
        self.assertEqual(arena.sample_tiles["pdf"].filename, "report.pdf")
        self.assertEqual(arena.sample_tiles["video"].filename, "clip.mp4")
        self.assertEqual(arena.sample_tiles["archive"].filename, "bundle.zip")
        self.assertFalse(arena.is_compressed)
        self.assertEqual(arena.donut_overlay.state, DonutState.IDLE)
        self.assertIs(arena.output_stack.currentWidget(), arena.empty_output_lbl)

        # Tutorial targets exclude Smallest / Custom and include 500 KB
        img_labels = [s.label for s in arena.donut_overlay.segments]
        self.assertIn("500 KB", img_labels)
        self.assertNotIn("Smallest / Custom", img_labels)

        # Simulate drop on radial target (200 KB)
        onboarding.simulate_tutorial_drop("200 KB")
        self.assertTrue(arena.is_compressed)
        self.assertIs(arena.output_stack.currentWidget(), arena.output_scroll)
        self.assertEqual(arena.output_flow.count(), 1)
        self.assertEqual(arena.last_result["output_name"], "photo_200KB.jpg")
        self.assertEqual(arena.donut_overlay.state, DonutState.SUCCESS)
        self.assertEqual(arena.donut_overlay._status_title, "")

        # Compressed chip displays only format badge and filename (no size/percentage stats)
        from PyQt5.QtWidgets import QLabel
        chip = arena.output_flow.itemAt(0).widget()
        chip_texts = [lbl.text() for lbl in chip.findChildren(QLabel)]
        self.assertEqual(chip_texts, ["JPG", "photo_200KB.jpg"])

        # Transition to Stage 2: Final Completion Screen
        onboarding.tutorial_next_btn.click()
        self.assertEqual(onboarding.current_page_index, 2)
        self.assertEqual(onboarding.start_btn.text(), "Start using SMOL")
        self.assertNotIn("→", onboarding.start_btn.text())

        recap_card = onboarding.final_page.findChild(QFrame, "RecapCard")
        self.assertIsNotNone(recap_card)
        final_labels = [lbl.text() for lbl in recap_card.findChildren(QLabel)]
        self.assertIn("Hold <b>Ctrl</b> and drag a file.", final_labels)
        self.assertIn("Hover over the donut to choose a size.", final_labels)
        self.assertIn("Drop to compress and save.", final_labels)

        # Completing onboarding returns first_run_completed = True
        completed_cfg = onboarding.updated_config()
        self.assertTrue(completed_cfg["first_run_completed"])

    def test_onboarding_tutorial_drag_donut_hover_progress_checkmark_and_cancel(self) -> None:
        store = ConfigStore(self.root / "config.json")
        cfg = store.load()

        onboarding = OnboardingView(cfg)
        self._register_widget_cleanup(onboarding)
        onboarding.show()
        self.app.processEvents()

        onboarding.get_started_btn.click()
        self.app.processEvents()
        arena = onboarding.arena

        # 1. Dragging image tile without Ctrl opens SMOL's actual radial donut
        img_tile = arena.sample_tiles["image"]
        start_pt = QPointF(img_tile.mapTo(arena.sandbox_stage, img_tile.rect().center()))
        arena._on_tile_drag_started("image", start_pt)
        self.assertEqual(arena.donut_overlay.state, DonutState.HOVER_READY)
        self.assertTrue(arena.donut_overlay.isVisible())
        self.assertEqual(arena.donut_overlay.segments[0].label, "50 KB")
        self.assertEqual(arena.donut_overlay.segments[2].label, "200 KB")

        # 2. Releasing in center cancels cleanly without adding an output chip
        center_in_stage = QPointF(
            arena.donut_overlay.x() + arena.donut_overlay.width() / 2.0,
            arena.donut_overlay.y() + arena.donut_overlay.height() / 2.0,
        )
        arena._on_tile_drag_moved("image", center_in_stage)
        self.assertTrue(arena.donut_overlay.center_cancel_hovered)
        arena._on_tile_drag_finished("image", center_in_stage)
        self.assertEqual(arena.donut_overlay.state, DonutState.IDLE)
        self.assertEqual(arena.hint_pill.text(), "Cancelled")
        self.assertEqual(arena.output_flow.count(), 0)

        # 3. Dragging video tile switches to media petals (5 MB, 10 MB, ..., 500 KB) without Smallest / Custom
        vid_tile = arena.sample_tiles["video"]
        vid_start = QPointF(vid_tile.mapTo(arena.sandbox_stage, vid_tile.rect().center()))
        arena._on_tile_drag_started("video", vid_start)
        media_labels = [s.label for s in arena.donut_overlay.segments]
        self.assertEqual(media_labels[0], "5 MB")
        self.assertEqual(media_labels[1], "10 MB")
        self.assertIn("500 KB", media_labels)
        self.assertNotIn("Smallest / Custom", media_labels)

        # Hover over 10 MB petal (index 1) and drop
        primaries, _, _ = arena.donut_overlay._compute_petal_geometries()
        g1 = primaries[1]
        mid_rad = math.radians(g1.mid_cw_deg - 90.0)
        r_mid = (g1.r_in + g1.r_out) * 0.5
        cx = arena.donut_overlay.width() / 2.0
        cy = arena.donut_overlay.height() / 2.0
        target_stage_pt = QPointF(
            arena.donut_overlay.x() + cx + r_mid * math.cos(mid_rad),
            arena.donut_overlay.y() + cy + r_mid * math.sin(mid_rad),
        )
        arena._on_tile_drag_moved("video", target_stage_pt)
        self.assertIsNotNone(arena.donut_overlay.hovered_segment)
        self.assertEqual(arena.donut_overlay.hovered_segment.label, "10 MB")  # type: ignore[union-attr]

        arena._on_tile_drag_finished("video", target_stage_pt)
        self.assertEqual(arena.donut_overlay.state, DonutState.COMPRESSING)

        # Advance progress ticks to 100% -> transitions to green checkmark SUCCESS state
        while arena._progress_timer.isActive():
            arena._on_progress_tick()
        self.assertEqual(arena.donut_overlay.state, DonutState.SUCCESS)
        self.assertEqual(arena.donut_overlay._status_title, "")
        self.assertEqual(arena.last_result["output_name"], "clip_10MB.mp4")
        self.assertIn("-80", arena.last_result["reduction"])
        self.assertEqual(arena.output_flow.count(), 1)

        # 4. PDF & Archive drops append additional output chips
        arena.select_format("pdf")
        onboarding.simulate_tutorial_drop("500 KB")
        self.assertEqual(arena.last_result["output_name"], "report_500KB.pdf")

        arena.select_format("archive")
        onboarding.simulate_tutorial_drop("500 KB")
        self.assertEqual(arena.last_result["output_name"], "bundle_500KB.zip")
        self.assertEqual(arena.output_flow.count(), 3)

        # 5. Reset clears chips back to placeholder state
        arena.reset_demo()
        self.assertFalse(arena.is_compressed)
        self.assertEqual(arena.output_flow.count(), 0)
        self.assertIs(arena.output_stack.currentWidget(), arena.empty_output_lbl)

    def test_app_controller_startup_key_only_does_not_show_donut(self) -> None:
        store = ConfigStore(self.root / "config.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        # Simulate key-only hold -> donut stays IDLE/hidden
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.08)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))

        # Manual toggle still works
        controller.toggle_donut_manual()
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)
        controller.stop()
        self.assertEqual(controller.donut.state, DonutState.IDLE)

    def test_smallest_custom_radial_branch_and_saved_custom_reuse(self) -> None:
        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        self.assertEqual(donut.segments[-1].key, "smallest_custom")
        self.assertTrue(donut.segments[-1].has_branch)

        donut.summon(manual_pinned=True)
        cx = donut.width() / 2.0
        cy = donut.height() / 2.0
        n = len(donut.segments)
        step = 360.0 / float(n)

        # Hover over Smallest / Custom parent petal -> branch opens
        parent_mid_deg = (n - 1) * step + step / 2.0
        parent_rad = math.radians(parent_mid_deg - 90.0)
        seg = donut.select_segment_at(cx + 95.0 * math.cos(parent_rad), cy + 95.0 * math.sin(parent_rad))
        self.assertIsNotNone(seg)
        self.assertEqual(seg.key, "smallest_custom")  # type: ignore[union-attr]
        self.assertTrue(donut.branch_open)

        # Move radially outward into the two fanned-out branch choices
        smallest_rad = math.radians((parent_mid_deg - 22.0) - 90.0)
        b_small = donut.select_segment_at(
            cx + 155.0 * math.cos(smallest_rad),
            cy + 155.0 * math.sin(smallest_rad),
        )
        self.assertIsNotNone(b_small)
        self.assertEqual(b_small.key, "smallest")  # type: ignore[union-attr]
        self.assertEqual(b_small.mode, CompressionMode.SMALLEST)  # type: ignore[union-attr]

        custom_rad = math.radians((parent_mid_deg + 22.0) - 90.0)
        b_custom = donut.select_segment_at(
            cx + 155.0 * math.cos(custom_rad),
            cy + 155.0 * math.sin(custom_rad),
        )
        self.assertIsNotNone(b_custom)
        self.assertEqual(b_custom.key, "custom")  # type: ignore[union-attr]
        self.assertEqual(b_custom.mode, CompressionMode.TARGET_SIZE)  # type: ignore[union-attr]

        # Moving away onto 50 KB collapses branch
        first_rad = math.radians((step / 2.0) - 90.0)
        donut.select_segment_at(cx + 95.0 * math.cos(first_rad), cy + 95.0 * math.sin(first_rad))
        self.assertFalse(donut.branch_open)

        # Esc dismisses cleanly
        cancels = []
        donut.cancel_requested.connect(lambda: cancels.append(True))
        esc = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        donut.keyPressEvent(esc)
        self.assertEqual(donut.state, DonutState.IDLE)
        self.assertFalse(donut.isVisible())
        self.assertEqual(cancels, [True])
        donut.close()
        donut.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

        def _attach_sync_batch(controller: AppController, collected: list) -> None:
            from smol.core.models import CompressionJob

            controller.batch_completed.connect(collected.extend)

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

            controller._start_next_batch = _sync_start  # type: ignore[method-assign]

        # End-to-end saved Custom value persistence and reuse across controller restarts
        sample = self.root / "custom_drop.jpg"
        rng = random.Random(17)
        im = Image.new("RGB", (1200, 900))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, 1100), rng.randint(0, 800)
            draw.rectangle((x0, y0, x0 + 90, y0 + 90), fill=(rng.randint(0, 255), 110, 190))
        im.save(str(sample), "JPEG", quality=96)

        cfg_path = self.root / "custom_cfg.json"
        store1 = ConfigStore(cfg_path)
        ctrl1 = AppController(
            self.app,
            config_store=store1,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(ctrl1)
        ctrl1.start(show_window=False)

        jobs1: list = []
        _attach_sync_batch(ctrl1, jobs1)
        ctrl1.donut.apply_custom_target_input(75.0, "KB", paths=[sample])
        self.app.processEvents()

        self.assertEqual(len(jobs1), 1)
        self.assertEqual(jobs1[0].output_path.name, "custom_drop_75KB.jpg")
        self.assertLessEqual(jobs1[0].compressed_size, 75 * 1000)
        ctrl1.stop()
        ctrl1.main_window.close()
        ctrl1.main_window.deleteLater()
        ctrl1.donut.close()
        ctrl1.donut.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

        # Reload fresh controller from disk -> Custom branch is already configured with 75 KB
        store2 = ConfigStore(cfg_path)
        ctrl2 = AppController(
            self.app,
            config_store=store2,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(ctrl2)
        ctrl2.start(show_window=False)
        self.assertTrue(ctrl2.donut.custom_configured)
        self.assertEqual(ctrl2.donut.custom_target_bytes, 75 * 1000)

        ctrl2.donut.summon(manual_pinned=True)
        cx2 = ctrl2.donut.width() / 2.0
        cy2 = ctrl2.donut.height() / 2.0
        # Open branch on parent, then drop directly onto Custom sub-petal without re-entering
        parent_pt = QPoint(int(round(cx2 + 95.0 * math.cos(parent_rad))), int(round(cy2 + 95.0 * math.sin(parent_rad))))
        custom_pt = QPoint(int(round(cx2 + 155.0 * math.cos(custom_rad))), int(round(cy2 + 155.0 * math.sin(custom_rad))))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        ctrl2.donut.dragEnterEvent(QDragEnterEvent(parent_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        ctrl2.donut.dragMoveEvent(QDragMoveEvent(custom_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(ctrl2.donut.hovered_segment.key, "custom")  # type: ignore[union-attr]

        jobs2: list = []
        _attach_sync_batch(ctrl2, jobs2)
        ctrl2.donut.dropEvent(QDropEvent(custom_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()

        self.assertEqual(len(jobs2), 1)
        self.assertEqual(jobs2[0].output_path.name, "custom_drop_75KB_1.jpg")
        self.assertLessEqual(jobs2[0].compressed_size, 75 * 1000)
        self.assertFalse(ctrl2.donut.is_awaiting_custom_input)
        ctrl2.stop()

    def test_donut_already_smol_text_fits_inside_inner_ring(self) -> None:
        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        donut.show_outcome(DonutState.SUCCESS, "Already smol", "Skipped", auto_hide_ms=0)
        inner_r = max(14.0, donut._CORE_RADIUS - donut._CORE_THICKNESS * 0.45)
        cx = donut.width() / 2.0
        cy = donut.height() / 2.0

        already_smol_layout = donut.compute_inner_text_layout(
            "Already smol", "Skipped", inner_radius=inner_r, cx=cx, cy=cy
        )
        self.assertGreaterEqual(already_smol_layout.title_font.pointSizeF(), 5.0)
        self.assertLessEqual(already_smol_layout.title_font.pointSizeF(), 8.5)

        for label in ("Already smol", "Already SMOL", "Smallest / Custom"):
            layout = donut.compute_inner_text_layout(label, "Skipped", inner_radius=inner_r, cx=cx, cy=cy)
            fm = QFontMetricsF(layout.title_font)
            bounds = fm.boundingRect(
                QRectF(0.0, 0.0, layout.title_rect.width(), layout.title_rect.height() * 2.0),
                layout.title_flags,
                label,
            )
            self.assertLessEqual(bounds.width(), layout.safe_rect.width() + 0.5)
            self.assertLessEqual(bounds.height(), layout.title_rect.height() + 0.5)

            # All 4 corners of title_rect and sub_rect must stay strictly inside inner_r
            rects = [layout.title_rect] + ([layout.sub_rect] if layout.sub_rect is not None else [])
            for r in rects:
                for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
                    self.assertLess(math.hypot(pt.x() - cx, pt.y() - cy), inner_r)

        # Ensure offscreen repaint succeeds cleanly
        donut.repaint()
        donut.hide_overlay()

    def test_donut_center_drop_cancels_and_dismisses_without_compressing(self) -> None:
        sample = self.root / "cancel_center.jpg"
        rng = random.Random(21)
        im = Image.new("RGB", (900, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(250):
            x0, y0 = rng.randint(0, 800), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 100, 150))
        im.save(str(sample), "JPEG", quality=96)
        orig_bytes = sample.read_bytes()

        store = ConfigStore(self.root / "center_cancel_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        dropped_events = []
        override_events = []
        cancel_events = []
        batch_events = []
        controller.donut.files_dropped.connect(lambda p: dropped_events.append(p))
        controller.donut.files_dropped_with_override.connect(lambda p, o: override_events.append((p, o)))
        controller.donut.cancel_requested.connect(lambda: cancel_events.append(True))
        controller.batch_completed.connect(lambda j: batch_events.extend(j))

        # Simulate trigger key + sustained mouse drag arming the invisible drop-catcher via real bridge signal
        controller.key_listener.set_dwell_ms(25)
        controller.key_listener.set_mouse_pressed(True)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.08)
        self.app.processEvents()
        self.assertTrue(controller.key_listener.is_holding)
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertTrue(controller.donut.isVisible())

        cx = controller.donut.width() / 2.0
        cy = controller.donut.height() / 2.0
        center_pt = QPoint(int(round(cx)), int(round(cy)))
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        petal_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])

        # Drag onto 50 KB petal first (reveals donut), then move back into the center cancel hole
        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertIsNotNone(controller.donut.hovered_segment)
        self.assertFalse(controller.donut.center_cancel_hovered)

        controller.donut.dragMoveEvent(QDragMoveEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertIsNone(controller.donut.hovered_segment)
        self.assertTrue(controller.donut.center_cancel_hovered)
        self.assertEqual(controller.donut._status_title, "Cancel")
        self.assertEqual(controller.donut._status_subtitle, "Dismiss")
        controller.donut.repaint()

        # Drop onto center -> cancels, dismisses immediately, leaves files untouched
        drop_ev = QDropEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        controller.donut.dropEvent(drop_ev)
        self.app.processEvents()

        self.assertTrue(drop_ev.isAccepted())
        self.assertEqual(dropped_events, [])
        self.assertEqual(override_events, [])
        self.assertEqual(cancel_events, [True])
        self.assertEqual(batch_events, [])
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        self.assertFalse(controller.donut._anim_timer.isActive())
        self.assertFalse(controller.donut.center_cancel_hovered)
        self.assertFalse(controller.key_listener.is_holding)
        self.assertEqual(sample.read_bytes(), orig_bytes)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.suffix == ".jpg"), ["cancel_center.jpg"])

        # Release mouse/Ctrl cleanly, then verify outside-ring drop also cancels cleanly
        controller.key_listener.set_mouse_pressed(False)
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))

        controller.donut.summon(manual_pinned=False)
        outside_pt = QPoint(6, 6)
        controller.donut.dragEnterEvent(QDragEnterEvent(outside_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        controller.donut.dropEvent(QDropEvent(outside_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()
        self.assertEqual(dropped_events, [])
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())

        # Subsequent drag & drop onto a valid target segment still works cleanly
        controller.donut.summon(manual_pinned=True)
        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        received = []
        self._attach_sync_batch(controller, received)
        controller.donut.dropEvent(QDropEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()

        self.assertEqual(len(received), 1)
        self.assertLessEqual(received[0].compressed_size, 50 * 1000)
        self.assertTrue(received[0].target_met)
        controller.stop()

    def test_modifier_normalization_and_active_drag_threshold_summoning(self) -> None:
        events = []
        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=60,
            drag_threshold_px=6.0,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
            on_cancel=lambda: events.append("cancel"),
        )

        # Verify VK fallbacks & modifier variants normalize properly
        self.assertEqual(listener._extract_key_token(_FakeKey(vk=0xFFE3)), "ctrl_l")
        self.assertEqual(listener._extract_key_token(_FakeKey(vk=0xA3)), "ctrl_r")
        self.assertEqual(listener._extract_key_token(_FakeKey(vk=0xFE03)), "alt_gr")
        self.assertEqual(listener._extract_key_token(_FakeKey(char="\x1a", vk=0x5A)), "z")

        # Stationary Ctrl+Click (no movement >= 6px) must NOT summon donut
        listener._handle_press(_FakeKey("ctrl_l"))
        listener._handle_mouse_click(100, 100, _FakeButton("left"), True)
        listener._handle_mouse_move(102, 102)  # < 6px jitter
        time.sleep(0.11)
        self.assertTrue(listener.is_key_held)
        self.assertTrue(listener.is_mouse_held)
        self.assertFalse(listener.is_drag_active)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, [])

        # Moving >= 6px activates drag detection, arms dwell, and summons cleanly
        listener._handle_mouse_move(112, 104)
        self.assertTrue(listener.is_drag_active)
        time.sleep(0.10)
        self.assertTrue(listener.is_holding)
        self.assertEqual(events, ["start"])

        # Releasing mouse ends hold cleanly
        listener._handle_mouse_click(112, 104, _FakeButton("left"), False)
        listener._handle_release(_FakeKey("ctrl_l"))
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, ["start", "end"])

        # Drag-first workflow: start mouse drag, move >= 6px, then press Ctrl_R
        listener._handle_mouse_click(200, 200, _FakeButton("left"), True)
        listener._handle_mouse_move(220, 210)
        self.assertTrue(listener.is_drag_active)
        listener._handle_press(_FakeKey(vk=0xFFE4))  # Ctrl_R via X11 keysym
        time.sleep(0.10)
        self.assertTrue(listener.is_holding)
        self.assertEqual(events, ["start", "end", "start"])
        listener.stop()

        # Provider fallback when mouse drag started before Ctrl press & mouse hook missed click
        provider_events = []
        listener_p = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=40,
            mouse_pressed_provider=lambda: True,
            on_hold_start=lambda: provider_events.append("start"),
            on_hold_end=lambda: provider_events.append("end"),
        )
        listener_p._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.09)
        self.assertTrue(listener_p.is_holding)
        self.assertEqual(provider_events, ["start"])
        listener_p.stop()

    def test_size_ring_expansion_requires_active_drag_not_plain_hover(self) -> None:
        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        donut.summon(manual_pinned=True)

        cx = donut.width() / 2.0
        cy = donut.height() / 2.0
        step = 360.0 / float(len(donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        petal_pt = QPointF(cx + 100.0 * math.cos(rad), cy + 100.0 * math.sin(rad))

        # Plain cursor hover (NO active drag) must NOT expand radial size ring
        hover_ev = QMouseEvent(
            QEvent.MouseMove,
            petal_pt,
            Qt.NoButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        donut.mouseMoveEvent(hover_ev)
        self.app.processEvents()
        self.assertFalse(donut.is_drag_active)
        self.assertEqual(donut.radialProgress, 0.0)
        self.assertNotEqual(donut._radial_anim.endValue(), 1.0)
        self.assertIsNone(donut.hovered_segment)
        self.assertEqual(donut.state, DonutState.SUMMONED)

        # Active drag session approaching/hovering DOES expand radial ring & select segment
        donut.set_drag_active(True)
        donut.mouseMoveEvent(hover_ev)
        self.app.processEvents()
        self.assertTrue(donut.is_drag_active)
        self.assertEqual(donut._radial_anim.endValue(), 1.0)
        self.assertIsNotNone(donut.hovered_segment)
        self.assertEqual(donut.hovered_segment.key, "50KB")  # type: ignore[union-attr]

        # Ending active drag collapses cleanly
        donut.set_drag_active(False)
        self.assertFalse(donut.is_drag_active)
        self.assertEqual(donut._radial_anim.endValue(), 0.0)
        self.assertIsNone(donut.hovered_segment)

        # Real file dragEnter / dragLeave expands on drag and collapses when drag leaves
        sample = self.root / "hover_gate.jpg"
        Image.new("RGB", (64, 64), (10, 20, 30)).save(str(sample), "JPEG")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])

        donut.dragEnterEvent(
            QDragEnterEvent(petal_pt.toPoint(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertTrue(donut.is_drag_active)
        self.assertEqual(donut.state, DonutState.HOVER_READY)
        self.assertEqual(donut._radial_anim.endValue(), 1.0)

        donut.dragLeaveEvent(QDragLeaveEvent())
        self.assertFalse(donut.is_drag_active)
        self.assertEqual(donut.state, DonutState.SUMMONED)
        self.assertEqual(donut._radial_anim.endValue(), 0.0)
        donut.hide_overlay()

    def test_manual_summon_donut_toggling_clarity_and_state_sync(self) -> None:
        store = ConfigStore(self.root / "summon_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        # Tooltip and Home drop hint explain manual fallback / testing purpose clearly
        tip = controller.main_window.donut_btn.toolTip().lower()
        hint = controller.main_window.home_drop_card.subtitle_lbl.text().lower()
        self.assertIn("test", tip)
        self.assertIn("fallback", tip)
        self.assertIn("donut", hint)
        self.assertEqual(controller.main_window.donut_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.donut_btn.isChecked())
        self.assertEqual(controller.main_window.home_summon_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.home_summon_btn.isChecked())

        # Toggle ON via GUI button click -> pinned open, button & state synchronized
        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_manual_pinned)
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)
        self.assertEqual(controller.main_window.donut_btn.text(), "Hide SMOL")
        self.assertTrue(controller.main_window.donut_btn.isChecked())
        self.assertEqual(controller.main_window.home_summon_btn.text(), "Hide SMOL")
        self.assertTrue(controller.main_window.home_summon_btn.isChecked())

        # Releasing Ctrl hold while manually pinned must NOT hide the pinned donut
        controller._on_hold_ended()
        self.assertTrue(controller.donut.isVisible())

        # Toggle OFF via GUI button click -> hides cleanly with no orphaned state
        controller.main_window.donut_btn.click()
        self.assertFalse(controller.donut.isVisible())
        self.assertFalse(controller.donut.is_manual_pinned)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertEqual(controller.main_window.donut_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.donut_btn.isChecked())
        self.assertEqual(controller.main_window.home_summon_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.home_summon_btn.isChecked())

        # Clicking Hide SMOL while showing outcome (SUCCESS) must also hide cleanly
        controller.donut.show_outcome(DonutState.SUCCESS, "-30%", "50 KB saved", auto_hide_ms=0)
        self.assertTrue(controller.donut.isVisible())
        controller.main_window.donut_btn.click()
        self.assertFalse(controller.donut.isVisible())
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertEqual(controller.main_window.donut_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.donut_btn.isChecked())

        # Toggling while COMPRESSING must NOT clobber active compression progress
        controller.donut.set_compressing(42, "1 file")
        controller.main_window.donut_btn.click()
        self.assertEqual(controller.donut.state, DonutState.COMPRESSING)
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.main_window.donut_btn.isChecked())
        self.assertEqual(controller.main_window.donut_btn.text(), "Hide SMOL")

        # Platform status banner reports restricted/limited hooks accurately
        caps = PlatformCapabilities(
            platform_name="Linux (X11)",
            is_wayland=False,
            global_hooks_supported=True,
            status_summary="X11 global shortcut & floating donut ready",
        )
        controller.main_window.update_platform_status(
            caps,
            listener_available=False,
            listener_error="pynput unavailable",
        )
        self.assertIn("limited", controller.main_window.status_title.text().lower())
        self.assertIn("pynput unavailable", controller.main_window.status_detail.text())

        # Default close behavior is "ask"
        self.assertEqual(controller.config["close_behavior"], "ask")
        self.assertEqual(controller.main_window.close_behavior_combo.currentData(), "ask")

        # Close-to-tray hides cleanly when tray mode is enabled
        idx_tray = controller.main_window.close_behavior_combo.findData("tray")
        controller.main_window.close_behavior_combo.setCurrentIndex(idx_tray)
        minimized = []
        controller.main_window.minimized_to_tray.connect(lambda: minimized.append(True))
        controller.main_window.set_hide_on_close(True)
        controller.main_window.show()
        controller.main_window.close()
        self.assertFalse(controller.main_window.isVisible())
        self.assertEqual(minimized, [True])
        controller.stop()

    def test_main_window_v4_navigation_home_drop_and_views(self) -> None:
        store = ConfigStore(self.root / "dashboard_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        mw = controller.main_window
        self.assertTrue(hasattr(mw, "home_drop_card"))
        self.assertTrue(mw.home_drop_card.acceptDrops())

        # Left sidebar switches cleanly across all 6 v4.0.0 views
        self.assertEqual(mw.stack.count(), 6)
        for idx in range(6):
            mw._nav_buttons[idx].click()
            self.assertEqual(mw.stack.currentIndex(), idx)

        # Collapsible sidebar toggle collapses & expands cleanly
        self.assertFalse(mw._sidebar_collapsed)
        mw.sidebar_toggle_btn.click()
        self.assertTrue(mw._sidebar_collapsed)
        self.assertFalse(mw.brand_text_widget.isVisibleTo(mw))
        mw.sidebar_toggle_btn.click()
        self.assertFalse(mw._sidebar_collapsed)

        # Inline queue card toggles cleanly on Home
        mw.switch_to_queue_tab()
        self.assertEqual(mw.stack.currentWidget(), mw.home_page)
        self.assertFalse(mw.queue_card.isHidden())
        mw.switch_to_results_tab()
        self.assertTrue(mw.queue_card.isHidden())
        controller.stop()

    def test_trigger_key_drag_repositions_donut_and_preserves_drop_support(self) -> None:
        sample = self.root / "repositioned.jpg"
        rng = random.Random(11)
        im = Image.new("RGB", (600, 400))
        draw = ImageDraw.Draw(im)
        for _ in range(120):
            x0, y0 = rng.randint(0, 520), rng.randint(0, 320)
            draw.rectangle((x0, y0, x0 + 60, y0 + 60), fill=(rng.randint(0, 255), 110, 180))
        im.save(str(sample), "JPEG", quality=92)

        store = ConfigStore(self.root / "reposition_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.isVisible())
        start_pos = controller.donut.pos()

        # Hold Ctrl + left-drag the donut itself to a new screen position
        local_center = QPoint(controller.donut.width() // 2, controller.donut.height() // 2)
        global_start = start_pos + local_center
        drag_delta = QPoint(-95, -70) if (start_pos.x() >= 250 or start_pos.y() >= 120) else QPoint(95, 70)
        global_end = global_start + drag_delta

        press_ev = QMouseEvent(
            QEvent.MouseButtonPress,
            local_center,
            global_start,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.ControlModifier,
        )
        controller.donut.mousePressEvent(press_ev)
        self.assertTrue(controller.donut.is_repositioning)

        move_ev = QMouseEvent(
            QEvent.MouseMove,
            local_center,
            global_end,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.ControlModifier,
        )
        controller.donut.mouseMoveEvent(move_ev)

        release_ev = QMouseEvent(
            QEvent.MouseButtonRelease,
            local_center,
            global_end,
            Qt.LeftButton,
            Qt.NoButton,
            Qt.ControlModifier,
        )
        controller.donut.mouseReleaseEvent(release_ev)
        self.assertFalse(controller.donut.is_repositioning)

        placed = controller.donut.placed_position
        self.assertIsNotNone(placed)
        self.assertNotEqual((start_pos.x(), start_pos.y()), placed)

        # Hide and re-summon -> donut remembers its placed position
        controller.main_window.donut_btn.click()
        self.assertFalse(controller.donut.isVisible())
        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.isVisible())
        self.assertEqual((controller.donut.x(), controller.donut.y()), placed)

        # Dragging a file onto the repositioned donut's radial target still works
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        cx = controller.donut.width() / 2.0
        cy = controller.donut.height() / 2.0
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        drop_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        controller.donut.dragEnterEvent(
            QDragEnterEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        dropped_batches = []
        self._attach_sync_batch(controller, dropped_batches)
        controller.donut.dropEvent(
            QDropEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.app.processEvents()
        self.assertEqual(len(dropped_batches), 1)

        # Resetting position clears saved placement
        controller._reset_donut_position()
        self.assertIsNone(controller.donut.placed_position)
        self.assertIsNone(controller.config.get("donut_position"))
        controller.stop()

    def test_listener_os_state_sync_recovers_missed_drag_and_release(self) -> None:
        events = []
        os_mouse = [False]
        os_key = [True]
        cursor = [(100, 100)]

        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=40,
            mouse_pressed_provider=lambda: os_mouse[0],
            cursor_provider=lambda: cursor[0],
            key_pressed_provider=lambda _tok: os_key[0],
            drag_threshold_px=6.0,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
        )
        listener._running = True
        listener._handle_press(_FakeKey("ctrl_l"), from_os=True)

        # Mouse hook missed ButtonPress while Ctrl was held: sync detects press & drag
        os_mouse[0] = True
        listener._sync_os_state()
        self.assertTrue(listener.is_mouse_held)
        self.assertFalse(listener.is_drag_active)  # Not moved >= 6px yet

        cursor[0] = (120, 108)
        listener._sync_os_state()
        self.assertTrue(listener.is_drag_active)
        time.sleep(0.08)
        self.assertTrue(listener.is_holding)
        self.assertEqual(events, ["start"])

        # Missed ButtonRelease: sync self-heals and fires end
        os_mouse[0] = False
        listener._sync_os_state()
        self.assertFalse(listener.is_mouse_held)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, ["start", "end"])

        # Missed KeyRelease: sync self-heals stuck key
        os_key[0] = False
        listener._sync_os_state()
        self.assertFalse(listener.is_key_held)
        listener.stop()

    def test_tray_activation_toggles_main_window_visibility(self) -> None:
        store = ConfigStore(self.root / "tray_toggle_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        self.assertFalse(controller.main_window.isVisible())

        # Click tray when hidden -> shows and activates main window
        controller._on_tray_activated(QSystemTrayIcon.Trigger)
        self.app.processEvents()
        self.assertTrue(controller.main_window.isVisible())
        self.assertFalse(controller.main_window.isMinimized())
        self.assertTrue(controller.main_window.isActiveWindow())

        # Click tray again when visible & active -> hides main window to tray
        controller._on_tray_activated(QSystemTrayIcon.Trigger)
        self.app.processEvents()
        self.assertFalse(controller.main_window.isVisible())

        # Click tray when minimized -> restores main window
        controller.main_window.showMinimized()
        self.app.processEvents()
        controller._on_tray_activated(QSystemTrayIcon.Trigger)
        self.app.processEvents()
        self.assertTrue(controller.main_window.isVisible())
        self.assertFalse(controller.main_window.isMinimized())

        # Click tray when visible but backgrounded (another window active) -> brings forward
        other_win = QWidget()
        other_win.show()
        other_win.activateWindow()
        self.app.processEvents()
        self.assertFalse(controller.main_window.isActiveWindow())
        controller._on_tray_activated(QSystemTrayIcon.Trigger)
        self.app.processEvents()
        self.assertTrue(controller.main_window.isVisible())
        self.assertTrue(controller.main_window.isActiveWindow())
        other_win.close()

        # Single-instance activation always shows rather than toggling off
        controller.activate_existing_instance()
        self.app.processEvents()
        self.assertTrue(controller.main_window.isVisible())

        # Next tray click hides cleanly again
        controller._on_tray_activated(QSystemTrayIcon.Trigger)
        self.app.processEvents()
        self.assertFalse(controller.main_window.isVisible())
        controller.stop()

    def test_double_click_drag_repositions_summoned_donut_and_preserves_drop(self) -> None:
        sample = self.root / "dblclick_repositioned.jpg"
        rng = random.Random(21)
        im = Image.new("RGB", (600, 400))
        draw = ImageDraw.Draw(im)
        for _ in range(120):
            x0, y0 = rng.randint(0, 520), rng.randint(0, 320)
            draw.rectangle((x0, y0, x0 + 60, y0 + 60), fill=(rng.randint(0, 255), 140, 200))
        im.save(str(sample), "JPEG", quality=92)

        store = ConfigStore(self.root / "dblclick_reposition_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        # Summon via Summon SMOL button
        controller.main_window.home_summon_btn.click()
        self.assertTrue(controller.donut.isVisible())
        start_pos = controller.donut.pos()

        # Double-click + hold and drag on second click (without any trigger key held)
        local_center = QPoint(controller.donut.width() // 2, controller.donut.height() // 2)
        global_start = start_pos + local_center
        drag_delta = QPoint(-110, -80) if (start_pos.x() >= 250 or start_pos.y() >= 120) else QPoint(110, 80)
        global_mid = global_start + QPoint(drag_delta.x() // 2, drag_delta.y() // 2)
        global_end = global_start + drag_delta

        dbl_ev = QMouseEvent(
            QEvent.MouseButtonDblClick,
            local_center,
            global_start,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        controller.donut.mouseDoubleClickEvent(dbl_ev)
        self.assertTrue(controller.donut.is_repositioning)

        # Even if a synthetic/platform press follows double-click, drag remains active
        press_ev = QMouseEvent(
            QEvent.MouseButtonPress,
            local_center,
            global_start,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        controller.donut.mousePressEvent(press_ev)
        self.assertTrue(controller.donut.is_repositioning)

        move_ev1 = QMouseEvent(
            QEvent.MouseMove,
            local_center,
            global_mid,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        controller.donut.mouseMoveEvent(move_ev1)

        move_ev2 = QMouseEvent(
            QEvent.MouseMove,
            local_center,
            global_end,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        controller.donut.mouseMoveEvent(move_ev2)

        release_ev = QMouseEvent(
            QEvent.MouseButtonRelease,
            local_center,
            global_end,
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        controller.donut.mouseReleaseEvent(release_ev)
        self.assertFalse(controller.donut.is_repositioning)
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)

        placed = controller.donut.placed_position
        self.assertIsNotNone(placed)
        self.assertNotEqual((start_pos.x(), start_pos.y()), placed)
        self.assertEqual(controller.config.get("donut_position"), [int(placed[0]), int(placed[1])])

        # Subsequent file drag-and-drop onto radial option works cleanly at new position
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        cx = controller.donut.width() / 2.0
        cy = controller.donut.height() / 2.0
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        drop_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        controller.donut.dragEnterEvent(
            QDragEnterEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        dropped_batches = []
        self._attach_sync_batch(controller, dropped_batches)
        controller.donut.dropEvent(
            QDropEvent(drop_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.app.processEvents()
        self.assertEqual(len(dropped_batches), 1)
        controller.stop()

    def test_repositioning_starts_on_second_click_without_third_click(self) -> None:
        store = ConfigStore(self.root / "second_click_reposition_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        controller.main_window.home_summon_btn.click()
        self.assertTrue(controller.donut.isVisible())
        start_pos = controller.donut.pos()

        local_center = QPoint(controller.donut.width() // 2, controller.donut.height() // 2)
        global_start = start_pos + local_center
        global_second_click = global_start + QPoint(4, 3)
        drag_delta = QPoint(-95, -70) if (start_pos.x() >= 250 or start_pos.y() >= 120) else QPoint(95, 70)
        global_drag = global_second_click + drag_delta

        # First click (press + release): must NOT start repositioning
        controller.donut.mousePressEvent(
            QMouseEvent(
                QEvent.MouseButtonPress,
                local_center,
                global_start,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
        )
        self.assertFalse(controller.donut.is_repositioning)
        controller.donut.mouseReleaseEvent(
            QMouseEvent(
                QEvent.MouseButtonRelease,
                local_center,
                global_start,
                Qt.LeftButton,
                Qt.NoButton,
                Qt.NoModifier,
            )
        )
        self.assertFalse(controller.donut.is_repositioning)

        # Second click (press + optional Qt DblClick + hold & move): starts immediately on 2nd click
        controller.donut.mousePressEvent(
            QMouseEvent(
                QEvent.MouseButtonPress,
                local_center,
                global_second_click,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
        )
        self.assertTrue(controller.donut.is_repositioning)

        controller.donut.mouseDoubleClickEvent(
            QMouseEvent(
                QEvent.MouseButtonDblClick,
                local_center,
                global_second_click,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
        )
        self.assertTrue(controller.donut.is_repositioning)

        controller.donut.mouseMoveEvent(
            QMouseEvent(
                QEvent.MouseMove,
                local_center,
                global_drag,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
        )
        placed = controller.donut.placed_position
        self.assertIsNotNone(placed)
        self.assertNotEqual((start_pos.x(), start_pos.y()), placed)

        controller.donut.mouseReleaseEvent(
            QMouseEvent(
                QEvent.MouseButtonRelease,
                local_center,
                global_drag,
                Qt.LeftButton,
                Qt.NoButton,
                Qt.NoModifier,
            )
        )
        self.assertFalse(controller.donut.is_repositioning)
        self.assertEqual(controller.config.get("donut_position"), [int(placed[0]), int(placed[1])])
        controller.stop()

    def test_second_click_reposition_tracks_via_tick_and_release_window(self) -> None:
        from smol.platform.base import PlatformCapabilities, PlatformHooksBase

        cursor_state = {"pos": (300, 300), "pressed": False}

        class _FakeHooks(PlatformHooksBase):
            def get_cursor_position(self):
                return cursor_state["pos"]

            def is_left_mouse_pressed(self) -> bool:
                return cursor_state["pressed"]

            def is_key_pressed(self, key_token: str):
                return False

            def is_wayland(self) -> bool:
                return False

            def get_capabilities(self) -> PlatformCapabilities:
                return PlatformCapabilities(
                    platform_name="Linux (Test)",
                    is_wayland=False,
                    global_hooks_supported=False,
                    transparency_supported=True,
                )

        store = ConfigStore(self.root / "tick_reposition_cfg.json")
        controller = AppController(self.app, config_store=store, platform_hooks=_FakeHooks())
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        controller.main_window.home_summon_btn.click()
        self.assertTrue(controller.donut.isVisible())
        start_pos = controller.donut.pos()

        local_center = QPoint(controller.donut.width() // 2, controller.donut.height() // 2)
        global_start = start_pos + local_center
        cursor_state["pos"] = (global_start.x(), global_start.y())

        # Unrelated single clicks far apart in time must not trigger repositioning
        QApplication.sendEvent(
            controller.donut,
            QMouseEvent(
                QEvent.MouseButtonPress,
                local_center,
                global_start,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            ),
        )
        QApplication.sendEvent(
            controller.donut,
            QMouseEvent(
                QEvent.MouseButtonRelease,
                local_center,
                global_start,
                Qt.LeftButton,
                Qt.NoButton,
                Qt.NoModifier,
            ),
        )
        self.assertFalse(controller.donut.is_repositioning)

        # Simulate a slightly long 1st click (press 520ms ago, release 250ms ago)
        now = time.monotonic()
        controller.donut._last_left_press_time = now - 0.52
        controller.donut._last_left_release_time = now - 0.25

        # Second click press + hold on second click immediately starts repositioning
        cursor_state["pressed"] = True
        QApplication.sendEvent(
            controller.donut,
            QMouseEvent(
                QEvent.MouseButtonPress,
                local_center,
                global_start + QPoint(6, -5),
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            ),
        )
        self.assertTrue(controller.donut.is_repositioning)

        # Even without mouseMoveEvent, 60fps _on_tick tracks pointer movement smoothly
        tick_delta = (-120, -85) if (start_pos.x() >= 250 or start_pos.y() >= 120) else (120, 85)
        cursor_state["pos"] = (global_start.x() + tick_delta[0], global_start.y() + tick_delta[1])
        controller.donut._on_tick()
        placed = controller.donut.placed_position
        self.assertIsNotNone(placed)
        self.assertNotEqual((start_pos.x(), start_pos.y()), placed)

        # Releasing the mouse button finalizes repositioning and persists donut_position
        cursor_state["pressed"] = False
        controller.donut._on_tick()
        self.assertFalse(controller.donut.is_repositioning)
        self.assertEqual(controller.config.get("donut_position"), [int(placed[0]), int(placed[1])])
        controller.stop()

    def test_natural_two_click_drag_and_transparent_mask_passthrough(self) -> None:
        store = ConfigStore(self.root / "mask_and_2click_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        controller.main_window.home_summon_btn.click()
        donut = controller.donut
        self.assertTrue(donut.isVisible())

        cx, cy = donut._core_center()
        core_pt = QPoint(int(round(cx)), int(round(cy)))
        outside_pt = QPoint(int(round(cx + 120.0)), int(round(cy + 10.0)))

        # Transparent area outside visible donut must NOT be in the hit mask or accept clicks
        self.assertTrue(donut.mask().contains(core_pt))
        self.assertFalse(donut.mask().contains(outside_pt))

        outside_ev = QMouseEvent(
            QEvent.MouseButtonPress,
            outside_pt,
            donut.pos() + outside_pt,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        donut.mousePressEvent(outside_ev)
        self.assertFalse(outside_ev.isAccepted())
        self.assertFalse(donut.is_repositioning)
        self.assertIsNone(donut._last_left_press_time)

        # First click inside visible core + natural 600ms pause + slight 32px drift -> 2nd click drags
        global_c1 = donut.pos() + core_pt
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt, global_c1, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, core_pt, global_c1, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_repositioning)

        now = time.monotonic()
        donut._last_left_press_time = now - 0.72
        donut._last_left_release_time = now - 0.60

        second_local = core_pt + QPoint(28, -14)
        global_c2 = donut.pos() + second_local
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, second_local, global_c2, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertTrue(donut.is_repositioning)
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, second_local, global_c2, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_repositioning)
        controller.stop()

    def test_near_edge_and_corner_sponge_wing_layout(self) -> None:
        store = ConfigStore(self.root / "edge_sponge_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        donut = controller.donut
        donut.summon(manual_pinned=True)

        # Place donut core right against left wall (screen x=62, y=300)
        half = donut._CANVAS_SIZE / 2.0
        wx, wy, ox, oy = donut._layout_for_screen_center(62.0, 300.0)
        donut.set_placed_position(int(round(wx)), int(round(wy)), core_offset=(int(round(ox)), int(round(oy))))
        core_gx = donut.x() + half + donut._core_offset_x
        self.assertLess(core_gx, 80.0)

        donut.set_drag_active(True)
        donut._radial_progress = 1.0
        donut._branch_open = True
        donut._branch_progress = 1.0
        primaries, branches, is_free = donut._compute_petal_geometries()
        self.assertFalse(is_free)
        self.assertEqual(len(primaries), len(donut.segments))
        self.assertGreaterEqual(len(branches), 2)

        cx, cy = donut._core_center()
        for g in primaries + branches:
            mid_rad = math.radians(g.mid_cw_deg - 90.0)
            r_mid = (g.r_in + g.r_out) / 2.0
            px = cx + r_mid * math.cos(mid_rad)
            py = cy + r_mid * math.sin(mid_rad)
            self.assertGreaterEqual(px, 0.0)
            self.assertLessEqual(px, float(donut.width()))
            self.assertGreaterEqual(py, 0.0)
            self.assertLessEqual(py, float(donut.height()))
            picked = donut.select_segment_at(px, py)
            self.assertIsNotNone(picked)
            self.assertEqual(picked.key, g.segment.key)  # type: ignore[union-attr]

        # Corner placement (62, 62): two-tier sponge arrangement keeps all options inside canvas
        c_wx, c_wy, c_ox, c_oy = donut._layout_for_screen_center(62.0, 62.0)
        donut.set_placed_position(int(round(c_wx)), int(round(c_wy)), core_offset=(int(round(c_ox)), int(round(c_oy))))
        c_primaries, c_branches, c_free = donut._compute_petal_geometries()
        self.assertFalse(c_free)
        self.assertEqual(len(c_primaries), len(donut.segments))
        cx2, cy2 = donut._core_center()
        for g in c_primaries + c_branches:
            mid_rad = math.radians(g.mid_cw_deg - 90.0)
            r_mid = (g.r_in + g.r_out) / 2.0
            px = cx2 + r_mid * math.cos(mid_rad)
            py = cy2 + r_mid * math.sin(mid_rad)
            self.assertGreaterEqual(px, 0.0)
            self.assertLessEqual(px, float(donut.width()))
            self.assertGreaterEqual(py, 0.0)
            self.assertLessEqual(py, float(donut.height()))
        donut.repaint()
        controller.stop()

    def test_trigger_key_release_after_drop_before_drop_and_custom_prompt_flow(self) -> None:
        sample = self.root / "release_flow.jpg"
        rng = random.Random(33)
        im = Image.new("RGB", (1400, 1000))
        draw = ImageDraw.Draw(im)
        for _ in range(450):
            x0, y0 = rng.randint(0, 1300), rng.randint(0, 900)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), rng.randint(0, 255), 110))
        im.save(str(sample), "JPEG", quality=98)
        self.assertGreater(sample.stat().st_size, 100 * 1000)

        store = ConfigStore(self.root / "release_flow_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        controller.key_listener.set_dwell_ms(20)

        # 1) Empty Ctrl+drag without files never displays visible donut; releasing Ctrl hides catcher immediately
        controller.key_listener.set_mouse_pressed(True)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        deadline = time.monotonic() + 0.5
        while not controller.donut.is_waiting_for_drag and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertTrue(controller.donut.isVisible())

        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        controller.key_listener.set_mouse_pressed(False)

        # 1b) After a real file drag enters, releasing trigger key BEFORE dropping -> donut hides cleanly
        cx, cy = controller.donut._core_center()
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        petal_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])

        controller.key_listener.set_mouse_pressed(True)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        deadline = time.monotonic() + 0.5
        while not controller.donut.is_waiting_for_drag and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()
        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)

        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        loop_hide = QEventLoop()
        QTimer.singleShot(520, loop_hide.quit)
        loop_hide.exec_()
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        controller.key_listener.set_mouse_pressed(False)

        # 2) Drop onto 50KB and IMMEDIATELY release trigger key -> compression completes cleanly
        controller.key_listener.set_mouse_pressed(True)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        deadline = time.monotonic() + 0.5
        while not controller.donut.is_waiting_for_drag and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()
        self.assertTrue(controller.donut.is_waiting_for_drag)

        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(controller.donut.is_overlay_visible)
        done_jobs = []
        self._attach_sync_batch(controller, done_jobs)
        controller.donut.dropEvent(QDropEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        # Release Ctrl + mouse immediately after dropping
        controller.key_listener.set_mouse_pressed(False)
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        self.assertEqual(len(done_jobs), 1)
        self.assertLessEqual(done_jobs[0].compressed_size, 50 * 1000)

        # 3) Drop onto unconfigured Custom, immediately release trigger key -> dialog stays open & compresses
        controller.donut.summon(manual_pinned=False)
        n = len(controller.donut.segments)
        parent_mid = (n - 1) * step + step / 2.0
        parent_pt = QPoint(
            int(round(cx + 95.0 * math.cos(math.radians(parent_mid - 90.0)))),
            int(round(cy + 95.0 * math.sin(math.radians(parent_mid - 90.0)))),
        )
        custom_pt = QPoint(
            int(round(cx + 155.0 * math.cos(math.radians((parent_mid + 22.0) - 90.0)))),
            int(round(cy + 155.0 * math.sin(math.radians((parent_mid + 22.0) - 90.0)))),
        )
        controller.donut.dragEnterEvent(QDragEnterEvent(parent_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        controller.donut.dragMoveEvent(QDragMoveEvent(custom_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))

        custom_jobs = []
        loop_custom = QEventLoop()
        self._attach_sync_batch(controller, custom_jobs)
        controller.batch_completed.connect(lambda _j: loop_custom.quit())

        custom_errors: list = []

        def _fill_and_accept_custom():
            try:
                dlg = controller.donut._custom_dialog
                if dlg is not None:
                    dlg.value_spin.setValue(85.0)
                    idx = dlg.unit_combo.findText("KB")
                    if idx >= 0:
                        dlg.unit_combo.setCurrentIndex(idx)
                    dlg.accept()
                else:
                    QTimer.singleShot(25, _fill_and_accept_custom)
            except BaseException as exc:
                custom_errors.append(exc)
                if controller.donut._custom_dialog is not None:
                    controller.donut._custom_dialog.reject()

        def _watchdog_custom():
            if controller.donut._custom_dialog is not None:
                custom_errors.append(TimeoutError("CustomTargetDialog did not close in time"))
                controller.donut._custom_dialog.reject()

        controller.donut.dropEvent(QDropEvent(custom_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(controller.donut.is_awaiting_custom_input)
        # Releasing trigger key & hover grace MUST NOT cancel Custom input
        controller._on_hold_ended()
        self.assertTrue(controller.donut.is_awaiting_custom_input)
        QTimer.singleShot(25, _fill_and_accept_custom)
        QTimer.singleShot(4000, _watchdog_custom)
        QTimer.singleShot(5000, loop_custom.quit)
        loop_custom.exec_()
        if custom_errors:
            raise custom_errors[0]

        self.assertEqual(len(custom_jobs), 1)
        self.assertEqual(custom_jobs[0].output_path.name, "release_flow_85KB.jpg")
        self.assertLessEqual(custom_jobs[0].compressed_size, 85 * 1000)
        controller.stop()

    def test_trigger_key_drag_always_spawns_at_current_cursor_after_gui_summon_and_hide(self) -> None:
        from smol.platform.base import PlatformCapabilities, PlatformHooksBase

        cursor_state = {"pos": (520, 360)}

        class _CursorHooks(PlatformHooksBase):
            def get_cursor_position(self):
                return cursor_state["pos"]

            def is_left_mouse_pressed(self) -> bool:
                return False

            def is_key_pressed(self, key_token: str):
                return False

            def is_wayland(self) -> bool:
                return False

            def get_capabilities(self) -> PlatformCapabilities:
                return PlatformCapabilities(
                    platform_name="Linux (Test)",
                    is_wayland=False,
                    global_hooks_supported=False,
                    transparency_supported=True,
                )

        store = ConfigStore(self.root / "cursor_spawn_cfg.json")
        controller = AppController(self.app, config_store=store, platform_hooks=_CursorHooks())
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        # Summon from GUI, park donut at a custom position, then hide via GUI
        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.isVisible())
        half = controller.donut.width() // 2
        parked_cx, parked_cy = 520, 370
        controller.donut.set_placed_position(parked_cx - half, parked_cy - half)
        controller._on_donut_position_changed(parked_cx - half, parked_cy - half)
        parked_origin = (controller.donut.x(), controller.donut.y())
        self.assertEqual(parked_origin, (parked_cx - half, parked_cy - half))

        controller.main_window.donut_btn.click()
        self.assertFalse(controller.donut.isVisible())

        # Subsequent trigger key + drag MUST arm at current cursor, NOT parked position, and stay invisible until files enter
        cursor_state["pos"] = (320, 260)
        controller._on_hold_started()
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertFalse(controller.donut.is_manual_pinned)
        self.assertEqual((controller.donut.x() + half, controller.donut.y() + half), (320, 260))
        self.assertNotEqual((controller.donut.x(), controller.donut.y()), parked_origin)

        # Once a real file drag enters, donut reveals at the anchored cursor spot
        sample = self.root / "cursor_spawn_file.jpg"
        Image.new("RGB", (64, 64), (10, 40, 80)).save(str(sample), "JPEG")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        controller.donut.dragEnterEvent(
            QDragEnterEvent(QPoint(half, half), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertEqual((controller.donut.x() + half, controller.donut.y() + half), (320, 260))

        # Trigger-key donut MUST stay anchored at its initial spawn spot while trigger key is held
        cursor_state["pos"] = (480, 350)
        for _ in range(5):
            controller.donut._on_tick()
        self.assertEqual((controller.donut.x() + half, controller.donut.y() + half), (320, 260))

        # Even if an outcome badge was still visible at an old spot, new trigger-key summon moves to cursor
        controller.donut.show_outcome(DonutState.SUCCESS, "-40%", "20 KB saved", auto_hide_ms=0)
        cursor_state["pos"] = (280, 240)
        controller._on_hold_started()
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertEqual((controller.donut.x() + half, controller.donut.y() + half), (280, 240))
        controller.donut.dragEnterEvent(
            QDragEnterEvent(QPoint(half, half), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertEqual((controller.donut.x() + half, controller.donut.y() + half), (280, 240))

        # Hiding and re-summoning from GUI still restores the parked GUI position
        controller.donut.hide_overlay()
        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.is_manual_pinned)
        self.assertEqual((controller.donut.x(), controller.donut.y()), parked_origin)
        controller.stop()

    def test_trigger_key_drag_stays_anchored_and_supports_release_or_drop(self) -> None:
        from smol.platform.base import PlatformCapabilities, PlatformHooksBase

        sample = self.root / "anchored_drop.jpg"
        rng = random.Random(55)
        im = Image.new("RGB", (900, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(260):
            x0, y0 = rng.randint(0, 800), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 95, 185))
        im.save(str(sample), "JPEG", quality=96)

        input_state = {"pos": (310, 250), "mouse": False, "key": False}

        class _AnchoredHooks(PlatformHooksBase):
            def get_cursor_position(self):
                return input_state["pos"]

            def is_left_mouse_pressed(self) -> bool:
                return input_state["mouse"]

            def is_key_pressed(self, key_token: str):
                return input_state["key"]

            def is_wayland(self) -> bool:
                return False

            def get_capabilities(self) -> PlatformCapabilities:
                return PlatformCapabilities(
                    platform_name="Linux (Test)",
                    is_wayland=False,
                    global_hooks_supported=False,
                    transparency_supported=True,
                )

        store = ConfigStore(self.root / "anchored_cfg.json")
        controller = AppController(self.app, config_store=store, platform_hooks=_AnchoredHooks())
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        controller.key_listener.set_dwell_ms(20)
        half = controller.donut.width() // 2

        # 1) Trigger key + drag arms invisible drop-catcher at exact instant cursor spot and keeps it stationary
        input_state["pos"] = (310, 250)
        input_state["mouse"] = True
        input_state["key"] = True
        controller.key_listener.set_mouse_pressed(True, pos=(310, 250), require_move=False)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.10)
        self.app.processEvents()

        self.assertTrue(controller.key_listener.is_holding)
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        initial_origin = (controller.donut.x(), controller.donut.y())
        self.assertEqual((initial_origin[0] + half, initial_origin[1] + half), (310, 250))

        # Moving cursor far away while holding Ctrl + mouse MUST NOT move or chase cursor
        input_state["pos"] = (560, 410)
        for _ in range(10):
            controller.donut._on_tick()
            self.app.processEvents()
        self.assertEqual((controller.donut.x(), controller.donut.y()), initial_origin)

        # Duplicate hold signal while already waiting keeps catcher anchored and invisible
        controller._on_hold_started()
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual((controller.donut.x(), controller.donut.y()), initial_origin)

        # Hovering onto donut with real file reveals it, and leaving while Ctrl stays held keeps it anchored
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        cx, cy = controller.donut._core_center()
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        petal_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        controller.donut.dragLeaveEvent(QDragLeaveEvent())
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)

        input_state["pos"] = (620, 460)
        for _ in range(6):
            controller.donut._on_tick()
        self.assertEqual((controller.donut.x(), controller.donut.y()), initial_origin)

        # Releasing trigger key before dropping dismisses the anchored donut cleanly
        input_state["key"] = False
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        loop_hide = QEventLoop()
        QTimer.singleShot(260, loop_hide.quit)
        loop_hide.exec_()
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        input_state["mouse"] = False
        controller.key_listener.set_mouse_pressed(False)

        # 2) New trigger key + drag spawns at new instant cursor, stays anchored, and accepts drop
        input_state["pos"] = (355, 290)
        input_state["mouse"] = True
        input_state["key"] = True
        controller.key_listener.set_mouse_pressed(True, pos=(355, 290), require_move=False)
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        time.sleep(0.10)
        self.app.processEvents()

        second_origin = (controller.donut.x(), controller.donut.y())
        self.assertEqual((second_origin[0] + half, second_origin[1] + half), (355, 290))

        input_state["pos"] = (510, 390)
        for _ in range(6):
            controller.donut._on_tick()
        self.assertEqual((controller.donut.x(), controller.donut.y()), second_origin)

        controller.donut.dragEnterEvent(QDragEnterEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        jobs = []
        self._attach_sync_batch(controller, jobs)
        controller.donut.dropEvent(QDropEvent(petal_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        input_state["mouse"] = False
        input_state["key"] = False
        controller.key_listener.set_mouse_pressed(False)
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        self.assertEqual((controller.donut.x(), controller.donut.y()), second_origin)
        self.assertEqual(len(jobs), 1)
        self.assertLessEqual(jobs[0].compressed_size, 50 * 1000)
        self.assertEqual((controller.donut.x(), controller.donut.y()), second_origin)
        controller.stop()

    def test_forgiving_two_click_drag_timing_and_movement_buffer(self) -> None:
        store = ConfigStore(self.root / "forgiving_2click_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        controller.main_window.home_summon_btn.click()
        donut = controller.donut
        self.assertTrue(donut.isVisible())
        start_pos = donut.pos()

        cx, cy = donut._core_center()
        core_pt = QPoint(int(round(cx)), int(round(cy)))
        global_c1 = start_pos + core_pt

        # First click (press + release)
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt, global_c1, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, core_pt, global_c1, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_repositioning)

        # Normal human pause (1.65s since 1st press, 1.45s since 1st release) + 65px drift
        now = time.monotonic()
        donut._last_left_press_time = now - 1.65
        donut._last_left_release_time = now - 1.45

        second_local = core_pt + QPoint(40, 32)
        global_c2 = start_pos + second_local
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, second_local, global_c2, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        # Must start repositioning immediately on 2nd click without requiring a 3rd click
        self.assertTrue(donut.is_repositioning)

        drag_delta = QPoint(-90, -60) if (start_pos.x() >= 250 or start_pos.y() >= 120) else QPoint(90, 60)
        global_end = global_c2 + drag_delta
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, second_local, global_end, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, second_local, global_end, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_repositioning)
        self.assertIsNotNone(donut.placed_position)
        self.assertNotEqual((start_pos.x(), start_pos.y()), donut.placed_position)
        controller.stop()

    def test_gui_summoned_donut_stays_alive_on_cancel_and_outcome(self) -> None:
        sample = self.root / "gui_keep_alive.jpg"
        rng = random.Random(41)
        im = Image.new("RGB", (800, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(200):
            x0, y0 = rng.randint(0, 700), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 120, 180))
        im.save(str(sample), "JPEG", quality=95)

        store = ConfigStore(self.root / "gui_keep_alive_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        cancels = []
        controller.donut.cancel_requested.connect(lambda: cancels.append(True))

        # Summon from GUI
        controller.main_window.donut_btn.click()
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_manual_pinned)

        cx, cy = controller.donut._core_center()
        center_pt = QPoint(int(round(cx)), int(round(cy)))
        outside_pt = QPoint(6, 6)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])

        # 1) Drag file to center cancel -> must NOT disappear
        controller.donut.dragEnterEvent(QDragEnterEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        controller.donut.dropEvent(QDropEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()
        self.assertEqual(cancels, [])
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_manual_pinned)
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)
        self.assertFalse(controller.donut.is_drag_active)

        # 2) Drag file outside petals -> also stays alive
        controller.donut.dragEnterEvent(QDragEnterEvent(outside_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        controller.donut.dropEvent(QDropEvent(outside_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_manual_pinned)
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)

        # 3) After outcome timer expires on GUI-summoned donut, it returns to SUMMONED ready for next drag
        controller.donut.show_outcome(DonutState.SUCCESS, "-45%", "40 KB saved", auto_hide_ms=40)
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec_()
        self.assertTrue(controller.donut.isVisible())
        self.assertTrue(controller.donut.is_manual_pinned)
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)
        controller.stop()

    def test_drag_to_action_radial_wings_and_drag_past_handoff_to_reposition(self) -> None:
        store = ConfigStore(self.root / "action_wings_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)

        settings_calls = []
        quit_calls = []
        controller.donut.settings_requested.connect(lambda: settings_calls.append(True))
        controller.donut.quit_requested.disconnect(controller.quit_application)
        controller.donut.quit_requested.connect(lambda: quit_calls.append(True))

        controller.main_window.donut_btn.click()
        donut = controller.donut
        self.assertTrue(donut.isVisible())

        cx, cy = donut._core_center()
        core_pt = QPoint(int(round(cx)), int(round(cy)))
        start_pos = donut.pos()
        global_core = start_pos + core_pt

        # Press on core -> move slightly (>8px) -> opens compact action wings, no label revealed yet
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt, global_core, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, core_pt + QPoint(0, -14), global_core + QPoint(0, -14), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertTrue(donut.is_action_drag_active)
        self.assertIsNone(donut.hovered_action_wing)
        self.assertEqual(donut._status_title, "Actions")

        # Drag onto each wing and verify hover reveals its action name; release triggers action
        wings, is_free, full_wing_r = donut._compute_action_wing_geometries()
        self.assertTrue(is_free)
        self.assertEqual([w.wing.key for w in wings], ["settings", "hide", "quit"])

        # Hover & release on "settings" (index 0, top) -> opens real PreferencesView and closes cleanly
        w_set = wings[0]
        r_mid = (w_set.r_in + w_set.r_out) / 2.0
        rad_set = math.radians(w_set.mid_cw_deg - 90.0)
        set_local = QPoint(int(round(cx + r_mid * math.cos(rad_set))), int(round(cy + r_mid * math.sin(rad_set))))
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, set_local, start_pos + set_local, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertIsNotNone(donut.hovered_action_wing)
        self.assertEqual(donut.hovered_action_wing.key, "settings")  # type: ignore[union-attr]
        self.assertEqual(donut._status_title, "Settings")
        donut._action_progress = 1.0
        donut.repaint()

        prefs_opened = []
        prefs_errors: list = []

        def _close_prefs_if_open() -> None:
            try:
                dlg = controller._active_preferences
                if dlg is not None:
                    prefs_opened.append(True)
                    dlg.reject()
                else:
                    QTimer.singleShot(20, _close_prefs_if_open)
            except BaseException as exc:
                prefs_errors.append(exc)
                if controller._active_preferences is not None:
                    controller._active_preferences.reject()

        def _watchdog_prefs() -> None:
            if controller._active_preferences is not None:
                prefs_errors.append(TimeoutError("PreferencesView did not close in time"))
                controller._active_preferences.reject()

        QTimer.singleShot(20, _close_prefs_if_open)
        QTimer.singleShot(4000, _watchdog_prefs)
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, set_local, start_pos + set_local, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        if prefs_errors:
            raise prefs_errors[0]
        self.assertEqual(settings_calls, [True])
        self.assertEqual(prefs_opened, [True])
        self.assertFalse(donut.is_action_drag_active)
        self.assertTrue(donut.isVisible())

        # Drag onto "quit" wing and release
        donut._last_left_press_time = None
        donut._last_left_release_time = None
        w_quit = wings[2]
        rad_quit = math.radians(w_quit.mid_cw_deg - 90.0)
        quit_local = QPoint(int(round(cx + r_mid * math.cos(rad_quit))), int(round(cy + r_mid * math.sin(rad_quit))))
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt, global_core, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, quit_local, start_pos + quit_local, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertEqual(donut.hovered_action_wing.key, "quit")  # type: ignore[union-attr]
        self.assertEqual(donut._status_title, "Quit SMOL")
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, quit_local, start_pos + quit_local, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertEqual(quit_calls, [True])

        # Drag onto "hide" wing and release -> hides donut cleanly
        donut._last_left_press_time = None
        donut._last_left_release_time = None
        w_hide = wings[1]
        rad_hide = math.radians(w_hide.mid_cw_deg - 90.0)
        hide_local = QPoint(int(round(cx + r_mid * math.cos(rad_hide))), int(round(cy + r_mid * math.sin(rad_hide))))
        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt, global_core, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, hide_local, start_pos + hide_local, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertEqual(donut.hovered_action_wing.key, "hide")  # type: ignore[union-attr]
        self.assertEqual(donut._status_title, "Hide SMOL")
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, hide_local, start_pos + hide_local, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.isVisible())
        self.assertEqual(donut.state, DonutState.IDLE)

        # Re-summon, start drag into wings, then drag FURTHER PAST wings -> smooth handoff to reposition
        controller.main_window.donut_btn.click()
        self.assertTrue(donut.isVisible())
        start_pos2 = donut.pos()
        cx2, cy2 = donut._core_center()
        core_pt2 = QPoint(int(round(cx2)), int(round(cy2)))
        global_core2 = start_pos2 + core_pt2

        donut.mousePressEvent(
            QMouseEvent(QEvent.MouseButtonPress, core_pt2, global_core2, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        # First inside wing band
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, core_pt2 + QPoint(0, -75), global_core2 + QPoint(0, -75), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertTrue(donut.is_action_drag_active)
        self.assertFalse(donut.is_repositioning)

        # Drag further past wings (> full_wing_r + handoff pad) on same drag gesture
        handoff_dir = -1 if (start_pos2.x() >= 250 or start_pos2.y() >= 120) else 1
        past_offset = QPoint(int(round(handoff_dir * (full_wing_r + 55.0))), handoff_dir * 40)
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, core_pt2 + past_offset, global_core2 + past_offset, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_action_drag_active)
        self.assertTrue(donut.is_repositioning)

        # Continue dragging and release to place
        final_offset = past_offset + QPoint(handoff_dir * 65, handoff_dir * 50)
        donut.mouseMoveEvent(
            QMouseEvent(QEvent.MouseMove, core_pt2 + final_offset, global_core2 + final_offset, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        )
        donut.mouseReleaseEvent(
            QMouseEvent(QEvent.MouseButtonRelease, core_pt2 + final_offset, global_core2 + final_offset, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        )
        self.assertFalse(donut.is_repositioning)
        self.assertIsNotNone(donut.placed_position)
        self.assertNotEqual((start_pos2.x(), start_pos2.y()), donut.placed_position)

        # Edge/sponge adaptation for action wings near wall & corner
        donut._simulated_rooms = (55.0, 260.0, 220.0, 220.0)
        edge_wings, edge_free, _ = donut._compute_action_wing_geometries()
        self.assertFalse(edge_free)
        self.assertEqual(len(edge_wings), 3)
        for w_g in edge_wings:
            mid_rad = math.radians(w_g.mid_cw_deg - 90.0)
            px = cx2 + ((w_g.r_in + w_g.r_out) / 2.0) * math.cos(mid_rad)
            py = cy2 + ((w_g.r_in + w_g.r_out) / 2.0) * math.sin(mid_rad)
            picked = donut.select_action_wing_at(px, py)
            self.assertIsNotNone(picked)
            self.assertEqual(picked.key, w_g.wing.key)  # type: ignore[union-attr]
        donut._simulated_rooms = None
        controller.stop()

    def test_donut_size_adjustment_and_live_folded_expanded_preview_in_settings(self) -> None:
        store = ConfigStore(self.root / "donut_size_cfg.json")
        cfg = store.load()

        prefs = PreferencesView(cfg)
        self._register_widget_cleanup(prefs)
        self.assertEqual(prefs.donut_size_slider.value(), 100)
        self.assertEqual(prefs.folded_preview.size_scale, 1.0)
        self.assertEqual(prefs.expanded_preview.size_scale, 1.0)

        # Resize slider to 135% -> both folded and expanded live previews update immediately
        prefs.donut_size_slider.setValue(135)
        self.assertIn("135%", prefs.donut_size_label.text())
        self.assertEqual(prefs.folded_preview.size_scale, 1.35)
        self.assertEqual(prefs.expanded_preview.size_scale, 1.35)

        # Verify folded & expanded previews render cleanly across Center, Edge, and Corner sponge modes
        prefs.folded_preview.resize(200, 250)
        prefs.expanded_preview.resize(300, 250)
        prefs.folded_preview.grab()

        for placement in ("center", "edge", "corner"):
            prefs._preview_place_buttons[placement].click()
            self.assertEqual(prefs.expanded_preview.placement, placement)
            for wing_kind in ("size", "actions"):
                prefs._preview_wing_buttons[wing_kind].click()
                self.assertEqual(prefs.expanded_preview.wing_kind, wing_kind)
                prefs.expanded_preview.grab()
                if wing_kind == "size":
                    primaries, _, is_free = prefs.expanded_preview._renderer._compute_petal_geometries()
                    self.assertEqual(len(primaries), 6)
                    self.assertEqual(is_free, placement == "center")
                else:
                    wings, is_free, _ = prefs.expanded_preview._renderer._compute_action_wing_geometries()
                    self.assertEqual(len(wings), 3)
                    self.assertEqual(is_free, placement == "center")

        updated_cfg = prefs.updated_config()
        self.assertEqual(updated_cfg["donut_scale"], 1.35)

        # Applying config to AppController resizes the live DonutOverlay cleanly
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        controller._apply_updated_config(updated_cfg)
        self.assertEqual(controller.donut.size_scale, 1.35)
        expected_canvas = int(round(440 * 1.35))
        self.assertEqual(controller.donut.width(), expected_canvas)
        self.assertEqual(controller.main_window.donut_size_spin.value(), 135)

        controller.donut.summon(manual_pinned=True)
        cx, cy = controller.donut._core_center()
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        scaled_r = 100.0 * 1.35
        picked = controller.donut.select_segment_at(cx + scaled_r * math.cos(rad), cy + scaled_r * math.sin(rad))
        self.assertIsNotNone(picked)
        self.assertEqual(picked.key, "50KB")  # type: ignore[union-attr]
        controller.stop()

    def test_action_wing_text_wrapping_is_stable_across_pulse_animation(self) -> None:
        from PyQt5.QtGui import QImage, QPainter

        for scale in (0.75, 1.0, 1.35):
            donut = DonutOverlay(size_scale=scale)
            donut.set_enable_sounds(False)
            self._register_widget_cleanup(donut)
            donut.summon(manual_pinned=True)
            donut._scale_current = 1.0
            donut._action_drag_active = True
            donut._action_progress = 1.0

            for label, sub in (("Quit SMOL", "Close app"), ("Hide SMOL", "Hide donut"), ("Settings", "Preferences")):
                donut._status_title = label
                donut._status_subtitle = sub
                observed_layouts = []
                orig_compute = donut.compute_inner_text_layout

                def capture_layout(*args, **kwargs):
                    res = orig_compute(*args, **kwargs)
                    observed_layouts.append(res)
                    return res

                img = QImage(donut.width(), donut.height(), QImage.Format_ARGB32_Premultiplied)
                with patch.object(donut, "compute_inner_text_layout", side_effect=capture_layout):
                    for step in range(36):
                        donut._phase = (step / 36.0) * math.tau
                        painter = QPainter(img)
                        cx, cy = donut._core_center()
                        donut.render_overlay_contents(painter, cx, cy, include_hit_backing=False)
                        painter.end()

                self.assertEqual(len(observed_layouts), 36)
                first = observed_layouts[0]
                for layout in observed_layouts[1:]:
                    self.assertEqual(layout.title_flags, first.title_flags)
                    self.assertAlmostEqual(layout.title_font.pointSizeF(), first.title_font.pointSizeF(), places=4)
                    self.assertAlmostEqual(layout.title_rect.height(), first.title_rect.height(), places=4)
            donut.hide_overlay()

    def test_action_wings_render_icon_only_without_floating_text_pills(self) -> None:
        from PyQt5.QtGui import QImage, QPainter

        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        donut.summon(manual_pinned=True)
        donut._action_drag_active = True
        donut._action_progress = 1.0
        img = QImage(donut.width(), donut.height(), QImage.Format_ARGB32_Premultiplied)

        for idx, wing in enumerate(donut.action_wings):
            donut._hovered_action_index = idx
            donut._action_hover_weights = [1.0 if i == idx else 0.0 for i in range(len(donut.action_wings))]
            donut._status_title = wing.label
            donut._status_subtitle = wing.subtitle

            painter = QPainter(img)
            with patch.object(painter, "drawText") as mock_text, patch.object(painter, "drawRoundedRect") as mock_pill:
                cx, cy = donut._core_center()
                donut._paint_action_wings(painter, cx, cy)
            painter.end()
            self.assertEqual(mock_text.call_count, 0)
            self.assertEqual(mock_pill.call_count, 0)
        donut.hide_overlay()

    def test_unsupported_file_hover_greys_out_donut_and_recovers_on_leave(self) -> None:
        txt_file = self.root / "notes.txt"
        txt_file.write_text("plain text", encoding="utf-8")
        folder = self.root / "subfolder"
        folder.mkdir()

        donut = DonutOverlay()
        donut.set_enable_sounds(False)
        self._register_widget_cleanup(donut)
        donut.summon(manual_pinned=True)
        dropped = []
        donut.files_dropped.connect(lambda p: dropped.append(p))

        cx, cy = donut._core_center()
        center_pt = QPoint(int(round(cx)), int(round(cy)))

        for bad_path in (txt_file, folder):
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(bad_path))])

            donut.dragEnterEvent(QDragEnterEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
            self.assertEqual(donut.state, DonutState.UNSUPPORTED)
            self.assertEqual(donut._status_title, "Unsupported format")
            self.assertFalse(donut.is_drag_active)
            self.assertNotEqual(donut._radial_anim.endValue(), 1.0)
            donut.repaint()

            donut.dragMoveEvent(QDragMoveEvent(center_pt, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
            self.assertEqual(donut.state, DonutState.UNSUPPORTED)
            self.assertEqual(donut._status_title, "Unsupported format")

            # Moving away restores summoned state cleanly
            donut.dragLeaveEvent(QDragLeaveEvent())
            self.assertEqual(donut.state, DonutState.SUMMONED)
            self.assertEqual(donut._status_title, "SMOL")
            self.assertEqual(donut._status_subtitle, "Drop file")

        # Dropping unsupported file does NOT queue compression
        bad_mime = QMimeData()
        bad_mime.setUrls([QUrl.fromLocalFile(str(txt_file))])
        donut.dragEnterEvent(QDragEnterEvent(center_pt, Qt.CopyAction, bad_mime, Qt.LeftButton, Qt.NoModifier))
        donut.dropEvent(QDropEvent(center_pt, Qt.CopyAction, bad_mime, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(dropped, [])
        donut.hide_overlay()

    def test_main_window_brand_lockup_and_assets_present(self) -> None:
        from smol.utils.resources import get_asset_path

        store = ConfigStore(self.root / "brand_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        mw = controller.main_window

        self.assertTrue(hasattr(mw, "brand_logo_widget"))
        self.assertTrue(hasattr(mw, "brand_wordmark_lbl"))
        self.assertEqual(mw.brand_wordmark_lbl.text(), "SMOL")

        for rel in (
            ("fonts", "Cantarell-ExtraBold.otf"),
            ("icons", "smol_app_icon.png"),
            ("icons", "smol_tray.png"),
            ("icons", "smol.ico"),
            ("icons", "smol_mark.svg"),
            ("brand", "smol_hero_banner.png"),
            ("brand", "smol_wordmark_dark.png"),
            ("brand", "smol_wordmark_light.png"),
            ("social", "github_social_preview.png"),
            ("social", "x_profile_400x400.png"),
            ("social", "x_header_1500x500.png"),
            ("social", "instagram_profile_320x320.png"),
            ("social", "instagram_post_1080x1080.png"),
            ("social", "instagram_story_1080x1920.png"),
        ):
            p = get_asset_path(*rel)
            self.assertTrue(p.is_file(), f"Missing asset: {p}")

        controller.stop()

    def test_first_run_onboarding_gates_live_donut_and_early_close_does_not_launch(self) -> None:
        cfg_path = self.root / "first_run_gate.json"
        store = ConfigStore(cfg_path)
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=True)

        # Before onboarding completes: service inactive, listener stopped, tray hidden, donut gated off
        self.assertFalse(controller.is_service_active)
        self.assertFalse(controller.key_listener.is_available)
        self.assertIsNone(controller.tray_icon)
        self.assertFalse(controller.main_window.isVisible())

        controller._on_hold_started()
        controller.toggle_donut_manual()
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())
        self.assertFalse(controller.compress_clipboard_image())

        # Close Get Started early without clicking "Start using SMOL"
        early_errors: list = []

        def _close_early() -> None:
            try:
                dlg = controller._active_onboarding
                if dlg is not None:
                    # Confirm gating still holds while dialog is open
                    controller._on_hold_started()
                    controller.toggle_donut_manual()
                    self.assertEqual(controller.donut.state, DonutState.IDLE)
                    self.assertFalse(controller.donut.isVisible())
                    controller.activate_existing_instance()
                    self.assertFalse(controller.main_window.isVisible())
                    dlg.close()
                else:
                    QTimer.singleShot(20, _close_early)
            except BaseException as exc:
                early_errors.append(exc)
                if controller._active_onboarding is not None:
                    controller._active_onboarding.reject()

        def _watchdog_early() -> None:
            if controller._active_onboarding is not None:
                early_errors.append(TimeoutError("Early onboarding dialog did not close in time"))
                controller._active_onboarding.reject()

        QTimer.singleShot(20, _close_early)
        QTimer.singleShot(4000, _watchdog_early)
        with patch.object(self.app, "quit") as mock_quit:
            controller.open_onboarding()
        if early_errors:
            raise early_errors[0]

        # Closing early must NOT mark first_run_completed or launch main window / live service
        mock_quit.assert_called_once()
        self.assertFalse(controller.config.get("first_run_completed", False))
        self.assertFalse(store.load().get("first_run_completed", False))
        self.assertFalse(controller.is_service_active)
        self.assertFalse(controller.main_window.isVisible())
        self.assertEqual(controller.donut.state, DonutState.IDLE)

    def test_completing_onboarding_activates_live_donut_and_service(self) -> None:
        cfg_path = self.root / "complete_onboarding.json"
        store = ConfigStore(cfg_path)
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=True)

        self.assertFalse(controller.is_service_active)

        finish_errors: list = []

        def _finish_onboarding() -> None:
            try:
                dlg = controller._active_onboarding
                if dlg is not None:
                    dlg.get_started_btn.click()
                    self.assertEqual(dlg.current_page_index, 1)
                    # Still gated while on tutorial stage
                    controller._on_hold_started()
                    self.assertEqual(controller.donut.state, DonutState.IDLE)
                    dlg.tutorial_next_btn.click()
                    self.assertEqual(dlg.current_page_index, 2)
                    dlg.start_btn.click()
                else:
                    QTimer.singleShot(20, _finish_onboarding)
            except BaseException as exc:
                finish_errors.append(exc)
                if controller._active_onboarding is not None:
                    controller._active_onboarding.reject()

        def _watchdog_finish() -> None:
            if controller._active_onboarding is not None:
                finish_errors.append(TimeoutError("Onboarding completion dialog did not close in time"))
                controller._active_onboarding.reject()

        QTimer.singleShot(20, _finish_onboarding)
        QTimer.singleShot(4000, _watchdog_finish)
        controller.open_onboarding()
        if finish_errors:
            raise finish_errors[0]

        # After clicking "Start using SMOL": persisted, service active, main window visible, donut works
        self.assertTrue(controller.config.get("first_run_completed", False))
        self.assertTrue(store.load().get("first_run_completed", False))
        self.assertTrue(controller.is_service_active)
        self.assertTrue(controller.main_window.isVisible())

        controller._on_hold_started()
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertTrue(controller.donut.isVisible())

        sample = self.root / "onboard_live.jpg"
        Image.new("RGB", (64, 64), (30, 80, 140)).save(str(sample), "JPEG")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(sample))])
        center = QPoint(controller.donut.width() // 2, controller.donut.height() // 2)
        controller.donut.dragEnterEvent(
            QDragEnterEvent(center, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertEqual([w.key for w in controller.donut.action_wings], ["settings", "hide", "quit"])
        self.assertEqual(controller.donut.segments[-1].key, "smallest_custom")
        controller.stop()

    def test_empty_ctrl_drag_stays_invisible_while_real_file_drag_reveals_and_compresses(self) -> None:
        from PyQt5.QtGui import QImage, QPainter

        sample = self.root / "real_drag.jpg"
        rng = random.Random(77)
        im = Image.new("RGB", (800, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(200):
            x0, y0 = rng.randint(0, 700), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 70, y0 + 70), fill=(rng.randint(0, 255), 90, 160))
        im.save(str(sample), "JPEG", quality=96)

        store = ConfigStore(self.root / "empty_vs_file_drag_cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_NoHookPlatformHooks(),
        )
        self._register_controller_cleanup(controller)
        controller.start(show_window=False)
        controller.key_listener.set_dwell_ms(30)

        visibility_events = []
        controller.donut.visibility_changed.connect(lambda v: visibility_events.append(v))

        # 1) Empty Ctrl + mouse drag (e.g. desktop marquee selection): no visible donut/wings
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        controller.key_listener._handle_mouse_click(100, 100, _FakeButton("left"), True)
        controller.key_listener._handle_mouse_move(160, 140)
        deadline = time.monotonic() + 0.5
        while not controller.donut.is_waiting_for_drag and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()

        self.assertTrue(controller.key_listener.is_holding)
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertEqual(visibility_events, [])
        self.assertEqual(controller.main_window.donut_btn.text(), "Summon SMOL")
        self.assertFalse(controller.main_window.donut_btn.isChecked())
        self.assertFalse(controller.donut._anim_timer.isActive())

        # Render offscreen to prove zero visible donut/petal/wing pixels are drawn while waiting
        img_wait = QImage(controller.donut.size(), QImage.Format_ARGB32)
        img_wait.fill(Qt.transparent)
        p_wait = QPainter(img_wait)
        cx, cy = controller.donut._core_center()
        controller.donut.render_overlay_contents(p_wait, cx, cy, include_hit_backing=True)
        p_wait.end()
        max_alpha_wait = max(
            (img_wait.pixelColor(x, y).alpha() for y in range(0, img_wait.height(), 8) for x in range(0, img_wait.width(), 8)),
            default=0,
        )
        self.assertLessEqual(max_alpha_wait, 1)

        # Non-file MIME drag (e.g. selected text) keeps donut invisible and ignores drop
        text_mime = QMimeData()
        text_mime.setText("selected text without files")
        text_enter = QDragEnterEvent(
            QPoint(int(round(cx)), int(round(cy))), Qt.CopyAction, text_mime, Qt.LeftButton, Qt.ControlModifier
        )
        controller.donut.dragEnterEvent(text_enter)
        self.assertFalse(text_enter.isAccepted())
        self.assertTrue(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertEqual(visibility_events, [])

        # Releasing mouse after empty Ctrl+drag immediately closes the invisible catcher
        controller.key_listener._handle_mouse_click(160, 140, _FakeButton("left"), False)
        controller.key_listener._handle_release(_FakeKey("ctrl_l"))
        self.app.processEvents()
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.isVisible())
        self.assertEqual(visibility_events, [])

        # 2) Safety timeout closes an unrevealed drag catcher if release was missed
        controller._on_hold_started()
        self.assertTrue(controller.donut.is_waiting_for_drag)
        controller.donut._on_empty_drag_timeout()
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertFalse(controller.donut.isVisible())

        # 3) Real file drag with Ctrl reveals donut with visible pixels and triggers enqueue on drop
        controller.key_listener._handle_press(_FakeKey("ctrl_l"))
        controller.key_listener._handle_mouse_click(200, 200, _FakeButton("left"), True)
        controller.key_listener._handle_mouse_move(240, 220)
        deadline = time.monotonic() + 0.5
        while not controller.donut.is_waiting_for_drag and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()
        self.assertTrue(controller.donut.is_waiting_for_drag)

        file_mime = QMimeData()
        file_mime.setUrls([QUrl.fromLocalFile(str(sample))])
        step = 360.0 / float(len(controller.donut.segments))
        rad = math.radians((step / 2.0) - 90.0)
        petal_pt = QPoint(int(round(cx + 100.0 * math.cos(rad))), int(round(cy + 100.0 * math.sin(rad))))

        file_enter = QDragEnterEvent(petal_pt, Qt.CopyAction, file_mime, Qt.LeftButton, Qt.ControlModifier)
        controller.donut.dragEnterEvent(file_enter)
        self.assertTrue(file_enter.isAccepted())
        self.assertFalse(controller.donut.is_waiting_for_drag)
        self.assertTrue(controller.donut.is_overlay_visible)
        self.assertEqual(controller.donut.state, DonutState.HOVER_READY)
        self.assertEqual(visibility_events, [True])

        # Let appear animation finish deterministically and verify visible pixels are rendered
        anim = controller.donut._appear_anim
        deadline = time.monotonic() + 0.5
        while anim.state() != anim.Stopped and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()
        img_live = QImage(controller.donut.size(), QImage.Format_ARGB32)
        img_live.fill(Qt.transparent)
        p_live = QPainter(img_live)
        controller.donut.render_overlay_contents(p_live, cx, cy, include_hit_backing=True)
        p_live.end()
        max_alpha_live = max(
            (img_live.pixelColor(x, y).alpha() for y in range(0, img_live.height(), 8) for x in range(0, img_live.width(), 8)),
            default=0,
        )
        self.assertGreater(max_alpha_live, 100)

        # Stub background compression worker startup while verifying enqueue_files receives the drop
        controller.donut.files_dropped_with_override.disconnect(controller.enqueue_files)
        with patch.object(controller, "_start_next_batch") as mock_start_batch, patch.object(
            controller, "enqueue_files", wraps=controller.enqueue_files
        ) as mock_enqueue:
            controller.donut.files_dropped_with_override.connect(mock_enqueue)
            try:
                controller.donut.dropEvent(
                    QDropEvent(petal_pt, Qt.CopyAction, file_mime, Qt.LeftButton, Qt.ControlModifier)
                )
                controller.key_listener._handle_mouse_click(240, 220, _FakeButton("left"), False)
                controller.key_listener._handle_release(_FakeKey("ctrl_l"))
                self.app.processEvents()
            finally:
                controller.donut.files_dropped_with_override.disconnect(mock_enqueue)
                controller.donut.files_dropped_with_override.connect(controller.enqueue_files)

        mock_enqueue.assert_called_once()
        enqueued_paths, enqueued_override = mock_enqueue.call_args[0]
        self.assertEqual([Path(p).resolve() for p in enqueued_paths], [sample.resolve()])
        self.assertIsNotNone(enqueued_override)
        self.assertEqual(enqueued_override.target_bytes, 50 * 1000)
        mock_start_batch.assert_called_once_with()
        self.assertEqual(controller.donut.state, DonutState.COMPRESSING)
        self.assertEqual(len(controller._pending_batches), 1)
        controller.stop()

    def test_linux_native_dialogs_configuration_and_offscreen_guard(self) -> None:
        from smol.platform.linux_hooks import LinuxHooks

        fake_themes_dir = self.root / "platformthemes"
        fake_themes_dir.mkdir(parents=True, exist_ok=True)
        (fake_themes_dir / "libqxdgdesktopportal.so").write_bytes(b"")

        hooks = LinuxHooks()

        # 1. Unset QT_QPA_PLATFORMTHEME on X11/Wayland activates xdgdesktopportal
        env = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        with patch.dict("os.environ", env, clear=True), patch.object(
            LinuxHooks, "_resolve_qt_platformthemes_dir", return_value=fake_themes_dir
        ):
            hooks.configure_native_dialogs()
            self.assertEqual(os.environ.get("QT_QPA_PLATFORMTHEME"), "xdgdesktopportal")
            self.assertEqual(os.environ.get("GTK_USE_PORTAL"), "1")

        # 2. Missing bundled plugin (e.g. distro sets gtk3) falls back to bundled xdgdesktopportal
        env_gtk3 = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "QT_QPA_PLATFORMTHEME": "gtk3",
        }
        with patch.dict("os.environ", env_gtk3, clear=True), patch.object(
            LinuxHooks, "_resolve_qt_platformthemes_dir", return_value=fake_themes_dir
        ):
            hooks.configure_native_dialogs()
            self.assertEqual(os.environ.get("QT_QPA_PLATFORMTHEME"), "xdgdesktopportal")

        # 3. Existing bundled theme plugin is preserved
        (fake_themes_dir / "libqcustomtheme.so").write_bytes(b"")
        env_custom = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "QT_QPA_PLATFORMTHEME": "customtheme",
        }
        with patch.dict("os.environ", env_custom, clear=True), patch.object(
            LinuxHooks, "_resolve_qt_platformthemes_dir", return_value=fake_themes_dir
        ):
            hooks.configure_native_dialogs()
            self.assertEqual(os.environ.get("QT_QPA_PLATFORMTHEME"), "customtheme")

        # 4. Offscreen mode does not alter QT_QPA_PLATFORMTHEME
        env_offscreen = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "QT_QPA_PLATFORM": "offscreen",
        }
        with patch.dict("os.environ", env_offscreen, clear=True), patch.object(
            LinuxHooks, "_resolve_qt_platformthemes_dir", return_value=fake_themes_dir
        ):
            hooks.configure_native_dialogs()
            self.assertNotIn("QT_QPA_PLATFORMTHEME", os.environ)

        # 5. main.py calls configure_native_dialogs before QApplication creation
        main_src = (Path(__file__).resolve().parents[1] / "src" / "smol" / "main.py").read_text(encoding="utf-8")
        self.assertIn("configure_native_dialogs()", main_src)
        self.assertLess(main_src.index("configure_native_dialogs()"), main_src.index("QApplication(sys.argv)"))


if __name__ == "__main__":
    unittest.main()
