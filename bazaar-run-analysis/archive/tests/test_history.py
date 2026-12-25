import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from history import INITIAL_CORE_IDS, SCHEMA, SINCE_MS, _compare, _early_core, _migrate_run_starts


class HistoryComparison(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.addCleanup(self.db.close)

    def add(self, rid, core, wins, started=SINCE_MS):
        self.db.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rid, "Dooley", core, core, "直接点选" if core else "未确认", wins, 10, SINCE_MS + 60000, 1, "", started),
        )

    def routes(self, rid, source, pages, fights=()):
        self.db.execute("INSERT INTO route_evidence VALUES(?,?,?,?)",
                        (rid, source, json.dumps(pages), json.dumps(fights)))

    def test_opposite_outcome_opportunity_rates_and_per_run_weights(self):
        self.db.executemany("INSERT INTO route_objects VALUES(?,?,?)", [
            ("e", "event", "蘑菇"), ("e2", "event", "蘑菇"), ("s", "shop", "安德"),
            ("w", "monster", "狼"), ("b", "monster", "鸟"), ("x", "monster", "事件内遭遇"),
        ])
        self.add("current", "a", 5)
        self.add("long", "a", 10)
        self.add("short", "a", 10)
        self.add("missing", "a", 10)
        self.add("other-core", "b", 10)
        self.add("same-outcome", "a", 6)
        self.add("old-ten", "a", 10, started=SINCE_MS - 1)
        self.add("old-loss", "a", 5, started=SINCE_MS - 1)
        self.add("no-start", "a", 10, started=None)
        first = [1, 1, "e", ["e", "e2", "s"]]
        skipped = [1, 2, "s", ["s", "e"]]
        self.routes("current", "bpp", [first, skipped, [1, 3, "w", ["w", "b"]],
                                      [2, 1, "e", ["e", "e2"]], [2, 2, "e", ["e", "s"]]],
                    [[1, 3, "w", 1], [1, 5, "x", 1]])
        self.routes("current", "comp", [first, [2, 2, "s", ["e", "s"]]], [[1, 3, "w", 1]])
        self.routes("long", "bpp", [first, [2, 1, "s", ["s", "e"]], [3, 1, "s", ["s", "e"]]])
        self.routes("long", "comp", [first])
        self.routes("short", "comp", [first])
        self.routes("missing", "comp", [[1, 1, "e", ["e", "unknown"]]], [[1, 5, "x", 1]])
        for rid in ["other-core", "same-outcome", "old-ten", "old-loss", "no-start"]:
            self.routes(rid, "bpp", [skipped])
        result = _compare(self.db, "current")
        events = {r["name"]: r for r in result["events"]}
        monsters = {r["name"]: r for r in result["monsters"]}
        self.assertEqual(result["reference_count"], 3)
        self.assertEqual(result["cohort_counts"], {"ten": 3, "under": 1})
        row = events["蘑菇"]
        self.assertEqual((row["picks"], row["offers"], row["value"], row["n"]), (1, 2, 50, 2))
        self.assertAlmostEqual(row["mean"], 200 / 3)
        self.assertEqual((row["ten_mean"], row["ten_n"]), (row["mean"], 2))
        self.assertEqual((row["ten_picks"], row["ten_offers"]), (2, 4))
        self.assertEqual((events["安德"]["ten_picks"], events["安德"]["ten_offers"]), (2, 4))
        self.assertEqual((row["under_mean"], row["under_n"]), (0, 1))
        self.assertAlmostEqual(row["delta"], -50 / 3)
        self.assertEqual(events["安德"]["kind"], "shop")
        self.assertEqual((monsters["狼"]["fights"], monsters["狼"]["picks"], monsters["狼"]["offers"]), (1, 1, 1))
        self.assertEqual(monsters["鸟"]["value"], 0)
        nested = monsters["事件内遭遇"]
        self.assertEqual((nested["fights"], nested["value"], nested["mean"], nested["delta"]), (1, None, None, None))
        self.assertEqual((nested["ten_picks"], nested["ten_offers"], nested["ten_n"]), (0, 0, 0))
        winner = _compare(self.db, "short")
        self.assertEqual(winner["cohort_counts"], {"ten": 2, "under": 2})
        winner_mushroom = next(row for row in winner["events"] if row["name"] == "蘑菇")
        self.assertEqual((winner["reference_count"], winner_mushroom["under_mean"], winner_mushroom["delta"]), (2, 25, 75))
        self.assertAlmostEqual(winner_mushroom["ten_mean"], 100 / 3)
        old = _compare(self.db, "old-ten")
        self.assertEqual(old["cohort_counts"], {"ten": 3, "under": 2})
        self.assertEqual(self.db.execute("SELECT runs FROM core_summary WHERE core_id='a'").fetchone()[0], 5)

    def test_migrate_v3_already_archived_starts_without_reimport(self):
        self.db.execute("DROP VIEW core_summary")
        self.db.execute("ALTER TABLE runs DROP COLUMN started_ms")
        self.db.execute("CREATE VIEW core_summary AS SELECT count(*) as runs FROM runs")
        for rid, starts in (("old", (SINCE_MS - 1, SINCE_MS + 500)), ("new", (None, SINCE_MS)), ("unknown", (None, None))):
            recorded = {str(i): [rid, "Dooley", ms, SINCE_MS + 1000, 10, 10, 0] for i, ms in enumerate(starts)}
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (rid, "Dooley", "a", "a", "直接点选", 10, 10, SINCE_MS + 1000, 1, json.dumps([3, recorded])))
        _migrate_run_starts(self.db)
        self.assertEqual(dict(self.db.execute("SELECT run_id,started_ms FROM runs")),
                         {"old": SINCE_MS - 1, "new": SINCE_MS, "unknown": None})
        self.assertEqual(self.db.execute("SELECT runs FROM core_summary").fetchone()[0], 1)
        _migrate_run_starts(self.db)
        self.assertEqual(self.db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0], "1")

    def test_unconfirmed_and_empty_reference(self):
        self.add("unknown", None, 2)
        self.add("only", "a", 10)
        for key in ("unknown", "only", "unfinished"):
            result = _compare(self.db, key)
            self.assertEqual(result["events"], [])
            self.assertEqual(result["monsters"], [])
            self.assertTrue(result["reason"])

    def test_same_outcome_mean_survives_an_empty_opposite_cohort(self):
        self.db.executemany("INSERT INTO route_objects VALUES(?,?,?)",
                            [("a", "event", "奇异蘑菇"), ("b", "shop", "安德")])
        for rid in ("mine", "other"):
            self.add(rid, "core", 10)
        self.routes("mine", "bpp", [[1, 1, "a", ["a", "b"]]])
        self.routes("other", "bpp", [[1, 1, "b", ["a", "b"]]])
        result = _compare(self.db, "mine")
        row = next(r for r in result["events"] if r["tid"] == "a")
        self.assertEqual(result["cohort_counts"], {"ten": 1, "under": 0})
        self.assertEqual((row["ten_picks"], row["ten_offers"]), (0, 1))
        self.assertEqual((row["value"], row["ten_mean"], row["ten_n"], row["under_mean"], row["under_n"], row["delta"]),
                         (100, 0, 1, None, 0, None))

    def test_early_board_requires_before_and_at_level_three(self):
        a, b = sorted(INITIAL_CORE_IDS)[:2]

        def hand(*tids):
            return json.dumps(
                dict(
                    items=[dict(type="Item", template_id=t) for t in tids],
                    source="OpeningMessage",
                    status="Captured",
                )
            )

        self.assertEqual(_early_core([(1, 2, hand()), (2, 3, hand(a))]), (a, False))
        for boards in (
            [(2, 3, hand(a))],
            [(1, 2, hand()), (2, 4, hand(a))],
            [(1, 2, hand(a)), (2, 3, hand(a))],
            [(1, 2, hand()), (2, 3, hand(a, b))],
        ):
            self.assertIsNone(_early_core(boards)[0])
        self.assertEqual(_early_core([]), (None, False))
        self.assertEqual(_early_core([(1, 2, hand()), (2, 3, hand(a, b))]), (None, True))
