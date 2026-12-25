from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import report


class ArchivePicker(unittest.TestCase):
    def test_switch_runs_offline_and_open_settlement_only_record(self):
        def run(rid, title, day):
            return dict(id=rid, title=title, meta="2026-12-05 20:00 · 排位", origins={}, art={},
                        days=[dict(day=day, hours=[], fights=[])], income={"complete": False})

        first = run("first", "第一局", 1)
        second = run("second", "第二局", 2)
        first["advice"] = {"second": "保留军刀给原子钟装弹"}
        second["days"][0]["credits"] = [dict(day=2, hour=1, kind="event", source="奖金", amount=7)]
        screenshot = run("screen", "结算存档", 3)
        screenshot.update(days=[], record_note="仅有结算截图。",
                          settlement_image="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
        with TemporaryDirectory() as folder, sync_playwright() as pw:
            root = Path(folder)
            archive = root / "对局收录"
            archive.mkdir()
            rows = []
            for i, data in enumerate((first, second, screenshot)):
                rid = data["id"]
                row = dict(id=rid, hero="Dooley", hero_label="杜利", core="暴击核心", current_version=(i != 2),
                           started_ms=1796443200000 - i * 3600000, wins=10 - i, route=f"对局收录/{rid}.js",
                           history=f"对局收录/{rid}-history.js", coverage="settlement" if i == 2 else "route")
                rows.append(row)
                (root / row["route"]).write_text("window.bazaarArchiveRun=" + json.dumps(data), encoding="utf-8")
                (root / row["history"]).write_text("window.bazaarArchiveHistory=" + json.dumps(
                    dict(reason=rid + "选择记录不足", core="暴击核心")), encoding="utf-8")
            (archive / "index.js").write_text("window.bazaarRunArchive=" + json.dumps({"runs": rows}), encoding="utf-8")
            (archive / "art.js").write_text("window.bazaarArchiveArt={};", encoding="utf-8")
            path = root / "对局.html"
            with patch.object(report, "OUTPUT_ROOT", root):
                report.write_html(first, path)
            with pw.chromium.launch() as browser:
                page = browser.new_page(viewport=dict(width=390, height=844), offline=True)
                page.set_default_timeout(5000)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(path.as_uri())
                selector = page.get_by_role("combobox", name="对局收录")
                self.assertEqual(selector.input_value(), "first")
                self.assertEqual(selector.locator("optgroup").count(), 2)
                self.assertEqual(page.locator("#review-advice").count(), 0)
                self.assertIn("收入未记录", page.locator("#grand").inner_text())
                search = page.locator("#archive-search")
                search.fill("0胜")
                self.assertTrue(selector.is_disabled())
                search.fill("杜利 9胜 sec")
                self.assertEqual(selector.locator("optgroup option").count(), 1)
                self.assertEqual(page.locator("#archive-count").inner_text(), "1 / 3")
                search.press("Enter")
                page.get_by_role("heading", name="第二局", exact=True).wait_for()
                self.assertEqual(selector.input_value(), "second")
                self.assertIn("?run=second", page.url)
                self.assertIn("7 金", page.locator("#grand").inner_text())
                self.assertIn("second选择记录不足", page.locator("#comparison").inner_text())
                self.assertIn("保留军刀", page.locator("#review-advice").inner_text())
                self.assertEqual(page.locator("#review-advice a").get_attribute("href"), "?view=reviews&run=second")
                self.assertEqual(page.locator("#route-1").count(), 0)
                self.assertEqual(page.locator("#route-2").count(), 1)
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                selector.select_option("screen")
                page.get_by_role("heading", name="结算存档", exact=True).wait_for()
                page.get_by_alt_text("本局结算截图").wait_for(state="visible")
                self.assertEqual(page.locator("#review-advice").count(), 0)
                self.assertEqual(page.locator("#grand,#item-origins").count(), 0)
                self.assertTrue(page.get_by_text("仅有结算截图。").is_visible())
                page.go_back()
                page.get_by_role("heading", name="第二局", exact=True).wait_for()
                self.assertEqual(selector.input_value(), "second")
                self.assertFalse(errors)
