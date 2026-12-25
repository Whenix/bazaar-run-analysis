"""Offline regression tests for the public Meta album and its editor."""

import atexit
from collections import Counter
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

from PIL import Image
from playwright.sync_api import sync_playwright

from build import main as build_album
from collect50 import main as collect_evidence
from quick_view import CHROME

# The numerical regressions use this historical cohort; the public evidence rolls forward.
_fixture = TemporaryDirectory()
atexit.register(_fixture.cleanup)
DATA = Path(_fixture.name) / "evidence.json"
collect_evidence(datetime.fromisoformat("2026-12-08T02:49:00+08:00"), DATA)
SOURCE = json.loads(DATA.read_text("utf-8"))
RAW = {r["id"]: r for r in SOURCE["runs"]}
NAMES = {
    c["name"]: i
    for i, c in enumerate(SOURCE["cards"])
    if c["type"] in ("Item", "Skill")
}


class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.album = Path(scratch.name) / "album.html"
        build_album(DATA, cls.album)

    def setUp(self):
        self.play = sync_playwright().start()
        self.browser = self.play.chromium.launch(executable_path=CHROME, headless=True)
        self.page = self.browser.new_page(
            viewport={"width": 1440, "height": 900}, offline=True
        )
        self.errors = []
        self.external = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on(
            "request",
            lambda req: (
                self.external.append(req.url)
                if req.url.startswith(("https:", "http:"))
                else None
            ),
        )
        self.page.goto(self.album.as_uri())
        self.page.locator(".run").first.wait_for()

    def tearDown(self):
        self.browser.close()
        self.play.stop()
        self.assertFalse(self.errors)
        self.assertFalse(self.external)

    def test_all_items_cores_and_seed_groups(self):
        page = self.page
        shown = page.locator(".run").evaluate_all("""els=>els.map(el=>[el.dataset.run,
          [...el.querySelectorAll('[data-core-item]')].map(x=>+x.dataset.coreItem),
          [...el.querySelectorAll('[data-item]')].map(x=>+x.dataset.item)])""")
        self.assertEqual(len(shown), 50)
        self.assertEqual({r for r, _, _ in shown}, set(RAW))
        for rid, cores, items in shown:
            raw = RAW[rid]["days"][-1]["board"]
            self.assertEqual(Counter(cores + items), Counter(i["c"] for i in raw))
            self.assertEqual(set(cores), set(SOURCE["pool"]) & {i["c"] for i in raw})
            self.assertTrue(
                all(SOURCE["cards"][c]["type"] == "Item" for c in cores + items)
            )
        self.assertTrue(
            page.evaluate("""book.runs.every(r=>r.items.every(x=>x.length===3)) &&
          book.metas.every(g=>g.runs.every(id=>g.anchors.every(a=>runsById.get(id).items.some(it=>it[0]===a))))""")
        )
        packed = page.evaluate("book.runs.map(r=>[r.id,r.items])")
        for rid, items in packed:
            self.assertEqual(
                Counter(map(tuple, items)),
                Counter(
                    (x["c"], x["tier"], x["enchant"])
                    for x in RAW[rid]["days"][-1]["board"]
                ),
            )
        self.assertTrue(
            page.evaluate(
                "Promise.all([...document.querySelectorAll('img[src]')].map(img=>img.decode())).then(()=>true)"
            )
        )
        for core in page.evaluate("book.cores"):
            page.locator(f'[data-core="{core["key"]}"]').click()
            expected = {
                r
                for r, cores, _ in shown
                if (core["card"] in cores if core["card"] is not None else not cores)
            }
            self.assertEqual(
                set(
                    page.locator(".run").evaluate_all("els=>els.map(e=>e.dataset.run)")
                ),
                expected,
            )
        page.goto(self.album.as_uri() + "#core=burn&stage=end")
        self.assertEqual(page.locator(".run").count(), 12)

    def test_each_run_shows_its_own_skill_icons_in_the_album_and_image(self):
        page = self.page
        shown = page.locator(".run").evaluate_all("""tiles=>tiles.map(tile=>{
          const list=tile.querySelector('.pieces + .run-skills');
          return [tile.dataset.run,[...list.querySelectorAll('[data-skill]')].map(button=>{
            const id=Number(button.dataset.skill);
            return [id,button.ariaLabel,button.innerText,button.querySelector('img').src===cards[id].art];
          })];
        })""")
        self.assertEqual(len(shown), len(RAW))
        expected = {}
        for rid, skills in shown:
            source = RAW[rid]
            ids = source["days"][-1]["skills"]
            self.assertEqual(Counter(entry[0] for entry in skills), Counter(ids))
            for id_, accessible_name, visible_text, correct_art in skills:
                self.assertEqual(accessible_name, SOURCE["cards"][id_]["name"])
                self.assertEqual(visible_text, "")
                self.assertTrue(correct_art)
            stamp = source["end"][5:].replace("T", " ").replace("-", ".")
            expected[stamp] = Counter(ids)

        # Check the actual exported pictures, including distinct records that share artwork.
        capture = """async()=>{
          const proto=CanvasRenderingContext2D.prototype, text=proto.fillText, draw=proto.drawImage;
          const images=new Map(await Promise.all(book.skills.map(async ([id])=>[await loadPicture(id),id])));
          const trace=[];
          proto.drawImage=function(image,...args){
            if(images.has(image)) trace.push(['skill',images.get(image)]);
            return draw.call(this,image,...args);
          };
          proto.fillText=function(label,...args){trace.push(['text',label]);return text.call(this,label,...args);};
          try {await albumPng();return trace;} finally {proto.fillText=text;proto.drawImage=draw;}
        }"""
        caption = "本局技能  "
        all_ids = set().union(*expected.values())
        skill_names = {SOURCE["cards"][i]["name"] for i in all_ids}
        rendered = {}
        current = None
        for kind, value in page.evaluate(capture):
            if kind == "skill":
                rendered[current][value] += 1
            else:
                self.assertNotIn(value, skill_names)
                if value in expected:
                    current = value
                elif value.startswith(caption):
                    self.assertNotIn(current, rendered)
                    self.assertEqual(
                        int(value.removeprefix(caption)), expected[current].total()
                    )
                    rendered[current] = Counter()
        self.assertEqual(rendered, expected)
        page.locator("#view-skills").click()
        library = page.evaluate(capture)
        self.assertEqual(
            Counter(v for kind, v in library if kind == "skill"), Counter(all_ids)
        )
        self.assertTrue(
            skill_names.isdisjoint(v for kind, v in library if kind == "text")
        )

    def test_comparing_by_item_and_separate_skills(self):
        page = self.page
        saw, smg = NAMES["恐龙小锯"], NAMES["冲锋枪"]
        page.locator(f'[data-item="{saw}"]').first.hover()
        self.assertTrue(page.locator("#loupe").is_visible())
        self.assertEqual(page.locator("#loupe-name").inner_text(), "恐龙小锯")
        self.assertEqual(
            page.locator("#loupe-variant").inner_text(),
            page.locator(f'[data-item="{saw}"]').first.get_attribute("data-variant"),
        )
        page.locator(f'[data-item="{saw}"]').first.click()
        self.assertEqual(page.locator(".run").count(), 5)
        page.locator(f'[data-item="{smg}"]').first.click()
        self.assertEqual(page.locator(".run").count(), 2)
        page.locator(f'[data-unpin="{saw}"]').click()
        self.assertEqual(page.locator(".run").count(), 13)
        page.locator(f'[data-unpin="{smg}"]').click()
        page.locator("#item-search").fill("贪婪渡鸦")
        self.assertEqual(page.locator(".run").count(), 1)
        rid = page.locator(".run").get_attribute("data-run")
        core = page.locator(".run [data-core-item]").first
        core.hover()
        self.assertEqual(
            page.locator("#loupe-variant").inner_text(),
            core.get_attribute("data-variant"),
        )
        first_skill = page.locator(".run-skill").first
        skill_name = first_skill.get_attribute("aria-label")
        first_skill.hover()
        self.assertTrue(page.locator("#loupe.skill-preview").is_visible())
        self.assertEqual(page.locator("#loupe-name").inner_text(), skill_name)
        self.assertEqual(
            page.locator("#loupe-art").get_attribute("src"),
            first_skill.locator("img").get_attribute("src"),
        )
        page.mouse.move(1, 1)
        self.assertFalse(page.locator("#loupe").is_visible())
        page.locator("[data-run-skills]").focus()
        page.keyboard.press("Tab")
        self.assertTrue(page.locator("#loupe").is_visible())
        self.assertEqual(page.locator("#loupe-name").inner_text(), skill_name)
        page.keyboard.press("Escape")
        self.assertFalse(page.locator("#loupe").is_visible())
        first_skill.click()
        self.assertEqual(page.locator("#dialog-title").inner_text(), skill_name)
        page.locator("#close").click()
        page.locator("[data-run-skills]").click()
        ids = page.locator("dialog [data-skill]").evaluate_all(
            "els=>els.map(e=>+e.dataset.skill)"
        )
        self.assertEqual(Counter(ids), Counter(RAW[rid]["days"][-1]["skills"]))
        self.assertEqual(page.locator("dialog [data-item]").count(), 0)
        page.locator("dialog [data-skill]").first.hover()
        self.assertTrue(page.locator("dialog #loupe").is_visible())
        self.assertEqual(page.locator("#loupe-name").inner_text(), skill_name)
        page.locator("#close").click()
        page.locator("#item-search").fill("")
        page.locator('[data-core="crit"]').click()
        page.locator("#view-skills").click()
        self.assertFalse(page.locator("#album").is_visible())
        self.assertEqual(page.locator("#library [data-item]").count(), 0)
        counts = Counter(i for r in RAW.values() for i in set(r["days"][-1]["skills"]))
        self.assertEqual(dict(page.evaluate("book.skills")), dict(counts))
        self.assertEqual(page.locator("#library [data-skill]").count(), 225)
        page.locator("#skill-search").fill("敏锐眼光")
        page.locator("#skill-grid button").hover()
        self.assertTrue(page.locator("#loupe").is_visible())
        self.assertEqual(page.locator("#loupe-name").inner_text(), "敏锐眼光")
        self.assertNotIn("敏锐眼光", page.locator("#skill-grid").inner_text())
        page.locator("#skill-grid button").click()
        self.assertIn(
            str(counts[NAMES["敏锐眼光"]]) + " / 50",
            page.locator(".skill-detail").inner_text(),
        )
        page.locator("#close").click()
        page.locator("#view-items").click()
        self.assertEqual(page.locator(".run").count(), 20)
        page.go_back()
        self.assertTrue(page.locator("#library").is_visible())

    def test_edit_reorder_persist_and_backup(self):
        page = self.page
        initial = page.evaluate("groups.map(g=>g.id)")
        rid, second = page.evaluate("groups.find(g=>g.id==='saw').runs.slice(0,2)")
        page.locator(".index [data-new]").click()
        page.locator("#group-name").fill("我的转型阵容")
        page.locator("#group-form [type=submit]").click()
        gid = page.evaluate("groups[0].id")
        self.assertNotIn(gid, initial)
        page.locator(f'[data-run="{rid}"]').drag_to(
            page.locator(f'[data-side-drop="{gid}"]')
        )
        self.assertEqual(
            page.evaluate("id=>groups.find(g=>g.id===id).runs", gid), [rid]
        )
        page.locator(f'[data-move="{second}"]').click()
        page.locator("#destination").select_option(gid)
        page.locator("#move-form [type=submit]").click()
        page.locator(f'[data-move="{second}"]').click()
        page.locator('[data-step="run:-1"]').click()
        page.locator("#move-form [type=submit]").click()
        self.assertEqual(
            page.evaluate("id=>groups.find(g=>g.id===id).runs", gid), [second, rid]
        )
        page.locator(f'[data-edit-group="{gid}"]').click()
        page.locator("#group-name").fill("小锯观察")
        page.locator('[data-step="group:1"]').click()
        page.locator("#group-form [type=submit]").click()
        page.reload()
        values = page.evaluate("groups")
        self.assertEqual(
            values[1], {"id": gid, "name": "小锯观察", "runs": [second, rid]}
        )
        page.locator("#files summary").click()
        with page.expect_download() as download:
            page.locator("#backup").click()
        backup = json.loads(Path(download.value.path()).read_text("utf-8"))
        self.assertEqual(backup["groups"], values)
        backup["groups"][1]["name"] = "换机还原"

        def choose(content):
            page.locator("#file-input").set_input_files(
                {
                    "name": "编排.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(content, ensure_ascii=False).encode(),
                }
            )

        choose(backup)
        page.locator("[data-cancel]").click()
        self.assertEqual(page.evaluate("groups[1].name"), "小锯观察")
        choose(backup)
        page.locator("[data-import-confirm]").click()
        self.assertEqual(page.evaluate("groups[1].name"), "换机还原")
        backup["groups"][1]["runs"].append(second)
        choose(backup)
        page.locator("#notice").wait_for()
        self.assertFalse(page.locator("dialog").is_visible())
        self.assertEqual(page.evaluate("groups[1].runs.length"), 2)
        page.locator("#edit").click()
        page.locator(f'[data-edit-group="{gid}"]').click()
        page.locator("[data-delete]").click()
        page.locator("[data-delete-confirm]").click()
        self.assertEqual(
            page.evaluate("groups.find(g=>g.id==='inbox').runs"), [second, rid]
        )
        self.assertEqual(set(page.evaluate("groups.flatMap(g=>g.runs)")), set(RAW))

    def test_saved_custom_group_survives_a_rolling_update(self):
        page = self.page
        group, kept, incoming = page.evaluate("""()=>{
          const older=defaultGroups(), group=older.find(g=>g.runs.length>=2);
          const [kept,incoming]=group.runs.splice(0,2);
          older.unshift({id:'m-kept',name:'手动分组',runs:[kept,'outside-current-window']});
          localStorage.setItem(storageKey,JSON.stringify({format:backupFormat,version:1,groups:older}));
          return [group.id,kept,incoming];
        }""")
        page.reload()
        self.assertEqual(page.evaluate("groups[0].runs"), [kept])
        self.assertEqual(page.evaluate("id=>groups.find(g=>g.id===id).runs[0]", group), incoming)
        self.assertEqual(Counter(page.evaluate("groups.flatMap(g=>g.runs)")), Counter(list(RAW)))

    def test_mobile_and_image_export(self):
        page = self.page
        for width in (360, 390, 680, 900):
            page.set_viewport_size({"width": width, "height": 800})
            self.assertTrue(
                page.evaluate("document.documentElement.scrollWidth===innerWidth")
            )
            self.assertTrue(
                page.locator(".run").evaluate_all("""tiles=>tiles.every(tile=>{
              const outer=tile.getBoundingClientRect(), items=tile.querySelector('.pieces').getBoundingClientRect();
              return [...tile.querySelectorAll('.run-skill')].every(button=>{
                const box=button.getBoundingClientRect();
                return box.top>=items.bottom && box.left>=outer.left && box.right<=outer.right+1 &&
                       box.bottom<=outer.bottom+1 && button.scrollWidth<=button.clientWidth+1;
              });
            })""")
            )
        page.set_viewport_size({"width": 390, "height": 800})
        self.assertTrue(page.locator("#jump").is_visible())
        page.locator("#jump").select_option("ruler")
        self.assertAlmostEqual(
            page.locator("#meta-ruler").bounding_box()["y"], 16, delta=6
        )
        for view in ("items", "skills"):
            page.locator("#view-" + view).click()
            page.locator("#files summary").click()
            with page.expect_download(timeout=20000) as download:
                page.locator("#png").click()
            with Image.open(BytesIO(Path(download.value.path()).read_bytes())) as im:
                self.assertEqual(im.format, "PNG")
                self.assertEqual(im.width, 1344)
                self.assertGreater(im.height, 1500)
                self.assertGreater(
                    len(im.crop((20, 140, 270, 330)).getcolors(100000)), 100
                )
