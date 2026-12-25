import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from daily_combat import _window, measure, report, review


def snapshot(uid):
    return json.dumps(dict(status="Captured", items=[dict(instance_id=uid)]))


SNAPS = [snapshot("mine"), snapshot("skill"), snapshot("foe"), snapshot("other")]


class DailyCombat(unittest.TestCase):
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
        self.assertEqual(initial["recent"]["n"], 2)
        self.assertEqual(initial["recent"]["days"][1]["winner"], [65, 1.5, 15])
        self.assertEqual(initial["total"]["days"][1]["win"], [46, 0, 0])
        self.assertNotIn(2, initial["total"]["days"])
        new = report([run("2026-12-14", 9, False, 20)] + records)
        self.assertEqual(new["recent"]["days"][1]["loss"], [20, 0, 0])
        self.assertEqual(report([])["total"]["days"], {})
