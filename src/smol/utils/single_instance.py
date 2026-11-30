"""Cross-platform single-instance lock and activation IPC for SMOL.

Prevents duplicate SMOL processes and duplicate system tray icons on Linux and
Windows 7/10/11 while recovering cleanly from stale lock files left by crashes
or SIGKILL. When a second instance is launched, it signals the running instance
to bring its window to the front and exits cleanly with status 0.
"""

import atexit
import ctypes
import errno
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

try:
    import fcntl  # type: ignore
except ImportError:
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt  # type: ignore
except ImportError:
    msvcrt = None  # type: ignore[assignment]

from smol.config.store import get_default_config_path

logger = logging.getLogger(__name__)

# On Windows, msvcrt.locking applies mandatory byte-range locking. Locking at a high
# offset (>64 KB) ensures the JSON header (PID, port, token) at bytes 0..4096 remains
# readable by secondary instances and inspectable without WinError 33 sharing violations.
_WIN_LOCK_OFFSET = 65536


def get_default_lock_path() -> Path:
    """Return the platform-standard per-user lock file path for SMOL."""
    return get_default_config_path().parent / "smol.lock"


def is_pid_alive(pid: int) -> bool:
    """Return True if *pid* refers to a live, non-zombie process."""
    if not isinstance(pid, int) or pid <= 0:
        return False

    if sys.platform == "win32":
        return _is_pid_alive_windows(pid)
    return _is_pid_alive_posix(pid)


def _is_pid_alive_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False

    # On Linux, treat zombie ('Z') processes as dead so stale locks recover immediately.
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        if stat_path.is_file():
            content = stat_path.read_text(encoding="utf-8", errors="ignore")
            rparen = content.rfind(")")
            if rparen != -1 and len(content) > rparen + 2:
                state = content[rparen + 2]
                if state == "Z":
                    return False
    except OSError:
        pass
    return True


def _is_pid_alive_windows(pid: int) -> bool:
    # PROCESS_QUERY_LIMITED_INFORMATION (0x1000) is supported on Windows Vista/7/10/11.
    process_query_limited_info = 0x1000
    still_active = 259
    error_access_denied = 5

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(process_query_limited_info, False, int(pid))
    if not handle:
        return ctypes.GetLastError() == error_access_denied  # type: ignore[attr-defined]

    try:
        exit_code = ctypes.c_ulong()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return exit_code.value == still_active
        return False
    finally:
        kernel32.CloseHandle(handle)


def _parse_lock_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    text = raw_text.strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            return None
    # Fallback for plain PID lock files
    first_line = text.splitlines()[0].strip()
    if first_line.isdigit():
        return {"pid": int(first_line)}
    return None


class SingleInstanceGuard:
    """OS-backed single-instance lock with loopback activation signaling."""

    def __init__(
        self,
        lock_path: Optional[Path] = None,
        on_activate: Optional[Callable[[], None]] = None,
    ) -> None:
        self.lock_path: Path = Path(lock_path) if lock_path is not None else get_default_lock_path()
        self._on_activate = on_activate

        self._lock = threading.RLock()
        self._lock_fd: Optional[int] = None
        self._pid_fallback_mode: bool = False
        self._acquired: bool = False
        self._recovered_stale: bool = False
        self._stale_pid: Optional[int] = None

        self._token: str = ""
        self._port: Optional[int] = None
        self._server_sock: Optional[socket.socket] = None
        self._server_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._atexit_registered: bool = False

    @property
    def is_acquired(self) -> bool:
        return self._acquired

    @property
    def recovered_stale(self) -> bool:
        return self._recovered_stale

    @property
    def stale_pid(self) -> Optional[int]:
        return self._stale_pid

    @property
    def port(self) -> Optional[int]:
        return self._port

    def set_activate_callback(self, callback: Optional[Callable[[], None]]) -> None:
        """Set or replace the callback invoked when a second launch signals activation."""
        with self._lock:
            self._on_activate = callback

    def _try_lock_fd(self, fd: int) -> str:
        """Attempt non-blocking OS lock on *fd*.

        Returns ``"locked"``, ``"busy"``, or ``"unsupported"``.
        """
        if sys.platform == "win32" and msvcrt is not None:
            try:
                os.lseek(fd, _WIN_LOCK_OFFSET, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                os.lseek(fd, 0, os.SEEK_SET)
                return "locked"
            except OSError:
                return "busy"

        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return "locked"
            except BlockingIOError:
                return "busy"
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    return "busy"
                if exc.errno in (errno.ENOLCK, errno.ENOSYS):
                    return "unsupported"
                return "busy"

        return "unsupported"

    def _unlock_fd(self, fd: int) -> None:
        if sys.platform == "win32" and msvcrt is not None:
            try:
                os.lseek(fd, _WIN_LOCK_OFFSET, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                os.lseek(fd, 0, os.SEEK_SET)
            except OSError:
                pass
            return

        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass

    def _read_fd_payload(self, fd: int) -> Optional[Dict[str, Any]]:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 4096).decode("utf-8", errors="ignore")
            return _parse_lock_payload(raw)
        except OSError:
            return None

    def _write_fd_payload(self, fd: int, payload: Dict[str, Any]) -> None:
        data = (json.dumps(payload) + "\n").encode("utf-8")
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, data)
        try:
            os.fsync(fd)
        except OSError:
            pass

    def _start_ipc_server(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(5)
        sock.settimeout(0.25)
        self._server_sock = sock
        self._port = int(sock.getsockname()[1])
        self._token = secrets.token_hex(16)
        self._stop_event.clear()

        thread = threading.Thread(
            target=self._serve_activations,
            name="smol-instance-ipc",
            daemon=True,
        )
        thread.start()
        self._server_thread = thread

    def _serve_activations(self) -> None:
        sock = self._server_sock
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            try:
                with conn:
                    conn.settimeout(1.0)
                    raw = conn.recv(1024).decode("utf-8", errors="ignore").strip()
                    parts = raw.split(" ", 1)
                    if (
                        len(parts) == 2
                        and parts[0] == "SHOW"
                        and secrets.compare_digest(parts[1], self._token)
                    ):
                        conn.sendall(b"OK\n")
                        cb = self._on_activate
                        if cb is not None:
                            try:
                                cb()
                            except Exception:
                                logger.exception("Error while handling single-instance activation.")
                    else:
                        conn.sendall(b"ERR\n")
            except OSError:
                continue

    def acquire(self, start_server: bool = True) -> bool:
        """Try to acquire the single-instance lock.

        Returns True if this process now owns the lock, or False if another live
        SMOL instance already holds it.
        """
        with self._lock:
            if self._acquired:
                return True

            self._recovered_stale = False
            self._stale_pid = None
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)

            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            lock_state = self._try_lock_fd(fd)

            if lock_state == "busy":
                existing = self._read_fd_payload(fd)
                old_pid = existing.get("pid") if existing else None
                if isinstance(old_pid, int) and not is_pid_alive(old_pid):
                    # Brief retry in case the previous owner is mid-shutdown.
                    time.sleep(0.05)
                    lock_state = self._try_lock_fd(fd)

                if lock_state == "busy":
                    os.close(fd)
                    return False

            existing = self._read_fd_payload(fd)
            old_pid = existing.get("pid") if existing else None

            if lock_state == "unsupported":
                if isinstance(old_pid, int) and old_pid != os.getpid() and is_pid_alive(old_pid):
                    os.close(fd)
                    return False
                self._pid_fallback_mode = True
            else:
                self._pid_fallback_mode = False

            if isinstance(old_pid, int) and old_pid != os.getpid() and not is_pid_alive(old_pid):
                self._recovered_stale = True
                self._stale_pid = old_pid
                logger.warning(
                    "Recovered stale SMOL lock file (dead PID %s) at %s.",
                    old_pid,
                    self.lock_path,
                )

            if start_server:
                try:
                    self._start_ipc_server()
                except OSError as exc:
                    logger.warning("Could not start single-instance IPC listener: %s", exc)
                    self._port = None
                    self._token = ""

            payload: Dict[str, Any] = {"pid": os.getpid()}
            if self._port is not None:
                payload["port"] = self._port
                payload["token"] = self._token

            self._write_fd_payload(fd, payload)
            self._lock_fd = fd
            self._acquired = True

            if not self._atexit_registered:
                atexit.register(self.release)
                self._atexit_registered = True

            return True

    def read_owner_info(self) -> Optional[Dict[str, Any]]:
        """Read the current lock file metadata if present."""
        with self._lock:
            if self._lock_fd is not None:
                payload = self._read_fd_payload(self._lock_fd)
                if payload is not None:
                    return payload
        try:
            raw = self.lock_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        return _parse_lock_payload(raw)

    def notify_existing_instance(self, timeout: float = 1.5) -> bool:
        """Signal the active SMOL instance to bring its window to the front."""
        deadline = time.monotonic() + max(0.2, timeout)
        info: Optional[Dict[str, Any]] = None
        while time.monotonic() < deadline:
            info = self.read_owner_info()
            if info and info.get("port") and info.get("token"):
                break
            time.sleep(0.05)

        if not info:
            return False

        port = info.get("port")
        token = info.get("token")
        if not isinstance(port, int) or not isinstance(token, str) or not token:
            return False

        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
                conn.settimeout(timeout)
                conn.sendall(f"SHOW {token}\n".encode("utf-8"))
                reply = conn.recv(64).decode("utf-8", errors="ignore").strip()
                return reply == "OK"
        except OSError as exc:
            logger.debug("Could not signal existing SMOL instance on port %s: %s", port, exc)
            return False

    def release(self) -> None:
        """Release the single-instance lock, stop IPC listener, and remove own lock file."""
        with self._lock:
            if not self._acquired and self._lock_fd is None:
                return

            self._stop_event.set()

            sock = self._server_sock
            self._server_sock = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

            thread = self._server_thread
            self._server_thread = None
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=0.5)

            fd = self._lock_fd
            self._lock_fd = None
            if fd is not None:
                if not self._pid_fallback_mode:
                    self._unlock_fd(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass

            # Only remove lock_path if it still belongs to this process.
            info = self.read_owner_info()
            if info is None or info.get("pid") == os.getpid():
                try:
                    self.lock_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass

            self._acquired = False
            self._port = None
            self._token = ""
