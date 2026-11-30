"""Results and compression statistics view.

Displays original vs. compressed size, space saved, percentage reduction,
target achievement status, output path, image/PDF preview thumbnails, and
quick Open Folder / Open File actions.
"""

from pathlib import Path
from typing import List, Optional, Set

from PyQt5.QtCore import QMimeData, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from smol.core.models import CompressionJob, FileType, JobStatus
from smol.utils.file_ops import open_file_default, reveal_in_file_manager
from smol.utils.formatting import format_bytes, format_duration_ms, format_reduction


def _build_thumbnail(job: CompressionJob, size: int = 48) -> QLabel:
    """Create a crisp preview badge/thumbnail for an image or PDF result."""
    thumb = QLabel()
    thumb.setFixedSize(size, size)
    thumb.setAlignment(Qt.AlignCenter)

    preview_path = job.output_path if (job.output_path and job.output_path.exists()) else job.source_path
    if job.file_type == FileType.IMAGE and preview_path.exists():
        pix = QPixmap(str(preview_path))
        if not pix.isNull():
            scaled = pix.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            thumb.setPixmap(scaled)
            thumb.setStyleSheet("border-radius: 8px; border: 1px solid #3c4054;")
            return thumb

    if job.file_type == FileType.PDF:
        thumb.setText("PDF")
        thumb.setStyleSheet(
            "background-color: #2c1e24; color: #fb7185; font-weight: 700; "
            "font-size: 11px; border-radius: 8px; border: 1px solid #4c2732;"
        )
        return thumb

    if job.file_type == FileType.DOCUMENT:
        ext_label = (preview_path.suffix.lstrip(".") or "DOC").upper()[:4]
        thumb.setText(ext_label)
        thumb.setStyleSheet(
            "background-color: #1c2538; color: #60a5fa; font-weight: 700; "
            "font-size: 11px; border-radius: 8px; border: 1px solid #2b3f66;"
        )
        return thumb

    if job.file_type == FileType.ARCHIVE:
        thumb.setText("ZIP")
        thumb.setStyleSheet(
            "background-color: #2a2417; color: #fbbf24; font-weight: 700; "
            "font-size: 11px; border-radius: 8px; border: 1px solid #4d3f1e;"
        )
        return thumb

    if job.file_type == FileType.VIDEO:
        thumb.setText("VID")
        thumb.setStyleSheet(
            "background-color: #231e36; color: #a78bfa; font-weight: 700; "
            "font-size: 11px; border-radius: 8px; border: 1px solid #3c3163;"
        )
        return thumb

    if job.file_type == FileType.AUDIO:
        thumb.setText("AUD")
        thumb.setStyleSheet(
            "background-color: #182b27; color: #34d399; font-weight: 700; "
            "font-size: 11px; border-radius: 8px; border: 1px solid #254b42;"
        )
        return thumb

    thumb.setText("FILE")
    thumb.setStyleSheet(
        "background-color: #1f2230; color: #94a3b8; font-weight: 700; "
        "font-size: 11px; border-radius: 8px; border: 1px solid #323648;"
    )
    return thumb


class BeforeAfterDialog(QDialog):
    """Split-screen interactive comparison viewer for original vs compressed image."""

    def __init__(
        self,
        job: CompressionJob,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.job = job
        self.setWindowTitle(f"SMOL Before & After — {job.source_path.name}")
        self.setMinimumSize(820, 560)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        # Header info
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(self.job.source_path.name)
        title_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
        saved_bytes, _, pct = format_reduction(self.job.original_size, self.job.compressed_size)
        subtitle_lbl = QLabel(
            f"{format_bytes(self.job.original_size)} → {format_bytes(self.job.compressed_size)} "
            f"({pct} reduction, {format_bytes(max(0, saved_bytes))} saved)"
        )
        subtitle_lbl.setStyleSheet("color: #38bdf8; font-size: 13px; font-weight: 600;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        header.addLayout(title_col, 1)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # Split screen container
        split_layout = QHBoxLayout()
        split_layout.setSpacing(14)

        # Left: Original
        orig_card = QFrame()
        orig_card.setObjectName("Card")
        orig_lay = QVBoxLayout(orig_card)
        orig_lay.setContentsMargins(12, 10, 12, 10)
        orig_lay.setSpacing(8)

        orig_hdr = QLabel(f"ORIGINAL ({format_bytes(self.job.original_size)})")
        orig_hdr.setObjectName("SectionHeading")
        orig_lay.addWidget(orig_hdr)

        orig_lbl = QLabel()
        orig_lbl.setAlignment(Qt.AlignCenter)
        orig_lbl.setStyleSheet("background-color: #12141c; border-radius: 8px;")
        if self.job.source_path.exists():
            pix_orig = QPixmap(str(self.job.source_path))
            if not pix_orig.isNull():
                orig_lbl.setPixmap(pix_orig.scaled(380, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                orig_dim = f"{pix_orig.width()} × {pix_orig.height()} px"
            else:
                orig_lbl.setText("No Preview")
                orig_dim = "Image"
        else:
            orig_lbl.setText("File moved or replaced")
            orig_dim = "Original"

        orig_lay.addWidget(orig_lbl, 1)
        orig_meta = QLabel(orig_dim)
        orig_meta.setObjectName("SubtitleLabel")
        orig_meta.setAlignment(Qt.AlignCenter)
        orig_lay.addWidget(orig_meta)
        split_layout.addWidget(orig_card, 1)

        # Right: Compressed
        comp_card = QFrame()
        comp_card.setObjectName("Card")
        comp_lay = QVBoxLayout(comp_card)
        comp_lay.setContentsMargins(12, 10, 12, 10)
        comp_lay.setSpacing(8)

        comp_hdr = QLabel(f"COMPRESSED ({format_bytes(self.job.compressed_size)}) — {pct}")
        comp_hdr.setStyleSheet("color: #10b981; font-weight: 700; font-size: 11px;")
        comp_lay.addWidget(comp_hdr)

        comp_lbl = QLabel()
        comp_lbl.setAlignment(Qt.AlignCenter)
        comp_lbl.setStyleSheet("background-color: #12141c; border-radius: 8px;")
        target_path = (
            self.job.output_path
            if (self.job.output_path and self.job.output_path.exists())
            else self.job.source_path
        )
        if target_path and target_path.exists():
            pix_comp = QPixmap(str(target_path))
            if not pix_comp.isNull():
                comp_lbl.setPixmap(pix_comp.scaled(380, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                comp_dim = f"{pix_comp.width()} × {pix_comp.height()} px"
            else:
                comp_lbl.setText("No Preview")
                comp_dim = "Image"
        else:
            comp_lbl.setText("No Output File")
            comp_dim = "Compressed"

        comp_lay.addWidget(comp_lbl, 1)
        comp_meta = QLabel(f"{comp_dim}  •  Strategy: {self.job.strategy_used or 'Optimized'}")
        comp_meta.setObjectName("SubtitleLabel")
        comp_meta.setAlignment(Qt.AlignCenter)
        comp_lay.addWidget(comp_meta)
        split_layout.addWidget(comp_card, 1)

        layout.addLayout(split_layout, 1)


class _ResultRowWidget(QFrame):
    """Displays metrics, preview, status, and actions for a single job."""

    def __init__(self, job: CompressionJob, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("ResultRow")
        self.job = job

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(12)

        root.addWidget(_build_thumbnail(job))

        info = QVBoxLayout()
        info.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        name_lbl = QLabel(job.source_path.name)
        name_lbl.setStyleSheet("font-weight: 600;")
        title_row.addWidget(name_lbl, 1)

        badge_lbl = QLabel(self._badge_text(job))
        badge_lbl.setStyleSheet(
            f"color: {self._badge_color(job)}; font-weight: 700; font-size: 11px;"
        )
        title_row.addWidget(badge_lbl)
        info.addLayout(title_row)

        if job.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED):
            saved_bytes, _, pct_badge = format_reduction(job.original_size, job.compressed_size)
            metrics_text = (
                f"{format_bytes(job.original_size)} → {format_bytes(job.compressed_size)}  •  "
                f"Saved {format_bytes(max(0, saved_bytes))} ({pct_badge})"
            )
            if job.elapsed_ms > 0:
                metrics_text += f"  •  {format_duration_ms(job.elapsed_ms)}"
            metrics_lbl = QLabel(metrics_text)
            metrics_lbl.setStyleSheet("font-size: 12px;")
            info.addWidget(metrics_lbl)

        if job.summary_message:
            msg_lbl = QLabel(job.summary_message)
            msg_lbl.setObjectName("SubtitleLabel")
            msg_lbl.setWordWrap(True)
            info.addWidget(msg_lbl)

        target_for_open = job.output_path or job.source_path
        if job.output_path is not None:
            path_lbl = QLabel(str(job.output_path))
            path_lbl.setObjectName("SubtitleLabel")
            path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            info.addWidget(path_lbl)

        root.addLayout(info, 1)

        actions = QVBoxLayout()
        actions.setSpacing(6)

        # Split-screen before/after preview for images
        if job.file_type == FileType.IMAGE and (
            (job.output_path and job.output_path.exists()) or job.source_path.exists()
        ):
            compare_btn = QPushButton("Compare 🔍")
            compare_btn.clicked.connect(self._open_comparison)
            actions.addWidget(compare_btn)

        folder_btn = QPushButton("Open Folder")
        folder_btn.clicked.connect(lambda: reveal_in_file_manager(target_for_open))
        folder_btn.setEnabled(target_for_open.exists())
        actions.addWidget(folder_btn)

        if job.output_path is not None and job.output_path.exists():
            open_btn = QPushButton("Open")
            open_btn.clicked.connect(lambda: open_file_default(job.output_path))  # type: ignore[arg-type]
            actions.addWidget(open_btn)

        if target_for_open.exists():
            copy_btn = QPushButton("Copy 📋")
            copy_btn.clicked.connect(lambda: self._copy_file(target_for_open, copy_btn))
            actions.addWidget(copy_btn)

        if job.metadata.get("replaced_original"):
            undo_btn = QPushButton("Undo Replace ↩")
            undo_btn.setStyleSheet("color: #fbbf24;")
            undo_btn.clicked.connect(lambda: self._undo_replace(undo_btn))
            actions.addWidget(undo_btn)

        actions.addStretch()
        root.addLayout(actions)

    def _open_comparison(self) -> None:
        dlg = BeforeAfterDialog(self.job, parent=self)
        dlg.exec_()

    def _copy_file(self, target_path: Path, button: QPushButton) -> None:
        app = QApplication.instance()
        if app:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(target_path))])
            mime.setText(str(target_path))
            app.clipboard().setMimeData(mime)
            button.setText("Copied! ✓")

    def _undo_replace(self, button: QPushButton) -> None:
        from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER
        restored = GLOBAL_TRASH_UNDO_MANAGER.undo_last()
        if restored:
            button.setText("Restored ✓")
            button.setEnabled(False)

    @staticmethod
    def _badge_text(job: CompressionJob) -> str:
        if job.status == JobStatus.SUCCESS:
            return "TARGET MET" if job.target_bytes else "COMPRESSED"
        if job.status == JobStatus.WARNING:
            return "ABOVE TARGET"
        if job.status == JobStatus.SKIPPED:
            return "SKIPPED (ALREADY SMALL)" if job.skipped_already_smaller else "KEPT ORIGINAL"
        if job.status == JobStatus.CANCELLED:
            return "CANCELLED"
        return "ERROR"

    @staticmethod
    def _badge_color(job: CompressionJob) -> str:
        if job.status == JobStatus.SUCCESS:
            return "#10b981"
        if job.status == JobStatus.WARNING:
            return "#f59e0b"
        if job.status == JobStatus.SKIPPED:
            return "#38bdf8"
        if job.status == JobStatus.CANCELLED:
            return "#94a3b8"
        return "#ef4444"


class ResultsView(QWidget):
    """Presents post-compression summary, previews, and folder actions."""

    results_cleared = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._jobs: List[CompressionJob] = []
        self._rows: List[_ResultRowWidget] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.summary_label = QLabel("No compressed files yet")
        self.summary_label.setObjectName("SubtitleLabel")
        header.addWidget(self.summary_label, 1)

        self.open_all_btn = QPushButton("Open Output Folder")
        self.open_all_btn.setEnabled(False)
        self.open_all_btn.clicked.connect(self._open_output_folders)
        header.addWidget(self.open_all_btn)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("GhostButton")
        self.clear_btn.setEnabled(False)
        self.clear_btn.clicked.connect(self.clear)
        header.addWidget(self.clear_btn)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._container = QWidget()
        self._list_layout = QVBoxLayout(self._container)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()
        scroll.setWidget(self._container)
        root.addWidget(scroll, 1)

    def add_results(self, jobs: List[CompressionJob]) -> None:
        """Prepend newest compression results to the results list."""
        for job in reversed(jobs):
            self._jobs.insert(0, job)
            row = _ResultRowWidget(job)
            self._rows.insert(0, row)
            self._list_layout.insertWidget(0, row)
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        if not self._jobs:
            self.summary_label.setText("No compressed files yet")
            self.open_all_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)
            return

        total_orig = sum(
            j.original_size for j in self._jobs
            if j.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED)
        )
        total_final = sum(
            j.compressed_size for j in self._jobs
            if j.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED)
        )
        saved = max(0, total_orig - total_final)
        _, _, badge = format_reduction(total_orig, total_final)
        outputs_exist = any(j.output_path and j.output_path.exists() for j in self._jobs)

        self.summary_label.setText(
            f"{len(self._jobs)} item{'s' if len(self._jobs) != 1 else ''}  •  "
            f"Total saved: {format_bytes(saved)} ({badge})"
        )
        self.open_all_btn.setEnabled(outputs_exist)
        self.clear_btn.setEnabled(True)

    def _open_output_folders(self) -> None:
        opened_dirs: Set[Path] = set()
        for job in self._jobs:
            if job.output_path and job.output_path.exists():
                parent = job.output_path.parent.resolve()
                if parent not in opened_dirs:
                    opened_dirs.add(parent)
                    reveal_in_file_manager(job.output_path)

    def clear(self) -> None:
        for row in self._rows:
            self._list_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self._jobs.clear()
        self._refresh_summary()
        self.results_cleared.emit()
