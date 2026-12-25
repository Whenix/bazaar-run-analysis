"""Read offline card illustrations by game template ID. Missing IDs have no entry."""

import base64
from collections import defaultdict
from contextlib import closing
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys
import tempfile
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bazaar_paths import GAME as DEFAULT_GAME, ROOT

DEFAULT_DATA = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
ART_CACHE = ROOT / "图片缓存"


def core_templates(cache=None):
    """Return game templates with a native Core tag, including non-initialization cores."""
    cache_dir = Path(cache or DEFAULT_DATA)
    locale = cache_dir / "translations/zh-CN.bytes"
    translations = {}
    if locale.is_file():
        with closing(sqlite3.connect(locale.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            translations = dict(db.execute("SELECT hash, text FROM translation"))
    query = """
        SELECT Id, json_extract(Data, '$.Localization.Title.Key'),
               json_extract(Data, '$.Localization.Title.Text'), json_extract(Data, '$.InternalName')
        FROM cards WHERE json_extract(Data, '$.Type') = 'Item'
          AND EXISTS (SELECT 1 FROM json_each(Data, '$.Tags') WHERE value = 'Core')
    """
    database = cache_dir / "GameData.db"
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {tid: translations.get(key) or title or internal or tid
                for tid, key, title, internal in db.execute(query)}


def _addressable_paths(data):
    """Resolve Unity Addressables' GUID keys to unique internal asset paths."""
    def word(offset):
        return struct.unpack_from("<I", data, offset)[0]

    def string(pointer):
        offset = pointer & 0x3fffffff
        encoding = "utf-16le" if pointer & 0x80000000 else "ascii"
        return data[offset:offset + word(offset - 4)].decode(encoding)

    def path(pointer):
        if not pointer & 0x40000000:
            return string(pointer)
        parts = []
        offset = pointer & 0x3fffffff
        while offset != 0xffffffff:
            if len(parts) == 64:
                raise ValueError("Invalid Addressables path")
            parts.append(string(word(offset)))
            offset = word(offset + 4)
        return "/".join(reversed(parts))

    paths = {}
    table = word(8)
    for offset in range(table, table + word(table - 4), 8):
        key, locations = struct.unpack_from("<II", data, offset)
        if key + 8 > len(data) or not 4 <= locations < len(data):
            continue
        value = word(key + 4)
        if value + 8 > len(data) or word(value + 4) != 0:
            continue
        start = word(value)
        if not 4 <= start <= len(data) - 32 or word(start - 4) != 32:
            continue
        guid = data[start:start + 32]
        if not re.fullmatch(b"[0-9a-f]{32}", guid):
            continue
        references = {word(pos) for pos in range(locations, locations + word(locations - 4), 4)}
        paths_for_key = {path(word(ref + 4)) for ref in references}
        if len(paths_for_key) == 1:
            paths[guid.decode("ascii")] = paths_for_key.pop()
    return paths


def _art_keys(template_ids, database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        result = {}
        for template in set(template_ids):
            row = db.execute("SELECT Data FROM cards WHERE Id = ?", (template,)).fetchone()
            if row and (key := json.loads(row[0]).get("ArtKey")) and re.fullmatch("[0-9a-f]{32}", key):
                result[template] = key
    return result


def _texture_bytes(material, bundle_dir, max_side):
    from PIL import Image

    props = material.deref().read_typetree()["m_SavedProperties"]["m_TexEnvs"]
    texture_refs = [entry["m_Texture"] for name, entry in props if name == "_MainTex"]
    if len(texture_refs) != 1:
        return None
    ref = texture_refs[0]
    owner = material.assetsfile
    if ref["m_FileID"]:
        import UnityPy
        # Octopus keeps its diffuse texture in a separate image bundle.
        cabinet = Path(owner.externals[ref["m_FileID"] - 1].path).name.lower()
        for bundle in bundle_dir.glob("*.bundle"):
            with bundle.open("rb") as handle:
                if cabinet.encode("ascii") not in handle.read(16384).lower():
                    continue
            external = UnityPy.load(str(bundle)).get_cab(cabinet)
            if external is not None:
                owner = external
                break
        else:
            return None
    texture = owner.objects.get(ref["m_PathID"])
    if not texture or texture.type.name != "Texture2D":
        return None
    # The alpha channel belongs to the game's shader. Keep the full RGB illustration.
    image = texture.read().image.convert("RGB")
    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=82)
    return buffer.getvalue()


def _extract(wanted, catalog, aa_dir, max_side):
    import UnityPy

    paths = _addressable_paths(catalog)
    card_paths = defaultdict(set)
    for key in wanted:
        if key in paths:
            card_paths[paths[key]].add(key)
    if not card_paths:
        return {}
    bundles = sorted((aa_dir / "StandaloneWindows64").glob("card_*_assets_all.bundle"))
    bundles = [bundle for bundle in bundles if bundle.name != "card_vfx_assets_all.bundle"]
    pending = defaultdict(set)
    images = {}
    UnityPy.config.FALLBACK_UNITY_VERSION = "6000.3.27f2"

    def scan(bundle, find_cards):
        container = UnityPy.load(str(bundle)).container
        if find_cards:
            for name in card_paths.keys() & container.keys():
                tree = container[name].deref().read_typetree()
                guid = (tree.get("cardMaterialReference") or {}).get("m_AssetGUID")
                if guid in paths:
                    pending[paths[guid]].update(card_paths[name])
        for name in pending.keys() & container.keys():
            keys = pending.pop(name)
            art = _texture_bytes(container[name], bundle.parent, max_side)
            if art:
                images.update(dict.fromkeys(keys, art))

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="No valid Unity version found.*")
        for bundle in bundles:
            scan(bundle, True)
            gc.collect()
            if images.keys() >= wanted:
                break
        # A card can reference a material in an earlier bundle.
        for bundle in bundles:
            if not pending:
                break
            scan(bundle, False)
            gc.collect()
    return images


def _cache_write(path, data):
    # Two simultaneous reports can request the same picture.
    tmp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
        os.replace(tmp_path, path)
    except OSError:
        pass
    finally:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)


def load_art(template_ids, *, cache=None, game_dir=None, max_side=144):
    """Return {template_id: WebP data URI}. cache is the game data directory."""
    requested = {t for t in template_ids if t}
    if not requested:
        return {}
    aa_dir = Path(game_dir or DEFAULT_GAME) / "TheBazaar_Data/StreamingAssets/aa"
    database = Path(cache or DEFAULT_DATA) / "GameData.db"
    if not database.is_file() or not (aa_dir / "catalog.bin").is_file():
        return {}
    keys = _art_keys(requested, database)
    if not keys:
        return {}
    catalog = (aa_dir / "catalog.bin").read_bytes()
    version = hashlib.sha256(catalog).hexdigest()[:20]
    thumbs = ART_CACHE / f"webp-{max_side}" / version
    images = {}
    for key in set(keys.values()):
        try:
            raw = (thumbs / (key + ".webp")).read_bytes()
        except OSError:
            continue
        if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP" and len(raw) == int.from_bytes(raw[4:8], "little") + 8:
            images[key] = raw
    missing = set(keys.values()) - images.keys()
    if missing:
        try:
            extracted = _extract(missing, catalog, aa_dir, max_side)
        except (ImportError, OSError, ValueError, struct.error) as error:
            print(f"读取本机卡图失败：{error}", file=sys.stderr)
            extracted = {}
        for key, raw in extracted.items():
            images[key] = raw
            _cache_write(thumbs / (key + ".webp"), raw)
    return {
        template: "data:image/webp;base64," + base64.b64encode(images[key]).decode("ascii")
        for template, key in keys.items() if key in images
    }
