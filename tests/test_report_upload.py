#!/usr/bin/env python3
"""scripts/report_upload.py against scripts/report_receiver.py on this machine. python tests/test_report_upload.py"""
import io
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import report_receiver  # noqa: E402
import report_upload  # noqa: E402


class ReportUploadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.server = report_receiver.make_server(self.root / "in", port=0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/report"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("info.txt", "test")
        self.zip = self.root / "bundle.zip"
        self.zip.write_bytes(buffer.getvalue())

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def stored(self):
        return sorted((self.root / "in").glob("*.zip"))

    def test_round_trip(self):
        name = report_upload.upload(self.url, self.zip)
        self.assertEqual([p.stem for p in self.stored()], [name])
        self.assertEqual(self.stored()[0].read_bytes(), self.zip.read_bytes())

    def test_only_https_or_this_machine(self):
        for url in ("", "http://example.com/r", "ftp://example.com/r", "https://user:pw@example.com/r", "example.com"):
            with self.assertRaises(ValueError):
                report_upload.check_url(url)
        self.assertEqual(report_upload.check_url("https://example.com/r"), "https://example.com/r")

    def test_not_a_zip_is_not_sent_or_stored(self):
        bad = self.root / "bad.zip"
        bad.write_bytes(b"hello")
        with self.assertRaises(ValueError):
            report_upload.upload(self.url, bad)
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(urllib.request.Request(self.url, data=b"hello", method="POST"), timeout=10)
        self.assertEqual(raised.exception.code, 400)
        self.assertEqual(self.stored(), [])

    def test_limits(self):
        for _ in range(report_receiver.PER_HOUR):
            report_upload.upload(self.url, self.zip)
        with self.assertRaises(urllib.error.HTTPError) as raised:
            report_upload.upload(self.url, self.zip)
        self.assertEqual(raised.exception.code, 429)
        self.assertEqual(len(self.stored()), report_receiver.PER_HOUR)

    def test_full_and_get(self):
        small = report_receiver.make_server(self.root / "small", port=0, max_total=10)
        threading.Thread(target=small.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as raised:
                report_upload.upload(f"http://127.0.0.1:{small.server_address[1]}/", self.zip)
            self.assertEqual(raised.exception.code, 507)
        finally:
            small.shutdown()
            small.server_close()
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(self.url, timeout=10)
        self.assertEqual(raised.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
