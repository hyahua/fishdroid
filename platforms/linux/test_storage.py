"""Linux storage tests. Run from this directory with python -m unittest."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import linux_storage as subject

M = subject.MIB


class StorageTests(unittest.TestCase):
    def test_df_reserved(self):
        with patch.object(subject.shutil, "disk_usage", return_value=(40*M, 12*M, 25*M)):
            data = subject.disk_metrics("/data")
        self.assertEqual((data["used_mb"], data["total_mb"], data["free_mb"]), (12, 40, 25))
        self.assertEqual(data["reserved_mb"], 3)
        self.assertEqual(data["percent"], 33)

    def test_no_disk(self):
        with patch.object(subject.shutil, "disk_usage", side_effect=OSError):
            self.assertTrue(all(x is None for x in subject.disk_metrics("/data").values()))

    def test_full(self):
        with patch.object(subject.shutil, "disk_usage", return_value=(40*M, 38*M, 0)):
            data = subject.disk_metrics("/data")
        self.assertEqual(data["percent"], 100)
        self.assertEqual(data["free_mb"], 0)

    def test_breakdown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ("app", "venv", "data", "data/snapshots", "data/linux-releases/old",
                         "logs", "anchor-homes/demo/media", "anchor-homes/demo/config"):
                folder = root / name
                folder.mkdir(parents=True, exist_ok=True)
                with (folder / "file").open("wb") as stream:
                    stream.truncate(M)
            counts = subject.directory_metrics(root)
            self.assertEqual(counts, dict(runtime_mb=2, data_mb=2, snapshots_mb=1,
                                          logs_mb=1, protocol_media_mb=1))

    def test_shared_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "data"
            version = data / "linux-releases" / "active-version"
            version.mkdir(parents=True)
            with (data / "file").open("wb") as stream:
                stream.truncate(M)
            try:
                (version / "data").symlink_to(data, target_is_directory=True)
                (data / "loop").symlink_to(data, target_is_directory=True)
            except OSError:
                self.skipTest("Host lacks symlink support")
            self.assertEqual(subject.directory_metrics(version)["data_mb"], 1)


if __name__ == "__main__":
    unittest.main()
