"""Unit tests for file validators and magic-byte inspection."""

from pathlib import Path
import tempfile
import unittest

from PIL import Image

from smol.core.models import FileType
from smol.core.validators import identify_file_type, validate_input_file


class TestValidators(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_images_and_pdf(self) -> None:
        jpg = self.root / "photo.jpg"
        png = self.root / "diagram.png"
        webp = self.root / "sticker.webp"
        pdf = self.root / "doc.pdf"

        Image.new("RGB", (32, 32), (10, 120, 220)).save(str(jpg), "JPEG")
        Image.new("RGBA", (32, 32), (10, 120, 220, 255)).save(str(png), "PNG")
        Image.new("RGB", (32, 32), (200, 40, 80)).save(str(webp), "WEBP")
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")

        for img_path in (jpg, png, webp):
            res = validate_input_file(img_path)
            self.assertTrue(res.is_valid, res.error_message)
            self.assertEqual(res.file_type, FileType.IMAGE)
            self.assertEqual(identify_file_type(img_path), FileType.IMAGE)

        pdf_res = validate_input_file(pdf)
        self.assertTrue(pdf_res.is_valid, pdf_res.error_message)
        self.assertEqual(pdf_res.file_type, FileType.PDF)
        self.assertEqual(identify_file_type(pdf), FileType.PDF)

    def test_rejects_missing_directory_empty_and_unsupported(self) -> None:
        missing = self.root / "nope.jpg"
        res_missing = validate_input_file(missing)
        self.assertFalse(res_missing.is_valid)
        self.assertIn("not found", res_missing.error_message.lower())

        folder = self.root / "adir"
        folder.mkdir()
        res_dir = validate_input_file(folder)
        self.assertFalse(res_dir.is_valid)
        self.assertIn("folder", res_dir.error_message.lower())

        empty = self.root / "empty.png"
        empty.write_bytes(b"")
        res_empty = validate_input_file(empty)
        self.assertFalse(res_empty.is_valid)
        self.assertIn("empty", res_empty.error_message.lower())

        txt = self.root / "notes.txt"
        txt.write_text("hello", encoding="utf-8")
        res_txt = validate_input_file(txt)
        self.assertFalse(res_txt.is_valid)
        self.assertIn("unsupported format", res_txt.error_message.lower())

    def test_rejects_spoofed_magic_bytes(self) -> None:
        fake_pdf = self.root / "fake.pdf"
        fake_pdf.write_bytes(b"NOT_A_PDF_HEADER")
        res = validate_input_file(fake_pdf)
        self.assertFalse(res.is_valid)
        self.assertIn("valid pdf", res.error_message.lower())

        fake_png = self.root / "fake.png"
        fake_png.write_bytes(b"plain text disguised as png")
        res_png = validate_input_file(fake_png)
        self.assertFalse(res_png.is_valid)
        self.assertIn("valid png", res_png.error_message.lower())

    def test_case_symlink_header_and_missing_codec_edge_cases(self) -> None:
        from unittest.mock import patch
        from smol.core.validators import build_file_dialog_filter, is_supported_drop_path

        # Uppercase extension
        upper_jpg = self.root / "PHOTO.JPG"
        Image.new("RGB", (32, 32), (100, 150, 200)).save(str(upper_jpg), "JPEG")
        res_upper = validate_input_file(upper_jpg)
        self.assertTrue(res_upper.is_valid, res_upper.error_message)
        self.assertEqual(res_upper.file_type, FileType.IMAGE)

        # Valid symlink
        link_ok = self.root / "link_photo.jpg"
        link_ok.symlink_to(upper_jpg)
        self.assertTrue(is_supported_drop_path(link_ok))
        self.assertTrue(validate_input_file(link_ok).is_valid)

        # Broken symlink
        link_bad = self.root / "broken_link.jpg"
        link_bad.symlink_to(self.root / "does_not_exist.jpg")
        self.assertFalse(is_supported_drop_path(link_bad))
        res_bad = validate_input_file(link_bad)
        self.assertFalse(res_bad.is_valid)
        self.assertIn("broken symbolic link", (res_bad.error_message or "").lower())

        # SVG with long header comment pushing <svg past 1024 bytes
        svg_long = self.root / "long_header.svg"
        svg_long.write_text(
            '<?xml version="1.0"?>\n<!-- ' + ("license text " * 120) + ' -->\n<svg xmlns="http://www.w3.org/2000/svg"></svg>',
            encoding="utf-8",
        )
        res_svg = validate_input_file(svg_long)
        self.assertTrue(res_svg.is_valid, res_svg.error_message)
        self.assertEqual(res_svg.file_type, FileType.DOCUMENT)

        # MOV starting with moov atom instead of ftyp
        mov_moov = self.root / "legacy.mov"
        mov_moov.write_bytes(b"\x00\x00\x00\x20moov" + b"\x00" * 32)
        res_mov = validate_input_file(mov_moov)
        self.assertTrue(res_mov.is_valid, res_mov.error_message)
        self.assertEqual(res_mov.file_type, FileType.VIDEO)

        # BigTIFF header
        big_tif = self.root / "big.tif"
        big_tif.write_bytes(b"II+\x00" + b"\x00" * 32)
        res_tif = validate_input_file(big_tif)
        self.assertTrue(res_tif.is_valid, res_tif.error_message)
        self.assertEqual(res_tif.file_type, FileType.IMAGE)

        # AVIF missing codec reports unavailable instead of unsupported format
        avif_file = self.root / "sample.avif"
        avif_file.write_bytes(b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1")
        with patch("smol.core.validators.is_avif_codec_available", return_value=False):
            res_avif = validate_input_file(avif_file)
        self.assertFalse(res_avif.is_valid)
        self.assertIn("avif support is unavailable", (res_avif.error_message or "").lower())
        self.assertNotIn("unsupported format", (res_avif.error_message or "").lower())

        # Dialog filter stays synced with registry
        flt = build_file_dialog_filter()
        for ext in ("*.jpg", "*.png", "*.avif", "*.pdf", "*.docx", "*.mp4", "*.opus"):
            self.assertIn(ext, flt)


if __name__ == "__main__":
    unittest.main()
