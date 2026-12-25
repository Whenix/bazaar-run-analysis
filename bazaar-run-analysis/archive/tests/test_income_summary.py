"""Check named sale receipts and concurrent rewards in the whole-run ledger."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from report import write_html


class IncomeSummary(unittest.TestCase):
    def test_same_hour_rewards_and_item_receipts(self):
        credits = [
            ("event", "转动转盘 · 金币袋", 20), ("event", "升级 · 黄金战利品", 2),
            ("sale", "卖出 · 燧石", 1), ("sale", "卖出 · 燧石", 2),
        ]
        day = dict(day=1, hours=[], fights=[],
                   credits=[dict(day=1, hour=5, kind=k, source=s, amount=v) for k, s, v in credits],
                   gains=[dict(day=1, hour=5, source="升级 · 黄金战利品", name="医疗包", method="免费领取"),
                          dict(day=1, hour=2, id="first", tid="flint", name="燧石", source="安德", method="购买（2 金）"),
                          dict(day=1, hour=3, id="second", tid="flint", name="燧石", source="火灵", method="打野战利品"),
                          dict(day=1, hour=5, id="skill", name="坚韧", kind="技能", source="升级", method="升级奖励")],
                   sales=[dict(day=1, hour=4, id="a", name="壮胆酒", gold=0),
                          dict(day=1, hour=4, id="b", name="余烬", gold=None)])
        for receipt, iid in zip(day["credits"][2:], ("first", "second")):
            receipt.update(id=iid, tid="flint")
        data = dict(days=[day], id="local", title="测试", meta="杜利", origins={}, art={},
                    income=dict(complete=False), itemsAvailable=True)
        with TemporaryDirectory() as directory, sync_playwright() as pw:
            path = Path(directory) / "summary.html"
            write_html(data, path)
            with pw.chromium.launch(channel="msedge") as browser:
                page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
                page.goto(path.as_uri())
                page.get_by_role("link", name="整局收入", exact=True).click()
                summary = page.locator("#grand")
                self.assertIn("25 金", summary.locator("h2 + span").inner_text())
                event = summary.locator("[data-kind='event'] .income-line")
                self.assertIn("医疗包", event.filter(has_text="升级").inner_text())
                self.assertNotIn("医疗包", event.filter(has_text="转动转盘").inner_text())
                sale = summary.locator("[data-kind='sale']")
                self.assertIn("+3 金", sale.locator("h3").inner_text())
                self.assertIn("燧石 ×2", sale.locator(".income-line").inner_text())
                self.assertIn("壮胆酒", sale.locator(".sale-notes").filter(has_text="0 金售出").inner_text())
                self.assertIn("余烬", sale.locator(".sale-notes").filter(has_text="实收未记录").inner_text())
                source_rows = page.locator("#item-origins tbody tr")
                self.assertEqual(source_rows.filter(has_text="燧石").count(), 2)
                self.assertEqual(source_rows.filter(has_text="坚韧").count(), 0)
                links = sale.locator(".income-line a")
                for link, name, place, price in zip(links.all(), ("安德", "火灵"), ("#h-1-2", "#h-1-3"), (1, 2)):
                    self.assertIn(name, link.inner_text())
                    target = link.get_attribute("href")
                    link.click()
                    self.assertTrue(page.url.endswith(target))
                    row = page.locator(target)
                    self.assertIn(name, row.inner_text())
                    self.assertIn(f"卖出 · {price} 金", row.inner_text())
                    self.assertEqual(row.get_by_role("link").first.get_attribute("href"), place)
                self.assertEqual(page.locator(".days a").last.get_attribute("href"), "#item-origins")
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                page.set_viewport_size({"width": 1200, "height": 900})
                flint = source_rows.filter(has_text="火灵")
                stamp, source = (flint.locator(selector).bounding_box() for selector in (".acquired", ".method"))
                self.assertGreater(source["x"], stamp["x"])
                self.assertLess(abs(source["y"] - stamp["y"]), 4)
                self.assertLessEqual(flint.bounding_box()["height"], 30)
