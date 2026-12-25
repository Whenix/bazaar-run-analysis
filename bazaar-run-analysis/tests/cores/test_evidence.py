"""Regression checks for joining acquisitions, routes and daily opening hands."""

import sqlite3
import json
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/cores"))

from evidence import _companion, _next_map, _choice, _link_routes, _pick_status, _route, _timeline
from pve_monsters import join_evidence, read_fights


class EvidenceTests(unittest.TestCase):
    def test_recorded_monsters_and_exact_loot_host(self):
        catalog = {"m": {"name": "火灵", "type": "monster"}, "e": {"type": "event"}}
        record = {"day": 1, "hour": 3, "encounter_id": "m", "winner": "Opponent",
                  "gold_thresholds_hit": 0, "opponent_health_thresholds_for_gold": [0.5]}
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE run_events(run_id,seq,ts_at_ms,kind,payload_json)")
            for seq, obj in enumerate([record, {**record, "hour": 4, "loser": "Opponent"}, {"day": 1}, record]):
                db.execute("INSERT INTO run_events VALUES ('r',?,?,'pve_combat_recorded',?)",
                           (seq, 30 + seq, json.dumps(obj)))
            fights, bad = read_fights(db, "r", "v6", 33, catalog)
        self.assertEqual((len(fights), bad), (2, 1))
        self.assertEqual((fights[0]["gold"], fights[0]["gold_max"], fights[0]["xp"]), (0, 1, None))
        route = dict(scope="map", day=1, hour=3, name="火灵", tid="m", voluntary=False)
        event = dict(route, hour=4, name="山间小路", tid="e")
        reward = dict(day=1, hour=3, ts_ms=32, host="m", iid="r1", tid="loot", name="余烬", kind="物品")
        join_evidence(fights, [route, event], [reward, dict(reward, host="shop"), dict(reward, ts_ms=29)], catalog)
        self.assertEqual([(f["source"], f["result"]) for f in fights], [("地图单选", "负"), ("事件内", "未确认")])
        self.assertEqual([g["iid"] for g in fights[0]["loot"]], ["r1"])
        self.assertEqual(fights[1]["loot"], [])

    def test_legacy_pve_without_event_table_or_before_cutoff(self):
        with sqlite3.connect(":memory:") as db:
            self.assertEqual(read_fights(db, "r", "legacy", 2000, {}), ([], 0))
            db.execute("CREATE TABLE run_events(run_id,seq,ts_utc,kind,payload_json)")
            record = json.dumps(dict(day=1, hour=3, encounter_id="m", winner="Player"))
            for seq in [1, 2]:
                db.execute("INSERT INTO run_events VALUES ('r',?,?,'pve_combat_recorded',?)",
                           (seq, f"1970-01-01T00:00:0{seq}Z", record))
            fights, bad = read_fights(db, "r", "legacy", 2000, {})
        self.assertEqual(([f["seq"] for f in fights], bad), ([1], 0))
        self.assertEqual(fights[0]["source"], "未确认")

    def test_lineage_and_missing_battle(self):
        same = ("template", None)
        items = {}
        _choice("r", "original", "template", {}, 1, 1, "shop", "encounter", True, None, items, 10)
        boards = [
            (1, {"original": same}, False, 20),
            (2, {"replacement": same}, False, 30),
            (3, {"original": same, "replacement": same}, True, 40),
        ]
        _timeline("r", {"final_day": 3}, {}, items, boards)
        self.assertTrue(items["original"]["final"])
        self.assertFalse(items["original"]["continuous"])
        self.assertTrue(items["replacement"]["observed_continuous"])
        self.assertIsNone(items["replacement"]["day"])
        self.assertIsNone(items["replacement"]["continuous"])
        items = {}
        _timeline("r", {"final_day": 3}, {}, items, [boards[0], boards[-1]])
        self.assertIsNone(items["original"]["observed_continuous"])

    def test_acquisition_after_evenings_battle(self):
        items = {}
        _choice("r", "new", "a", {}, 1, 6, None, "level", True, None, items, 25)
        _timeline("r", {"final_day": 2}, {}, items, [(1, {}, False, 10), (2, {"new": ("a", None)}, True, 35)])
        self.assertTrue(items["new"]["continuous"])

    def test_source_and_voluntariness(self):
        items, routes = {}, {}
        _route("r", "event", "E", {}, 1, 1, "map", [("event", "E"), ("other", "F")], routes)
        _route("r", "vendor", "V", {}, 1, 1, "nested", [("vendor", "V")], routes)
        _choice("r", "bought", "i", {}, 1, 1, "V", "encounter", True, None, items, 12)
        _link_routes(items, routes)
        self.assertEqual(items["bought"]["route_iid"], "vendor")
        self.assertEqual(routes["vendor"]["parent_iid"], "event")
        self.assertFalse(routes["vendor"]["voluntary"])
        self.assertTrue(routes["event"]["voluntary"])
        self.assertFalse(_pick_status((False, True, False), 1))
        self.assertTrue(_pick_status((False, True, True), 1))
        self.assertIsNone(_pick_status(None, 1))

    def test_replay_only_confirms_the_menu(self):
        ids = ["one", "two"]
        update = [
            [(1, ("one", "A", 4)), (1, ("two", "B", 4))],
            None,
            None,
            None,
            [4, 0],
            [0, None, None, None, ids],
        ]
        catalog = {"A": {"name": "商店"}, "B": {"name": "事件"}}
        page = _next_map(update, "run", "battle", 3, catalog)
        self.assertEqual((page["day"], page["hour"], page["offers"]), (4, 0, ["商店", "事件"]))
        self.assertNotIn("chosen", page)
        update[5][0] = 5
        self.assertIsNone(_next_map(update, "run", "battle", 3, catalog))
        update[5][0] = 0
        update[0].pop()
        self.assertIsNone(_next_map(update, "run", "battle", 3, catalog))

    def test_delayed_pick_and_overnight_reward(self):
        board = {"playerBoard": [], "playerStash": [], "currentEncounterId": "host"}
        item = {"Kind": "Item", "InstanceId": "offered", "TemplateId": "template"}
        held = {"type": "Item", "instanceId": "offered", "templateId": "template"}
        offered = dict(Day=7, Hour=6, Context="EncounterState", Options=[item], Board=board)
        taken = dict(
            Day=8,
            Hour=0,
            CardKind="Item",
            InstanceId="offered",
            TemplateId="template",
            Board={**board, "playerStash": [held]},
        )
        for delayed in (True, False):
            with sqlite3.connect(":memory:") as db:
                db.execute("CREATE TABLE events(runId, seq, id, type, timestampUtc, payloadJson)")
                rows = [("OptionsPresented", offered)]
                if delayed:
                    rows.append(("OptionsPresented", {**offered, "Options": []}))
                rows.append(("Selected", taken))
                for seq, (kind, obj) in enumerate(rows):
                    db.execute(
                        "INSERT INTO events VALUES ('r',?,?,?,'2026-11-01T12:00:00Z',?)",
                        (seq, seq, kind, json.dumps(obj)),
                    )
                items = {}
                _companion(
                    db,
                    "r",
                    "r",
                    {"final_day": 10},
                    9_000_000_000_000,
                    {},
                    items,
                    {},
                    [],
                    {"host": (False, True, True)},
                )
                self.assertEqual(items["offered"]["day"], 7)
                self.assertIs(items["offered"]["picked"], None if delayed else True)

    def test_cross_recorder_pvp(self):
        routes = {}
        for tid in ("first-placeholder", "second-placeholder"):
            _route("r", "pvp_abc", tid, {}, 1, 6, "map", [("pvp_abc", tid)], routes)
        self.assertEqual(len(routes), 1)
        self.assertFalse(routes["pvp_abc"]["voluntary"])


if __name__ == "__main__":
    unittest.main()
