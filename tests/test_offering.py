import tempfile
import time
import unittest
from pathlib import Path

from app.offering import OfferingBook

G, A, B = "20001", "10001", "10002"


class OfferingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book = OfferingBook(Path(tmp.name))
        self.t = time.time()
        self.prompt()

    def prompt(self, mid="p", player=A):
        self.book.observe(G, "bot", "献上贡品", [player], True, self.t, prompt_id=mid)

    def say(self, word, ref="", player=A, group=G, local=False, sec=14):
        self.book.observe(group, player, word, now=self.t + sec, answer_kind="none",
                          reply_id=ref, local_sender=local)

    def settle(self, sec=15, player=A, narrative="精灵", amount=30):
        self.book.observe(G, "bot", f"{narrative}（恢复了{amount}体力）", [player],
                          True, self.t + sec)
        return self.book._read_records()[-1]["answer"]

    def test_cast_rank_and_persistence(self):
        self.say("抛竿")
        self.assertEqual(self.settle(), "抛竿")
        self.settle(16)
        self.book.flush()
        self.assertEqual(len(self.book._read_records()), 1)
        self.assertIn("抛竿", self.book.format_summary())
        self.assertEqual(self.book.recommend_info(min_stamina=29)["answer"], "抛竿")
        self.assertTrue(self.book.history_ranking(7))

    def test_no_local_cast(self):
        self.say("抛竿", local=True)
        self.assertIsNone(self.settle())

    def test_local_explicit_offer(self):
        self.say("抛竿", local=True)
        self.assertTrue(self.book.record_answer(G, A, "抛竿"))
        self.assertEqual(self.settle(), "抛竿")

    def test_no_ordinary_gain(self):
        self.say("抛竿")
        self.assertIsNone(self.settle(narrative=""))

    def test_mismatched_protocol(self):
        self.say("潮汐", "protocol-copy")
        self.say("潮汐", "other-copy")
        self.assertEqual(self.settle(amount=27), "潮汐")

    def test_late_unknown(self):
        self.say("潮汐", "other-copy")
        self.assertIsNone(self.settle(21))
        self.say("其他", "unknown", sec=22)
        self.assertIsNone(self.book._read_records()[0]["answer"])

    def test_alias_after_settlement(self):
        self.prompt("copy")
        self.settle()
        self.say("潮汐", "copy", sec=16)
        self.assertEqual(self.book._read_records()[0]["answer"], "潮汐")

    def test_other_owner(self):
        self.prompt("other", B)
        self.say("潮汐", "other")
        self.say("潮汐", "p", player=B)
        self.say("潮汐", "p", group="20002")
        self.assertIsNone(self.settle())
        self.assertIsNone(self.settle(player=B))

    def test_conflict(self):
        self.say("抛竿")
        self.say("潮汐", "unknown")
        self.assertIsNone(self.settle())

    def test_exact_beats_weak(self):
        self.say("抛竿")
        self.say("抛竿潮汐", "p")
        self.assertEqual(self.settle(), "抛竿潮汐")

    def test_controls_and_unverified_history(self):
        for command in ("使用104", "/祭品", "收竿", "抛竿 3"):
            self.say(command, "p")
        self.assertIsNone(self.settle())
        self.book.add_manual("抛竿", stamina=30)
        self.assertNotIn("抛竿", self.book.format_summary())

    def test_timeout_drops_candidate(self):
        self.say("抛竿")
        self.book.observe(G, "bot", "什么也没有发生", [A], True, self.t + 16)
        self.assertIsNone(self.book._read_records()[0]["answer"])

    def test_alias_before_dedup(self):
        self.book.note_prompt_alias(G, A, "fire", "copy")
        self.say("抛竿", "copy", local=True)
        self.assertEqual(self.settle(), "抛竿")
