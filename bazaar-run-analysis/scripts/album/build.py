"""Build the local, self-contained ten-win Meta album at its existing public address."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bazaar_paths import ROOT
from meta_data import archived_layout, build_album

ASSETS = Path(__file__).resolve().parents[2] / "assets/album"
WORK = ROOT / "数据/工作文件/最近50个十胜组合"
DATA = ROOT / "数据/最近50个十胜-组合证据.json"
HTML = ROOT / "大巴扎分析.html"


def render_html(data_path=DATA, *, boards=None):
    evidence = json.loads(Path(data_path).read_text("utf-8"))
    album = build_album(ROOT, evidence, WORK / "卡图网络缓存.json")
    if boards:
        catalog = {c["id"]: i for i, c in enumerate(evidence["cards"])}
        for run in album["runs"]:
            run["opening"] = boards(ROOT, run["id"]).get(str(run["day"]))
            if run["layout"] is None and run["opening"]:
                run["layout"] = archived_layout(run["opening"], run["day"], catalog, run["items"])
    data = json.dumps(album, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    scripts = ("meta.js", "meta_analysis.js", "meta_organize.js", "meta_export.js", "meta_events.js")
    js = "\n".join((ASSETS / name).read_text("utf-8") for name in scripts)
    html = (ASSETS / "meta.html").read_text("utf-8")
    html = html.replace("__ALBUM_CSS__", (ASSETS / "meta.css").read_text("utf-8"))
    html = html.replace("__ALBUM_JS__", js).replace("__ALBUM_DATA__", data)
    return html


def main(data_path=DATA, destination=HTML):
    if Path(destination).resolve().parent == ROOT.resolve():
        if Path(data_path).resolve() != DATA.resolve():
            raise ValueError("自选证据请渲染到临时工作文件")
        from dashboard import update
        print(update())
        return
    html = render_html(data_path)
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(html, encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA, help="对局证据 JSON")
    parser.add_argument("--html", type=Path, help="单独渲染到指定工作文件；默认更新大巴扎分析")
    args = parser.parse_args()
    main(args.data, args.html or HTML)
