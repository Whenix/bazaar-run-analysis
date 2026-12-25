from base64 import b64decode
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

CALC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CALC))
from build_art import build, MARKER, PAGE, split_page


class LocalArt(unittest.TestCase):
    def test_public_template_has_no_pictures_or_scan_samples(self):
        page = (CALC / PAGE).read_bytes()
        self.assertEqual(split_page(page)[1], b"{}")
        self.assertNotIn(b"UklGR", page)
        for name in ("items.json", "skills.json"):
            data = (CALC / "assets" / name).read_bytes()
            self.assertIn(data, page)
            self.assertTrue(all("ref" not in item for item in json.loads(data)))

    def test_only_known_local_images_are_used_and_partial_refresh_keeps_good_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            assets, catalog = root / "assets", root / "catalog"
            assets.mkdir()
            catalog.mkdir()
            page = root / PAGE
            page.write_bytes(MARKER + b"{}</script>after")
            (assets / "items.json").write_text('[{"uid":"card","size":1}]')
            (assets / "skills.json").write_text('[{"uid":"skill"}]')
            (assets / "extra-cards.json").write_text('{"extra":"Ticket","bad":"Bad"}')
            build(root, catalog)
            self.assertEqual(split_page(page.read_bytes())[1], b"{}")
            Image.new("RGB", (32, 32), "red").save(catalog / "one.webp")
            Image.new("RGB", (32, 32), "blue").save(root / "outside.webp")
            (catalog / "broken.webp").write_bytes(b"bad")
            index = catalog / "index.json"
            index.write_text(json.dumps({"cards": {
                "card": "one.webp", "skill": "one.webp", "extra": "../outside.webp",
                "bad": "broken.webp", "unrelated": "one.webp"
            }}))
            build(root, catalog)
            before, payload, after = split_page(page.read_bytes())
            self.assertEqual((before, after), (MARKER, b"</script>after"))
            art = json.loads(payload)
            self.assertEqual(set(art), {"card", "skill"})
            for record in art.values():
                self.assertEqual(len(b64decode(record["ref"])), 192)
                self.assertEqual(b64decode(record["webp"])[8:12], b"WEBP")
            stamp = page.stat().st_mtime_ns
            with patch("build_art.picture", side_effect=AssertionError("unchanged image decoded")):
                index.write_text('{"cards":{"card":"one.webp","skill":"one.webp"}}')
                build(root, catalog)
            self.assertEqual(page.stat().st_mtime_ns, stamp)
            Image.new("RGB", (16, 16), "green").save(catalog / "two.webp")
            index.write_text('{"cards":{"card":"one.webp","skill":"two.webp"}}')
            build(root, catalog)
            changed = json.loads(split_page(page.read_bytes())[1])
            self.assertEqual(changed["card"], art["card"])
            self.assertNotEqual(changed["skill"]["ref"], art["skill"]["ref"])
            index.write_text('{"cards":{"card":"missing.webp","extra":"one.webp"}}')
            build(root, catalog)
            refreshed = json.loads(split_page(page.read_bytes())[1])
            self.assertEqual(refreshed["card"], art["card"])
            self.assertIn("webp", refreshed["extra"])
            self.assertNotIn("ref", refreshed["extra"])
