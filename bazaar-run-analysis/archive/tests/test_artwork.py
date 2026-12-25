from base64 import b64decode, b64encode
from io import BytesIO
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from artwork import illustrations, restore_card_shapes
from bazaar_paths import GAME


class GameArtwork(unittest.TestCase):
    @unittest.skipUnless((GAME / "TheBazaar_Data/StreamingAssets/aa/catalog.bin").is_file(), "需要本机游戏素材")
    def test_event_portrait_from_separate_reward_bundle(self):
        candy_stash = "e6e09e6a-ebe0-46f8-bfbb-716b74f78bc6"
        image = illustrations({candy_stash}, set())[candy_stash]
        with Image.open(BytesIO(b64decode(image.split(",")[1]))) as portrait:
            self.assertEqual(portrait.size, (132, 132))

    def test_square_materials_recover_mesh_aspect(self):
        def encoded(size):
            out = BytesIO()
            Image.new("RGB", size).save(out, "WEBP")
            return "data:image/webp;base64," + b64encode(out.getvalue()).decode()

        with TemporaryDirectory() as directory:
            path = Path(directory) / "cards.db"
            db = sqlite3.connect(path)
            db.execute("create table cards(Id text, Data text)")
            for key, size in (("s", "Small"), ("m", "Medium"), ("l", "Large"), ("ready", "Small")):
                db.execute("insert into cards values(?, json_object('Type','Item','Size',?))", (key, size))
            db.commit()
            db.close()
            square = encoded((120, 120))
            art = dict.fromkeys(("s", "m", "l"), square)
            art["ready"] = encoded((50, 100))
            restore_card_shapes(art, path)
            sizes = {key: Image.open(BytesIO(b64decode(uri.split(",")[1]))).size for key, uri in art.items()}
            self.assertEqual(sizes, {"s": (60, 120), "m": (120, 120), "l": (120, 80), "ready": (50, 100)})
