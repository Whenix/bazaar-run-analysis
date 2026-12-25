"""Build and update the one public 大巴扎分析 HTML."""

import argparse
from base64 import b64encode
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gzip
from html import escape, unescape
import json
import msvcrt
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from zipfile import ZIP_DEFLATED, ZipFile

from bazaar_paths import ROOT

SCRIPTS = Path(__file__).resolve().parent
ASSETS = SCRIPTS.parent / "assets"
STATE = ROOT / "数据"
ARCHIVE = SCRIPTS.parent / "archive/scripts"
PUBLIC = ROOT / "大巴扎分析.html"
TOPICS = STATE / "专题复盘.zip"
ZONE = timezone(timedelta(hours=8))


def pack(markup):
    return b64encode(gzip.compress(markup.encode("utf-8"), compresslevel=3, mtime=0)).decode("ascii")


@contextmanager
def topic_lock():
    with (STATE / "latest.lock").open("a+b") as lock:
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                time.sleep(0.5)
        yield


def register_topics(pages):
    """Retain each unique original. Re-publishing a named topic replaces that topic."""
    if any(not title.strip() or any(c in title for c in "/\\\0") for title in pages):
        raise ValueError("专题名称须为简短的标题")
    with topic_lock():
        with NamedTemporaryFile(dir=STATE, delete=False) as f:
            temp = Path(f.name)
        try:
            with ZipFile(temp, "w", compression=ZIP_DEFLATED, compresslevel=5) as new:
                if TOPICS.is_file():
                    with ZipFile(TOPICS) as old:
                        for name in old.namelist():
                            if name.removesuffix(".html") not in pages:
                                new.writestr(name, old.read(name))
                for title, content in pages.items():
                    new.writestr(title + ".html", content)
            temp.replace(TOPICS)
        finally:
            temp.unlink(missing_ok=True)


def update():
    subprocess.run([sys.executable, "-X", "utf8", "-B", str(ARCHIVE / "sync_history.py"),
                    "--wait", "--progress"], check=True)
    if not PUBLIC.is_file():
        sys.path.insert(0, str(ARCHIVE))
        from history import SINCE
        from review_shops import default_bpp
        raise ValueError(f"暂无可展示的结算。请确认 {default_bpp()} 中有 {SINCE}（北京时间）以后的已结算对局。")
    return PUBLIC


def public_topic(output, markup):
    """Public destinations become topics. Standalone renderers still support temporary work files."""
    output = Path(output).resolve()
    if output.parent != ROOT.resolve():
        return False
    register_topics({output.stem: markup.encode("utf-8")})
    update()
    return True


def render(run_id, destination):
    for folder in (SCRIPTS, SCRIPTS / "album", ARCHIVE):
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    from album.build import DATA, render_html as album_html
    from archive import archived_boards
    from coach_service import PORT, RESULT, local_key
    from daily_combat import collect as combat_samples, report as combat_report
    from report import build as route_data, render_html as route_html

    db = sqlite3.connect((STATE / "history.sqlite3").as_uri() + "?mode=ro", uri=True)
    try:
        latest_ids = [row[0] for row in db.execute(
            "SELECT run_id FROM runs WHERE wins=10 ORDER BY ended_ms DESC,run_id LIMIT 50")]
        ended, wins = db.execute("SELECT ended_ms,wins FROM runs WHERE run_id=?", (run_id,)).fetchone()
        daily = combat_report(combat_samples(db, STATE))
    finally:
        db.close()
    try:
        evidence_ids = [row["id"] for row in json.loads(DATA.read_text("utf-8"))["runs"]]
    except (FileNotFoundError, ValueError, KeyError):
        evidence_ids = None
    if latest_ids:
        try:
            if evidence_ids != latest_ids:
                from album.collect50 import main as collect
                collect(output=DATA)
            album = album_html(DATA, boards=archived_boards)
        except (AssertionError, LookupError, ValueError, TypeError, OSError, sqlite3.Error) as error:
            detail = str(error) or "十胜记录与战斗快照不一致"
            print(f"Meta 图册未生成。{detail}", file=sys.stderr)
            album = f"<h2>Meta 图册暂不可用</h2><p>{escape(detail)}</p><p>请核对十胜局的战斗快照和游戏素材后再更新。</p>"
    else:
        album = "<h2>暂无十胜局</h2><p>收录首场十胜后，更新战绩即可查看阵容和技能。</p>"
    latest = route_data(run_id)
    latest["history"]["boards"] = archived_boards(ROOT, run_id)
    panels = dict(current=run_id, meta=pack(album), topics={}, reviews={})
    stats = json.dumps(daily, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    panels["daily"] = pack((ASSETS / "daily.html").read_text("utf-8").replace("__DAILY_DATA__", stats))
    latest["advice"] = {}
    if TOPICS.is_file():
        with ZipFile(TOPICS) as topics:
            for filename in topics.namelist():
                content = topics.read(filename).decode("utf-8-sig")
                content = content.replace("大巴扎-最近一局.html?run=", "?view=route&run=")
                content = content.replace("target.searchParams.set('run', select.value);",
                                          "target.search = new URLSearchParams({view:'route',run:select.value});")
                title = filename.removesuffix(".html")
                panels["topics"][title] = pack(content)
                # Only a deliberately marked, plain-text conclusion belongs to a run.
                note = re.search(r'<p data-review-run="([\w-]+)">([^<]+)</p>', content)
                if note and note[2].strip():
                    panels["reviews"][note[1]] = title
                    latest["advice"][note[1]] = unescape(note[2].strip())
    panels["route"] = pack(route_html(latest))
    coach = dict(id=run_id, ended=datetime.fromtimestamp(ended / 1000, ZONE).strftime("%Y-%m-%d %H:%M"),
                 wins=wins, previous=next((t for t in panels["topics"] if t.startswith("单局教练-")), None),
                 result=json.loads(RESULT.read_text("utf-8")) if RESULT.is_file() else None,
                 port=PORT, key=local_key())
    config = json.dumps(coach, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    panels["coach"] = pack((ASSETS / "coach.html").read_text("utf-8").replace("__COACH_DATA__", config))
    payload = json.dumps(panels, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    destination.write_text((ASSETS / "dashboard.html").read_text("utf-8").replace("__HUB_DATA__", payload), "utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("update", help="更新路线、逐日攻防、最近 50 个十胜及官网评价")
    fetch = sub.add_parser("fetch", help="抓取并更新官网评价")
    fetch.add_argument("run", nargs="?", default="latest")
    fetch.add_argument("--file", type=Path, help="导入该局官网的评价 JSON")
    fetch.add_argument("--login", action="store_true", help="打开专用登录窗口")
    fetch.add_argument("--active-tab", action="store_true", help="允许操作当前官网标签页")
    topic = sub.add_parser("topic", help="在同一页面添加或替换专题")
    topic.add_argument("file", type=Path)
    topic.add_argument("--title", required=True)
    args = parser.parse_args()
    try:
        if args.command == "fetch":
            from coach_service import analyze, save_result
            data = json.loads(args.file.read_text("utf-8-sig")) if args.file else None
            save_result(analyze(args.run, data, login=args.login, active_tab=args.active_tab))
        elif args.command == "topic":
            register_topics({args.title: args.file.read_bytes()})
        print(update())
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, str(error) + "\n")
