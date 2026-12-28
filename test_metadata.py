"""Regression tests for mismatched ZIP metadata, descriptors and ZIP64."""
import binascii
import hashlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unzip_zip


class Seekless(io.BytesIO):
    def seekable(self):
        return False

    def seek(self, *args):
        raise OSError("not seekable")


class MetadataTests(unittest.TestCase):
    def assert_rejected(self, path, message):
        digest = hashlib.sha256(path.read_bytes()).digest()
        with self.assertRaisesRegex(ValueError, message):
            unzip_zip.unpack(path)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)

    def test_false_uncompressed_size(self):
        payload = b"Hello world" * 100
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            for both_headers in (False, True):
                with self.subTest(compression=compression, both_headers=both_headers):
                    with tempfile.TemporaryDirectory() as tmp:
                        path = Path(tmp) / "malformed.zip"
                        with zipfile.ZipFile(path, "w", compression=compression) as z:
                            z.writestr("data.txt", payload)
                        raw = bytearray(path.read_bytes())
                        c = raw.index(b"PK\x01\x02")
                        crc = binascii.crc32(payload[:9])
                        struct.pack_into("<I", raw, c + 16, crc)
                        struct.pack_into("<I", raw, c + 24, 9)
                        if both_headers:
                            struct.pack_into("<I", raw, 14, crc)
                            struct.pack_into("<I", raw, 22, 9)
                        path.write_bytes(raw)
                        self.assert_rejected(path, "damaged compressed data" if both_headers
                                             else "inconsistent entry metadata")

    def test_false_compressed_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "malformed.zip"
            payload = b"x" * 1100
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("data.txt", payload)
            raw = bytearray(path.read_bytes())
            c = raw.index(b"PK\x01\x02")
            struct.pack_into("<III", raw, c + 16, binascii.crc32(payload[:9]), 9, 9)
            path.write_bytes(raw)
            self.assert_rejected(path, "inconsistent entry metadata")

    def test_valid_descriptors_and_zip64(self):
        payload = b"contents" * 5000
        for descriptor in (False, True):
            for zip64 in (False, True):
                for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    with self.subTest(descriptor=descriptor, zip64=zip64, compression=compression):
                        with tempfile.TemporaryDirectory() as tmp:
                            b = Seekless() if descriptor else io.BytesIO()
                            with zipfile.ZipFile(b, "w", compression=compression) as z:
                                z.writestr("folder/", b"")
                                with z.open("folder/data.txt", "w", force_zip64=zip64) as member:
                                    member.write(payload)
                                z.writestr("empty.txt", b"")
                            path = Path(tmp) / "valid.zip"
                            path.write_bytes(b.getvalue())
                            out = unzip_zip.unpack(path)
                            self.assertEqual((out / "folder/data.txt").read_bytes(), payload)
                            self.assertEqual((out / "empty.txt").read_bytes(), b"")

    @unittest.skipUnless(hasattr(zipfile, "ZIP_ZSTANDARD") and hasattr(unzip_zip, "ZstdError"),
                         "Zstandard ZIP support is optional")
    def test_bad_zstandard_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "malformed.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_ZSTANDARD) as z:
                z.writestr("data.txt", b"test data" * 1000)
            raw = bytearray(path.read_bytes())
            name_len, extra_len = struct.unpack_from("<HH", raw, 26)
            start = 30 + name_len + extra_len
            raw[start:start + 3] = bytes([255]) * 3
            path.write_bytes(raw)
            self.assert_rejected(path, "damaged compressed data")


if __name__ == "__main__":
    unittest.main()
