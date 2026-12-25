from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from route import attach_steps


class EventSteps(unittest.TestCase):
    def test_link_nested_picks_but_exclude_unrelated_upgrades_and_unselected_options(self):
        root = dict(day=12, hour=2, chosen={"template_id": "library"})
        catalog = {name: dict(name=name, type=kind) for name, kind in (
            ("hire", "step"), ("burn", "step"), ("teacher", "merchant"), ("skill", "skill")
        )}

        def event(n, iid, tid, host, state=2, price=0):
            return dict(day=12, hour=2, game_state=state, seq=n, ts_ms=n, confirmed=True,
                        chosen=dict(id=iid, template_id=tid), context_template_id=host, price_paid=price,
                        offers=[dict(id=iid), dict(id="skip")])

        server = [event(2, "a", "hire", "library", price=20), event(4, "b", "teacher", "library"),
                  event(6, "c", "skill", "teacher"), event(8, "d", "burn", None, state=5)]
        companion = [(12, 2, 1, "a", "hire", "library", None), (12, 2, 3, "b", "teacher", "hire", None)]
        attach_steps([root], server, companion, catalog)
        self.assertEqual([(r["name"], r["price"]) for r in root["steps"]], [("hire", 20), ("teacher", 0)])
        for s in server:
            s["confirmed"] = False
        comp_only = dict(day=12, hour=2, chosen={"template_id": "library"})
        attach_steps([comp_only], server, companion, catalog)
        self.assertEqual([r["name"] for r in comp_only["steps"]], ["hire", "teacher"])
