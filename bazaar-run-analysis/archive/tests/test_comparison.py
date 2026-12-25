"""Check entity rates, missing opportunities and two-column layout in an offline report."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from report import write_html


class Comparison(unittest.TestCase):
    def test_event_and_monster_rates(self):
        def item(tid, name, kind, picks, offers, mean, n, fights=0, ten_mean=0, ten_n=3, ten_picks=0, ten_offers=3):
            value = picks * 100 / offers if offers else None
            delta = value - mean if value is not None and mean is not None else None
            return dict(tid=tid, name=name, kind=kind, picks=picks, offers=offers, fights=fights,
                        value=value, mean=mean, delta=delta, n=n, under_mean=mean, under_n=n,
                        ten_mean=ten_mean, ten_n=ten_n, ten_picks=ten_picks, ten_offers=ten_offers)

        mushroom = item("mushroom", "奇异蘑菇", "event", 2, 3, 59.090909, 11, ten_mean=50, ten_n=4,
                        ten_picks=7, ten_offers=14)
        shop = item("shop", "丛林深处的秘密集市", "shop", 1, 1, None, 0)
        skip = item("skip", "旧遗迹", "event", 0, 1, 25, 4)
        monster = item("fire", "火灵", "monster", 1, 1, 75, 4, 1, ten_mean=None, ten_n=0, ten_offers=0)
        untracked = item("rare", "强盗", "monster", 0, 0, 50, 2, 1)
        history = dict(core="暴击核心", core_id="crit", outcome="十胜", reference_label="未十胜", reference_count=35,
                       cohort_counts=dict(ten=10, under=35), since="2026-12-03 02:00",
                       events=[skip, shop, mushroom], monsters=[untracked, monster])

        def hour(n, selected, *others):
            return dict(hour=n, choices=[dict(i, selected=i is selected) for i in (selected, *others)])

        early_mushroom = dict(mushroom, tid="early-mushroom")
        days = [dict(day=1, hours=[hour(1, early_mushroom, skip), hour(2, shop, mushroom), hour(3, monster, skip),
                                   hour(4, mushroom)], fights=[])]
        pixel = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="
        run = dict(title="测试", meta="排位", days=days, art={"mushroom": pixel, "fire": pixel, "crit": pixel},
                   origins={}, income={"complete": True}, history=history)
        with TemporaryDirectory() as temp, sync_playwright() as pw, pw.chromium.launch(channel="msedge") as browser:
            path = Path(temp) / "test.html"
            write_html(run, path)
            page = browser.new_page(viewport={"width": 1200, "height": 900}, offline=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(path.as_uri())
            panels = page.locator(".compare-block")
            self.assertEqual(panels.locator("h3").all_text_contents(), ["事件对比", "野怪对比"])
            self.assertEqual(panels.nth(0).bounding_box()["y"], panels.nth(1).bounding_box()["y"])
            self.assertGreater(panels.nth(1).bounding_box()["x"], panels.nth(0).bounding_box()["x"])
            events = panels.nth(0)
            for panel in panels.all():
                self.assertEqual(panel.locator(":scope > table thead th").all_text_contents(),
                                 ["名称", "十胜选取次数", "十胜均值", "未十胜均值", "本局 − 未十胜百分点"])
            portrait = page.locator(".core-portrait")
            self.assertEqual(portrait.locator("img").get_attribute("src"), pixel)
            self.assertEqual(portrait.inner_text(), "暴击核心")
            heading = page.get_by_role("heading", name="同核心历史对照")
            for width in (1200, 360):
                page.set_viewport_size({"width": width, "height": 900})
                box = portrait.bounding_box()
                self.assertAlmostEqual(box["width"], box["height"], delta=1)
                self.assertLess(box["x"] + box["width"], heading.bounding_box()["x"])
            page.set_viewport_size({"width":1200,"height":900})
            context = page.locator(".compare-context").inner_text()
            self.assertIn("十胜 10 局、未十胜 35 局", context)
            self.assertIn("北京时间 2026-12-03 02:00 起开局", context)
            chosen = events.locator(":scope > table tbody tr")
            self.assertEqual(chosen.locator("b").all_text_contents(), ["奇异蘑菇", shop["name"]])
            first = chosen.first
            self.assertEqual(first.locator("img").count(), 1)
            self.assertEqual(first.locator("a").get_attribute("href"), "#h-1-1")
            ratio = first.locator(".compare-entity .compare-ratio")
            self.assertEqual(ratio.inner_text(), "2 / 3")
            self.assertEqual(ratio.get_attribute("title"), "本局选中 2 次，遇见 3 次")
            self.assertEqual(first.locator(".compare-picks").inner_text(), "7 次")
            self.assertIn("遇见 14 次", first.locator(".compare-picks").get_attribute("title"))
            self.assertIn("+7.58", first.inner_text())
            self.assertNotIn("66.67%", first.inner_text())
            self.assertEqual(first.locator(".compare-ten").inner_text().splitlines(), ["50%", "4 局"])
            self.assertEqual(first.locator(".compare-under").inner_text().splitlines(), ["59.09%", "11 局"])
            self.assertEqual(chosen.nth(1).locator(".compare-ten").inner_text().splitlines(), ["0%", "3 局"])
            self.assertEqual(chosen.nth(1).locator(".compare-picks").inner_text(), "0 次")
            self.assertIn("无样本", chosen.nth(1).inner_text())
            self.assertEqual(chosen.nth(1).locator(".compare-delta").inner_text(), "—")
            skipped = events.get_by_role("row", name="事件 · 跳过 旧遗迹", exact=False)
            events.locator("summary").click()
            self.assertEqual(skipped.locator(".compare-ratio").inner_text(), "0 / 1")
            self.assertIn("−25", skipped.inner_text())
            monsters = panels.nth(1)
            self.assertIn("+25", monsters.locator("tbody tr").first.inner_text())
            self.assertEqual(monsters.locator("tbody tr").first.locator(".compare-ten").inner_text().splitlines(),
                             ["—", "无样本"])
            self.assertEqual(monsters.locator("tbody tr").first.locator(".compare-picks").inner_text(), "—")
            rare = monsters.get_by_role("row", name="野怪 · 交战 1 次 强盗", exact=False)
            self.assertEqual(rare.locator(".compare-ratio").inner_text(), "—")
            self.assertIn("无可比选项", rare.locator(".compare-ratio").get_attribute("title"))
            self.assertEqual(rare.locator(".compare-delta").inner_text(), "—")
            self.assertNotIn("逐日对照", page.locator("#comparison").inner_text())
            page.set_viewport_size({"width": 360, "height": 780})
            self.assertGreater(panels.nth(1).bounding_box()["y"], panels.nth(0).bounding_box()["y"])
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            for cell in chosen.locator(".compare-entity").all():
                name, label, card = (cell.locator(sel).bounding_box() for sel in ("b", ".compare-ratio", "a"))
                self.assertGreaterEqual(label["y"], name["y"] + name["height"] - 1)
                self.assertAlmostEqual(label["x"] + label["width"], card["x"] + card["width"] - 3, delta=1)
            history.update(outcome="未十胜", reference_label="十胜", reference_count=10)
            for row in history["events"] + history["monsters"]:
                row.update(mean=row["ten_mean"], n=row["ten_n"])
                row["delta"] = row["value"] - row["mean"] if row["value"] is not None and row["mean"] is not None else None
            write_html(run, path)
            page.reload()
            self.assertIn("本局 − 十胜", events.locator(":scope > table thead").inner_text())
            self.assertEqual(first.locator(".compare-delta").inner_text(), "+16.67")
            self.assertEqual(monsters.locator("tbody tr").first.locator(".compare-delta").inner_text(), "—")
            for core, tid, has_core_system, expected, card_text in (
                    ("引燃核心", "unavailable", True, "引燃核心", "引燃核心"),
                    ("三级未选核心", "no-core", True, "无核心", ""),
                    (None, None, True, "核心未确认", "?"),
                    (None, None, False, "无核心", "")):
                state = dict(core=core, core_id=tid, has_core_system=has_core_system)
                if has_core_system:
                    state["reason"] = "对照样本不足"
                run["history"] = state
                write_html(run, path)
                page.reload()
                self.assertIn(expected, page.locator(".compare-context").inner_text())
                self.assertEqual(portrait.inner_text(), card_text)
                self.assertEqual(portrait.locator("img").count(), 0)
                self.assertEqual(page.locator(".compare-block").count(), 0)
            self.assertEqual(errors, [])
