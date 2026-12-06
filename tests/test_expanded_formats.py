"""Tests for expanded file format validators and compression engines."""

from copy import deepcopy
import io
from pathlib import Path
import random
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image, ImageDraw, features as pil_features

from smol.config.defaults import DEFAULT_CONFIG
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    DropTargetOverride,
    FileType,
    JobStatus,
)
from smol.core.pipeline import CompressionPipeline
from smol.core.validators import (
    identify_file_type,
    is_supported_drop_path,
    validate_input_file,
)
from smol.utils.binary_resolver import resolve_ffmpeg_binary
from smol.utils.file_ops import TempFileManager


class TestExpandedFormats(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_mgr = TempFileManager()
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.pipeline = CompressionPipeline(config=self.cfg, temp_manager=self.temp_mgr)

    def tearDown(self) -> None:
        self.temp_mgr.cleanup_all()
        self._tmp.cleanup()

    @staticmethod
    def _noisy_image(w: int = 800, h: int = 600, seed: int = 42) -> Image.Image:
        rng = random.Random(seed)
        im = Image.new("RGB", (w, h))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, max(1, w - 80)), rng.randint(0, max(1, h - 80))
            draw.rectangle(
                (x0, y0, x0 + 80, y0 + 80),
                fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
            )
        return im

    def test_tiff_avif_and_animated_gif_compression(self) -> None:
        # 1. Uncompressed TIFF -> shrinks dramatically via tiff_deflate / jpeg
        tif_path = self.root / "scan.tiff"
        self._noisy_image(640, 480, seed=1).save(str(tif_path), format="TIFF")
        res_tif = self.pipeline.process_single(
            CompressionJob(
                source_path=tif_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=200 * 1000,
                    label="200 KB",
                    size_suffix="_200KB",
                ),
            )
        )
        self.assertEqual(res_tif.file_type, FileType.IMAGE)
        self.assertEqual(res_tif.status, JobStatus.SUCCESS)
        self.assertIsNotNone(res_tif.output_path)
        self.assertLessEqual(res_tif.compressed_size, 200 * 1000)
        self.assertLess(res_tif.compressed_size, tif_path.stat().st_size)

        # 2. AVIF -> compresses cleanly when Pillow has native AVIF support (Pillow 11+)
        if pil_features.check("avif"):
            avif_path = self.root / "hero.avif"
            self._noisy_image(900, 600, seed=2).save(str(avif_path), format="AVIF", quality=95)
            self.assertEqual(identify_file_type(avif_path), FileType.IMAGE)
            self.assertTrue(is_supported_drop_path(avif_path))
            res_avif = self.pipeline.process_single(
                CompressionJob(
                    source_path=avif_path,
                    target_override=DropTargetOverride(
                        mode=CompressionMode.SMALLEST,
                        target_bytes=None,
                        label="Smallest",
                        size_suffix="_smallest",
                    ),
                )
            )
            self.assertIn(res_avif.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
            if res_avif.output_path is not None:
                self.assertLess(res_avif.compressed_size, avif_path.stat().st_size)

        # 3. Animated GIF -> shrinks while preserving all frames
        gif_path = self.root / "anim.gif"
        frames = []
        for idx in range(5):
            im = self._noisy_image(420, 300, seed=10 + idx)
            frames.append(im)
        frames[0].save(
            str(gif_path),
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=90,
            loop=0,
        )
        self.assertEqual(identify_file_type(gif_path), FileType.IMAGE)
        res_gif = self.pipeline.process_single(
            CompressionJob(
                source_path=gif_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.SMALLEST,
                    target_bytes=None,
                    label="Smallest",
                    size_suffix="_smallest",
                ),
            )
        )
        self.assertEqual(res_gif.status, JobStatus.SUCCESS)
        self.assertIsNotNone(res_gif.output_path)
        self.assertLess(res_gif.compressed_size, gif_path.stat().st_size)
        with Image.open(str(res_gif.output_path)) as out_gif:
            self.assertEqual(getattr(out_gif, "n_frames", 1), 5)

    def test_docx_epub_svg_and_zip_compression(self) -> None:
        # Prepare a heavy >150 KB JPEG (fast to encode & embed) inside Office / EPUB
        rng = random.Random(7)
        im_heavy = Image.new("RGB", (900, 650))
        draw = ImageDraw.Draw(im_heavy)
        for y in range(0, 650, 12):
            for x in range(0, 900, 12):
                draw.rectangle(
                    (x, y, x + 11, y + 11),
                    fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
                )
        img_buf = io.BytesIO()
        im_heavy.save(img_buf, format="JPEG", quality=98)
        big_jpg = img_buf.getvalue()
        self.assertGreater(len(big_jpg), 100 * 1000)

        # 1. DOCX with embedded media/image1.jpg
        docx_path = self.root / "deck.docx"
        with zipfile.ZipFile(str(docx_path), "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document><w:body/></w:document>")
            zf.writestr("word/media/image1.jpg", big_jpg)

        res_docx = self.pipeline.process_single(
            CompressionJob(
                source_path=docx_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=100 * 1000,
                    label="100 KB",
                    size_suffix="_100KB",
                ),
            )
        )
        self.assertEqual(res_docx.file_type, FileType.DOCUMENT)
        self.assertEqual(res_docx.status, JobStatus.SUCCESS)
        self.assertTrue(res_docx.target_met)
        self.assertIsNotNone(res_docx.output_path)
        self.assertLessEqual(res_docx.compressed_size, 100 * 1000)
        with zipfile.ZipFile(str(res_docx.output_path), "r") as zout:
            self.assertIn("word/media/image1.jpg", zout.namelist())
            self.assertEqual(zout.read("word/document.xml"), b"<w:document><w:body/></w:document>")

        # 2. EPUB preserves mimetype first with ZIP_STORED
        epub_path = self.root / "book.epub"
        with zipfile.ZipFile(str(epub_path), "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("mimetype", b"application/epub+zip")
            zf.writestr("OEBPS/cover.jpg", big_jpg)

        res_epub = self.pipeline.process_single(
            CompressionJob(
                source_path=epub_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.SMALLEST,
                    target_bytes=None,
                    label="Smallest",
                    size_suffix="_smallest",
                ),
            )
        )
        self.assertEqual(res_epub.status, JobStatus.SUCCESS)
        with zipfile.ZipFile(str(res_epub.output_path), "r") as zout:
            infos = zout.infolist()
            self.assertEqual(infos[0].filename, "mimetype")
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)

        # 3. SVG lossless minification
        svg_path = self.root / "logo.svg"
        svg_path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!-- Editor export comment -->\n'
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" viewBox="0 0 100 100">\n'
            '  <metadata>Huge editor metadata block</metadata>\n'
            '  <circle cx="50" cy="50" r="40" inkscape:label="ring" fill="#6366f1"/>\n'
            '</svg>\n',
            encoding="utf-8",
        )
        res_svg = self.pipeline.process_single(
            CompressionJob(
                source_path=svg_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.SMALLEST,
                    target_bytes=None,
                    label="Smallest",
                    size_suffix="_smallest",
                ),
            )
        )
        self.assertEqual(res_svg.file_type, FileType.DOCUMENT)
        self.assertEqual(res_svg.status, JobStatus.SUCCESS)
        self.assertLess(res_svg.compressed_size, svg_path.stat().st_size)
        parsed = ET.fromstring(res_svg.output_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
        self.assertTrue(parsed.tag.endswith("svg"))

        # 4. ZIP lossless Deflate-9 repack
        zip_path = self.root / "bundle.zip"
        payload = ("SMOL local compression test line.\n" * 600).encode("utf-8")
        with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("notes.txt", payload)

        res_zip = self.pipeline.process_single(
            CompressionJob(
                source_path=zip_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.SMALLEST,
                    target_bytes=None,
                    label="Smallest",
                    size_suffix="_smallest",
                ),
            )
        )
        self.assertEqual(res_zip.file_type, FileType.ARCHIVE)
        self.assertEqual(res_zip.status, JobStatus.SUCCESS)
        self.assertLess(res_zip.compressed_size, zip_path.stat().st_size)
        with zipfile.ZipFile(str(res_zip.output_path), "r") as zout:
            self.assertEqual(zout.read("notes.txt"), payload)

    def test_audio_and_video_compression_and_missing_ffmpeg_error(self) -> None:
        mp3_path = self.root / "voice.mp3"
        mp4_path = self.root / "clip.mp4"

        ff = resolve_ffmpeg_binary()
        if ff is None:
            self.skipTest("FFmpeg not available in environment")

        # Generate real high-bitrate MP3 and MP4 inputs
        subprocess.run(
            [
                str(ff),
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=4",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
                str(mp3_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                str(ff),
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=640x360:rate=24",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-c:v",
                "libx264",
                "-crf",
                "12",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(mp4_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        self.assertEqual(identify_file_type(mp3_path), FileType.AUDIO)
        self.assertEqual(identify_file_type(mp4_path), FileType.VIDEO)

        res_mp3 = self.pipeline.process_single(
            CompressionJob(
                source_path=mp3_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=50 * 1000,
                    label="50 KB",
                    size_suffix="_50KB",
                ),
            )
        )
        self.assertEqual(res_mp3.status, JobStatus.SUCCESS)
        self.assertTrue(res_mp3.target_met)
        self.assertLessEqual(res_mp3.compressed_size, 50 * 1000)

        res_mp4 = self.pipeline.process_single(
            CompressionJob(
                source_path=mp4_path,
                target_override=DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=50 * 1000,
                    label="50 KB",
                    size_suffix="_50KB",
                ),
            )
        )
        self.assertEqual(res_mp4.status, JobStatus.SUCCESS)
        self.assertTrue(res_mp4.target_met)
        self.assertLessEqual(res_mp4.compressed_size, 50 * 1000)

        # Missing ffmpeg reports clear error
        missing_pipe = CompressionPipeline(
            config=self.cfg,
            ffmpeg_binary_path=self.root / "missing_ffmpeg",
            temp_manager=self.temp_mgr,
        )
        with patch("smol.core.media_compressor.resolve_ffmpeg_binary", return_value=None):
            err_res = missing_pipe.process_single(
                CompressionJob(
                    source_path=mp3_path,
                    target_override=DropTargetOverride(
                        mode=CompressionMode.SMALLEST,
                        target_bytes=None,
                        label="Smallest",
                        size_suffix="_smallest",
                    ),
                )
            )
        self.assertEqual(err_res.status, JobStatus.ERROR)
        self.assertIn("ffmpeg", (err_res.error_message or "").lower())

    def test_spoofed_expanded_magic_bytes_rejected(self) -> None:
        fake_docx = self.root / "fake.docx"
        fake_docx.write_bytes(b"NOT_A_ZIP_DOCUMENT")
        res_docx = validate_input_file(fake_docx)
        self.assertFalse(res_docx.is_valid)
        self.assertFalse(is_supported_drop_path(fake_docx))

        fake_mp4 = self.root / "fake.mp4"
        fake_mp4.write_bytes(b"plain text disguised as video")
        res_mp4 = validate_input_file(fake_mp4)
        self.assertFalse(res_mp4.is_valid)
        self.assertFalse(is_supported_drop_path(fake_mp4))


if __name__ == "__main__":
    unittest.main()
