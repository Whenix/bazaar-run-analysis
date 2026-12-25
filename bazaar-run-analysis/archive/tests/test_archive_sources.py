"""Archived runs with only a legacy battle, a settlement image, or core evidence."""

import base64
from collections import defaultdict
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from history import SCHEMA, SINCE_MS, _compare
from income import _read_receipts, load_income
from route import _add_bpp_fights, _companion_fights, _health_drop, _opening_cards, _stamp, load_route
from bpp_choices import msgpack


class ArchiveSources(unittest.TestCase):
    def test_peak_loss_uses_two_seconds_excludes_overkill_and_counts_healing(self):
        frames = [((), None, None, None)] * 82
        for tick, before, after in [(0, 300, 230), (5, 230, 250), (40, 250, 170), (81, 170, 110)]:
            frames[tick] = ((), (False, [], {10: (10, before, after)}), None, None)
        self.assertEqual(_health_drop(frames, 0), dict(start=0, end=2, before=300, after=170, loss=130))
        self.assertIsNone(_health_drop(frames, 1))
        frames[81] = ((), (False, [], {10: (10, 170, -500)}), None, None)
        self.assertEqual(_health_drop(frames, 0)["loss"], 170)

    def test_opponent_hand_skills_missing_and_empty_are_distinct(self):
        skill = dict(type="Skill", template_id="a", tier="Gold")
        item = dict(type="Item", template_id="b", instance_id="1", size="Medium", socket="Socket_3", enchant="Icy")
        row = dict(hand=json.dumps(dict(status="Captured", items=[item])),
                   skills=json.dumps(dict(status="Captured", items=[skill])),
                   empty='{"status":"CapturedEmpty"}', missing='{"status":"Unavailable"}')
        self.assertEqual(_opening_cards(row, "hand", {})[0]["slot"], 3)
        self.assertEqual(_opening_cards(row, "hand", {})[0]["enchant"], "Icy")
        self.assertEqual(_opening_cards(row, "skills", {"a": {"name": "测试"}}, skills=True),
                         [dict(tid="a", tier="Gold", name="测试")])
        self.assertEqual(_opening_cards(row, "empty", {}), [])
        self.assertIsNone(_opening_cards(row, "missing", {}))
        self.assertIsNone(_opening_cards(row, "unknown", {}))

    def test_local_replay_fills_only_unrecorded_stash(self):
        card = dict(InstanceId="a", TemplateId="tool", Type="Item", Section="Stash",
                    Socket="Socket_7", Size="Medium", Tier="Gold", Name="Tool")
        stash = [card, dict(card, InstanceId="b", Socket="Socket_0")]
        frames = [((), None, None, None)] * 21
        frames[20] = ((), None, (False, [(0, 0, -15), (0, 2, -5), (2, 0, -4)], {}), None)
        message = msgpack.packb([[frames, 0, 0, [], [], {}]])
        replays = [dict(BattleId="1", PlayerStash=stash, CombatMessageBytes=message),
                   dict(BattleId="2", PlayerStash=[], CombatMessageBytes=message),
                   dict(BattleId="3"), dict(BattleId="wrong", PlayerStash=stash, CombatMessageBytes=message),
                   dict(BattleId="5", PlayerStash=stash)]
        fights = defaultdict(list)
        fights[5].append(dict(hour=6, kind="PVP", items=[], stash=[]))
        with closing(sqlite3.connect(":memory:")) as db, patch("route.read_replay", side_effect=replays):
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE battles(run_id,battle_id,day,hour,source,combat_kind,recorded_at_ms);
                CREATE TABLE battle_snapshots(battle_id,player_hand_json,player_skills_json,
                                               opponent_hand_json,opponent_skills_json);
                CREATE TABLE run_events(run_id,seq,kind,payload_json);
            """)
            db.executemany("INSERT INTO battles VALUES('r',?,?,6,'LOCAL','PVPCombat',?)",
                           [(str(day), day, day) for day in range(1, 6)])
            empty = json.dumps(dict(status="CapturedEmpty", items=[]))
            db.executemany("INSERT INTO battle_snapshots VALUES(?,?,?,?,?)", [(bid, *([empty]*4)) for bid in ("1", "4")])
            _add_bpp_fights(db, Path("local.db"), "r", fights, {"tool": {"name": "工具"}})
        self.assertEqual(fights[1][0]["stash"], [
            dict(id="b", tid="tool", name="工具", slot=0, span=2, tier="Gold"),
            dict(id="a", tid="tool", name="工具", slot=7, span=2, tier="Gold"),
        ])
        self.assertEqual([fights[d][0]["stash"] for d in range(2, 6)], [[], None, None, []])
        self.assertEqual(fights[1][0]["damage"], 24)
        self.assertEqual(fights[1][0]["duel"]["me"][0], 24)
        self.assertEqual(fights[1][0]["duel"]["foe"], [0, 0, 0])
        self.assertEqual(fights[1][0]["opponent_items"], [])
        self.assertNotIn("duel", fights[4][0])
        self.assertNotIn("damage", fights[2][0])
        self.assertNotIn("damage", fights[4][0])

    def test_day_opening_precedes_all_updates_in_the_dawn_packet(self):
        def update(day, hour, gold, ops):
            return [3, [[ops, [0, {4: gold}], None, {}, [day, hour], [0, None, None, None, []], []]]]

        initial = [4, [[[None, 1, 0], [0, None, None, None, None, []], [0, {4: 15}], []]]]
        packets = [initial, update(1, 6, 0, []), update(2, 0, 9, [[17, [2]], [15, [5]]]),
                   update(3, 0, 17, [[17, [3]], [15, [8]]])]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE run_events(run_id,seq,kind,payload_json)")
            db.execute("INSERT INTO run_events VALUES('r',0,'stream_command',?)",
                       (json.dumps({"command": "SendInitializeRun"}),))
            for i, packet in enumerate(packets, 1):
                payload = {"message": base64.b64encode(msgpack.packb(packet)).decode(), "responds_to_seq": 0 if i == 1 else None}
                db.execute("INSERT INTO run_events VALUES('r',?,'stream_message',?)", (i, json.dumps(payload)))
            openings = {}
            _, payouts, *_, broken = _read_receipts(db, "r", day_openings=openings)
            self.assertFalse(broken)
            self.assertEqual(openings, {1: 15, 2: 0})
            self.assertEqual(payouts, {2: 5, 3: 8})

    def test_pvp_end_matches_its_start_even_when_other_battles_end(self):
        start = dict(Day=3, Hour=6, IsPvp=True, EventId="pvp")
        rows = [
            ("CombatStart", start),
            ("CombatStart", dict(start, Hour=3, IsPvp=False, EventId="monster")),
            ("CombatEnd", dict(CombatStartEventId="monster", Outcome="Win", ExpectedSimFrames=801)),
            ("CombatEnd", dict(CombatStartEventId="pvp", Outcome="Loss", SimFrames=241)),
        ]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE events(runId,type,seq,id,payloadJson)")
            db.executemany("INSERT INTO events VALUES('r',?,?,?,?)", [
                (kind, i, i, json.dumps(e)) for i, (kind, e) in enumerate(rows)])
            fight, monster = _companion_fights(db, "r", {})[3]
            self.assertEqual((fight["result"], fight["duration_s"]), ("loss", 12))
            self.assertNotIn("result", monster)

    def test_early_companion_start_without_clock(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            database = root / "BazaarDBCompanion/history.db"
            database.parent.mkdir()
            with closing(sqlite3.connect(database)) as db:
                db.executescript("""
                    CREATE TABLE runs(id,realRunId,eventCount);
                    CREATE TABLE events(runId,type,seq,id,payloadJson);
                    INSERT INTO runs VALUES('early','early',3);
                """)
                rows = [
                    ("RunStarted", {"PlayMode": "Ranked"}),
                    ("OptionsPresented", {"Board": {"day": 1, "hour": 5, "gold": 14, "income": 7}}),
                    ("RunEnded", {"Day": 2, "Hour": 0, "Board": {"day": 2, "hour": 0, "gold": 21}}),
                ]
                db.executemany("INSERT INTO events VALUES('early',?,?,?,?)", [
                    (kind, i, i, json.dumps(payload)) for i, (kind, payload) in enumerate(rows)
                ])
                db.commit()
            with patch("income.ROAMING", root), patch("income.default_bpp", return_value=root / "absent.db"):
                ledger = load_income("early", catalog={})
            self.assertIsNone(ledger["opening_gold"])
            self.assertFalse(ledger["complete"])
            self.assertEqual([(r["day"], r["kind"], r["amount"]) for r in ledger["entries"]], [(2, "daily", 7)])
            with closing(sqlite3.connect(database)) as db, db:
                db.execute("UPDATE events SET payloadJson=? WHERE type='OptionsPresented'", (json.dumps(
                    {"Board": {"day": 1, "hour": 0, "gold": 15, "runState": "Choice"}}),))
            with patch("income.ROAMING", root), patch("income.default_bpp", return_value=root / "absent.db"):
                self.assertEqual(load_income("early", catalog={})["day_openings"], {1: 15})

    def test_legacy_board_and_screenshot_only_run(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            current = root / "BazaarPlusPlusV6/bazaarplusplus.db"
            old = root / "BazaarPlusPlus/bazaarplusplus.db"
            old.parent.mkdir()
            screen = old.parent / "Screenshots/2026-12-03/end.png"
            screen.parent.mkdir(parents=True)
            screen.touch()
            replays = old.parent / "CombatReplays"
            replays.mkdir()
            for bid, day, after in (("fight", 1, 5), ("fight2", 2, 8)):
                dawn = [[[17, [day + 1]], [15, [5]]], [0, {4: after}], None, {}, [day + 1, 0]]
                replay = dict(CombatMessageBytes=msgpack.packb([[[[]] * 241, 0, 0, [], [], {}]]),
                              DespawnMessageBytes=msgpack.packb([dawn]), PlayerAttributes={"Gold": 0})
                (replays / (bid + ".payload.mpack.gz")).write_bytes(gzip.compress(msgpack.packb(replay, use_bin_type=True)))
            with closing(sqlite3.connect(old)) as db:
                db.executescript("""
                    CREATE TABLE battles(run_id, battle_id, day, hour, source, combat_kind, recorded_at_utc);
                    CREATE TABLE battle_snapshots(battle_id, player_hand_json);
                    CREATE TABLE run_events(run_id, seq, kind, payload_json);
                    CREATE TABLE runs(run_id, status, game_mode, losses);
                    CREATE TABLE run_screenshots(run_id, capture_source, is_primary, image_relative_path);
                    INSERT INTO runs VALUES('old','completed','Ranked',1);
                    INSERT INTO battles VALUES('old','fight',1,6,'LOCAL','PVPCombat','2026-12-02T18:01:00Z');
                    INSERT INTO battles VALUES('old','fight2',2,6,'LOCAL','PVPCombat','2026-12-02T18:04:00Z');
                    INSERT INTO battles VALUES('old','fight3',3,6,'LOCAL','PVPCombat','2026-12-02T18:08:00Z');
                    INSERT INTO run_screenshots VALUES('screen','end_of_run_auto',1,'2026-12-03/end.png');
                """)
                item = dict(type="Item", template_id="tool", instance_id="a", size="Medium", socket="Hand_2")
                db.execute("INSERT INTO battle_snapshots VALUES('fight',?)",
                           (json.dumps(dict(items=[item], status="Captured")),))
                db.commit()

            start = _stamp("2026-12-03T02:00:00+08:00")
            archived = dict(run_id="old", renderable=0, hero="Dooley", wins=2, started_ms=start,
                            ended_ms=start + 3_600_000)
            params = dict(bpp=current, companion=root / "absent.db", catalog={"tool": {"name": "测试道具"}})
            old_run = load_route("old", archived=archived, **params)
            self.assertEqual(old_run["meta"], "2026-12-03 02:00 · 排位 · 2 胜 1 负")
            self.assertEqual([d["opening_gold"] for d in old_run["days"]], [None, 0, None])
            day = old_run["days"][0]
            self.assertEqual((day["day"], day["hours"]), (1, []))
            fight, = day["fights"]
            self.assertEqual((fight["result"], fight["duration_s"]), ("win", 12))
            self.assertEqual((fight["hour"], fight["kind"], fight["stash"]), (6, "PVP", None))
            card, = fight["items"]
            self.assertEqual((card["name"], card["id"], card["slot"], card["span"]), ("测试道具", "a", 2, 2))

            archived.update(run_id="screen", started_ms=None)
            screenshot_only = load_route("screen", archived=archived, **params)
            self.assertEqual(screenshot_only["days"], [])
            self.assertEqual(screenshot_only["meta"], "结算 2026-12-03 03:00 · 2 胜")
            self.assertEqual(screenshot_only["settlement_image"], screen.resolve().as_uri())

    def test_confirmed_skip_unknown_and_hero_without_core(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            db.executemany("""INSERT INTO runs(run_id,hero,core_id,core,core_state,wins,ended_ms,renderable,signature)
                              VALUES(?,?,?,?,?,5,?,0,'')""", [
                ("skip", "Dooley", "no-core", "三级未选核心", "直接点选", SINCE_MS),
                ("unknown", "Dooley", None, None, "未确认", SINCE_MS),
                ("vanessa", "Vanessa", None, None, "未确认", SINCE_MS),
            ])
            skipped, unknown, vanessa = (_compare(db, rid) for rid in ("skip", "unknown", "vanessa"))
            self.assertEqual((skipped["has_core_system"], skipped["core_id"]), (True, "no-core"))
            self.assertEqual((unknown["has_core_system"], unknown["core_id"]), (True, None))
            self.assertEqual((vanessa["has_core_system"], vanessa["core_id"]), (False, None))
            self.assertIn("未确认", unknown["reason"])
