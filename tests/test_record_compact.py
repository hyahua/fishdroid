import unittest
from app import ocr


class Compact(unittest.TestCase):
    def test_geometry_and_fallback(self):
        rects = [(650, 780, 500, 30), (220, 380, 500, 30),
                 (50, 140, 1500, 30), (430, 510, 1500, 30),
                 (90, 600, 810, 40), (100, 200, 1750, 40)]
        self.assertEqual(ocr._selection("record", rects, 840, 1860), [4, 5])
        self.assertFalse(ocr._selection("record", rects, 820, 1860))
        self.assertFalse(ocr._selection("record", rects[1:], 840, 1860))
        self.assertFalse(ocr._selection("bag", rects, 840, 1860))
        self.assertFalse(ocr._fields_ok("record", [dict(text="当前体力 2/99")]))

    def test_missing_fields_rescan_only_skipped_boxes(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        calls = []
        class Box:
            def __getitem__(self, key):
                return [5, 25]
        class Reader:
            def get_crop_img_list(self, img, polys):
                return [0, 1, 2]
            def text_rec(self, crops, word):
                calls.append(crops)
                return [(str(i), 1.) for i in crops], 0.1
            def get_final_res(self, polys, cls, rows, dt, ct, rt):
                box = [(0,0),(1,0),(1,1),(0,1)]
                return [(box, text, score) for text, score in rows if score], [dt, ct, rt]
            def __call__(self, path):
                polys = [Box() for _ in range(3)]
                crops = self.get_crop_img_list(SimpleNamespace(shape=(1860,840)), polys)
                rows, rt = self.text_rec(crops)
                return self.get_final_res(polys, None, rows, .1, 0., rt)
        with patch.object(ocr, "_selection", return_value=[1]):
            timing = {}
            text, _ = ocr._scan(Reader(), "fixture", "record", timing)
        self.assertEqual(calls, [[0, 2], [1]])
        self.assertEqual(text, "0 1 2")
        self.assertEqual((timing["fallback"], timing["omit"]), (1, 0))
