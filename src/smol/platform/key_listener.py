"""Global key and mouse listener wrapping pynput with drag & anti-lasso dwell guard.

Requires BOTH the configured trigger key AND an active mouse drag (button held
with pointer movement >= drag threshold, or OS drag state) to remain active for
the dwell threshold (default 300 ms) before summoning the donut, preventing
accidental activation on quick key presses, stationary Ctrl+clicks, or short
Ctrl+drag selection lassos.
"""

import logging
import math
import threading
import time
from typing import Any, Callable, Dict, Optional, Set, Tuple

from smol.config.defaults import DEFAULT_DWELL_MS
from smol.config.store import normalize_trigger_key
from smol.utils.env_check import format_import_diagnostics

logger = logging.getLogger(__name__)


class KeyHoldListener:
    """Listens for global trigger-key + mouse-drag hold with 300ms dwell guard."""

    _MODIFIER_FAMILIES: Dict[str, Tuple[str, ...]] = {
        "ctrl": ("ctrl", "ctrl_l", "ctrl_r"),
        "alt": ("alt", "alt_l", "alt_r", "alt_gr"),
        "shift": ("shift", "shift_l", "shift_r"),
        "super": ("cmd", "cmd_l", "cmd_r", "super", "super_l", "super_r"),
    }

    _TOKEN_ALIASES: Dict[str, str] = {
        "cmd": "super",
        "cmd_l": "super_l",
        "cmd_r": "super_r",
        "control": "ctrl",
        "control_l": "ctrl_l",
        "control_r": "ctrl_r",
        "meta": "super",
        "meta_l": "alt_l",
        "meta_r": "alt_r",
        "win": "super",
        "win_l": "super_l",
        "win_r": "super_r",
        "escape": "esc",
        "return": "enter",
        "iso_level3_shift": "alt_gr",
        "mode_switch": "alt_gr",
    }

    # Common X11 keysyms & Win32 VK fallbacks when pynput passes a raw KeyCode(vk=...)
    _VK_FALLBACKS: Dict[int, str] = {
        # Win32 virtual keys
        0x10: "shift",
        0xA0: "shift_l",
        0xA1: "shift_r",
        0x11: "ctrl",
        0xA2: "ctrl_l",
        0xA3: "ctrl_r",
        0x12: "alt",
        0xA4: "alt_l",
        0xA5: "alt_r",
        0x5B: "super_l",
        0x5C: "super_r",
        0x1B: "esc",
        0x14: "caps_lock",
        0x09: "tab",
        0x20: "space",
        0x0D: "enter",
        # X11 keysyms
        0xFFE1: "shift_l",
        0xFFE2: "shift_r",
        0xFFE3: "ctrl_l",
        0xFFE4: "ctrl_r",
        0xFFE7: "alt_l",
        0xFFE8: "alt_r",
        0xFFE9: "alt_l",
        0xFFEA: "alt_r",
        0xFE03: "alt_gr",
        0xFF7E: "alt_gr",
        0xFFEB: "super_l",
        0xFFEC: "super_r",
        0xFF1B: "esc",
        0xFFE5: "caps_lock",
        0xFF09: "tab",
        0xFF0D: "enter",
    }

    _SYNC_INTERVAL_S = 0.04

    def __init__(
        self,
        target_key: str = "ctrl",
        dwell_ms: int = DEFAULT_DWELL_MS,
        mouse_pressed_provider: Optional[Callable[[], bool]] = None,
        cursor_provider: Optional[Callable[[], Tuple[int, int]]] = None,
        key_pressed_provider: Optional[Callable[[str], Optional[bool]]] = None,
        drag_threshold_px: float = 6.0,
        on_hold_start: Optional[Callable[[], None]] = None,
        on_hold_end: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        self.target_key = normalize_trigger_key(target_key)
        self.dwell_ms = max(0, int(dwell_ms))
        self._mouse_pressed_provider = mouse_pressed_provider
        self._cursor_provider = cursor_provider
        self._key_pressed_provider = key_pressed_provider
        self.drag_threshold_px = max(0.0, float(drag_threshold_px))
        self.on_hold_start = on_hold_start
        self.on_hold_end = on_hold_end
        self.on_cancel = on_cancel

        self._lock = threading.Lock()
        self._pressed_keys: Set[str] = set()
        self._key_held = False
        self._key_from_os = False
        self._mouse_held = False
        self._mouse_from_os = False
        self._mouse_down_pos: Optional[Tuple[int, int]] = None
        self._drag_moved = False
        self._is_summoned = False
        self._dwell_gen = 0
        self._dwell_timer: Optional[threading.Timer] = None

        self._kb_listener: Optional[Any] = None
        self._mouse_listener: Optional[Any] = None
        self._sync_thread: Optional[threading.Thread] = None
        self._sync_stop_event = threading.Event()
        self._sync_wake_event = threading.Event()
        self._running = False
        self._available = False
        self._error_reason: Optional[str] = None

    @property
    def is_holding(self) -> bool:
        """Return True when the donut hold gesture is armed/summoned."""
        with self._lock:
            return self._is_summoned

    @property
    def is_key_held(self) -> bool:
        with self._lock:
            return self._key_held

    @property
    def is_mouse_held(self) -> bool:
        with self._lock:
            return self._mouse_held

    @property
    def is_drag_active(self) -> bool:
        """Return True when left mouse button is held and pointer has moved past drag threshold."""
        with self._lock:
            return self._mouse_held and self._drag_moved

    @property
    def is_available(self) -> bool:
        return self._available

    @property
    def error_reason(self) -> Optional[str]:
        return self._error_reason

    def set_target_key(self, target_key: str) -> None:
        """Update the watched trigger key immediately without leaving stale state."""
        end_needed = False
        with self._lock:
            self.target_key = normalize_trigger_key(target_key)
            self._cancel_dwell_locked()
            self._pressed_keys.clear()
            self._key_held = False
            self._key_from_os = False
            if self._is_summoned:
                self._is_summoned = False
                end_needed = True
        if end_needed and self.on_hold_end:
            self.on_hold_end()

    def set_dwell_ms(self, dwell_ms: int) -> None:
        with self._lock:
            self.dwell_ms = max(0, int(dwell_ms))

    def cancel_hold(self) -> None:
        """Disarm any active hold or pending dwell timer without emitting callbacks."""
        with self._lock:
            self._cancel_dwell_locked()
            self._is_summoned = False

    def _reset_input_state_locked(self) -> None:
        self._cancel_dwell_locked()
        self._pressed_keys.clear()
        self._key_held = False
        self._key_from_os = False
        self._mouse_held = False
        self._mouse_from_os = False
        self._mouse_down_pos = None
        self._drag_moved = False
        self._is_summoned = False

    def start(self) -> bool:
        """Start global keyboard and mouse hooks; returns False cleanly if unavailable."""
        with self._lock:
            if self._running:
                return self._available
            self._reset_input_state_locked()

        try:
            from pynput import keyboard, mouse  # type: ignore
        except Exception as exc:
            diag = format_import_diagnostics("pynput", exc=exc)
            with self._lock:
                self._reset_input_state_locked()
                self._kb_listener = None
                self._mouse_listener = None
                self._running = False
                self._available = False
                self._error_reason = (
                    f"Global hotkey listener unavailable: {diag} "
                    "You can still drop files onto the main window or use Summon Donut."
                )
            logger.warning("Global hotkey listener unavailable: %s", diag)
            return False

        kb_listener: Optional[Any] = None
        mouse_listener: Optional[Any] = None
        try:
            kb_listener = keyboard.Listener(
                on_press=self._on_pynput_press,
                on_release=self._on_pynput_release,
            )
            kb_listener.daemon = True
            kb_listener.start()

            # Wait briefly without hanging forever to confirm listener thread did not abort immediately
            deadline = time.monotonic() + 0.35
            while time.monotonic() < deadline:
                if getattr(kb_listener, "_ready", False):
                    break
                if not kb_listener.is_alive():
                    break
                time.sleep(0.01)

            if not kb_listener.is_alive():
                raise RuntimeError("Keyboard hook listener thread stopped during startup")

            try:
                mouse_listener = mouse.Listener(
                    on_click=self._on_pynput_click,
                    on_move=self._on_pynput_move,
                )
                mouse_listener.daemon = True
                mouse_listener.start()
                m_deadline = time.monotonic() + 0.25
                while time.monotonic() < m_deadline:
                    if getattr(mouse_listener, "_ready", False):
                        break
                    if not mouse_listener.is_alive():
                        break
                    time.sleep(0.01)
                if not mouse_listener.is_alive():
                    logger.warning(
                        "Global mouse hook did not stay active; falling back to OS mouse state polling."
                    )
                    self._stop_pynput_listener(mouse_listener)
                    mouse_listener = None
            except Exception as mouse_exc:
                logger.warning(
                    "Global mouse hook unavailable (%s); falling back to OS mouse state polling.",
                    mouse_exc,
                )
                mouse_listener = None

            with self._lock:
                self._kb_listener = kb_listener
                self._mouse_listener = mouse_listener
                self._running = True
                self._available = True
                self._error_reason = None
            self._start_sync_thread()
            logger.info(
                "Global hotkey listener started (target_key=%s, dwell_ms=%d, mouse_hook=%s).",
                self.target_key,
                self.dwell_ms,
                mouse_listener is not None,
            )
            return True
        except Exception as exc:
            for listener in (kb_listener, mouse_listener):
                if listener is not None:
                    self._stop_pynput_listener(listener)
            with self._lock:
                self._reset_input_state_locked()
                self._kb_listener = None
                self._mouse_listener = None
                self._running = False
                self._available = False
                self._error_reason = (
                    f"Global hotkey listener could not start ({exc}). "
                    "Use the main window drop zone or Summon Donut."
                )
            logger.warning("Global hotkey listener could not start: %s", exc)
            return False

    @staticmethod
    def _stop_pynput_listener(listener: Any, timeout_s: float = 0.35) -> None:
        """Stop a pynput listener on a daemon thread so X11/Xlib shutdown cannot deadlock."""
        def _do_stop() -> None:
            try:
                listener.stop()
            except Exception:
                pass

        stopper = threading.Thread(target=_do_stop, daemon=True)
        stopper.start()
        stopper.join(timeout=max(0.05, float(timeout_s)))

    def stop(self) -> None:
        """Stop listening to hooks, cancel pending dwell timers, and reset state."""
        with self._lock:
            kb_listener = self._kb_listener
            mouse_listener = self._mouse_listener
            sync_thread = self._sync_thread
            self._kb_listener = None
            self._mouse_listener = None
            self._sync_thread = None
            self._running = False
            self._available = False
            self._reset_input_state_locked()

        self._sync_stop_event.set()
        self._sync_wake_event.set()

        for listener in (kb_listener, mouse_listener):
            if listener is not None:
                self._stop_pynput_listener(listener)

        if sync_thread is not None and sync_thread.is_alive():
            sync_thread.join(timeout=0.5)

    def _start_sync_thread(self) -> None:
        if self._mouse_pressed_provider is None and self._key_pressed_provider is None:
            return
        self._sync_stop_event.clear()
        self._sync_wake_event.clear()
        thread = threading.Thread(target=self._sync_loop, name="smol-hook-sync", daemon=True)
        self._sync_thread = thread
        thread.start()

    def _wake_sync_locked(self) -> None:
        if self._key_held or self._mouse_held or self._is_summoned:
            self._sync_wake_event.set()

    def _sync_loop(self) -> None:
        """Self-heal missed release/press events & track drag movement while active; 0% idle CPU."""
        while not self._sync_stop_event.is_set():
            # Sleep completely idle until either a key or mouse button is active
            with self._lock:
                active = self._key_held or self._mouse_held or self._is_summoned
            if not active:
                self._sync_wake_event.wait(timeout=1.0)
                self._sync_wake_event.clear()
                continue

            self._sync_os_state()
            self._sync_stop_event.wait(self._SYNC_INTERVAL_S)

    def _sync_os_state(self) -> None:
        """Reconcile OS key/mouse/cursor state while an interaction is underway."""
        fire_start = False
        fire_end = False

        actual_mouse: Optional[bool] = None
        if self._mouse_pressed_provider is not None:
            try:
                actual_mouse = bool(self._mouse_pressed_provider())
            except Exception:
                actual_mouse = None

        cursor_pos: Optional[Tuple[int, int]] = None
        if self._cursor_provider is not None:
            try:
                cx, cy = self._cursor_provider()
                cursor_pos = (int(cx), int(cy))
            except Exception:
                cursor_pos = None

        actual_key: Optional[bool] = None
        if self._key_pressed_provider is not None:
            try:
                actual_key = self._key_pressed_provider(self.target_key)
            except Exception:
                actual_key = None

        with self._lock:
            if not self._running:
                return

            # Reconcile missed KeyRelease (only if key came from OS or OS explicitly says False)
            if self._key_held and self._key_from_os and actual_key is False:
                self._pressed_keys.clear()
                self._key_held = False
                self._key_from_os = False
                self._cancel_dwell_locked()
                if self._is_summoned:
                    self._is_summoned = False
                    fire_end = True

            # Reconcile mouse state when provider is available
            if actual_mouse is True:
                if not self._mouse_held:
                    # Missed ButtonPress (e.g. Ctrl held first & mouse hook missed click)
                    self._mouse_held = True
                    self._mouse_from_os = True
                    self._mouse_down_pos = cursor_pos
                    self._drag_moved = cursor_pos is None or self.drag_threshold_px <= 0.0
                elif (
                    self._mouse_from_os
                    and not self._drag_moved
                    and cursor_pos is not None
                    and self._mouse_down_pos is not None
                ):
                    dist = math.hypot(
                        cursor_pos[0] - self._mouse_down_pos[0],
                        cursor_pos[1] - self._mouse_down_pos[1],
                    )
                    if dist >= self.drag_threshold_px:
                        self._drag_moved = True
                if self._maybe_arm_dwell_locked():
                    fire_start = True
            elif actual_mouse is False and self._mouse_held and self._mouse_from_os:
                self._mouse_held = False
                self._mouse_from_os = False
                self._mouse_down_pos = None
                self._drag_moved = False
                self._cancel_dwell_locked()
                if self._is_summoned:
                    self._is_summoned = False
                    fire_end = True

        if fire_start and self.on_hold_start:
            self.on_hold_start()
        elif fire_end and self.on_hold_end:
            self.on_hold_end()

    @classmethod
    def _extract_key_token(cls, key: Any) -> Optional[str]:
        """Extract normalized key token from a pynput key object, KeyCode, or mock."""
        if key is None:
            return None

        key_name = getattr(key, "name", None)
        if key_name:
            lowered = str(key_name).strip().lower().replace(" ", "_")
            return cls._TOKEN_ALIASES.get(lowered, lowered)

        vk = getattr(key, "vk", None)
        char = getattr(key, "char", None)
        if char and isinstance(char, str):
            # Ignore non-printable control characters emitted when Ctrl+<letter> is held
            if len(char) == 1 and ord(char) >= 32:
                cleaned = char.strip().lower()
                if cleaned:
                    return cls._TOKEN_ALIASES.get(cleaned, cleaned)
            elif len(char) > 1:
                cleaned = char.strip().lower().replace(" ", "_")
                if cleaned:
                    return cls._TOKEN_ALIASES.get(cleaned, cleaned)

        if vk is not None:
            try:
                vk_int = int(vk)
            except (TypeError, ValueError):
                vk_int = -1
            if vk_int in cls._VK_FALLBACKS:
                return cls._VK_FALLBACKS[vk_int]
            # Win32 F1..F24
            if 0x70 <= vk_int <= 0x87:
                return f"f{vk_int - 0x70 + 1}"
            # X11 F1..F24 (XK_F1 = 0xFFBE)
            if 0xFFBE <= vk_int <= 0xFFD5:
                return f"f{vk_int - 0xFFBE + 1}"
            # ASCII letters / digits
            if 0x30 <= vk_int <= 0x39 or 0x41 <= vk_int <= 0x5A:
                return chr(vk_int).lower()
            if 0x61 <= vk_int <= 0x7A:
                return chr(vk_int)

        return None

    def _matches_target(self, token: str) -> bool:
        if self.target_key in self._MODIFIER_FAMILIES:
            allowed = self._MODIFIER_FAMILIES[self.target_key]
            mapped = self._TOKEN_ALIASES.get(token, token)
            return mapped in allowed or token in allowed
        return token == self.target_key

    def _cancel_dwell_locked(self) -> None:
        self._dwell_gen += 1
        if self._dwell_timer is not None:
            try:
                self._dwell_timer.cancel()
            except Exception:
                pass
            self._dwell_timer = None

    def _maybe_arm_dwell_locked(self) -> bool:
        """Arm the hold-dwell timer if key AND active mouse drag are held."""
        if not (self._key_held and self._mouse_held and self._drag_moved):
            return False
        if self._is_summoned:
            return False
        if self.dwell_ms <= 0:
            self._is_summoned = True
            return True
        if self._dwell_timer is not None:
            return False

        self._dwell_gen += 1
        gen = self._dwell_gen
        timer = threading.Timer(
            self.dwell_ms / 1000.0,
            self._on_dwell_elapsed,
            args=(gen,),
        )
        timer.daemon = True
        self._dwell_timer = timer
        timer.start()
        return False

    def _on_dwell_elapsed(self, gen: int) -> None:
        fire_start = False
        with self._lock:
            if gen != self._dwell_gen:
                return
            self._dwell_timer = None
            if self._key_held and self._mouse_held and self._drag_moved and not self._is_summoned:
                self._is_summoned = True
                fire_start = True
        if fire_start and self.on_hold_start:
            self.on_hold_start()

    def _on_pynput_press(self, key: Any) -> None:
        self._handle_press(key, from_os=True)

    def _on_pynput_release(self, key: Any) -> None:
        self._handle_release(key)

    def _on_pynput_click(self, x: int, y: int, button: Any, pressed: bool) -> None:
        self._handle_mouse_click(x, y, button, pressed, from_os=True)

    def _on_pynput_move(self, x: int, y: int) -> None:
        self._handle_mouse_move(x, y)

    def _handle_press(self, key: Any, from_os: bool = False) -> None:
        token = self._extract_key_token(key)
        if not token:
            return

        if token == "esc":
            cancel_needed = False
            with self._lock:
                was_active = self._is_summoned or (self._dwell_timer is not None) or self._key_held
                self._cancel_dwell_locked()
                self._pressed_keys.clear()
                self._key_held = False
                self._key_from_os = False
                if self._is_summoned or was_active:
                    self._is_summoned = False
                    cancel_needed = True
            if cancel_needed and self.on_cancel:
                self.on_cancel()
            return

        instant_start = False
        with self._lock:
            if not self._matches_target(token):
                return
            self._pressed_keys.add(token)
            self._key_held = True
            self._key_from_os = self._key_from_os or from_os
            if not self._mouse_held and self._mouse_pressed_provider is not None:
                try:
                    if self._mouse_pressed_provider():
                        # Mouse button was already held before trigger key press (mid-drag)
                        self._mouse_held = True
                        self._mouse_from_os = True
                        self._drag_moved = True
                except Exception:
                    pass
            self._wake_sync_locked()
            instant_start = self._maybe_arm_dwell_locked()

        if instant_start and self.on_hold_start:
            self.on_hold_start()

    def _handle_release(self, key: Any) -> None:
        token = self._extract_key_token(key)
        if not token or token == "esc":
            return

        fire_end = False
        with self._lock:
            if not self._matches_target(token):
                return
            self._pressed_keys.discard(token)
            if not any(self._matches_target(k) for k in self._pressed_keys):
                self._key_held = False
                self._key_from_os = False
                self._cancel_dwell_locked()
                if self._is_summoned:
                    self._is_summoned = False
                    fire_end = True

        if fire_end and self.on_hold_end:
            self.on_hold_end()

    def _handle_mouse_click(
        self,
        x: int,
        y: int,
        button: Any,
        pressed: bool,
        from_os: bool = False,
    ) -> None:
        btn_name = getattr(button, "name", str(button)).lower()
        if "left" not in btn_name and btn_name != "button.left":
            return
        self.set_mouse_pressed(
            bool(pressed),
            pos=(int(x), int(y)),
            require_move=self.drag_threshold_px > 0.0,
            from_os=from_os,
        )

    def _handle_mouse_move(self, x: int, y: int) -> None:
        instant_start = False
        with self._lock:
            if not self._mouse_held or self._drag_moved:
                return
            if self._mouse_down_pos is None:
                self._mouse_down_pos = (int(x), int(y))
                return
            dist = math.hypot(int(x) - self._mouse_down_pos[0], int(y) - self._mouse_down_pos[1])
            if dist < self.drag_threshold_px:
                return
            self._drag_moved = True
            instant_start = self._maybe_arm_dwell_locked()

        if instant_start and self.on_hold_start:
            self.on_hold_start()

    def set_mouse_pressed(
        self,
        pressed: bool,
        pos: Optional[Tuple[int, int]] = None,
        require_move: bool = False,
        from_os: bool = False,
    ) -> None:
        """Update primary mouse button drag state and evaluate dwell/release."""
        instant_start = False
        fire_end = False
        with self._lock:
            if pressed:
                was_held = self._mouse_held
                self._mouse_held = True
                self._mouse_from_os = self._mouse_from_os or from_os
                if not was_held:
                    self._mouse_down_pos = pos
                    self._drag_moved = not require_move
                elif not require_move:
                    self._drag_moved = True
                self._wake_sync_locked()
                instant_start = self._maybe_arm_dwell_locked()
            else:
                self._mouse_held = False
                self._mouse_from_os = False
                self._mouse_down_pos = None
                self._drag_moved = False
                self._cancel_dwell_locked()
                if self._is_summoned:
                    self._is_summoned = False
                    fire_end = True

        if instant_start and self.on_hold_start:
            self.on_hold_start()
        elif fire_end and self.on_hold_end:
            self.on_hold_end()
