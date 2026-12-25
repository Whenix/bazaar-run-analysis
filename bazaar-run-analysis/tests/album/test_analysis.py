from base64 import urlsafe_b64encode
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/album"))
from build import render_html
from meta_data import archived_layout, board_layout, build_album


def evidence():
    cards = [dict(id="a", type="Item", name="冲锋枪"), dict(id="b", type="Item", name="冰锥"),
             dict(id="s", type="Skill", name="护盾")]
    gun = dict(c=0, iid="one", slot=5, tier="Gold", enchant="Icy", size=1)
    ice = dict(c=1, iid="two", slot=0, tier="Silver", enchant="", size=2)
    days = [dict(day=2, win=False, winsBefore=1, board=[ice], skills=None),
            dict(day=4, win=True, winsBefore=2, board=[dict(gun, iid="old")], skills=[2]),
            dict(day=12, win=True, winsBefore=9, board=[gun, dict(gun, iid="copy", slot=8), ice], skills=[2])]
    return dict(cards=cards, cutoff="2026-12-25", pool=[],
                runs=[dict(id="example", end="2026-12-24T11:11", days=days)])


class LineupAnalysis(unittest.TestCase):
    @patch("meta_data.picture_catalog", return_value={})
    def test_slots_are_not_the_alphabetical_order_and_first_seen_is_by_template(self, _):
        src = evidence()
        record = build_album(Path(), src, Path())["runs"][0]
        self.assertEqual([row[3:] for row in record["layout"]], [[0, 2], [5, 1], [8, 1]])
        self.assertEqual(record["first"], {1: 2, 0: 4, 2: 4})
        self.assertEqual(len(record["items"]), 3)
        self.assertNotIn("iid", json.dumps(record))
        src["runs"][0]["days"][-1]["skills"] = None
        current = build_album(Path(), src, Path())["runs"][0]
        self.assertFalse(current["skillsKnown"])
        self.assertEqual(current["skills"], [])

    def test_old_layout_needs_matching_day_counts_tiers_and_unoccupied_slots(self):
        hand = evidence()["runs"][0]["days"][-1]["board"]
        self.assertIsNone(board_layout([hand[0], hand[0]]))
        self.assertIsNone(board_layout([dict(hand[0], slot=9, size=2)]))
        self.assertIsNone(board_layout([dict(hand[0], slot=None)]))
        rows = [["a", "gold", {}, "Icy", 5, 1], ["b", "silver", {}, "", 0, 2],
                ["a", "gold", {}, "Icy", 8, 1]]
        link = urlsafe_b64encode(json.dumps(dict(v=1, day=12, items=rows)).encode())
        items = [[c["c"], c["tier"], c["enchant"]] for c in hand]
        lookup = {"a": 0, "b": 1}
        self.assertEqual(archived_layout(link, 12, lookup, items), board_layout(hand))
        self.assertIsNone(archived_layout(link, 10, lookup, items))
        self.assertIsNone(archived_layout(link, 12, lookup, items[1:]))
        self.assertIsNone(archived_layout(link, 12, lookup, [[0, "Gold", ""], *items[1:]]))
        self.assertIsNone(archived_layout("bad", 12, lookup, items))

    @patch("meta_data.picture_catalog", return_value={})
    def test_standalone_page_contains_analysis_and_no_unresolved_template(self, _):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "test.json"
            source.write_text(json.dumps(evidence()), "utf-8")
            markup = render_html(source)
        self.assertNotIn("__ALBUM_", markup)
        self.assertIn("function showComparison", markup)
        self.assertIn('id="patterns"', markup)
        self.assertIn('"first":', markup)
