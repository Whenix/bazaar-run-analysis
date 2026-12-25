"""Check shared and per-item event fees against a recorded local run."""

from contextlib import closing
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from items import _readonly, default_bpp, load_items


class EventCosts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rid = os.environ.get("BAZAAR_EVENT_COSTS_RUN_ID")
        if not rid:
            raise unittest.SkipTest("需要用 BAZAAR_EVENT_COSTS_RUN_ID 指定符合样例的本地对局")
        companion = Path(os.environ.get("APPDATA", "")) / "BazaarDBCompanion/history.db"
        if not companion.is_file() or not default_bpp().is_file():
            raise unittest.SkipTest("本机没有样稿使用的战绩库")
        with closing(_readonly(companion)) as db:
            if not db.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone():
                raise unittest.SkipTest("本机没有这局样稿")
        data = load_items(rid)
        cls.gains, cls.effects = data["gains"], data["effects"]

    def test_pip_bundle(self):
        for day, hour in [(1, 1), (2, 5)]:
            skills = [g for g in self.gains if (g["day"], g["hour"], g["kind"]) == (day, hour, "技能")]
            self.assertEqual(len(skills), 2)
            self.assertEqual({g["source"] for g in skills}, {"皮普 · 随机技能（共付 3 金）"})
            self.assertEqual({g["method"] for g in skills}, {"领取"})

    def test_gumball_exchanges(self):
        balls = [g for g in self.gains if (g["day"], g["hour"]) == (9, 1) and "口香糖球" in g["name"]]
        self.assertEqual(len({g["id"] for g in balls}), 10)
        self.assertEqual({g["method"] for g in balls}, {"付 1 金兑换"})

    def test_non_item_rewards_and_upgrades(self):
        slots = {(e["day"], e["hour"], e["name"]) for e in self.effects}
        self.assertIn((8, 4, "永久生命再生 +27"), slots)
        self.assertIn((10, 4, "经验 +2"), slots)
        self.assertIn((3, 4, "打火机升至白银"), slots)
        self.assertIn((8, 6, "焊接枪获得长青附魔"), slots)
        self.assertIn((8, 2, "最大生命 +10%（当天）"), slots)
        self.assertNotIn((8, 2, "最大生命 +726（当天）"), slots)
