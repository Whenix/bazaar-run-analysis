"""Write a standalone route map for one local Bazaar run."""

import argparse
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import sqlite3

from artwork import illustrations
from income import load_income
from items import load_items
from paths import OUTPUT_ROOT
from route import load_route
from encounter_catalog import load_catalog


@lru_cache(maxsize=1)
def _catalog():
    return load_catalog()


def build_archive_run(run_id, db_row):
    catalog = _catalog()
    route = load_route(run_id, archived=db_row, catalog=catalog)
    if "origins" in route and "income" in route:
        return route
    if db_row is not None and not db_row["renderable"]:
        route.update(origins={}, itemsAvailable=False, income={"complete": False, "opening_gold": None, "notes": {}})
        return route
    items = load_items(route["id"], catalog=catalog)
    income = load_income(route["id"], catalog=catalog)
    sale_values = income.pop("sale_values", {})
    for sale in items["sales"]:
        sale["gold"] = sale_values.get(sale["id"])
    sales_by_id = {r["id"]: r for r in items["sales"]}
    for entry in income["entries"]:
        if entry["kind"] == "sale" and not entry.get("tid"):
            sale = sales_by_id.get(entry.get("id"))
            if sale and sale.get("tid"):
                entry.update(tid=sale["tid"], source="卖出 · " + sale["name"])
    days = {d["day"]: d for d in route["days"]}
    for n, gold in income.pop("day_openings", {}).items():
        days.setdefault(n, {"day": n, "hours": [], "fights": []})["opening_gold"] = gold
    for key, values in (("gains", items["gains"]), ("sales", items["sales"]),
                        ("effects", items.get("effects", [])), ("credits", income["entries"])):
        by_day = defaultdict(list)
        for record in values:
            by_day[record["day"]].append(record)
        for n, rows in by_day.items():
            days.setdefault(n, {"day": n, "hours": [], "fights": []})[key] = rows
    route["days"] = [days[n] for n in sorted(days)]
    route["origins"] = items["origins"]
    route["itemsAvailable"] = items.get("available", items.get("complete", True))
    route["income"] = {k: v for k, v in income.items() if k != "entries"}
    return route


def artwork_ids(route, core_id=None):
    history = route.get("history", {})
    event_ids = {row["tid"] for group in ("events", "monsters") for row in history.get(group, [])}
    core_id = core_id or history.get("core_id")
    board_ids = {core_id} if core_id and core_id != "no-core" else set()
    item_ids = {row.get("tid") for row in route["origins"].values() if row.get("kind") == "道具"}
    for day in route["days"]:
        item_ids.update(r.get("tid") for key in ("gains", "sales") for r in day.get(key, []))
        for h in day["hours"]:
            event_ids.update(c.get("tid") for c in h["choices"])
            event_ids.update(c.get("tid") for c in h.get("steps", []))
        for fight in day["fights"]:
            if fight["kind"] == "PVE":
                event_ids.add(fight.get("tid"))
            for key in ("items", "stash", "opponent_items"):
                templates = {c["tid"] for c in fight.get(key) or [] if c.get("tid")}
                item_ids.update(templates)
                if fight["kind"] == "PVP":
                    board_ids.update(templates)
    return event_ids - {None, ""}, item_ids - {None, ""}, board_ids


def build(run_id):
    from history import DATABASE, sync_history, _compare

    sync_history()
    with closing(sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        route = build_archive_run(run_id, row)
        route["history"] = _compare(db, route["id"])
    route["art"] = illustrations(*artwork_ids(route))
    return route


def render_html(data, with_archive=True):
    template = Path(__file__).resolve().parents[1] / "assets/report.html"
    html = template.read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    js = template.with_name("report.js").read_text(encoding="utf-8")
    for marker, asset in (("/* COMPARISON-CSS */", "comparison.css"), ("/* COMPARISON-JS */", "comparison.js"),
                          ("/* DUEL-CSS */", "duel.css"), ("/* DUEL-JS */", "duel.js"),
                          ("/* ARCHIVE-JS */", "archive.js")):
        if marker not in html:
            continue
        html = html.replace(marker, template.with_name(asset).read_text(encoding="utf-8"), 1)
    archive_script = '<script src="对局收录/index.js"></script>' if with_archive else ""
    html = html.replace("<!--ARCHIVE-SCRIPT-->", archive_script)
    html = html.replace("/* REPORT-JS */", js, 1).replace("<!--RUN-DATA-->", payload.replace("<", r"\u003c"), 1)
    return html


def write_html(data, output):
    with_archive = output.resolve().parent == OUTPUT_ROOT.resolve()
    markup = render_html(data, with_archive)
    if with_archive:
        from dashboard import public_topic
        if public_topic(output, markup):
            return
    output.write_text(markup, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("output", type=Path, nargs="?", help="默认在大巴扎分析内打开该局")
    args = parser.parse_args()
    if args.output:
        data = build(args.run_id)
        output = OUTPUT_ROOT / args.output
        output.parent.mkdir(parents=True, exist_ok=True)
        write_html(data, output)
    else:
        from dashboard import update
        from urllib.parse import urlencode
        print(update().as_uri() + "?" + urlencode(dict(view="route", run=args.run_id)))
