"""Unit tests for CompressionPipeline batch routing and error isolation."""

from copy import deepcopy
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from smol.config.defaults import DEFAULT_CONFIG
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    DropTargetOverride,
    FileType,
    JobStatus,
)
from smol.core.pipeline import CompressionPipeline
from smol.utils.binary_resolver import resolve_ghostscript_binary
from smol.utils.file_ops import TempFileManager, format_size_suffix


class TestCompressionPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_mgr = TempFileManager()
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["image"]["mode"] = "smallest"
        self.pipeline = CompressionPipeline(config=self.cfg, temp_manager=self.temp_mgr)

    def tearDown(self) -> None:
        self.temp_mgr.cleanup_all()
        self._tmp.cleanup()

    def test_batch_isolates_invalid_files_from_valid_ones(self) -> None:
        valid_img = self.root / "photo.jpg"
        rng = random.Random(11)
        im = Image.new("RGB", (800, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(200):
            x0, y0 = rng.randint(0, 700), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 90, 160))
        im.save(str(valid_img), "JPEG", quality=96)

        bad_txt = self.root / "readme.txt"
        bad_txt.write_text("not an image", encoding="utf-8")

        missing = self.root / "ghost.png"

        jobs = [
            CompressionJob(source_path=valid_img),
            CompressionJob(source_path=bad_txt),
            CompressionJob(source_path=missing),
        ]

        finished_events = []
        self.pipeline.process_jobs(
            jobs,
            max_workers=2,
            on_job_finished=lambda idx, job: finished_events.append((idx, job.status)),
        )

        self.assertEqual(len(finished_events), 3)
        self.assertEqual(jobs[0].file_type, FileType.IMAGE)
        self.assertIn(jobs[0].status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
        self.assertTrue((self.root / "photo_smallest.jpg").exists())

        self.assertEqual(jobs[1].status, JobStatus.ERROR)
        self.assertIn("unsupported format", (jobs[1].error_message or "").lower())

        self.assertEqual(jobs[2].status, JobStatus.ERROR)
        self.assertIn("not found", (jobs[2].error_message or "").lower())
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_per_drop_target_override_produces_size_suffixed_file_without_mutating_defaults(self) -> None:
        src = self.root / "banner.jpg"
        rng = random.Random(99)
        im = Image.new("RGB", (1000, 700))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, 900), rng.randint(0, 600)
            draw.rectangle((x0, y0, x0 + 90, y0 + 90), fill=(rng.randint(0, 255), 130, 80))
        im.save(str(src), "JPEG", quality=97)
        orig_bytes = src.read_bytes()

        override = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=50 * 1000,
            label="50 KB",
            size_suffix="_50KB",
        )
        job = CompressionJob(source_path=src, target_override=override)
        result = self.pipeline.process_single(job)

        self.assertEqual(result.status, JobStatus.SUCCESS)
        self.assertTrue(result.target_met)
        self.assertIsNotNone(result.output_path)
        self.assertEqual(result.output_path.name, "banner_50KB.jpg")  # type: ignore[union-attr]
        self.assertTrue(result.output_path.exists())  # type: ignore[union-attr]
        self.assertLessEqual(result.compressed_size, 50 * 1000)
        # Original untouched & default config untouched
        self.assertEqual(src.read_bytes(), orig_bytes)
        self.assertEqual(self.cfg["image"]["mode"], "smallest")

    def test_universal_strict_ceiling_across_all_sizes_and_repeated_runs(self) -> None:
        rng = random.Random(77)
        im = Image.new("RGB", (2200, 1500))
        draw = ImageDraw.Draw(im)
        for y in range(0, 1500, 12):
            for x in range(0, 2200, 12):
                draw.rectangle(
                    (x, y, x + 11, y + 11),
                    fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
                )
        img_src = self.root / "poster.jpg"
        im.save(str(img_src), "JPEG", quality=98)
        img_orig_bytes = img_src.read_bytes()

        targets = [
            50 * 1000,
            100 * 1000,
            200 * 1000,
            500 * 1000,
            1000 * 1000,
            150 * 1000,  # custom
        ]
        for target in targets:
            suffix = format_size_suffix("target_size", target)
            # Run via DropTargetOverride twice (repeated runs)
            for run_idx in range(2):
                override = DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=target,
                    label=suffix.lstrip("_"),
                    size_suffix=suffix,
                )
                res = self.pipeline.process_single(
                    CompressionJob(source_path=img_src, target_override=override)
                )
                self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res.target_met, f"Failed for target={target} run={run_idx}: {res.summary_message}")
                if res.output_path is not None:
                    self.assertTrue(res.output_path.exists())
                    self.assertEqual(res.compressed_size, res.output_path.stat().st_size)
                self.assertLessEqual(res.compressed_size, target)
                self.assertLessEqual(res.compressed_size, len(img_orig_bytes))

        # Config-driven target (without DropTargetOverride) for 100 KB
        cfg_100 = deepcopy(DEFAULT_CONFIG)
        cfg_100["image"]["mode"] = "target_size"
        cfg_100["image"]["preset"] = "100 KB"
        cfg_100["image"].pop("target_bytes", None)
        pipe_cfg = CompressionPipeline(config=cfg_100, temp_manager=self.temp_mgr)
        res_cfg = pipe_cfg.process_single(CompressionJob(source_path=img_src))
        self.assertEqual(res_cfg.status, JobStatus.SUCCESS)
        self.assertTrue(res_cfg.target_met)
        self.assertLessEqual(res_cfg.output_path.stat().st_size, 100 * 1000)  # type: ignore[union-attr]

        # PDF pipeline strict ceiling check when Ghostscript is available
        if resolve_ghostscript_binary() is not None:
            pdf_src = self.root / "doc.pdf"
            im.save(str(pdf_src), "PDF", resolution=250.0)
            for target in (50 * 1000, 100 * 1000, 200 * 1000, 150 * 1000):
                override = DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=target,
                    label=f"{target // 1000} KB",
                    size_suffix=f"_{target // 1000}KB",
                )
                res_pdf = self.pipeline.process_single(
                    CompressionJob(source_path=pdf_src, target_override=override)
                )
                self.assertIn(res_pdf.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res_pdf.target_met)
                actual = res_pdf.output_path.stat().st_size if res_pdf.output_path else res_pdf.compressed_size
                self.assertLessEqual(actual, target)

        self.assertEqual(img_src.read_bytes(), img_orig_bytes)

    def test_pipeline_post_conditions_downgrade_over_target_and_drop_bloated_output(self) -> None:
        src = self.root / "tiny.jpg"
        Image.new("RGB", (200, 200), (40, 80, 120)).save(str(src), "JPEG", quality=85)
        orig_size = src.stat().st_size

        def fake_over_target(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"x" * max(10, orig_size - 100))
            job.status = JobStatus.SUCCESS
            job.target_met = True  # Intentionally lie to test pipeline enforcement
            return job

        override_tight = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=1024,
            label="1 KB",
            size_suffix="_1KB",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_over_target):
            res1 = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_tight))
        self.assertEqual(res1.status, JobStatus.WARNING)
        self.assertFalse(res1.target_met)
        self.assertIn("was not reached", res1.summary_message.lower())

        def fake_bloated(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"y" * (orig_size + 500))
            job.status = JobStatus.SUCCESS
            return job

        override_bloated = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=1024,
            label="1 KB",
            size_suffix="_1KB_bloated",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_bloated):
            res2 = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_bloated))
        self.assertIsNone(res2.output_path)
        self.assertTrue(res2.kept_smaller_original)
        self.assertEqual(res2.compressed_size, orig_size)
        self.assertFalse((self.root / "tiny_1KB_bloated.jpg").exists())

    def test_oversized_output_is_verified_and_renamed_away_from_misleading_target_suffix(self) -> None:
        src = self.root / "heavy_scan.jpg"
        rng = random.Random(55)
        im = Image.new("RGB", (1400, 1000))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, 1300), rng.randint(0, 900)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 100, 180))
        im.save(str(src), "JPEG", quality=98)
        orig_size = src.stat().st_size
        self.assertGreater(orig_size, 150 * 1000)

        def fake_oversized_143kb(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"x" * 143_200)
            job.compressed_size = 143_202
            job.status = JobStatus.SUCCESS
            job.target_met = True
            return job

        override_50kb = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=50 * 1000,
            label="50 KB",
            size_suffix="_50KB",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_oversized_143kb):
            res = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_50kb))

        self.assertEqual(res.status, JobStatus.WARNING)
        self.assertFalse(res.target_met)
        self.assertIsNotNone(res.output_path)
        self.assertTrue(res.output_path.exists())  # type: ignore[union-attr]
        self.assertNotIn("_50KB", res.output_path.name)  # type: ignore[union-attr]
        self.assertIn("_144KB", res.output_path.name)  # type: ignore[union-attr]
        self.assertFalse((self.root / "heavy_scan_50KB.jpg").exists())
        self.assertEqual(res.compressed_size, 143_202)
        self.assertIn("was not reached", res.summary_message.lower())


if __name__ == "__main__":
    unittest.main()
