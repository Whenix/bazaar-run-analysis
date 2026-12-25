import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from daily_combat import report
from dashboard import ASSETS, pack


class OfflineDashboard(unittest.TestCase):
    def test_selection_and_daily_export(self):
        def run(won, value):
            fight = dict(win=won, me=[value, 3, 15], foe=[45, 7, 35], estimated=False)
            return dict(ended="2026-12-25 09:00", wins=10 if won else 5, final=2,
                        fights={1: fight}, missing_reasons={2: "缺少回放文件"})

        def render(name, marker, data):
            return (ASSETS / name).read_text("utf-8").replace(marker, json.dumps(data))

        daily = render("daily.html", "__DAILY_DATA__", report([run(False, 30), run(True, 50)]))
        coach = render("coach.html", "__COACH_DATA__", dict(id="newest", ended="today", wins=5))
        panels = dict(current="newest", daily=pack(daily), coach=pack(coach), route=pack("<h1>路线</h1>"),
                      topics={"第一局": pack("<h1>第一局</h1>")}, reviews={"newest": "第一局"})
        with TemporaryDirectory() as tmp, sync_playwright() as pw, pw.chromium.launch() as browser:
            root = Path(tmp)
            path = root / "dashboard.html"
            path.write_text(render("dashboard.html", "__HUB_DATA__", panels), "utf-8")
            page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(path.as_uri() + "?view=daily&run=old")
            page.select_option("#scope", "total")
            page.click('[data-mode="loss"]')
            self.assertEqual(page.locator(".rate").inner_text(), "50%")
            self.assertEqual(page.locator(".delta").first.inner_text(), "-20")
            self.assertIn("缺少回放文件 2 场", page.locator("#missing").inner_text())
            page.uncheck("#delta")
            self.assertEqual(page.locator(".delta").count(), 0)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            with page.expect_download() as pending:
                page.click("#export")
            with pending.value.path().open(encoding="utf-8-sig", newline="") as handle:
                row, = csv.DictReader(handle)
            self.assertEqual((row["对照方"], row["我的胜率"], row["DPS差值"]), ("我输时", "50.0%", "-20.00"))
            page.get_by_text("抓取分析", exact=True).click()
            self.assertEqual(page.input_value("#target"), "old")
            page.get_by_text("复盘建议", exact=True).click()
            page.get_by_text("这局还没有复盘建议", exact=False).wait_for()
            self.assertIn("run=old", page.locator('.hub-links a').first.get_attribute("href"))
            page.select_option("#hub-reviews select", "newest")
            page.get_by_role("heading", name="第一局").wait_for()
            self.assertIn("run=newest", page.locator('.hub-links a').first.get_attribute("href"))
            self.assertFalse(errors)
