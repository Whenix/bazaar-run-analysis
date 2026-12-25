"""Load visually reviewed result boards only when the source image still matches."""

import base64
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / "references/final-boards.json"


@lru_cache(maxsize=1)
def _manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8-sig")) if MANIFEST.is_file() else {}


def load_board(run_id, bpp_path):
    """Each verified item has a zero-based left socket and a game template ID."""
    board = _manifest().get(run_id)
    if not board or not bpp_path:
        return None
    path = Path(bpp_path).parent / "Screenshots" / board["relative_path"]
    try:
        with path.open("rb") as source:
            digest = hashlib.sha256(source.read()).hexdigest()
    except OSError:
        return None
    if digest != board["sha256"]:
        return None
    return {**board, "path": str(path)}


def board_image(board):
    """Offline full result screenshot preserving the hero, victory badge and board."""
    from PIL import Image

    with Image.open(board["path"]) as image:
        image.thumbnail((1200, 750), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.convert("RGB").save(output, "WEBP", quality=82)
    return "data:image/webp;base64," + base64.b64encode(output.getvalue()).decode("ascii")
