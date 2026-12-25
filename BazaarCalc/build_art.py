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


def build(folder, catalog):
    index = catalog / "index.json"
    try:
        cards = json.loads(index.read_bytes())["cards"]
        if not isinstance(cards, dict):
            raise ValueError("cards")
    except (OSError, ValueError, KeyError, TypeError):
        print("未找到可用的 Bazaar++ 图鉴。已保留原页面，可手动试摆。请在「游戏资产」中重新生成，再运行「更新卡图.cmd」。")
        return

    assets = folder / "assets"
    sizes = {row["uid"]: row["size"] for row in json.loads((assets / "items.json").read_bytes())}
    sizes.update((row["uid"], 0) for row in json.loads((assets / "skills.json").read_bytes()))
    sizes.update(dict.fromkeys(json.loads((assets / "extra-cards.json").read_bytes())))
    page = folder / PAGE
    before, payload, after = split_page(page.read_bytes())
    art = json.loads(payload)
    updated = 0
    print("正在从本机 Bazaar++ 图鉴生成卡图、技能图标和截图识别数据…", flush=True)
    for uid, size in sizes.items():
        name = cards.get(uid)
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+\.webp", name):
            continue
        path = catalog / name
        try:
            if path.is_symlink():
                continue
            art[uid] = picture(path, size)
            updated += 1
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
    print(f"本次更新 {updated}/{len(sizes)} 张，页面现有 {len(art)} 张。")
    if updated < len(sizes):
        print("未找到的图会保留上次生成的版本。首次缺图时只显示名称，可在 Bazaar++ 重新生成后重试。")


if __name__ == "__main__":
    root = Path.home() / "巴扎精通录/BazaarCalc"
    if (root / ".git").exists() or (root.parent / ".git").exists():
        raise SystemExit("请在安装目录生成卡图，避免把本机图片写入源码仓库。")
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    build(root, local / "BazaarPlusPlusInstaller/card-catalog")
