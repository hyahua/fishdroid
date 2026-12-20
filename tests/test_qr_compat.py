"""Windows compatibility checks without a login service or a local account."""
from pathlib import Path
import importlib.util
import tempfile
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location("qr_flow", Path(__file__).resolve().parents[1] / "platforms/windows/qr_compat.py")
qr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qr)


class LoginRequests(unittest.IsolatedAsyncioTestCase):
    async def test_only_explicit_requests(self):
        async def handle(request):
            return qr._requested.get()

        for op, mode, expected in (("add", "qr", "99990"), ("add", "password", ""), ("remove", "qr", "")):
            async def body():
                return dict(op=op, login_mode=mode, uin="99990")

            req = SimpleNamespace(method="POST", path="/api/accounts", match_info={}, json=body)
            self.assertEqual(await qr.explicit_qr(req, handle), expected)
            self.assertEqual(qr._requested.get(), "")
        req = SimpleNamespace(method="POST", path="/api/accounts/99990/force_qr", match_info={"uin": "99990"})
        self.assertEqual(await qr.explicit_qr(req, handle), "99990")
        self.assertEqual(qr._requested.get(), "")

    def test_keep_unknown_and_modern(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lib.cjs"
            path.write_bytes(b"unknown")
            self.assertFalse(qr.prepare(path.parent, SimpleNamespace(_digest=lambda b: "unknown")))
            self.assertEqual(path.read_bytes(), b"unknown")
        self.assertIsNone(qr.bind(SimpleNamespace(request_qr_once=True), None))

    def test_login_phases(self):
        history = ["==== 真登录开始", "二维码图已存"]
        adapter = SimpleNamespace(
            _shared_guard_bound=True, start=None, qr_file=lambda u: Path(__file__),
            login_state=lambda u: dict(state="waiting_qr", qr={"path": "test"}),
            tail_log=lambda *args: history,
        )
        qr.bind(adapter, None)
        self.assertTrue(adapter.login_state("99990")["qr"]["rev"])
        for msg, stage in (("已扫码，等确认", "scanned"), ("扫码会话失败", "qr_retry"),
                           ("扫码登录成功", "connecting"), ("扫码账号不匹配", "failed")):
            history.append(msg)
            st = adapter.login_state("99990")
            self.assertEqual(st["state"], stage)
            self.assertIsNone(st["qr"])
