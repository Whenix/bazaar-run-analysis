import json
from pathlib import Path
import unittest

try:
    from playwright.sync_api import Error, sync_playwright
except ImportError:
    sync_playwright = None


def report_html():
    def group(run_id, name, receipts):
        return {"tid": name, "name": name, "copies": [
            dict(run_id=run_id, iid=iid, picked=picked, final=final, board_days=[])
            for iid, picked, final in receipts]}

    def column(name, items):
        return {"name": name, "runs": [{"id": name, "ended": "", "battle_days": []}], "items": items,
                "routes": [{"name": name + "店", "scope": "map", "goods": [], "visits": [[name, 1]], "seen": 1}],
                "shown": []}

    first = column("甲", [
        group("甲", "同名牌", [("留到最后", True, True), ("原件", True, False), ("换入件", None, True)]),
        group("甲", "缺少拿取记录", [("仅见终战", None, True)])])
    second = column("乙", [group("乙", "乙的牌", [("乙件", True, False)])])
    first["runs"][0].update(monster_fights=[
        dict(day=2, hour=3, name="火灵", route="火灵", source="地图直选", result="胜",
             gold=2, gold_max=2, xp=3, xp_max=3, loot=[dict(kind="物品", name="余烬")])],
        monster_pages=[dict(day=2, hour=3, name="火灵", voluntary=True, offers=["火灵", "蕉宝"],
                            monster_offers=["火灵", "蕉宝"])])
    data = {"columns": [first, second], "art": {}, "sources": [], "conflicts": [], "templates": 3}
    template = Path(__file__).resolve().parents[2] / "scripts/cores/report.html"
    return template.read_text(encoding="utf-8").replace("{{REPORT_DATA}}", json.dumps(data, ensure_ascii=False))


@unittest.skipUnless(sync_playwright, "Playwright unavailable")
class ReportUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = sync_playwright().start()
        cls.addClassCleanup(runtime.stop)
        try:
            cls.browser = runtime.chromium.launch()
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                raise unittest.SkipTest("Chromium unavailable") from exc
            raise
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_content(report_html())

    def test_one_core_and_route_view_is_preserved(self):
        page = self.page
        self.assertEqual(page.get_by_role("tab", selected=True).count(), 1)
        self.assertEqual(page.get_by_role("heading", level=3).all_text_contents(), ["同名牌", "缺少拿取记录"])
        page.get_by_role("button", name="路线", exact=True).click()
        page.get_by_role("tab", name="乙").click()
        self.assertEqual(page.get_by_role("heading", level=3).all_text_contents(), ["乙店"])
        page.get_by_role("button", name="物品", exact=True).click()
        self.assertEqual(page.get_by_role("heading", level=3).all_text_contents(), ["乙的牌"])
        self.assertIn("乙", page.get_by_role("tab", selected=True).inner_text())

    def test_only_the_picked_instance_can_be_kept(self):
        for name, expected in [("同名牌", "拿2次，留1次"), ("缺少拿取记录", "拿—，留—")]:
            card = self.page.get_by_role("article").filter(has=self.page.get_by_role("heading", name=name, exact=True))
            self.assertIn(expected, "".join(card.inner_text().split()))

    def test_monsters_keep_map_opportunities_separate_from_battles(self):
        page = self.page
        page.get_by_role("button", name="野怪", exact=True).click()
        fire = page.get_by_role("row").filter(has=page.get_by_role("cell", name="火灵", exact=True))
        fire.get_by_text("实战与掉落").click()
        self.assertIn("余烬（物品）", fire.inner_text())
        self.assertIn("1/1 次", fire.inner_text())
        other = page.get_by_role("row").filter(has=page.get_by_role("cell", name="蕉宝", exact=True))
        self.assertIn("0/1 次", other.inner_text())
        self.assertIn("无实战记录", other.inner_text())
        page.get_by_role("tab", name="乙").click()
        self.assertIn("0 / 1 局有野怪实战记录", page.locator("#cards").inner_text())
