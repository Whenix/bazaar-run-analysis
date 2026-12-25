import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from income import _issued_items
from items import _collect, _grant_origin
from passive_items import match_passive_origins


class ItemReceipts(unittest.TestCase):
    def test_daily_passive_requires_one_held_matching_source(self):
        maker = {"Tiers": {"Bronze": {"AbilityIds": ["0"]}}, "Abilities": {
            "0": {"ActiveIn": "HandAndStash", "Trigger": {"$type": "TTriggerOnDayStarted"},
                  "Action": {"$type": "TActionGameSpawnCards", "SpawnContext": {"Groups": [
                      {"Filters": [{"$type": "TSpawnFilterQuery", "Constraints":
                                   {"$type": "ConstraintTag", "Tags": ["Relic"]}}]}]}}}}}
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE cards(Id, Data)")
            db.executemany("INSERT INTO cards VALUES (?,?)", [("maker", json.dumps(maker)),
                           ("relic", json.dumps({"Tags": ["Relic"]})), ("tool", json.dumps({"Tags": ["Tool"]}))])
            common = dict(before=(1, 6, 9, None), day=2, hour=0, observed=False, choice=None, transformed=False)
            grants = {"one": dict(common, tid="relic", held=["maker"]),
                      "two": dict(common, tid="relic", held=["maker", "maker"]),
                      "absent": dict(common, tid="relic", held=[]),
                      "no_match": dict(common, tid="tool", held=["maker"])}
            match_passive_origins(grants, db)
        self.assertEqual(grants["one"]["passive"], ("maker", "日初生成"))
        self.assertTrue(all("passive" not in grants[k] for k in ("two", "absent", "no_match")))

    def test_owned_transforms_and_same_name_grants_retain_separate_receipts(self):
        entities = {"old": ("fish", 0), "machine": ("line", 0), "buy": ("option", 3)}
        catalog = {key: {"name": label} for key, label in {
            "line": "装配线", "fish": "幽渊鮟鱇", "option": "买两颗", "shop": "贩售机",
        }.items()}
        ops = [(10, ["trigger", "9", 14, None, ["machine"]]),
               (25, ["trigger", "old", [["converted", "starfish", 0, 0, 1, 3]]]),
               (8, ["enemy", "starfish", 0, 1, 0, 0])]
        grants = {}
        _issued_items(ops, entities, grants, (7, 5), (7, 5, 1, "monster"), {})
        self.assertEqual(set(grants), {"converted"})
        self.assertEqual(_grant_origin(grants["converted"], catalog), ("装配线", "由幽渊鮟鱇转化"))
        args = {"command": "SendSelectEncounter", "command_args": {"id": "buy"}}
        batch = [(6, ["buy", 2]), (8, ["first", "gum", 0, 0, 1, 0]), (8, ["second", "gum", 0, 0, 1, 1])]
        _issued_items(batch, entities, grants, (13, 5), (13, 5, 2, "shop"), args)
        self.assertEqual(_grant_origin(grants["second"], catalog), ("贩售机 · 买两颗", "共付 2 金领取 2 件"))
        self.assertEqual(entities["first"], entities["second"])
        self.assertEqual(set(grants), {"converted", "first", "second"})

    def test_reconnected_inventory_and_companion_snapshots_do_not_count_as_new_gains(self):
        grants = {}
        _issued_items([(8, ["seen", "tool", 0, 0, 1, 0])], {}, grants, (6, 2),
                      None, {"command": "SendInitializeRun"})
        self.assertTrue(grants["seen"]["observed"])
        self.assertEqual(_grant_origin(grants["seen"], {}), ("来源未录", "首次见于持有记录"))
        data = _collect([("OptionsPresented", {"Day": 6, "Hour": 2, "Context": "ChoiceState",
                         "Board": {"playerStash": [{"instanceId": "seen", "templateId": "tool", "type": "Item"}]}})],
                        {"tool": {"name": "工具"}}, lambda tid: {}, {}, {})
        self.assertFalse(data["gains"])
        self.assertEqual(data["origins"]["seen"]["name"], "工具")
        self.assertEqual(data["origins"]["seen"]["method"], "首次见于持有记录")
