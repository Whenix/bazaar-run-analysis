"""Fill the installed offline calculator from Bazaar++'s local card catalog."""

from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


PAGE = "大巴扎伤害计算器.html"
MARKER = b'<script type="application/json" id="bpp-art">'
CATALOG = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "BazaarPlusPlusInstaller/card-catalog"


def split_page(page):
    start = page.index(MARKER) + len(MARKER)
    end = page.index(b"</script>", start)
    return page[:start], page[start:end], page[end:]


def picture(path, size):
    from PIL import Image

    with Image.open(path, formats=["WEBP"]) as image:
        image.thumbnail((256, 256), Image.Resampling.LANCZOS)
        buf = BytesIO()
        image.save(buf, "WEBP", quality=85)
        result = {"webp": b64encode(buf.getvalue()).decode("ascii")}
        if size is not None:
            # Sample the visible area inside the card frame or circular skill border.
            w, h = image.size
            dx = w * (0.105 / size if size else 0.14)
            box = (dx, h * 0.14, w - dx, h * (0.92 if size else 0.86))
            rgb = image.convert("RGB").resize((8, 8), Image.Resampling.BOX, box=box)
            result["ref"] = b64encode(rgb.tobytes()).decode("ascii")
        return result


def card_sizes(folder):
    assets = folder / "assets"
    sizes = {row["uid"]: row["size"] for row in json.loads((assets / "items.json").read_bytes())}
    sizes.update((row["uid"], 0) for row in json.loads((assets / "skills.json").read_bytes()))
    sizes.update(dict.fromkeys(json.loads((assets / "extra-cards.json").read_bytes())))
    return sizes


def build(folder, catalog):
    index = catalog / "index.json"
    try:
        cards = json.loads(index.read_bytes())["cards"]
        if not isinstance(cards, dict):
            raise ValueError("cards")
    except (OSError, ValueError, KeyError, TypeError):
        print("未找到可用的 Bazaar++ 图鉴。已保留原页面，可手动试摆。请在「游戏资产」中重新生成，再运行「更新卡图.cmd」。")
        return

    sizes = card_sizes(folder)
    page = folder / PAGE
    before, payload, after = split_page(page.read_bytes())
    art = json.loads(payload)
    updated = reused = 0
    print("正在从本机 Bazaar++ 图鉴生成卡图、技能图标和截图识别数据…", flush=True)
    for uid, size in sizes.items():
        name = cards.get(uid)
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+\.webp", name):
            continue
        path = catalog / name
        try:
            if path.is_symlink():
                continue
            stat = path.stat()
            # The filename may change with a game patch, or the same file may be regenerated.
            source = [name, stat.st_size, stat.st_mtime_ns, size]
            old = art.get(uid, {})
            if old.get("source") == source and old.get("webp") and (size is None or old.get("ref")):
                reused += 1
                continue
            art[uid] = dict(picture(path, size), source=source)
            updated += 1
            if updated % 300 == 0:
                print(f"已生成 {updated} 张，复用 {reused} 张。", flush=True)
        except (OSError, ValueError):
            continue
    if updated:
        encoded = json.dumps(art, separators=(",", ":")).replace("<", "\\u003c").encode("ascii")
        pending = None
        try:
            with NamedTemporaryFile(dir=folder, delete=False) as tmp:
                pending = Path(tmp.name)
                tmp.write(before)
                tmp.write(encoded)
                tmp.write(after)
            pending.replace(page)
        finally:
            if pending:
                pending.unlink(missing_ok=True)
    missing = len(sizes) - updated - reused
    print(f"新生成 {updated} 张，复用 {reused} 张，缓存缺失或损坏 {missing} 张。页面现有 {len(art)} 张。")
    if missing:
        print("缺图时保留上次生成的版本。首次缺图时只显示名称，可在 Bazaar++ 重新生成后重试。")


if __name__ == "__main__":
    root = Path.home() / "巴扎精通录/BazaarCalc"
    if (root / ".git").exists() or (root.parent / ".git").exists():
        raise SystemExit("请在安装目录生成卡图，避免把本机图片写入源码仓库。")
    build(root, CATALOG)
