"""Regression tests: damaged compression and nonempty directory records."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unzip_zip


class CorruptionTests(unittest.TestCase):
    def assert_rejected(self, path, message):
        digest = hashlib.sha256(path.read_bytes()).digest()
        with self.assertRaisesRegex(ValueError, message):
            unzip_zip.unpack(path)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)

    def test_bad_deflate_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("data.txt", "test data" * 100)
            raw = bytearray(path.read_bytes())
            name_len, extra_len = struct.unpack_from("<HH", raw, 26)
            # Deflate block type 3 is reserved and must fail decompression.
            raw[30 + name_len + extra_len] |= 0x06
            path.write_bytes(raw)
            self.assert_rejected(path, "damaged compressed data")

    def test_nonempty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("folder/", b"data that would otherwise be lost")
            self.assert_rejected(path, "data in a directory entry")

    def test_valid_directory_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "good.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("folder/", b"")
                z.writestr("folder/good.txt", "good")
            first = unzip_zip.unpack(path)
            second = unzip_zip.unpack(path)
            self.assertNotEqual(first, second)
            self.assertEqual((first / "folder/good.txt").read_text(), "good")
            self.assertEqual((second / "folder/good.txt").read_text(), "good")


if __name__ == "__main__":
    unittest.main()
