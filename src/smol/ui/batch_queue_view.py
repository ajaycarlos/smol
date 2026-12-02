"""Batch compression queue view.

Displays real-time progress bars, individual file statuses, per-file error
messages, and cancellation controls when processing one or more files.
"""

from typing import Dict, List, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from smol.core.models import CompressionJob, JobStatus
from smol.ui.theme import ThemePalette, get_theme_palette
from smol.utils.formatting import format_bytes


class _QueueRowWidget(QFrame):
    """Single item row inside BatchQueueView."""

    def __init__(
        self,
        job: CompressionJob,
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("QueueRow")
        self._job = job
        self._palette = palette or get_theme_palette()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)

        self.name_label = QLabel(job.source_path.name)
        self.name_label.setStyleSheet("font-weight: 600;")
        top.addWidget(self.name_label, 1)

        size_text = format_bytes(job.original_size) if job.original_size > 0 else "—"
        self.size_label = QLabel(size_text)
        self.size_label.setObjectName("SubtitleLabel")
        top.addWidget(self.size_label)

        self.status_badge = QLabel("Queued")
        top.addWidget(self.status_badge)
        layout.addLayout(top)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(job.progress)
        layout.addWidget(self.progress_bar)

        self.detail_label = QLabel("")
        self.detail_label.setObjectName("SubtitleLabel")
        self.detail_label.setWordWrap(True)
        self.detail_label.hide()
        layout.addWidget(self.detail_label)

        self.update_from_job(job)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update_from_job(self._job)

    def update_progress_only(self, progress: int) -> None:
        self._job.progress = max(0, min(100, int(progress)))
        self.progress_bar.setValue(self._job.progress)
        self.status_badge.setText(f"Compressing ({self._job.progress}%)")
        self.status_badge.setStyleSheet(
            f"color: {self._palette.accent}; font-size: 11px; font-weight: 700;"
        )

    def update_from_job(self, job: CompressionJob) -> None:
        self._job = job
        p = self._palette
        self.progress_bar.setValue(max(0, min(100, int(job.progress))))
        if job.original_size > 0:
            self.size_label.setText(format_bytes(job.original_size))

        color_map = {
            JobStatus.PENDING: p.text_muted,
            JobStatus.RUNNING: p.accent,
            JobStatus.SUCCESS: p.success,
            JobStatus.SKIPPED: p.info,
            JobStatus.WARNING: p.warning,
            JobStatus.ERROR: p.error,
            JobStatus.CANCELLED: p.text_muted,
        }
        label_map = {
            JobStatus.PENDING: "Queued",
            JobStatus.RUNNING: f"Compressing ({job.progress}%)",
            JobStatus.SUCCESS: "Done",
            JobStatus.SKIPPED: "Skipped",
            JobStatus.WARNING: "Reduced (Above Target)",
            JobStatus.ERROR: "Error",
            JobStatus.CANCELLED: "Cancelled",
        }
        color = color_map.get(job.status, p.text_muted)
        self.status_badge.setText(label_map.get(job.status, job.status.value))
        self.status_badge.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 700;")

        msg = job.error_message or job.summary_message
        if msg:
            self.detail_label.setText(msg)
            self.detail_label.show()
        else:
            self.detail_label.hide()


class BatchQueueView(QWidget):
    """Visual queue displaying ongoing batch compression jobs."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rows: Dict[int, _QueueRowWidget] = {}
        self._palette: ThemePalette = get_theme_palette()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.summary_label = QLabel("No active compression queue")
        self.summary_label.setObjectName("SubtitleLabel")
        header.addWidget(self.summary_label, 1)

        self.cancel_btn = QPushButton("Cancel Batch")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        header.addWidget(self.cancel_btn)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setObjectName("ScrollViewport")
        self._container = QWidget()
        self._container.setObjectName("ScrollContent")
        self._list_layout = QVBoxLayout(self._container)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()
        scroll.setWidget(self._container)
        root.addWidget(scroll, 1)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        for row in self._rows.values():
            row.refresh_theme(palette)

    def set_jobs(self, jobs: List[CompressionJob]) -> None:
        """Populate queue view with a fresh list of CompressionJobs."""
        self.clear()
        for idx, job in enumerate(jobs):
            row = _QueueRowWidget(job, palette=self._palette)
            self._rows[idx] = row
            self._list_layout.insertWidget(self._list_layout.count() - 1, row)
        self.cancel_btn.setEnabled(bool(jobs))
        self.summary_label.setText(
            f"Processing {len(jobs)} file{'s' if len(jobs) != 1 else ''}..."
            if jobs
            else "No active compression queue"
        )

    def update_job_progress(self, index: int, progress: int) -> None:
        row = self._rows.get(index)
        if row is not None:
            row.update_progress_only(progress)

    def update_job(self, index: int, job: CompressionJob) -> None:
        row = self._rows.get(index)
        if row is not None:
            row.update_from_job(job)

    def set_queued_batches_count(self, pending_count: int) -> None:
        if pending_count > 0:
            base = self.summary_label.text().split(" (")[0]
            self.summary_label.setText(f"{base} ({pending_count} more queued)")

    def mark_batch_finished(self, jobs: List[CompressionJob]) -> None:
        self.cancel_btn.setEnabled(False)
        ok_count = sum(
            1 for j in jobs if j.status in (JobStatus.SUCCESS, JobStatus.SKIPPED, JobStatus.WARNING)
        )
        err_count = sum(1 for j in jobs if j.status == JobStatus.ERROR)
        cancel_count = sum(1 for j in jobs if j.status == JobStatus.CANCELLED)
        summary = f"Batch finished: {ok_count}/{len(jobs)} completed"
        if err_count:
            summary += f", {err_count} failed"
        if cancel_count:
            summary += f", {cancel_count} cancelled"
        self.summary_label.setText(summary)

    def clear(self) -> None:
        for row in self._rows.values():
            self._list_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self.cancel_btn.setEnabled(False)
        self.summary_label.setText("No active compression queue")
