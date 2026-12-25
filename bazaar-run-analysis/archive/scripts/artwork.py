"""Small offline illustrations from the same templates as this run's cards."""

import base64
from contextlib import closing
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import sqlite3
import sys

from paths import ANALYSIS_SCRIPTS
import warnings


def restore_card_shapes(images, database):
    from PIL import Image

    # Unity maps a square material onto a 1:2, 2:2 or 3:2 mesh in the game.
    # Keep already rectangular illustrations and medium cards at their native dimensions.
    query = """SELECT Id,json_extract(Data,'$.Size') FROM cards
               WHERE json_extract(Data,'$.Type')='Item'"""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for tid, size in db.execute(query):
            if tid not in images or size not in ("Small", "Large"):
                continue
            data = base64.b64decode(images[tid].split(",", 1)[1])
            with Image.open(BytesIO(data)) as art:
                if art.width != art.height:
                    continue
                target = (art.width // 2, art.height) if size == "Small" else (art.width, round(art.height * 2 / 3))
                restored = art.resize(target, Image.Resampling.LANCZOS)
                stream = BytesIO()
                restored.save(stream, "WEBP", quality=89)
            images[tid] = "data:image/webp;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def illustrations(event_ids, item_ids, board_ids=()):
    sys.path.append(str(ANALYSIS_SCRIPTS / "cores"))
    try:
        import UnityPy
        from PIL import Image
        from card_art import DEFAULT_DATA, DEFAULT_GAME, _addressable_paths, _art_keys, load_art
    except ImportError:
        return {}
    board_ids = set(board_ids)
    images = load_art(set(item_ids) - board_ids)
    images.update(load_art(board_ids, max_side=512))
    if images:
        restore_card_shapes(images, DEFAULT_DATA / "GameData.db")
    aa = DEFAULT_GAME / "TheBazaar_Data/StreamingAssets/aa"
    if not event_ids or not (aa / "catalog.bin").is_file():
        return images
    paths = _addressable_paths((aa / "catalog.bin").read_bytes())
    keys = _art_keys(event_ids, DEFAULT_DATA / "GameData.db")
    names = {tid: paths[key] for tid, key in keys.items() if key in paths}
    UnityPy.config.FALLBACK_UNITY_VERSION = "6000.3.27f2"
    bundles = aa / "StandaloneWindows64"

    @lru_cache(maxsize=None)
    def external_file(cabinet):
        for bundle in bundles.glob("*.bundle"):
            with bundle.open("rb") as stream:
                if cabinet.encode("ascii") not in stream.read(16384).lower():
                    continue
            external = UnityPy.load(str(bundle)).get_cab(cabinet)
            if external is not None:
                return external
        return None

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="No valid Unity version found.*")
        # S21 splits encounters by game day. Older builds used the quest bundle.
        shared = [bundles / f"{name}_assets_all.bundle" for name in ("merchant", "combat", "quest", "encounter")]
        for bundle in [*shared, *bundles.glob("encounter_day*_assets_all.bundle")]:
            if not bundle.exists():
                continue
            container = UnityPy.load(str(bundle)).container
            for tid, path in names.items():
                if path not in container:
                    continue
                asset = container[path].deref()
                data = asset.read_typetree()
                pointer = data.get("portraitTextureReference") or {}
                if not pointer.get("m_PathID"):
                    pointer = data.get("backgroundTextureReference") or {}
                owner = asset.assets_file
                if file_id := pointer.get("m_FileID"):
                    owner = external_file(Path(owner.externals[file_id - 1].path).name.lower())
                texture = owner.objects.get(pointer.get("m_PathID")) if owner else None
                if not texture or texture.type.name not in {"Sprite", "Texture2D"}:
                    continue
                portrait = texture.read().image.convert("RGBA")
                portrait.thumbnail((132, 132), Image.Resampling.LANCZOS)
                stream = BytesIO()
                portrait.save(stream, "WEBP", quality=83)
                images[tid] = "data:image/webp;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
    return images
