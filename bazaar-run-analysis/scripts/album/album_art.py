"""Render local item and skill thumbnails for the Meta album."""

from base64 import b64encode
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
import sys
import warnings

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bazaar_paths import GAME

CORE_ORDER = [
    ("primal", "原始核心"),
    ("crit", "暴击核心"),
    ("burn", "引燃核心"),
    ("weapon", "武装核心"),
    ("armor", "装甲核心"),
    ("omni", "全能核心"),
    ("launch", "发射核心"),
    ("friend", "伙伴核心"),
    ("focus", "聚焦核心"),
    ("none", "无初始核心"),
]
DATA_CACHE = (
    Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache/GameData.db"
)
BUNDLES = GAME / "TheBazaar_Data/StreamingAssets/aa/StandaloneWindows64"


def encode_picture(im, is_skill=False):
    side = 144
    if is_skill:
        picture = ImageOps.contain(
            im.convert("RGBA"), (side, side), Image.Resampling.LANCZOS
        )
    else:
        src = im.convert("RGB")
        picture = ImageOps.fit(src, (side, side), method=Image.Resampling.LANCZOS)
        if src.width != src.height:
            picture = ImageEnhance.Brightness(
                picture.filter(ImageFilter.GaussianBlur(8))
            ).enhance(0.68)
            intact = ImageOps.contain(src, (side, side), Image.Resampling.LANCZOS)
            picture.paste(
                intact, ((side - intact.width) // 2, (side - intact.height) // 2)
            )
    buf = BytesIO()
    picture.save(buf, "WEBP", quality=87, method=4)
    return "data:image/webp;base64," + b64encode(buf.getvalue()).decode("ascii")


def skill_pictures(ids, cards):
    import UnityPy

    targets = {}
    with closing(
        sqlite3.connect(DATA_CACHE.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for i in ids:
            row = db.execute(
                "SELECT json_extract(Data,'$.ArtKey') FROM cards WHERE Id=?",
                (cards[i]["id"],),
            ).fetchone()
            if row and row[0]:
                targets.setdefault(Path(row[0]).stem.casefold(), []).append(i)
    out = {}
    UnityPy.config.FALLBACK_UNITY_VERSION = "6000.3.27f2"
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="No valid Unity version found.*")
        for name in ("skills", "achievements"):
            if not targets:
                break
            library = UnityPy.load(str(BUNDLES / (name + "_assets_all.bundle")))
            for path, pointer in library.container.items():
                key = Path(path).stem.casefold()
                if key == "icon_skill_getbackinthere!" and key not in targets:
                    key = "icon_skill_getbackinthere"
                if key not in targets or Path(path).suffix.lower() != ".png":
                    continue
                obj = pointer.deref()
                if obj.type.name not in {"Sprite", "Texture2D"}:
                    continue
                picture = encode_picture(obj.read().image, is_skill=True)
                for i in targets.pop(key):
                    out[i] = picture
    if targets:
        raise ValueError("Missing skill artwork: " + ", ".join(targets))
    return out
