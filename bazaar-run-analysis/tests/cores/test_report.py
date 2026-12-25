import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/cores"))
from report import final_groups, summarize


class ReportTest(unittest.TestCase):
    def test_core_removed_before_final_and_unconfirmed_route(self):
        runs = {rid: dict(core="引燃", core_id="core", core_kind="direct", core_evidence="三级选取",
                          ended_at_ms=1000) for rid in ["one", "two"]}
        data = {"runs": runs, "cores": {"core": "引燃"}}
        coverage = {rid: dict(final_board=True, battle_days=[1, 2]) for rid in runs}
        def item(rid, iid, tid, final, route=None):
            return dict(run_id=rid, iid=iid, tid=tid, name=tid, route_iid=route, day=1, source="小店",
                        picked=True, final=final, continuous=final, observed_continuous=final, board_days=[1])
        ev = dict(coverage=coverage, items=[item("one", "a", "core", False),
                  item("one", "x", "tool", True, "visit"), item("two", "a", "core", True)],
                  routes=[dict(run_id="one", iid="visit", parent_iid=None, day=1, scope="map",
                               name="小店", offers=["小店", "休息"], voluntary=True)],
                  unconfirmed_pages=[dict(run_id="two", day=2, offers=["小店", "休息"])])
        groups = summarize(data, ev)
        main = next(c for c in groups if c["name"] == "引燃")
        self.assertEqual(main["items"][0]["tid"], "tool")
        self.assertTrue(main["items"][0]["copies"][0]["strong"])
        store = next(s for s in main["routes"] if s["name"] == "小店")
        self.assertEqual((store["seen"], len(store["visits"]), store["goods"]), (1, 1, ["tool"]))
        final = {c["name"]: c for c in final_groups(data, ev, groups, {"core": "引燃"})}
        self.assertEqual(final["无核"]["runs"], ["one"])
        self.assertEqual(final["引燃"]["runs"], ["two"])
        self.assertEqual(dict(final["引燃"]["shown"])["小店"][0][:2], ["two", 2])


if __name__ == "__main__":
    unittest.main()
