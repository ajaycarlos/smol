"""Safe trash and undo manager for SMOL.

Provides safe 'Replace Original' support by moving the original file to
the OS Trash / Recycle Bin (compliant with FreeDesktop.org Trash specification
on Linux) rather than destructive deletion, and maintains an in-memory
undo/restore stack so users can safely revert any replacement.
"""

from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import shutil
import sys
import time
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class ReplaceUndoEntry:
    """Represents a single replaced file and the location of its trashed original."""

    source_path: Path
    trashed_file_path: Path
    trash_info_path: Optional[Path] = None
    backup_path: Optional[Path] = None
    timestamp: float = 0.0


class TrashUndoManager:
    """Manages safe trashing of replaced files and restoration on undo."""

    def __init__(self, fallback_dir: Optional[Path] = None) -> None:
        self._history: List[ReplaceUndoEntry] = []
        if fallback_dir is not None:
            self._fallback_dir = fallback_dir
        else:
            self._fallback_dir = Path.home() / ".local" / "share" / "smol" / "trash_backup"

    def _get_linux_trash_dirs(self) -> Tuple[Path, Path]:
        data_home = os.environ.get("XDG_DATA_HOME")
        base = Path(data_home) if data_home else Path.home() / ".local" / "share"
        trash_dir = base / "Trash"
        files_dir = trash_dir / "files"
        info_dir = trash_dir / "info"
        files_dir.mkdir(parents=True, exist_ok=True)
        info_dir.mkdir(parents=True, exist_ok=True)
        return files_dir, info_dir

    def safe_trash_file(self, path: Path) -> Tuple[Optional[Path], Optional[Path]]:
        """Move path safely to OS trash or local backup directory without deleting."""
        if not path.exists():
            return None, None

        if sys.platform.startswith("linux"):
            try:
                files_dir, info_dir = self._get_linux_trash_dirs()
                dest_name = path.name
                counter = 1
                dest_path = files_dir / dest_name
                while dest_path.exists():
                    dest_path = files_dir / f"{path.stem}_{counter}{path.suffix}"
                    counter += 1

                info_path = info_dir / f"{dest_path.name}.trashinfo"
                iso_date = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                trash_info_content = (
                    "[Trash Info]\n"
                    f"Path={path.resolve()}\n"
                    f"DeletionDate={iso_date}\n"
                )
                info_path.write_text(trash_info_content, encoding="utf-8")
                shutil.move(str(path), str(dest_path))
                logger.info("Moved %s safely to Linux trash: %s", path, dest_path)
                return dest_path, info_path
            except Exception as exc:
                logger.warning("Could not move %s to XDG trash (%s); falling back to backup dir.", path, exc)

        # Fallback for Windows or restricted Linux
        try:
            self._fallback_dir.mkdir(parents=True, exist_ok=True)
            ts = int(time.time() * 1000)
            backup_path = self._fallback_dir / f"{ts}_{path.name}"
            shutil.move(str(path), str(backup_path))
            logger.info("Moved %s to backup trash directory: %s", path, backup_path)
            return backup_path, None
        except Exception as exc:
            logger.error("Failed to trash %s: %s", path, exc)
            return None, None

    def record_replacement(
        self,
        source_path: Path,
        trashed_file_path: Path,
        trash_info_path: Optional[Path] = None,
    ) -> ReplaceUndoEntry:
        """Record a replacement operation in the undo history."""
        entry = ReplaceUndoEntry(
            source_path=source_path,
            trashed_file_path=trashed_file_path,
            trash_info_path=trash_info_path,
            timestamp=time.time(),
        )
        self._history.append(entry)
        return entry

    @property
    def can_undo(self) -> bool:
        return len(self._history) > 0

    def undo_last(self) -> Optional[ReplaceUndoEntry]:
        """Undo the most recent replace-original operation by restoring the original."""
        if not self._history:
            return None
        entry = self._history.pop()
        if not entry.trashed_file_path.exists():
            logger.warning("Cannot restore %s: trashed file missing at %s.", entry.source_path, entry.trashed_file_path)
            return None

        try:
            # If a file is currently at source_path (the compressed version), remove or rename it
            if entry.source_path.exists():
                try:
                    entry.source_path.unlink()
                except OSError:
                    pass
            shutil.move(str(entry.trashed_file_path), str(entry.source_path))
            if entry.trash_info_path and entry.trash_info_path.exists():
                try:
                    entry.trash_info_path.unlink()
                except OSError:
                    pass
            logger.info("Successfully restored original file %s from trash.", entry.source_path)
            return entry
        except Exception as exc:
            logger.error("Error restoring original %s: %s", entry.source_path, exc)
            return None


GLOBAL_TRASH_UNDO_MANAGER = TrashUndoManager()
