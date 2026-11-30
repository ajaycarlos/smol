"""Dropzone folder watcher for automated file compression.

Uses QFileSystemWatcher to monitor a user-designated dropzone folder,
debounces writes to avoid processing partially-written files, and safely
notifies the pipeline without re-compressing output files.
"""

import logging
from pathlib import Path
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QFileSystemWatcher, QObject, QTimer

from smol.core.validators import is_supported_drop_path

logger = logging.getLogger(__name__)


class DropzoneFolderWatcher(QObject):
    """Monitors a local filesystem directory for newly dropped files."""

    def __init__(
        self,
        on_files_detected: Optional[Callable[[List[Path]], None]] = None,
        output_suffix: str = "_smol",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._on_files_detected = on_files_detected
        self._output_suffix = output_suffix
        self._watched_dir: Optional[Path] = None
        self._known_files: Dict[str, Tuple[int, float]] = {}  # key -> (size, mtime)
        self._pending_files: Set[Path] = set()

        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_directory_changed)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(450)
        self._debounce_timer.timeout.connect(self._process_pending_files)

    def set_callback(self, callback: Callable[[List[Path]], None]) -> None:
        self._on_files_detected = callback

    def set_output_suffix(self, suffix: str) -> None:
        self._output_suffix = suffix

    @property
    def is_active(self) -> bool:
        return self._watched_dir is not None and len(self._watcher.directories()) > 0

    @property
    def watched_directory(self) -> Optional[Path]:
        return self._watched_dir

    def start_watching(self, directory_path: Path) -> bool:
        """Start monitoring directory_path for new files."""
        self.stop_watching()
        target = Path(directory_path).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            logger.warning("Cannot watch folder %s: directory does not exist.", target)
            return False

        # Index existing files so we don't accidentally ingest everything already present
        self._known_files.clear()
        try:
            for item in target.iterdir():
                if item.is_file():
                    stat = item.stat()
                    self._known_files[str(item.resolve())] = (stat.st_size, stat.st_mtime)
        except OSError as exc:
            logger.error("Failed to index initial files in %s: %s", target, exc)

        self._watched_dir = target
        self._watcher.addPath(str(target))
        logger.info("Started watching dropzone folder: %s", target)
        return True

    def stop_watching(self) -> None:
        """Stop monitoring the dropzone directory."""
        if self._watched_dir is not None:
            current_dirs = self._watcher.directories()
            if current_dirs:
                self._watcher.removePaths(current_dirs)
            logger.info("Stopped watching dropzone folder: %s", self._watched_dir)
            self._watched_dir = None
        self._debounce_timer.stop()
        self._pending_files.clear()

    def _on_directory_changed(self, path_str: str) -> None:
        if self._watched_dir is None:
            return
        try:
            current_files = list(self._watched_dir.iterdir())
        except OSError:
            return

        for f in current_files:
            if not f.is_file():
                continue
            name = f.name
            # Skip hidden, temporary, or already-compressed output files
            if name.startswith(".") or name.startswith("~"):
                continue
            if self._output_suffix and self._output_suffix in f.stem:
                continue
            if not is_supported_drop_path(f):
                continue

            resolved_str = str(f.resolve())
            try:
                stat = f.stat()
            except OSError:
                continue

            last_info = self._known_files.get(resolved_str)
            if last_info is None:
                # Newly added file!
                self._pending_files.add(f)
            elif stat.st_mtime > last_info[1] + 1.0 and stat.st_size != last_info[0]:
                # Modified file with changed size
                self._pending_files.add(f)

        if self._pending_files:
            self._debounce_timer.start()

    def _process_pending_files(self) -> None:
        if not self._pending_files:
            return

        ready_files: List[Path] = []
        still_pending: Set[Path] = set()

        for f in self._pending_files:
            if not f.exists():
                continue
            try:
                stat = f.stat()
                sz = stat.st_size
                if sz <= 0:
                    still_pending.add(f)
                    continue

                # Verify file can be opened for reading (writer has finished closing it)
                with f.open("rb") as handle:
                    handle.read(16)

                self._known_files[str(f.resolve())] = (sz, stat.st_mtime)
                ready_files.append(f)
            except (OSError, PermissionError):
                still_pending.add(f)

        self._pending_files = still_pending
        if still_pending:
            self._debounce_timer.start(500)

        if ready_files and self._on_files_detected:
            logger.info("Dropzone watcher detected %d new file(s): %s", len(ready_files), [p.name for p in ready_files])
            self._on_files_detected(ready_files)
