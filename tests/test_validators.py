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


if __name__ == "__main__":
    unittest.main()
