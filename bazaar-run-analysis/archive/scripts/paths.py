from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys


ANALYSIS_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.append(str(ANALYSIS_SCRIPTS))
from bazaar_paths import ROOT as OUTPUT_ROOT

WEB_BPP = OUTPUT_ROOT / "数据/网页战绩/records.sqlite3"


def has_page_routes(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_page_routes'").fetchone() is not None


def page_route(db, run_id):
    if has_page_routes(db):
        row = db.execute("SELECT route_json FROM web_page_routes WHERE run_id=?", (run_id,)).fetchone()
        if row:
            return json.loads(row[0])


def bpp_for_run(run_id, local):
    if WEB_BPP.is_file():
        with closing(sqlite3.connect(WEB_BPP.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone():
                return WEB_BPP
    return local
