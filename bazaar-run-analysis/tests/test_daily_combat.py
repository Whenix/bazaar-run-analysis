import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from daily_combat import _window, collect, measure, report, review


def snapshot(uid):
    return json.dumps(dict(status="Captured", items=[dict(instance_id=uid)]))


SNAPS = [snapshot("mine"), snapshot("skill"), snapshot("foe"), snapshot("other")]


class DailyCombat(unittest.TestCase):
    def test_missing_replays_exclude_days_recovered_from_a_second_source(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "archive/scripts"))
        from history import SINCE_MS

        with TemporaryDirectory() as directory:
            root = Path(directory)
            history = sqlite3.connect(":memory:")
            self.addCleanup(history.close)
            history.execute("CREATE TABLE runs(run_id,hero,started_ms,ended_ms,wins,final_day)")
            history.execute("INSERT INTO runs VALUES ('one','Dooley',?,?,1,3)", (SINCE_MS, SINCE_MS + 100))
            local, web = root / "local.db", root / "web.db"
            for path, days in [(local, [1, 2]), (web, [1])]:
                db = sqlite3.connect(path)
                db.executescript("""
                    CREATE TABLE runs(run_id,hero,game_mode,status);
                    INSERT INTO runs VALUES('one','Dooley','Ranked','completed');
                    CREATE TABLE battles(day,battle_id,result,opponent_hero,run_id,source,combat_kind,recorded_at_ms);
                    CREATE TABLE battle_snapshots(battle_id,player_hand_json,player_skills_json,opponent_hand_json,opponent_skills_json);
                """)
                for day in days:
                    db.execute("INSERT INTO battles VALUES(?,?,'win','Mak','one','LOCAL','PVPCombat',1)", (day, str(day)))
                    db.execute("INSERT INTO battle_snapshots VALUES(?,?,?,?,?)", [str(day), *SNAPS])
                db.commit()
                db.close()
            (root / "one.msgpack.gz").touch()
            with patch("daily_combat.default_bpp", return_value=local), patch("paths.WEB_BPP", web), \
                    patch("daily_combat.read_web_replays", return_value={"1": [None, None, b"x"]}), \
                    patch("daily_combat.decode_combat", return_value=([((), None, None, None)] * 21, 0)):
                runs = collect(history, root, update_cache=False)
            self.assertEqual(set(runs[0]["fights"]), {1})
            self.assertEqual(runs[0]["missing_reasons"], {2: "缺少回放文件", 3: "没有战斗记录"})

    def test_rolling_window_and_strictly_earlier_runs(self):
        rows = [(str(i), i) for i in range(60, 0, -1)]
        rows.insert(2, ('tie', 59))
        self.assertEqual(_window(rows, None), rows[:50])
        self.assertEqual(_window(rows, 'latest'), rows)
        self.assertEqual(_window(rows, '59'), [rows[1]] + rows[3:])
        with self.assertRaises(ValueError):
            _window(rows, 'unknown')

    def test_both_sides_ranked_against_same_day_winners_only(self):
        def fight(win, me, foe):
            return dict(win=win, me=me, foe=foe, estimated=False)
        current = dict(final=3, fights={
            1: fight(False, [20, 0, 0], [40, 20, 80]),
            3: fight(True, [40, 2, 10], [5, 0, 0])})
        past = [dict(final=1, fights={1: fight(True, [20, 0, 0], [1, 8, 80])}),
                dict(final=1, fights={1: fight(False, [50, 20, 200], [30, 0, 0])})]
        data = review([current] + past)
        self.assertEqual(data['run']['missing'], [2])
        self.assertEqual(data['prior']['days'][1]['winner'], [25, 0, 0])
        self.assertEqual(data['run']['fights'][1]['me_pct'], [25, 50, 50])
        self.assertEqual(data['run']['fights'][1]['prior_count'], 2)
        self.assertEqual(data['run']['fights'][1]['me_delta'], [-5, 0, 0])
        self.assertEqual(data['run']['fights'][1]['foe_delta'], [15, 20, 80])
        self.assertIsNone(data['run']['fights'][3]['me_delta'])
        self.assertEqual(data['run']['fights'][1]['foe_pct'], [100, 100, 100])
        self.assertIsNone(data['run']['fights'][3]['me_pct'])
        self.assertIsNone(review([current])['run']['fights'][1]['foe_pct'])

    def test_burn_before_shield_and_effective_healing(self):
        frames = [((), None, None, None)] * 21
        frames[0] = ((), (False, [(4, 0, 80), (5, 2, 25)], {10: (10, 100, 100)}), None, None)
        frames[10] = ((), (False, [(0, 0, -10), (0, 2, -25), (7, 0, 15)], {10: (10, 100, 100)}),
                      (False, [(1, 2, -4), (2, 0, -3)], {0: (0, 9, 8), 10: (10, 98, 95)}), None)
        frames[20] = ((), None, (False, [(0, 0, -20), (0, 2, -5), (3, 0, -100)],
                                  {10: (10, 95, -25)}), None)
        fight = measure((frames, 0), "win", SNAPS)
        self.assertEqual(fight["me"], [37, 35, 35])
        self.assertEqual(fight["foe"], [35, 0, 0])
        with self.assertRaises(ValueError):
            measure((frames, 1), "win", SNAPS)
        with self.assertRaises(ValueError):
            measure((frames[:1], 0), "win", SNAPS)

    def test_self_poison_is_not_opponent_damage(self):
        def application(uid):
            return [(5, (None, None, 32, None, (uid,), None, (2, (0,))))]
        frames = [((), None, None, None)] * 21
        frames[0] = (application("skill"), (False, [(2, 0, -2)], {16: (16, 0, 2)}), None, None)
        frames[1] = (application("foe"), (False, [], {16: (16, 2, 8)}), None, None)
        frames[20] = ((), (False, [(2, 0, -8)], {10: (10, 8, 0)}), None, None)
        f = measure((frames, 1), "loss", SNAPS)
        self.assertEqual(f["foe"][0], 6)
        self.assertTrue(f["estimated"])

    def test_settlement_day_and_independent_medians(self):
        def run(date, wins, won, dps):
            fight = dict(win=won, me=[dps, 0, 0], foe=[90, 3, 30], estimated=False)
            return dict(ended=date, wins=wins, final=2, fights={1: fight})
        records = [run("2026-12-13", 8, False, 30), run("2026-12-13", 3, True, 40),
                   run("2026-12-13", 10, True, 52), run("2026-12-12", 6, False, 5)]
        initial = report(records)
        self.assertEqual(initial["total"]["days"][1]["win_rate"], 50)
        self.assertEqual(initial["recent"]["days"][1]["win_rate"], 50)
        records[0]["missing_reasons"] = {2: "缺少回放文件"}
        self.assertEqual(report(records)["recent"]["missing_reasons"], {"缺少回放文件": 1})
        self.assertEqual(initial["recent"]["n"], 2)
        self.assertEqual(initial["recent"]["days"][1]["winner"], [65, 1.5, 15])
        self.assertEqual(initial["total"]["days"][1]["win"], [46, 0, 0])
        self.assertNotIn(2, initial["total"]["days"])
        new = report([run("2026-12-14", 9, False, 20)] + records)
        self.assertEqual(new["recent"]["days"][1]["loss"], [20, 0, 0])
        self.assertEqual(report([])["total"]["days"], {})
