import json
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path[:0] = [str(SCRIPTS / "album"), str(SCRIPTS)]
from build import ROOT
from review_shops import connect, default_bpp
from album_browser import Browser, SOURCE as D  # noqa: F401

RUNS = D["runs"]
IDS = {c["name"]: i for i, c in enumerate(D["cards"]) if c["type"] in ("Item", "Skill")}


class Evidence(unittest.TestCase):
    def test_all_final_boards_and_skills_against_original_openings(self):
        final_ids = set()
        with ExitStack() as stack:
            bpp = connect(stack, default_bpp())
            web = connect(stack, ROOT / "数据/网页战绩/records.sqlite3")
            for r in RUNS:
                db = web if r["source"].startswith("本机") else bpp
                row = db.execute(
                    "SELECT b.battle_id,s.player_hand_json,s.player_skills_json FROM battles b JOIN battle_snapshots s USING(battle_id) WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat' AND b.day=? AND b.player_victories=9 AND b.result='win'",
                    (r["id"], r["finalDay"]),
                ).fetchall()
                self.assertEqual(len(row), 1)
                bid, items, skills = row[0]
                d = r["days"][-1]
                self.assertEqual(d["id"], bid)
                self.assertGreater(d["seconds"], 0)
                self.assertNotIn(bid, final_ids)
                final_ids.add(bid)
                self.assertEqual(
                    Counter(
                        (x["instance_id"], x["template_id"])
                        for x in json.loads(items)["items"]
                        if x["type"] == "Item"
                    ),
                    Counter((x["iid"], D["cards"][x["c"]]["id"]) for x in d["board"]),
                )
                self.assertEqual(
                    Counter(x["template_id"] for x in json.loads(skills)["items"]),
                    Counter(D["cards"][i]["id"] for i in d["skills"]),
                )
        self.assertEqual(len(final_ids), 50)

    def test_opportunities_and_holdouts(self):
        potential = {IDS[n] for n in ("冲锋枪", "贪婪渡鸦", "恐龙小锯")}
        target = IDS["原始核心"]
        cases = [
            r
            for r in RUNS
            if r["build"] == "13390"
            and r["opening"]
            and r["core"]
            and target in r["core"]["offers"]
        ]
        seen = lambda r: set(
            r["earlyOwned"]
            + r["core"]["held"]
            + r["core"]["skills"]
            + [i for p in r["earlyOffers"] for i in p["ids"]]
        )
        picked = lambda rs: sum(r["core"]["pick"] == target for r in rs)
        yes = [r for r in cases if seen(r) & potential]
        no = [r for r in cases if not seen(r) & potential]
        doubles = [r for r in cases if len(seen(r) & potential) >= 2]
        self.assertEqual(
            (picked(yes), len(yes), picked(no), len(no), picked(doubles), len(doubles)),
            (5, 14, 0, 9, 2, 3),
        )
        for r in RUNS:
            if r["core"]:
                self.assertTrue(
                    all(p["seq"] < r["core"]["seq"] for p in r["earlyOffers"])
                )
            for p in r["shelves"]:
                self.assertTrue(set(p["always"]) <= set(p["held"]) <= set(p["ever"]))
                for o in p["offers"]:
                    if o["receipts"]:
                        self.assertTrue(o["available"])
                        self.assertTrue(
                            all(
                                i in o["instances"] and (price == 0) == o["free"]
                                for _, i, price in o["receipts"]
                            )
                        )

    def test_observed_combo_counts(self):
        fs = [
            (set(x["c"] for x in r["days"][-1]["board"]), set(r["days"][-1]["skills"]))
            for r in RUNS
        ]
        self.assertEqual(len(set.union(*(x for x, _ in fs))), 134)
        self.assertEqual(len(set.union(*(s for _, s in fs))), 225)
        self.assertEqual(
            sum(
                v >= 2
                for v in Counter((x, y) for f, s in fs for x in f for y in s).values()
            ),
            491,
        )
        self.assertEqual(sum(len(r["days"]) for r in RUNS), 597)
        self.assertEqual(sum(r["core"] is not None for r in RUNS), 46)


if __name__ == "__main__":
    unittest.main(verbosity=2)
