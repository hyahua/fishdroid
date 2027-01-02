import unittest
import test_item_extensions as fixture
from app.flow8 import bundled


class Builtins(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.Items.setUp
    asyncSetUp = fixture.Items.asyncSetUp
    close_host = fixture.Items.close_host
    restart = fixture.Items.restart

    async def test_initial_and_later(self):
        h = self.h
        users = []
        self.p._all_uins = lambda: list(users)
        await bundled.initialize(h)
        self.assertEqual(set(h.config), {"better_items", "angler_digest"}, list(h.logs))
        self.assertFalse(h.subs)
        for row in h.config.values():
            self.assertTrue(row["enabled"] and row["auto_accounts"])
        users.append(fixture.A)
        await bundled.sync(h)
        for row in h.config.values():
            self.assertEqual(row["accounts"], users, list(h.logs))
        self.assertTrue(h.item_source(fixture.A))
        a = h.config["angler_digest"]
        await h.change(dict(action="save", id="angler_digest", confirm=a["sha256"], config=dict(accounts=[])))
        users.append(fixture.B)
        await bundled.sync(h)
        self.assertEqual(h.config["angler_digest"]["accounts"], [fixture.B])
        self.assertEqual(set(h.config["better_items"]["accounts"]),set(users))
        await h.change(dict(action="remove",id="angler_digest"))
        await h.change(dict(action="disable_all"))
        await self.restart()
        await bundled.initialize(self.h)
        self.assertNotIn("angler_digest",self.h.config)
        self.assertFalse(self.h.config["better_items"]["enabled"])

    async def test_existing_index(self):
        self.h.index.parent.mkdir(exist_ok=True)
        self.h.index.write_bytes(b"{}")
        await bundled.initialize(self.h)
        self.assertFalse(self.h.config)
