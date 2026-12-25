"""Exercise the offline report with two same-name items and a changing daily payout."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from report import write_html


class OfflineReport(unittest.TestCase):
    def assert_card_board(self, container, expected):
        rows = container.locator(".inventory-row")
        self.assertEqual(rows.count(), 2)
        for index, (title, items) in enumerate(expected):
            row = rows.nth(index)
            self.assertIn(title, row.inner_text())
            cards = row.locator(".loadout-card")
            self.assertEqual(cards.count(), len(items))
            for card, item in zip(cards.all(), items):
                self.assertEqual(card.get_attribute("data-tier"), item["tier"])
                position = card.evaluate("c => [getComputedStyle(c).gridColumnStart, getComputedStyle(c).gridColumnEnd]")
                self.assertEqual(position, [str(item["slot"] + 1), "span " + str(item["span"])])
                name = card.get_by_text(item["name"], exact=True)
                pic = card.locator("img")
                self.assertEqual(pic.count(), 1)
                card_box, pic_box, name_box = (e.bounding_box() for e in (card, pic, name))
                self.assertGreater(pic_box["height"], card_box["height"] * .85)
                self.assertGreater(pic_box["width"], card_box["width"] * .85)
                self.assertGreater(name_box["y"], card_box["y"] + card_box["height"] * .55)
                self.assertLess(name_box["y"], pic_box["y"] + pic_box["height"])

    def test_single_route_with_sources_and_income(self):
        from playwright.sync_api import sync_playwright

        a = dict(name="燧石", id="a", tid="t1", slot=1, span=1, tier="Bronze")
        b = dict(name="燧石", id="b", tid="t2", slot=6, span=3, tier="Gold")
        c = dict(name="虫翅", id="c", tid="t3", slot=4, span=2, tier="Silver")
        days = []
        origins = {}
        for day, item, event, payout in ((1, a, "安德", 5), (2, b, "火葬堆", 7)):
            origins[item["id"]] = dict(day=day, hour=1, source=event, method="领取")
            days.append(dict(day=day, hours=[
                dict(hour=1, choices=[dict(name=event, selected=True, kind="event")]),
                dict(hour=6, choices=[dict(name="玩家对战", selected=True, kind="pvp")])],
                fights=[dict(hour=6, kind="PVP", label="玩家对战", items=[a] if day == 1 else [a,b], stash=None)],
                gains=[dict(item, **origins[item["id"]])],
                credits=[dict(day=day, hour=0, kind="daily", source="每日自动收入", amount=payout)]))
        first_hour = days[0]["hours"][0]
        days[0]["fights"][0].update(result="win", duration_s=12.55)
        days[1]["fights"][0].update(result="loss", duration_s=8.05, damage=6596)
        days[1]["opening_gold"] = 0
        first_hour["choices"].append(dict(name="备选事件", selected=False, kind="event"))
        first_hour["steps"] = [dict(name="聘请教师", tid="teacher", price=20), dict(name="扎拉", tid="z", price=0)]
        days[0]["fights"][0]["stash"] = [c]
        days[0]["fights"].insert(0, dict(hour=1, kind="PVE", label="野怪", items=[{"id": "d", "name": "木棒"}], stash=[]))
        origins["c"] = dict(day=1, hour=0, tid="t3", name="虫翅", kind="道具", source="来源未录", method="首次见于持有记录")
        days[1]["gains"].append(dict(day=2, hour=1, id="material", tid="t1", name="燧石", kind="道具",
                                     source="商店", method="购买（2 金），并入同名道具", merged_into="a"))
        days.append(dict(day=3, hours=[], fights=[dict(hour=6, kind="PVP", label="玩家对战", items=[a], stash=[])]))
        pixel = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="
        run = dict(title="测试", meta="排位", days=days, art=dict.fromkeys(["t1", "t2", "t3"], pixel), itemsAvailable=False, origins=origins,
                   income=dict(complete=False, opening_gold=10, notes={"2": "记录不全"}))
        with TemporaryDirectory() as directory, sync_playwright() as pw:
            report = Path(directory) / "test.html"
            write_html(run, report)
            with pw.chromium.launch(channel="msedge", headless=True) as browser:
                page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
                page.goto(report.as_uri())
                self.assertEqual(page.locator(".wires path").count(), 2)
                trail = page.locator("#h-1-1 .on .event-steps")
                self.assertIn("聘请教师（20 金）", trail.inner_text())
                self.assertIn("扎拉", trail.inner_text())
                self.assertEqual(page.locator("#h-1-1 .node:not(.on) .event-steps").count(), 0)
                self.assert_card_board(page.locator("#h-1-6 .pvp"), [("上阵", [a]), ("仓库", [c])])
                self.assert_card_board(page.locator("#h-2-6 .pvp"), [("上阵", [a,b]), ("仓库", [])])
                day_links = page.locator(".days a[data-result]")
                self.assertEqual(day_links.evaluate_all("els => els.map(e => e.dataset.result)"), ["win", "loss", "unknown"])
                self.assertEqual(len(set(day_links.evaluate_all("els => els.map(e => getComputedStyle(e).backgroundColor)"))), 3)
                self.assertIn("胜利", page.locator("#h-1-6 h4").inner_text())
                self.assertIn("约 13 秒", page.locator("#h-1-6 h4").inner_text())
                self.assertIn("失败", page.locator("#h-2-6 h4").inner_text())
                self.assertIn("8.05 秒", page.locator("#h-2-6 h4").inner_text())
                self.assertIn("实战伤害 6,596", page.locator("#h-2-6 h4").inner_text())
                self.assertNotIn("伤害", page.locator("#h-3-6 h4").inner_text())
                self.assertIn("时长未记录", page.locator("#h-3-6 h4").inner_text())
                self.assertEqual(page.locator(".opening-balance").all_text_contents(),
                                 ["收入前余额 10 金", "收入前余额 0 金", "收入前余额未记录"])
                self.assertIn("未记录", page.locator("#h-2-6").inner_text())
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                self.assertEqual(page.get_by_role("tab").count(), 0)
                self.assertEqual(page.locator(".card-board").count(), 3)
                self.assertIn("空", page.locator("#route-3 .pvp .inventory-row").last.inner_text())
                day_one = page.locator("#route-1")
                day_one.locator(".item-sources summary").click()
                self.assertEqual(day_one.locator(".fight-table th").all_text_contents(), ["道具", "获得来源"])
                self.assertIn("木棒", day_one.locator(".fight-table tbody").inner_text())
                page.locator("#route-2 .item-sources summary").click()
                rows = page.locator("#route-2 tbody tr")
                self.assertEqual(rows.count(), 2)
                self.assertIn("安德", rows.nth(0).inner_text())
                self.assertIn("火葬堆", rows.nth(1).inner_text())
                self.assertIn("12 金", page.locator("#grand").inner_text())
                self.assertIn("已确认", page.locator("#grand").inner_text())
                rows.nth(0).get_by_role("link", name="查看第 1 天 H1 的路线").click()
                self.assertTrue(page.url.endswith("#h-1-1"))
                self.assertTrue(page.locator("#route").is_visible())
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                ledger = page.locator("#item-origins")
                source_rows = ledger.locator("tbody tr")
                self.assertIn("首次见于持有记录", source_rows.filter(has_text="虫翅").inner_text())
                self.assertIn("末场上阵", source_rows.filter(has_text="安德").inner_text())
                material = source_rows.filter(has_text="商店")
                target = material.locator("td").last.get_by_role("link").get_attribute("href")
                self.assertIn("安德", page.locator(target).inner_text())
