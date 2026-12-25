import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "album")]
import coach_service as service
import dashboard
from meta_data import MODULE_BUILDS, MODULE_TEMPLATE, build_album
from quick_view import CHROME


class Dashboard(unittest.TestCase):
    def test_module_is_a_build_core_only_for_the_two_combinations(self):
        cards = [dict(id=tid, name=name, type="Item") for tid, name in [
            (MODULE_TEMPLATE, "内存狂暴模块"), (MODULE_BUILDS["module-rod"][1], "避雷针"),
            (MODULE_BUILDS["module-dragon"][1], "风之巨龙")]]
        def run(name, board):
            items = [dict(c=i, tier="Gold", enchant="") for i in board]
            return dict(id=name, end="", days=[dict(win=True, winsBefore=9, day=10, board=items, skills=[])])
        source = dict(cards=cards, cutoff="2026-12-11", pool=[],
                      runs=[run("rod", [0, 1]), run("dragon", [0, 2]), run("module-only", [0])])
        with patch("meta_data.picture_catalog", return_value={}):
            book = build_album(Path(), source, Path())
        self.assertEqual([(g["name"], g["runs"]) for g in book["metas"]], [
            ("模块避雷针", ["rod"]), ("模块风龙", ["dragon"]), ("待归类", ["module-only"])])
        self.assertEqual([r["cores"] for r in book["runs"]], [[0], [0], []])
        self.assertEqual(book["cores"][0]["name"], "异常模块")
        self.assertEqual(source["pool"], [])

    def test_browser_fetch_and_import_publish_one_review(self):
        run_id = "12345678-1234-1234-1234-123456789012"
        raw = dict(run_id=run_id, c=[dict(d=3, h=2, dw=-8, wr=60, ok=1, p=0, r=1, k="e",
                                         o=[["a"], ["b"]], reason="站方逐步说明"), dict(d=4, h=1)])
        with TemporaryDirectory() as directory, patch.object(dashboard, "update") as publish:
            root = Path(directory)
            with (patch.multiple(service, STATE=root, KEY=root/"key", RESULT=root/"result.json"),
                  patch("encounter_catalog.load_catalog", return_value={"a":{"name":"甲"},"b":{"name":"乙"}}),
                  patch.object(service.review, "get_review", return_value=(raw, service.review.SITE+"/records/"+run_id)) as fetch,
                  service.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler) as server):
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    info = dict(id=run_id, ended="", wins=10, result=None, previous=None,
                                port=server.server_port, key=service.local_key())
                    page_path = root/"test.html"
                    template = (dashboard.ASSETS/"coach.html").read_text("utf-8")
                    page_path.write_text(template.replace("__COACH_DATA__", json.dumps(info)), "utf-8")
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(headless=True, executable_path=CHROME)
                        page = browser.new_page()
                        page.goto(page_path.as_uri())
                        page.locator("#fetch").click()
                        page.locator("#drops tr").wait_for()
                        self.assertIn("60% → 52%", page.locator("#drops").inner_text())
                        self.assertIn("站方逐步说明", page.locator("#drops").inner_text())
                        fetch.assert_called_once()
                        raw["c"][0]["dw"] = -12
                        page.locator("#upload").set_input_files(dict(name="review.json", mimeType="application/json",
                                                                      buffer=json.dumps(raw).encode()))
                        page.wait_for_function("document.querySelector('#drops').innerText.includes('48%')")
                        browser.close()
                    self.assertEqual(fetch.call_count, 1)
                    self.assertEqual(publish.call_count, 2)
                    result = json.loads(service.RESULT.read_text("utf-8"))
                    self.assertEqual((result["missing"], result["rows"][0]["drop"]), (1, 12))
                finally:
                    server.shutdown()
                    worker.join()
