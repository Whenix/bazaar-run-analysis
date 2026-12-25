import json
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


PAGE = Path(__file__).resolve().parents[1] / "大巴扎伤害计算器.html"


class Lineup(unittest.TestCase):
    def test_board_search_undo_and_file_roundtrip(self):
        with sync_playwright() as pw, pw.chromium.launch() as browser:
            page = browser.new_page(offline=True, viewport={"width": 1280, "height": 900})
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(PAGE.as_uri())
            page.select_option("#examples", "simple")
            page.click("#snapshot")
            page.click("#bag-add")
            page.fill("#search", "杜利 武器 射线 安德")
            page.click('#catalog [data-id="alpha-ray"]')
            page.fill("#search", "杜利 电池")
            page.click('#catalog [data-id="battery"]')
            page.click("#back")
            page.click("#skill-add")
            page.fill("#skill-search", "杜利 敏捷护盾")
            page.click('#modal [data-id="finesse-shield"]')
            if page.is_visible("#modal"):
                page.click("#dismiss")
            page.fill("#hp", "3456")
            page.locator("#hp").blur()
            page.click("#lineup-files")
            with page.expect_download() as pending:
                page.click("#save-lineup")
            data = json.loads(pending.value.path().read_bytes())
            self.assertEqual(len(data["pieces"]), 3)
            self.assertEqual(len(data["bag"]["pieces"]), 2)
            self.assertEqual(data["cfg"]["skills"][0][0], "finesse-shield")
            self.assertEqual(data["cfg"]["hp"], 3456)
            self.assertEqual(len(data["snapshot"]["pieces"]), 3)
            self.assertNotIn("webp", json.dumps(data))
            page.click("#clear")
            page.click("#bag-clear")
            page.click("#undo")
            self.assertEqual(page.locator("#bag-list .equip").count(), 2)
            page.keyboard.press("Control+z")
            self.assertEqual(page.locator("#board .card").count(), 3)
            page.keyboard.press("Control+Shift+z")
            self.assertEqual(page.locator("#board .card").count(), 0)
            page.click("#redo")
            self.assertEqual(page.locator("#bag-list .equip").count(), 0)
            page.click("#lineup-files")
            self.load(page, {**data, "pieces": [["bad", "gold", {}]], "sizes": [1]})
            page.wait_for_selector("#file-error:not(:empty)")
            self.assertEqual(page.locator("#board .card").count(), 0)
            self.load(page, data)
            page.wait_for_selector("#modal", state="hidden")
            self.assertEqual(page.locator("#board .card").count(), 3)
            self.assertEqual(page.locator("#bag-list .equip").count(), 2)
            self.assertTrue(page.is_visible("#comparison"))
            self.assertEqual(page.locator('[data-skill="finesse-shield"]').count(), 1)
            page.click("#undo")
            self.assertEqual(page.locator("#board .card").count(), 0)
            page.select_option("#examples", "dooley")
            self.assertTrue(page.is_disabled("#redo"))
            page.set_viewport_size({"width": 390, "height": 844})
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            self.assertFalse(errors)

    @staticmethod
    def load(page, data):
        page.set_input_files("#lineup-input", dict(name="lineup.json", mimeType="application/json",
                                                   buffer=json.dumps(data).encode()))
