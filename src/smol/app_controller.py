"""Central application coordinator for SMOL.

Orchestrates communication between the OS key listener, floating donut overlay,
background QThread compression workers, system tray icon, and desktop UI.
"""

from collections import deque
import logging
from pathlib import Path
import threading
from typing import Any, Deque, Dict, List, Optional, Tuple

from PyQt5.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from smol.config.defaults import DEFAULT_DONUT_SCALE, DEFAULT_DWELL_MS, KB_BYTES
from smol.config.store import ConfigStore, apply_custom_target_to_config
from smol.core.models import CompressionJob, DropTargetOverride, JobStatus
from smol.core.pipeline import CompressionPipeline
from smol.platform import KeyHoldListener, PlatformHooksBase, create_platform_hooks
from smol.ui.donut_overlay import DonutOverlay, DonutState
from smol.ui.main_window import MainWindow
from smol.ui.onboarding_view import OnboardingView
from smol.ui.preferences_view import PreferencesView
from smol.ui.theme import apply_app_theme
from smol.utils.autostart import set_autostart_enabled
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER
from smol.utils.formatting import format_bytes, format_reduction
from smol.utils.resources import get_asset_path, load_brand_fonts
from smol.utils.single_instance import SingleInstanceGuard

logger = logging.getLogger(__name__)


class _HotkeyBridge(QObject):
    """Thread-safe signal bridge from pynput hook thread into Qt main loop."""

    hold_started = pyqtSignal()
    hold_ended = pyqtSignal()
    cancel_triggered = pyqtSignal()


class _ActivationBridge(QObject):
    """Thread-safe signal bridge from single-instance IPC thread into Qt main loop."""

    activation_requested = pyqtSignal()


class _BatchWorker(QObject):
    """Background worker executing a batch of CompressionJobs inside a QThread."""

    job_progress = pyqtSignal(int, int)
    job_finished = pyqtSignal(int, object)
    batch_finished = pyqtSignal(list)

    def __init__(
        self,
        jobs: List[CompressionJob],
        pipeline: CompressionPipeline,
        max_workers: int = 2,
    ) -> None:
        super().__init__()
        self._jobs = jobs
        self._pipeline = pipeline
        self._max_workers = max_workers
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            self._pipeline.process_jobs(
                self._jobs,
                max_workers=self._max_workers,
                on_job_progress=lambda idx, pct: self.job_progress.emit(idx, pct),
                on_job_finished=lambda idx, job: self.job_finished.emit(idx, job),
                is_cancelled=self._cancel_event.is_set,
            )
        finally:
            self.batch_finished.emit(self._jobs)


class AppController(QObject):
    """Coordinates lifecycle, overlay triggers, and compression pipelines."""

    batch_completed = pyqtSignal(list)

    def __init__(
        self,
        app: QApplication,
        config_store: Optional[ConfigStore] = None,
        platform_hooks: Optional[PlatformHooksBase] = None,
        instance_guard: Optional[SingleInstanceGuard] = None,
    ) -> None:
        super().__init__()
        self.app = app
        self.config_store = config_store or ConfigStore()
        self.platform_hooks = platform_hooks or create_platform_hooks()
        self._instance_guard = instance_guard

        self.config: Dict[str, Any] = self.config_store.load()
        self.pipeline = CompressionPipeline(config=self.config)

        self._hotkey_bridge = _HotkeyBridge()
        self._hotkey_bridge.hold_started.connect(self._on_hold_started)
        self._hotkey_bridge.hold_ended.connect(self._on_hold_ended)
        self._hotkey_bridge.cancel_triggered.connect(self._on_cancel_triggered)

        self._activation_bridge = _ActivationBridge()
        self._activation_bridge.activation_requested.connect(self.activate_existing_instance)
        if self._instance_guard is not None:
            self._instance_guard.set_activate_callback(
                self._activation_bridge.activation_requested.emit
            )

        self.key_listener = KeyHoldListener(
            target_key=str(self.config.get("trigger_key", "ctrl")),
            dwell_ms=int(self.config.get("dwell_ms", DEFAULT_DWELL_MS)),
            mouse_pressed_provider=self.platform_hooks.is_left_mouse_pressed,
            cursor_provider=self.platform_hooks.get_cursor_position,
            key_pressed_provider=self.platform_hooks.is_key_pressed,
            on_hold_start=self._hotkey_bridge.hold_started.emit,
            on_hold_end=self._hotkey_bridge.hold_ended.emit,
            on_cancel=self._hotkey_bridge.cancel_triggered.emit,
        )

        self.donut = DonutOverlay(
            cursor_provider=self.platform_hooks.get_cursor_position,
            mouse_pressed_provider=self.platform_hooks.is_left_mouse_pressed,
            trigger_key=str(self.config.get("trigger_key", "ctrl")),
            trigger_key_pressed_provider=self._is_trigger_key_pressed,
            size_scale=float(self.config.get("donut_scale", DEFAULT_DONUT_SCALE)),
        )
        self.donut.set_enable_sounds(bool(self.config.get("enable_sounds", True)))
        self.donut.set_reduce_animations(bool(self.config.get("reduce_animations", False)))
        saved_pos = self.config.get("donut_position")
        saved_offset = self.config.get("donut_core_offset")
        core_offset = (
            (int(saved_offset[0]), int(saved_offset[1]))
            if isinstance(saved_offset, (list, tuple)) and len(saved_offset) == 2
            else None
        )
        if isinstance(saved_pos, (list, tuple)) and len(saved_pos) == 2:
            self.donut.set_placed_position(
                int(saved_pos[0]),
                int(saved_pos[1]),
                core_offset=core_offset,
            )
        self._sync_donut_custom_target()
        self.main_window = MainWindow()
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_donut_action: Optional[QAction] = None
        self._recent_menu: Optional[QMenu] = None
        self._recent_jobs: Deque[CompressionJob] = deque(maxlen=8)
        self._tray_hide_notified = False

        from smol.utils.folder_watcher import DropzoneFolderWatcher
        self.folder_watcher = DropzoneFolderWatcher(
            on_files_detected=self.enqueue_files,
            output_suffix=str(self.config.get("output_suffix", "_smol")),
            parent=self,
        )
        self._stopping = False
        self._service_active = False
        self._onboarding_pending = False
        self._active_onboarding: Optional[OnboardingView] = None
        self._active_preferences: Optional[PreferencesView] = None

        self._pending_batches: Deque[Tuple[List[Path], Optional[DropTargetOverride]]] = deque()
        self._worker_thread: Optional[QThread] = None
        self._worker: Optional[_BatchWorker] = None
        self._active_jobs: List[CompressionJob] = []

        self._hover_release_grace = QTimer(self)
        self._hover_release_grace.setSingleShot(True)
        self._hover_release_grace.timeout.connect(self._hide_if_not_active)

        self._onboarding_launch_timer = QTimer(self)
        self._onboarding_launch_timer.setSingleShot(True)
        self._onboarding_launch_timer.timeout.connect(self.open_onboarding)

        self._connect_signals()

    def _connect_signals(self) -> None:
        self.donut.files_dropped_with_override.connect(self.enqueue_files)
        self.donut.custom_target_updated.connect(self._on_donut_custom_target_updated)
        self.donut.custom_prompt_started.connect(self._on_custom_prompt_started)
        self.donut.position_changed.connect(self._on_donut_position_changed)
        self.donut.cancel_requested.connect(self._on_cancel_triggered)
        self.donut.settings_requested.connect(self.open_preferences)
        self.donut.quit_requested.connect(self.quit_application)
        self.donut.visibility_changed.connect(self._on_donut_visibility_changed)

        self.main_window.preferences_requested.connect(self.open_preferences)
        self.main_window.onboarding_requested.connect(self.open_onboarding)
        self.main_window.summon_donut_requested.connect(self.toggle_donut_manual)
        self.main_window.reset_donut_position_requested.connect(self._reset_donut_position)
        self.main_window.retry_hooks_requested.connect(self.reinitialize_key_listener)
        self.main_window.files_dropped.connect(self.enqueue_files)
        self.main_window.files_selected_for_donut.connect(self.present_donut_for_files)
        self.main_window.cancel_donut_selection_requested.connect(self._on_cancel_donut_selection)
        self.main_window.config_updated.connect(self._apply_updated_config)
        self.main_window.minimized_to_tray.connect(self._on_main_window_minimized_to_tray)
        self.main_window.quit_requested.connect(self.quit_application)
        self.main_window.uninstall_requested.connect(self.uninstall_application)
        self.main_window.clipboard_compress_requested.connect(lambda: self.compress_clipboard_image())
        self.main_window.undo_requested.connect(self.undo_last_replacement)
        self.main_window.queue_view.cancel_requested.connect(self.cancel_active_batch)
        self.main_window.results_view.results_cleared.connect(self._on_results_cleared)

        self.app.aboutToQuit.connect(self.stop)

    @property
    def is_service_active(self) -> bool:
        """Return True once onboarding is satisfied and live background services are active."""
        return self._service_active and not self._stopping

    def _is_live_interaction_allowed(self) -> bool:
        """Return True only when live donut/compression triggers are permitted."""
        return (
            not self._stopping
            and self._service_active
            and not self._onboarding_pending
            and self._active_onboarding is None
        )

    def start(self, show_window: bool = True) -> None:
        """Initialize styling, icons, and either first-run onboarding or live SMOL services."""
        self._stopping = False
        load_brand_fonts()
        self._apply_theme()
        self._apply_app_icon()
        self.main_window.update_config_summary(self.config)

        needs_onboarding = show_window and not bool(self.config.get("first_run_completed", False))
        if needs_onboarding:
            self._service_active = False
            self._onboarding_pending = True
            self.key_listener.stop()
            self.folder_watcher.stop_watching()
            self.donut.hide_overlay()
            self.app.setQuitOnLastWindowClosed(True)
            self.main_window.set_hide_on_close(False)
            self._onboarding_launch_timer.start(50)
        else:
            self._onboarding_pending = False
            self._onboarding_launch_timer.stop()
            self._activate_live_service(show_main_window=show_window)

    def _activate_live_service(self, show_main_window: bool = True) -> None:
        """Activate tray icon, global key listener, folder watcher, and dashboard."""
        if self._stopping:
            return
        self._onboarding_pending = False
        self._service_active = True
        self._setup_tray()

        if self.tray_icon is not None and self.tray_icon.isVisible():
            self.app.setQuitOnLastWindowClosed(False)
            self.main_window.set_hide_on_close(True)
        else:
            self.app.setQuitOnLastWindowClosed(True)
            self.main_window.set_hide_on_close(False)

        self._initialize_key_listener()
        self._sync_folder_watcher()
        self.main_window.update_config_summary(self.config)

        if show_main_window:
            self._show_main_window()

    def _initialize_key_listener(self) -> bool:
        """Stop any previous hook state, start global hooks if supported, and sync UI status."""
        self.key_listener.stop()
        reset_fn = getattr(self.platform_hooks, "reset_x11_state", None)
        if callable(reset_fn):
            reset_fn()

        self.key_listener.set_target_key(str(self.config.get("trigger_key", "ctrl")))
        self.key_listener.set_dwell_ms(int(self.config.get("dwell_ms", DEFAULT_DWELL_MS)))

        caps = self.platform_hooks.get_capabilities()
        listener_ok = self.key_listener.start() if caps.global_hooks_supported else False
        if not caps.global_hooks_supported:
            logger.info(
                "Global hotkey hooks disabled on %s: %s",
                caps.platform_name,
                caps.status_summary,
            )
        elif not listener_ok:
            logger.warning(
                "Global hotkey hooks failed to start on %s: %s",
                caps.platform_name,
                self.key_listener.error_reason,
            )

        self.main_window.update_platform_status(
            caps,
            listener_available=listener_ok,
            listener_error=self.key_listener.error_reason,
        )
        return listener_ok

    def reinitialize_key_listener(self) -> bool:
        """Cleanly restart global hooks from fallback or running mode without app restart."""
        if self._stopping or not self._service_active:
            return False
        self._hover_release_grace.stop()
        return self._initialize_key_listener()

    def stop(self) -> None:
        """Tear down listeners, active workers, temp files, and tray icon."""
        if self._stopping:
            return
        self._stopping = True
        self._service_active = False
        self._onboarding_pending = False
        self._onboarding_launch_timer.stop()
        self._hover_release_grace.stop()
        self._pending_batches.clear()
        self.key_listener.stop()
        if hasattr(self, "folder_watcher"):
            self.folder_watcher.stop_watching()
        self.donut.hide_overlay()
        self.main_window.set_hide_on_close(False)
        self.main_window.hide()

        if self._active_onboarding is not None:
            try:
                self._active_onboarding.reject()
            except Exception:
                pass
        if self._active_preferences is not None:
            try:
                self._active_preferences.reject()
            except Exception:
                pass

        if self._worker is not None:
            self._worker.request_cancel()
        if self._worker_thread is not None:
            if self._worker_thread.isRunning():
                self._worker_thread.quit()
                self._worker_thread.wait(2500)
            self._worker_thread = None
        self._worker = None

        if self.tray_icon is not None:
            menu = self.tray_icon.contextMenu()
            self.tray_icon.setContextMenu(None)
            if menu is not None:
                menu.deleteLater()
            self._recent_menu = None
            self.tray_icon.hide()
            self.tray_icon.deleteLater()
            self.tray_icon = None

        try:
            self.app.aboutToQuit.disconnect(self.stop)
        except Exception:
            pass

        GLOBAL_TEMP_MANAGER.cleanup_all()
        if self._instance_guard is not None:
            self._instance_guard.release()

    def quit_application(self) -> None:
        """Explicitly quit SMOL from tray or shortcut, bypassing hide-to-tray."""
        self.main_window.set_hide_on_close(False)
        self.stop()
        self.app.quit()

    def uninstall_application(self, remove_config: bool = True) -> None:
        """Cleanly remove SMOL user data, shortcuts, autostart, and packaged files, then exit."""
        from PyQt5.QtWidgets import QMessageBox
        from smol.utils.uninstaller import collect_uninstall_targets, perform_uninstall

        plan = collect_uninstall_targets(config_file=self.config_store.path)
        self.main_window.set_hide_on_close(False)
        self.main_window.hide()
        self.stop()

        result = perform_uninstall(
            plan,
            remove_config=remove_config,
            remove_registry=True,
            launch_deferred_cleanup=True,
        )

        is_windows_inno = (
            plan.context.platform == "win32"
            and plan.context.inno_uninstaller is not None
            and plan.context.inno_uninstaller.is_file()
        )
        if not is_windows_inno:
            if result.errors:
                lines = list(result.errors)
                if result.removed_paths:
                    lines.append(f"\nPartially cleaned ({len(result.removed_paths)} item(s) removed).")
                QMessageBox.warning(
                    None,
                    "SMOL Uninstall",
                    "\n".join(lines),
                )
            else:
                lines = [f"SMOL was successfully uninstalled ({len(result.removed_paths)} item(s) removed)."]
                if result.deferred_cleanup:
                    lines.append(result.deferred_cleanup)
                if result.manual_notes:
                    lines.extend(result.manual_notes)
                QMessageBox.information(
                    None,
                    "SMOL Uninstall",
                    "\n".join(lines),
                )

        self.app.quit()

    def _apply_theme(self) -> None:
        theme = str(self.config.get("theme", "auto"))
        accent = self.config.get("accent_color")
        apply_app_theme(self.app, theme, accent_color=accent)

    def _on_results_cleared(self) -> None:
        self._recent_jobs.clear()
        self._update_tray_recent_menu()

    def _apply_app_icon(self) -> None:
        icon = QIcon()
        for sz in (16, 24, 32, 48, 64, 128, 256):
            sized_icon = get_asset_path("icons", f"smol_app_icon_{sz}.png")
            if sized_icon.exists():
                icon.addFile(str(sized_icon))
        full_icon = get_asset_path("icons", "smol_app_icon.png")
        if full_icon.exists():
            icon.addFile(str(full_icon))
        if icon.isNull():
            fallback = get_asset_path("icons", "smol_tray.png")
            if fallback.exists():
                icon = QIcon(str(fallback))
        if not icon.isNull():
            self.app.setWindowIcon(icon)
            self.main_window.setWindowIcon(icon)
            self.donut.setWindowIcon(icon)

    def _setup_tray(self) -> None:
        if self.tray_icon is not None:
            self.tray_icon.show()
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon_path = get_asset_path("icons", "smol_tray.png")
        icon = QIcon(str(icon_path)) if icon_path.exists() else self.app.windowIcon()
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("SMOL — Hold. Drag. Drop.")

        menu = QMenu()
        open_act = QAction("Open SMOL", menu)
        open_act.triggered.connect(self._show_main_window)
        menu.addAction(open_act)

        donut_act = QAction("Summon SMOL", menu)
        donut_act.triggered.connect(self.toggle_donut_manual)
        menu.addAction(donut_act)
        self._tray_donut_action = donut_act

        clip_act = QAction("Compress Clipboard Image", menu)
        clip_act.triggered.connect(lambda: self.compress_clipboard_image())
        menu.addAction(clip_act)

        self._recent_menu = QMenu("Recent Smols", menu)
        menu.addMenu(self._recent_menu)
        self._update_tray_recent_menu()

        prefs_act = QAction("Preferences…", menu)
        prefs_act.triggered.connect(self.open_preferences)
        menu.addAction(prefs_act)

        guide_act = QAction("Welcome Guide", menu)
        guide_act.triggered.connect(self.open_onboarding)
        menu.addAction(guide_act)

        menu.addSeparator()
        quit_act = QAction("Quit SMOL", menu)
        quit_act.triggered.connect(self.quit_application)
        menu.addAction(quit_act)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    def _update_tray_recent_menu(self) -> None:
        if self._recent_menu is None:
            return
        self._recent_menu.clear()
        if not self._recent_jobs:
            empty_act = QAction("No recent files", self._recent_menu)
            empty_act.setEnabled(False)
            self._recent_menu.addAction(empty_act)
            return

        from smol.utils.file_ops import open_file_default, reveal_in_file_manager
        for job in list(self._recent_jobs):
            target = (
                job.output_path
                if (job.output_path and job.output_path.exists())
                else job.source_path
            )
            _, _, pct_badge = format_reduction(job.original_size, job.compressed_size)
            item_menu = QMenu(
                f"{job.source_path.name} ({format_bytes(job.compressed_size)}, {pct_badge})",
                self._recent_menu,
            )

            open_act = QAction("Open File", item_menu)
            open_act.triggered.connect(lambda _, p=target: open_file_default(p))
            item_menu.addAction(open_act)

            reveal_act = QAction("Reveal in Folder", item_menu)
            reveal_act.triggered.connect(lambda _, p=target: reveal_in_file_manager(p))
            item_menu.addAction(reveal_act)

            copy_path_act = QAction("Copy Path", item_menu)
            copy_path_act.triggered.connect(
                lambda _, p=target: self.app.clipboard().setText(str(p))
            )
            item_menu.addAction(copy_path_act)

            self._recent_menu.addMenu(item_menu)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.toggle_main_window()

    def toggle_main_window(self) -> None:
        """Toggle main window visibility: raise if hidden/minimized/backgrounded, hide if active."""
        if (
            not self.main_window.isVisible()
            or self.main_window.isMinimized()
            or not self.main_window.isActiveWindow()
        ):
            self._show_main_window()
        else:
            self.main_window.hide()

    def _on_main_window_minimized_to_tray(self) -> None:
        if (
            self.tray_icon is not None
            and not self._tray_hide_notified
            and self.config.get("show_notifications", True)
        ):
            self._tray_hide_notified = True
            key_label = self.config.get("trigger_key", "ctrl").upper()
            self.tray_icon.showMessage(
                "SMOL is running in the tray",
                f"Hold {key_label} + drag a file anywhere, or click the tray icon to reopen.",
                QSystemTrayIcon.Information,
                3000,
            )

    def _on_donut_visibility_changed(self, visible: bool) -> None:
        self.main_window.set_donut_visible(visible)
        if self._tray_donut_action is not None:
            self._tray_donut_action.setText("Hide SMOL" if visible else "Summon SMOL")

    def _show_main_window(self) -> None:
        if self.main_window.isMinimized():
            self.main_window.setWindowState(
                (self.main_window.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive
            )
        self.main_window.showNormal()
        self.main_window.raise_()
        self.main_window.activateWindow()

    def activate_existing_instance(self) -> None:
        """Bring the existing SMOL window (or onboarding dialog) to the front on duplicate launch."""
        if self._stopping:
            return
        if self._active_onboarding is not None:
            self._active_onboarding.showNormal()
            self._active_onboarding.raise_()
            self._active_onboarding.activateWindow()
            return
        if self._onboarding_pending or (
            not self._service_active and not self.config.get("first_run_completed", False)
        ):
            self.open_onboarding()
            return
        self._show_main_window()

    def toggle_donut_manual(self) -> None:
        """Toggle floating donut manually (test overlay or fallback on restricted hosts)."""
        if not self._is_live_interaction_allowed():
            return
        self._hover_release_grace.stop()
        if self.donut.state == DonutState.COMPRESSING:
            self.donut.raise_()
            self._on_donut_visibility_changed(self.donut.isVisible())
            return
        if self.donut.is_waiting_for_drag:
            self.donut.summon(manual_pinned=True)
            return
        if self.donut.isVisible() or self.donut.state != DonutState.IDLE:
            self.donut.hide_overlay()
        else:
            self.donut.summon(manual_pinned=True)

    def _is_trigger_key_pressed(self) -> bool:
        key = str(self.config.get("trigger_key", "ctrl"))
        try:
            if self.platform_hooks.is_key_pressed(key):
                return True
        except Exception:
            pass
        return self.key_listener.is_key_held

    def _on_donut_position_changed(self, x: int, y: int) -> None:
        updated = dict(self.config)
        updated["donut_position"] = [int(x), int(y)]
        offset = self.donut.placed_core_offset
        if offset is not None and (offset[0] != 0 or offset[1] != 0):
            updated["donut_core_offset"] = [int(offset[0]), int(offset[1])]
        else:
            updated["donut_core_offset"] = None
        self.config = self.config_store.save(updated)
        self.main_window.update_config_summary(self.config)

    def _reset_donut_position(self) -> None:
        self.donut.reset_placed_position()
        updated = dict(self.config)
        updated["donut_position"] = None
        updated["donut_core_offset"] = None
        self.config = self.config_store.save(updated)
        self.main_window.update_config_summary(self.config)

    def open_onboarding(self) -> None:
        """Display the guided Get Started experience and interactive tutorial."""
        if self._stopping:
            return
        if self._active_onboarding is not None:
            self._active_onboarding.showNormal()
            self._active_onboarding.raise_()
            self._active_onboarding.activateWindow()
            return

        self._onboarding_pending = False
        self._onboarding_launch_timer.stop()
        self._hover_release_grace.stop()
        self.key_listener.cancel_hold()
        self.donut.hide_overlay()

        was_first_run = not bool(self.config.get("first_run_completed", False))
        parent = self.main_window if self.main_window.isVisible() else None
        dialog = OnboardingView(self.config, parent=parent)
        self._active_onboarding = dialog
        accepted = False
        try:
            result = dialog.exec_()
            accepted = result == OnboardingView.Accepted and dialog.is_completed
            if accepted:
                self._apply_updated_config(dialog.updated_config())
        finally:
            self._active_onboarding = None
            try:
                dialog.close()
                dialog.deleteLater()
            except Exception:
                pass

        if self._stopping:
            return

        if accepted:
            if not self._service_active:
                self._activate_live_service(show_main_window=True)
            else:
                self._show_main_window()
            return

        # Early close / cancel before clicking 'Start using SMOL':
        # Never falsely mark onboarding complete or launch the main window/service on first run.
        if was_first_run and not self.config.get("first_run_completed", False):
            self.quit_application()
        elif self.main_window.isVisible():
            self._show_main_window()

    def open_preferences(self) -> None:
        """Display the preferences dialog and persist updated settings."""
        if self._stopping or not self._service_active or self._active_onboarding is not None:
            return
        if self._active_preferences is not None:
            self._active_preferences.raise_()
            self._active_preferences.activateWindow()
            return
        parent = self.main_window if self.main_window.isVisible() else None
        dialog = PreferencesView(self.config, parent=parent)
        self._active_preferences = dialog
        try:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            if dialog.exec_() == PreferencesView.Accepted and not self._stopping:
                self._apply_updated_config(dialog.updated_config())
        finally:
            self._active_preferences = None
            try:
                dialog.close()
                dialog.deleteLater()
            except Exception:
                pass

    def _sync_donut_custom_target(self) -> None:
        custom_cfg = self.config.get("custom_target", {})
        configured = bool(custom_cfg.get("configured", False))
        val = float(custom_cfg.get("value", 150.0))
        unit = str(custom_cfg.get("unit", "KB"))
        target_bytes = int(custom_cfg.get("target_bytes", 150 * KB_BYTES))

        if not configured:
            for section in (self.config.get("image", {}), self.config.get("pdf", {})):
                if section.get("preset") == "Custom":
                    target_bytes = int(section.get("target_bytes", target_bytes))
                    val = float(section.get("custom_value", val))
                    unit = str(section.get("custom_unit", unit))
                    configured = True
                    break

        self.donut.set_custom_target(
            target_bytes,
            value=val,
            unit=unit,
            configured=configured,
        )

    def _on_donut_custom_target_updated(
        self,
        value: float,
        unit: str,
        target_bytes: int,
    ) -> None:
        updated = apply_custom_target_to_config(self.config, value, unit)
        self._apply_updated_config(updated)

    def _apply_updated_config(self, new_config: Dict[str, Any]) -> None:
        prev_autostart = bool(self.config.get("launch_on_login", False))
        prev_theme = (
            str(self.config.get("theme", "auto")),
            str(self.config.get("accent_color", "")),
        )
        self.config = self.config_store.save(new_config)
        new_autostart = bool(self.config.get("launch_on_login", False))
        if new_autostart != prev_autostart:
            set_autostart_enabled(new_autostart)

        self.pipeline.update_config(self.config)
        self.key_listener.set_target_key(str(self.config.get("trigger_key", "ctrl")))
        self.key_listener.set_dwell_ms(int(self.config.get("dwell_ms", DEFAULT_DWELL_MS)))
        self.donut.set_trigger_key(str(self.config.get("trigger_key", "ctrl")))
        self.donut.set_size_scale(float(self.config.get("donut_scale", DEFAULT_DONUT_SCALE)))
        self.donut.set_enable_sounds(bool(self.config.get("enable_sounds", True)))
        self.donut.set_reduce_animations(bool(self.config.get("reduce_animations", False)))
        if not bool(self.config.get("keep_history", True)):
            self._recent_jobs.clear()
            self._update_tray_recent_menu()
        self._sync_donut_custom_target()
        if self._service_active:
            self._sync_folder_watcher()
        new_theme = (
            str(self.config.get("theme", "auto")),
            str(self.config.get("accent_color", "")),
        )
        if new_theme != prev_theme:
            self._apply_theme()
        self.main_window.update_config_summary(self.config)

    def _sync_folder_watcher(self) -> None:
        if not hasattr(self, "folder_watcher"):
            return
        enabled = bool(self.config.get("watch_folder_enabled", False))
        folder_str = str(self.config.get("watch_folder_path", "") or "").strip()
        if enabled and folder_str:
            p = Path(folder_str)
            if p.exists() and p.is_dir():
                self.folder_watcher.start_watching(p)
                return
        self.folder_watcher.stop_watching()

    def compress_clipboard_image(
        self,
        target_override: Optional[DropTargetOverride] = None,
    ) -> bool:
        """Compress the image currently on the system clipboard."""
        if not self._is_live_interaction_allowed():
            return False
        clipboard = self.app.clipboard()
        img = clipboard.image()
        if img.isNull():
            if self.tray_icon is not None and self.config.get("show_notifications", True):
                self.tray_icon.showMessage(
                    "SMOL Clipboard",
                    "No image found on the clipboard to compress.",
                    QSystemTrayIcon.Information,
                    2500,
                )
            return False

        temp_file = GLOBAL_TEMP_MANAGER.create_temp_file(prefix="clipboard_", suffix=".png")
        if not img.save(str(temp_file), "PNG"):
            return False

        override = target_override or DropTargetOverride(copy_to_clipboard=True)
        override.copy_to_clipboard = True
        self.enqueue_files([temp_file], target_override=override)
        if self.tray_icon is not None and self.config.get("show_notifications", True):
            self.tray_icon.showMessage(
                "SMOL Clipboard",
                "Compressing image from clipboard…",
                QSystemTrayIcon.Information,
                2000,
            )
        return True

    def undo_last_replacement(self) -> bool:
        """Undo the most recent replace-original operation."""
        from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER
        restored = GLOBAL_TRASH_UNDO_MANAGER.undo_last()
        if restored:
            if self.tray_icon is not None and self.config.get("show_notifications", True):
                self.tray_icon.showMessage(
                    "SMOL Undo",
                    f"Restored original file: {restored.source_path.name}",
                    QSystemTrayIcon.Information,
                    2500,
                )
            return True
        return False

    def _on_hold_started(self) -> None:
        if not self._is_live_interaction_allowed():
            return
        self._hover_release_grace.stop()
        if self.donut.state == DonutState.COMPRESSING:
            return
        if self.donut.isVisible() and not self.donut._dismissing:
            if self.donut.is_manual_pinned or self.donut.state in (
                DonutState.SUMMONED,
                DonutState.HOVER_READY,
            ):
                self.donut.raise_()
                return
            if self.donut.is_waiting_for_drag:
                return
        self.donut.summon_for_drag()

    def _on_custom_prompt_started(self) -> None:
        """Allow user to release the trigger key immediately once Custom is chosen."""
        self._hover_release_grace.stop()
        self.key_listener.cancel_hold()

    def _on_hold_ended(self) -> None:
        if not self._is_live_interaction_allowed():
            return
        if (
            self.donut.state == DonutState.COMPRESSING
            or self.donut.is_manual_pinned
            or self.donut.is_awaiting_custom_input
            or self.donut.is_file_selection_active
        ):
            return
        if self.donut.is_waiting_for_drag:
            self.donut.hide_overlay()
            return
        if self.donut.state in (DonutState.HOVER_READY, DonutState.UNSUPPORTED):
            # Brief grace period in case trigger key and mouse button are released together on drop
            self._hover_release_grace.start(260)
            return
        if self.donut.state == DonutState.SUMMONED:
            self.donut.dismiss_animated()

    def _hide_if_not_active(self) -> None:
        if self.donut.is_waiting_for_drag:
            self.donut.hide_overlay()
            return
        if (
            not self.donut.is_manual_pinned
            and not self.donut.is_awaiting_custom_input
            and self.donut.state in (DonutState.SUMMONED, DonutState.HOVER_READY, DonutState.UNSUPPORTED)
        ):
            self.donut.dismiss_animated()

    def _on_cancel_triggered(self) -> None:
        self._hover_release_grace.stop()
        self.key_listener.cancel_hold()
        if self.donut.state == DonutState.COMPRESSING:
            self.cancel_active_batch()
        self.donut.hide_overlay()

    def _on_cancel_donut_selection(self) -> None:
        if self.donut.is_file_selection_active:
            self._hover_release_grace.stop()
            self.key_listener.cancel_hold()
            self.donut.hide_overlay()

    def present_donut_for_files(self, paths: List[Path]) -> bool:
        """Open the radial donut over Home dropzone so user can pick a target for selected files."""
        if not self._is_live_interaction_allowed():
            return False
        clean_paths: List[Path] = []
        seen = set()
        for raw in paths:
            if not raw:
                continue
            path = Path(raw)
            key = str(path.resolve()) if path.exists() else str(path)
            if key in seen:
                continue
            seen.add(key)
            clean_paths.append(path)
        if not clean_paths:
            return False
        self._hover_release_grace.stop()
        self.key_listener.cancel_hold()
        anchor = self.main_window.home_drop_center_global()
        return self.donut.summon_for_file_selection(clean_paths, anchor_global_pos=anchor)

    def enqueue_files(
        self,
        paths: List[Path],
        target_override: Optional[DropTargetOverride] = None,
    ) -> None:
        """Queue one or more dropped/selected file paths for background compression."""
        if self._stopping or not self._service_active:
            return
        clean_paths: List[Path] = []
        seen = set()
        for raw in paths:
            if not raw:
                continue
            path = Path(raw)
            key = str(path.resolve()) if path.exists() else str(path)
            if key in seen:
                continue
            seen.add(key)
            clean_paths.append(path)
        if not clean_paths:
            return
        self._hover_release_grace.stop()
        self.key_listener.cancel_hold()
        self._pending_batches.append((clean_paths, target_override))
        if self._worker_thread is None:
            self._start_next_batch()
        else:
            self.main_window.queue_view.set_queued_batches_count(len(self._pending_batches))

    def _start_next_batch(self) -> None:
        if not self._pending_batches:
            return
        paths, target_override = self._pending_batches.popleft()
        self._active_jobs = [
            CompressionJob(source_path=p, target_override=target_override)
            for p in paths
        ]

        self.main_window.queue_view.set_jobs(self._active_jobs)
        self.main_window.switch_to_queue_tab()
        self.donut.set_compressing(
            5,
            f"{len(paths)} file" if len(paths) == 1 else f"{len(paths)} files",
        )

        max_workers = int(self.config.get("batch_concurrency", 2))
        thread = QThread(self)
        worker = _BatchWorker(
            jobs=self._active_jobs,
            pipeline=self.pipeline,
            max_workers=max_workers,
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.job_progress.connect(self._on_job_progress)
        worker.job_finished.connect(self._on_job_finished)
        worker.batch_finished.connect(self._on_batch_finished)
        worker.batch_finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_worker_thread_finished)
        thread.finished.connect(thread.deleteLater)

        self._worker_thread = thread
        self._worker = worker
        thread.start()

    def _on_worker_thread_finished(self) -> None:
        self._worker = None
        self._worker_thread = None
        if not self._stopping and self._pending_batches:
            self._start_next_batch()

    def cancel_active_batch(self) -> None:
        """Cancel currently running background batch compression safely."""
        if self._worker is not None:
            self._worker.request_cancel()

    def _on_job_progress(self, index: int, progress: int) -> None:
        if self._stopping:
            return
        if 0 <= index < len(self._active_jobs):
            self._active_jobs[index].progress = progress
        self.main_window.queue_view.update_job_progress(index, progress)

        if self._active_jobs:
            avg = int(sum(j.progress for j in self._active_jobs) / len(self._active_jobs))
            self.donut.set_compressing(avg)

    def _on_job_finished(self, index: int, job: CompressionJob) -> None:
        if self._stopping:
            return
        if 0 <= index < len(self._active_jobs):
            self._active_jobs[index] = job
        self.main_window.queue_view.update_job(index, job)

    def _on_batch_finished(self, jobs: List[CompressionJob]) -> None:
        self._worker = None
        if self._stopping:
            return

        # Execute quick-action modifier options (copy to clipboard, safe replace original)
        for job in jobs:
            if job.status in (JobStatus.SUCCESS, JobStatus.SKIPPED):
                override = job.target_override
                if override is not None:
                    if override.copy_to_clipboard:
                        self._copy_job_result_to_clipboard(job)
                    if override.replace_original:
                        self._safe_replace_original(job)

        self.main_window.queue_view.mark_batch_finished(jobs)
        self.main_window.results_view.add_results(jobs)
        self.main_window.switch_to_results_tab()

        if bool(self.config.get("keep_history", True)):
            for job in jobs:
                if job.status in (JobStatus.SUCCESS, JobStatus.SKIPPED):
                    self._recent_jobs.appendleft(job)
        self._update_tray_recent_menu()

        self._present_batch_outcome(jobs)
        self.batch_completed.emit(jobs)

    def _copy_job_result_to_clipboard(self, job: CompressionJob) -> bool:
        """Copy the compressed file or image directly to the system clipboard."""
        target_path = (
            job.output_path
            if (job.output_path and job.output_path.exists())
            else job.source_path
        )
        if not target_path or not target_path.exists():
            return False
        clipboard = self.app.clipboard()
        from smol.core.models import FileType
        if job.file_type == FileType.IMAGE:
            from PyQt5.QtGui import QImage
            img = QImage(str(target_path))
            if not img.isNull():
                clipboard.setImage(img)
                logger.info("Copied compressed image %s to clipboard.", target_path.name)
                return True
        from PyQt5.QtCore import QMimeData, QUrl
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(target_path))])
        mime.setText(str(target_path))
        clipboard.setMimeData(mime)
        logger.info("Copied file %s to clipboard.", target_path.name)
        return True

    def _safe_replace_original(self, job: CompressionJob) -> bool:
        """Move original source file safely to OS trash and replace with compressed file."""
        if not job.output_path or not job.output_path.exists():
            return False
        if not job.source_path.exists():
            return False
        if job.output_path.resolve() == job.source_path.resolve():
            return False
        from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER
        trashed_path, info_path = GLOBAL_TRASH_UNDO_MANAGER.safe_trash_file(job.source_path)
        if trashed_path is None:
            logger.warning(
                "Could not safely trash original file %s; aborting replacement.",
                job.source_path,
            )
            return False
        try:
            import shutil
            shutil.move(str(job.output_path), str(job.source_path))
            GLOBAL_TRASH_UNDO_MANAGER.record_replacement(
                job.source_path, trashed_path, info_path
            )
            job.output_path = job.source_path
            job.metadata["replaced_original"] = True
            logger.info("Replaced original file %s safely with compressed version.", job.source_path)
            return True
        except Exception as exc:
            logger.error("Failed to move compressed file to %s: %s", job.source_path, exc)
            return False

    def _present_batch_outcome(self, jobs: List[CompressionJob]) -> None:
        if not jobs:
            self.donut.hide_overlay()
            return

        total = len(jobs)
        errors = [j for j in jobs if j.status == JobStatus.ERROR]
        warnings = [j for j in jobs if j.status == JobStatus.WARNING]
        cancelled = [j for j in jobs if j.status == JobStatus.CANCELLED]
        succeeded = [j for j in jobs if j.status in (JobStatus.SUCCESS, JobStatus.SKIPPED)]

        orig_sum = sum(j.original_size for j in jobs if j.original_size > 0)
        comp_sum = sum(j.compressed_size for j in jobs if j.compressed_size > 0)
        saved_bytes, _, pct_badge = format_reduction(orig_sum, comp_sum)

        if len(cancelled) == total:
            self.donut.hide_overlay()
            return

        if len(errors) == total:
            title = "Error"
            if total == 1:
                err_txt = (errors[0].error_message or "").lower()
                if "ghostscript" in err_txt:
                    sub = "No Ghostscript"
                elif "ffmpeg" in err_txt:
                    sub = "No FFmpeg"
                elif "avif support is unavailable" in err_txt:
                    sub = "AVIF unavailable"
                elif "target size exceeded" in err_txt or "could not compress" in err_txt:
                    sub = "Target unmet"
                elif "folder" in err_txt:
                    sub = "Folder"
                elif "empty" in err_txt:
                    sub = "Empty file"
                elif "broken symbolic link" in err_txt or "not found" in err_txt:
                    sub = "Not found"
                elif "permission" in err_txt or "cannot read" in err_txt:
                    sub = "Read error"
                elif "unsupported format" in err_txt:
                    sub = "Unsupported"
                elif "does not look like a valid" in err_txt or "not a valid" in err_txt:
                    sub = "Invalid file"
                else:
                    sub = "Failed"
            else:
                sub = f"{total} failed"
            self.donut.show_outcome(DonutState.ERROR, title, sub, auto_hide_ms=1900)
        elif errors or warnings or cancelled:
            title = pct_badge if saved_bytes > 0 else "Notice"
            if errors:
                sub = f"{len(errors)} failed"
            elif warnings:
                sub = f"{len(warnings)} above target"
            else:
                sub = f"{len(cancelled)} cancelled"
            self.donut.show_outcome(DonutState.WARNING, title, sub, auto_hide_ms=2000)
        else:
            if all(j.skipped_already_smaller for j in succeeded):
                self.donut.show_outcome(DonutState.SUCCESS, "Already smol", "Skipped", auto_hide_ms=1600)
            else:
                self.donut.show_outcome(
                    DonutState.SUCCESS,
                    "",
                    "",
                    auto_hide_ms=1400,
                )

        if self.tray_icon is not None and self.config.get("show_notifications", True):
            if errors:
                if total == 1 and errors[0].error_message:
                    msg = errors[0].error_message
                else:
                    msg = f"{len(succeeded) + len(warnings)}/{total} processed, {len(errors)} error(s)."
            elif saved_bytes > 0:
                msg = f"Saved {format_bytes(saved_bytes)} ({pct_badge}) across {total} file(s)."
            else:
                msg = f"Processed {total} file(s)."
            self.tray_icon.showMessage("SMOL", msg, QSystemTrayIcon.Information, 3000)
