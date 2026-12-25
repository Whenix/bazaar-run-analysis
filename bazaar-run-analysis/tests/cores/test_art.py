import base64
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/cores"))
import card_art
import screen_boards


class CardArtTests(unittest.TestCase):
    def test_template_art_stays_distinct_and_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            aa = root / "TheBazaar_Data/StreamingAssets/aa"
            aa.mkdir(parents=True)
            (aa / "catalog.bin").write_bytes(b"catalog v1")
            art = {}
            db = sqlite3.connect(root / "GameData.db")
            try:
                db.execute("CREATE TABLE cards(Id TEXT PRIMARY KEY, Data TEXT)")
                for name, color, key in [("first", "red", "a" * 32), ("second", "blue", "b" * 32)]:
                    data = json.dumps({"ArtKey": key, "InternalName": "Same Name"})
                    db.execute("INSERT INTO cards VALUES(?,?)", (name, data))
                    output = io.BytesIO()
                    Image.new("RGB", (8, 8), color).save(output, "WEBP")
                    art[key] = output.getvalue()
                db.commit()
            finally:
                db.close()
            with patch.object(card_art, "ART_CACHE", root / "art-cache"), \
                 patch.object(card_art, "_extract", return_value=art) as extract:
                requested = ["first", "second", "unknown"]
                first = card_art.load_art(requested, cache=root, game_dir=root)
                self.assertEqual(first.keys(), {"first", "second"})
                self.assertNotEqual(first["first"], first["second"])
                self.assertEqual(first, card_art.load_art(requested, cache=root, game_dir=root))
                self.assertEqual(extract.call_count, 1)
                (aa / "catalog.bin").write_bytes(b"catalog v2")
                card_art.load_art(requested, cache=root, game_dir=root)
                self.assertEqual(extract.call_count, 2)

    def test_result_review_requires_original_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "Screenshots"
            archive.mkdir()
            image = archive / "result.png"
            Image.new("RGB", (2560, 1440), "blue").save(image)
            review = {"relative_path": image.name, "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}
            with patch.object(screen_boards, "_manifest", return_value={"this-run": review}):
                board = screen_boards.load_board("this-run", root / "match.db")
                uri = screen_boards.board_image(board)
                with Image.open(io.BytesIO(base64.b64decode(uri.split(",")[1]))) as thumb:
                    self.assertEqual(thumb.size, (1200, 675))
                image.write_bytes(b"replaced")
                self.assertIsNone(screen_boards.load_board("this-run", root / "match.db"))
