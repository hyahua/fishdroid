"""Run on Linux with the extracted release on PYTHONPATH, using synthetic QQ homes."""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch

from app import linux_media as media, retention
from app import linux_ops as ops


class TestMedia(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.root = self.base / "QQ"
        self.proc = self.base / "proc"
        self.homes = self.base / "anchor-homes"
        self.cfg = dict(qq_data_root=str(self.root), qq_media_cleanup_delete_nt_data=True)
        self.plugin = SimpleNamespace(_get=self.cfg.get, _all_uins=lambda: ["10001", "10002"])
        self.a = self.account("10001", "a")
        self.b = self.account("10002", "b")
        real = media._accounts
        for mock in (patch.object(retention,"DATA_ROOT",self.base),
                     patch.object(media,"_accounts",lambda root,ids,homes: real(root,ids,self.homes,self.proc))):
            mock.start()
            self.addCleanup(mock.stop)

    def account(self, uid, suffix):
        d = self.root / ("nt_qq_" + suffix * 32)
        (d / "nt_data/Pic").mkdir(parents=True)
        (d / "nt_db").mkdir()
        db = self.file(d / "nt_db/chat.db")
        pid = self.proc / uid
        (pid / "fd").mkdir(parents=True)
        (pid / "comm").write_text("node")
        (self.homes / uid).mkdir(parents=True)
        (pid / "cwd").symlink_to(self.homes / uid)
        (pid / "fd/1").symlink_to(db)
        return d / "nt_data"

    def file(self, path, size=10):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"a" * size)
        os.utime(path,(1, 1))
        return path

    def run_cleanup(self, *a, **kw):
        return retention.cleanup_qq_media(self.plugin,*a,**kw)

    def test_fresh_install_protected_home(self):
        self.cfg.clear()
        def probe(path):
            if path == Path("/root/.config/QQ"):
                raise PermissionError(path)
            return False
        with patch.dict(os.environ, FISH_QQ_DATA_ROOT=""), patch.object(
                Path, "home", return_value=self.base), patch.object(Path, "is_dir", probe):
            self.assertIsNone(retention._qq_data_root(self.plugin))
            sizes = retention.qq_cache_usage(True, self.plugin)
            self.assertEqual(sizes["qq_mb"], 0)
            self.assertEqual(sizes["qq_pic_mb"], 0)
            self.assertEqual(self.run_cleanup(force=True)["skipped"], "no_qq_root")
        self.file(self.a / "Pic/first", 1048576)
        self.cfg["qq_data_root"] = str(self.root)
        self.assertEqual(retention.qq_cache_usage(False, self.plugin)["qq_mb"], 1)

    def test_inaccessible_candidate_does_not_hide_next(self):
        self.cfg["qq_data_root"] = "/root/.config/QQ"
        real = Path.is_dir
        def probe(path):
            if str(path) == self.cfg["qq_data_root"]:
                raise PermissionError(path)
            return real(path)
        with patch.dict(os.environ, FISH_QQ_DATA_ROOT=str(self.root)), patch.object(
                Path, "is_dir", probe):
            self.assertEqual(retention._qq_data_root(self.plugin), self.root)

    def test_root_changes_while_scanning(self):
        for operation, error in (("iterdir", PermissionError), ("resolve", FileNotFoundError)):
            with self.subTest(operation=operation), patch.object(Path, operation, side_effect=error):
                self.assertEqual(retention.qq_cache_usage(True, self.plugin)["qq_mb"], 0)

    def test_usage_preview_protection(self):
        old = self.file(self.a/"Pic/old",1048576)
        self.file(self.b/"log/old",1048576)
        guard = [self.file(self.a/"Pic/a.db"),self.a.parent/"nt_db/chat.db",
                 self.file(self.a/"mmkv/id"),self.file(self.a/"File/doc"),
                 self.file(self.root/"global/nt_data/Pic/shared"),self.file(self.a/"Pic/current")]
        (self.proc/"10001/fd/2").symlink_to(guard[-1])
        (self.a/"Pic/link").symlink_to(self.b/"log")
        (self.a/"Pic/new").touch()
        sizes = retention.qq_cache_usage(True,self.plugin)
        self.assertEqual((sizes["qq_mb"],sizes["qq_pic_mb"],sizes["qq_log_mb"]), (2,1,1))
        self.assertEqual(self.run_cleanup("10001",dry_run=True,force=True)["files"],1)
        self.assertTrue(old.exists())
        self.assertEqual(self.run_cleanup("10001")["files"],1)
        self.assertFalse(old.exists())
        self.assertTrue(all(p.exists() for p in guard))
        self.assertTrue((self.a/"Pic/new").exists())
        self.assertTrue((self.b/"log/old").exists())
        self.assertEqual(self.run_cleanup()["uins"],["10002"])
        self.assertEqual(self.run_cleanup()["skipped"],"interval")
        self.assertEqual(retention.qq_cache_usage(False,self.plugin)["qq_mb"],0)

    def test_unverified_and_ambiguous(self):
        old = self.file(self.a/"Pic/old")
        (self.proc/"10002/fd/2").symlink_to(self.a.parent/"nt_db/chat.db")
        self.assertEqual(self.run_cleanup()["skipped"],"no_verified_account")
        self.assertEqual(self.run_cleanup("../10001")["skipped"],"no_accounts")
        self.assertTrue(old.exists())

    def test_legacy_offline_categories_and_disabled(self):
        (self.proc/"10001/fd/1").unlink()
        private = self.file(self.a/"Pic/old")
        old = self.file(self.root/"10001/nt_qq/nt_data/Pic/old")
        log = self.file(self.root/"10001/nt_qq/nt_data/log/keep")
        self.cfg["qq_media_cleanup_enable"]=False
        self.assertEqual(self.run_cleanup()["skipped"],"disabled")
        self.assertEqual(self.run_cleanup("10001",force=True,whole=False,categories=["pic"])["files"],1)
        self.assertTrue(log.exists() and private.exists() and not old.exists())

    def test_no_follow(self):
        old = self.file(self.a/"Pic/old")
        (self.a/"Pic").rename(self.a/"moved")
        (self.a/"Pic").symlink_to(self.a/"moved")
        self.assertEqual(self.run_cleanup()["files"],0)
        self.assertTrue(old.exists())

    def test_trim(self):
        fake = SimpleNamespace(_busy=0,_INFLIGHT={},_waiters=[],_LAST_USE=30,metrics={"runs":3})
        with patch.dict(ops.stats,total=1736):
            self.assertTrue(ops.can_trim(fake,60,25,2))
            self.assertFalse(ops.can_trim(fake,60,35,2))
            self.assertFalse(ops.can_trim(fake,60,25,3))
            fake._busy=1
            self.assertFalse(ops.can_trim(fake,60,25,2))


if __name__ == "__main__":
    unittest.main()
