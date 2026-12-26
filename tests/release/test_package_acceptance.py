import hashlib, tempfile, unittest, zipfile
from pathlib import Path
from tools.package_acceptance import sha256

class PackageAcceptanceUnitTests(unittest.TestCase):
    def test_sha256_matches_streamed_content(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"acceptance")
            path = Path(f.name)
        try:
            self.assertEqual(sha256(path), hashlib.sha256(b"acceptance").hexdigest())
        finally: path.unlink()

    def test_archive_has_single_portable_root(self):
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f: path=Path(f.name)
        try:
            with zipfile.ZipFile(path, "w") as z:
                for name in ("auto-purchase-1.0.0/server.py", "auto-purchase-1.0.0/runtime/python.exe"): z.writestr(name, b"")
            with zipfile.ZipFile(path) as z:
                self.assertEqual({n.split('/')[0] for n in z.namelist()}, {"auto-purchase-1.0.0"})
        finally: path.unlink()
