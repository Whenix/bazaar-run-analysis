"""Summarize confirmed top-level Bazaar routes in a Shanghai calendar window."""
import argparse
from collections import Counter
from contextlib import ExitStack, closing
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3

import bpp_choices
import companion_choices
from bazaar_paths import GAME
from encounter_catalog import load_catalog

SHANGHAI = timezone(timedelta(hours=8))
ROAMING = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))


def default_bpp():
    config = GAME / "BepInEx/plugins/BazaarPlusPlus.history-database.json"
    directory = json.loads(config.read_text(encoding="utf-8-sig"))["dataRootDirectoryName"] if config.exists() else "BazaarPlusPlusV6"
    return GAME / directory / "bazaarplusplus.db"


def connect(stack, path):
    db = stack.enter_context(closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def local_time(ms):
    return datetime.fromtimestamp(ms / 1000, SHANGHAI).isoformat(timespec="seconds")


def matched_key(row):
    selected = row.get("chosen")
    if selected:
        return row["run_id"], selected["id"]
    return None


def options_signature(row):
    return frozenset(option["id"] for option in row["offers"])


def merge(companion, bpp, *, nested=False):
    records = []
    index = {}
    pending = {}
    diagnostics = Counter()
    for row in companion:
        key = matched_key(row)
        record = dict(row, source="Companion")
        if key and key in index:
            diagnostics["repeated_companion_selection"] += 1
            continue
        if key:
            index[key] = record
        else:
            pending[(row["run_id"], options_signature(row))] = record
        records.append(record)
    for row in bpp:
        if not nested and (not row.get("is_route") or row.get("action") != "select"):
            continue
        key = matched_key(row)
        if not key:
            if nested and row.get("confirmed") and row["action"] in {"leave", "reroll"}:
                page_key = (row["run_id"], options_signature(row))
                status = "rerolled" if row["action"] == "reroll" else "leave"
                old = pending.get(page_key)
                if old:
                    old["source"] = "双源"
                    old["status"] = status
                else:
                    record = dict(row, status=status, source="BPP")
                    records.append(record)
                    pending[page_key] = record
                continue
            diagnostics["bpp_route_without_choice"] += 1
            continue
        if key in index:
            previous = index[key]
            if previous["source"] == "双源":
                diagnostics["repeated_bpp_selection"] += 1
                continue
            diagnostics["matched"] += 1
            if options_signature(previous) != options_signature(row):
                diagnostics["different_offer_sets"] += 1
            if previous["day"] != row["day"]:
                diagnostics["different_day"] += 1
            previous["source"] = "双源"
        else:
            record = dict(row, source="BPP")
            old = pending.pop((row["run_id"], options_signature(row)), None)
            if old is not None:
                old.update(record)
                record = old
            else:
                records.append(record)
            index[key] = record
    return sorted(records, key=lambda r: (r["ts_ms"], r["run_id"])), dict(diagnostics)


def normalize(opt, catalog):
    template = str(opt.get("template_id") or "").lower()
    entry = catalog.get(template, {})
    kind = entry.get("type", opt.get("type", "unknown"))
    if str(opt["id"]).startswith("pvp_"):
        kind = "pvp"
    name = "玩家对战" if kind == "pvp" else entry.get("name") or template or str(opt["id"])
    return {"id": opt["id"], "template_id": template, "name": name,
            "type": kind, "is_shop": bool(entry.get("is_shop")),
            "subtype": entry.get("subtype"), "description": entry.get("description", "")}


def summarize(records, catalog, scope):
    pages, shops, days = [], {}, {}
    for r in records:
        day = r["day"]
        chosen = normalize(r["chosen"], catalog) if r.get("chosen") else None
        offers = [normalize(o, catalog) for o in r["offers"]]
        selected_id = chosen["id"] if chosen else None
        if selected_id and selected_id not in {o["id"] for o in offers}:
            raise ValueError(f"Confirmed selection missing from offers: {r['run_id']} / {selected_id}")
        status = "selected" if chosen else r.get("status", "pending")
        parent_id = r.get("parent_template_id") or r.get("context_template_id")
        parent = catalog.get(parent_id, {}).get("name") if scope == "nested" else None
        pages.append({"time": local_time(r["ts_ms"]), "run_id": r["run_id"], "day": day,
                      "hour": r.get("hour"), "source": r["source"], "scope": scope,
                      "status": status, "parent": parent, "single_option": len(offers) == 1,
                      "chosen": chosen, "offers": offers})
        # Inside a vendor-selection event a confirmed reroll/exit is also a decision to pass.
        if not chosen and not (scope == "nested" and status in {"rerolled", "leave"}):
            continue
        info = days.setdefault(day, {"runs": set(), "pages": 0, "shop_pages": 0, "entered": 0})
        info["runs"].add(r["run_id"])
        info["pages"] += 1
        shop_names = {o["name"]: o for o in offers if o["is_shop"]}
        if shop_names:
            info["shop_pages"] += 1
        if chosen and chosen["is_shop"]:
            info["entered"] += 1
        for name, option in shop_names.items():
            slot = shops.setdefault((day, name), {"day": day, "name": name, "subtype": option["subtype"], "offers": 0, "visits": 0})
            slot["offers"] += 1
            slot["visits"] += int(bool(chosen and chosen["is_shop"] and chosen["name"] == name))
    day_rows = [dict(item, day=day, runs=len(item["runs"])) for day, item in sorted(days.items())]
    shop_rows = sorted(shops.values(), key=lambda item: (item["day"], -item["visits"], -item["offers"], item["name"]))
    if sum(r["visits"] for r in shop_rows) != sum(d["entered"] for d in day_rows):
        raise ValueError("Daily shop visits did not reconcile")
    return pages, day_rows, shop_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat, help="First Shanghai date")
    parser.add_argument("--end", required=True, type=date.fromisoformat, help="Last Shanghai date (inclusive)")
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="Optional local snapshot time")
    parser.add_argument("--bpp", type=Path, default=default_bpp())
    parser.add_argument("--companion", type=Path, default=ROAMING / "BazaarDBCompanion/history.db")
    parser.add_argument("--cache", type=Path, help="Override the game's prod/cache directory")
    parser.add_argument("--out", type=Path, help="Write JSON to this path; default prints the summary")
    parser.add_argument("--html", type=Path, help="Write an offline, interactive HTML report")
    args = parser.parse_args()
    begin = datetime.combine(args.start, time.min, SHANGHAI)
    end = datetime.combine(args.end + timedelta(days=1), time.min, SHANGHAI)
    cutoff = args.as_of or datetime.now(SHANGHAI)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=SHANGHAI)
    end = min(end, cutoff, datetime.now(SHANGHAI))
    if begin >= end:
        parser.error("The analysis window must have positive length")
    a, z = [int(d.timestamp() * 1000) for d in (begin, end)]
    sources, runs, nested_companion = {}, {}, {"records": [], "diagnostics": {}}
    catalog = load_catalog(args.cache) if args.cache else load_catalog()
    with ExitStack() as stack:
        if args.bpp.is_file():
            db = connect(stack, args.bpp)
            for row in db.execute("""SELECT run_id, started_at_ms, ended_at_ms, status, hero, game_mode, victories
                FROM runs WHERE started_at_ms < ? AND COALESCE(ended_at_ms, last_seen_at_ms) >= ?""", (z, a)):
                runs[row["run_id"]] = dict(row)
            sources["bpp"] = bpp_choices.extract(db, a, z)
        if args.companion.is_file():
            db = connect(stack, args.companion)
            sources["companion"] = companion_choices.extract(db, a, z)
            nested_companion = companion_choices.extract_nested(db, a, z, catalog)
    if not sources:
        parser.error("Neither history database was found; specify --bpp or --companion")
    records, agreement = merge(sources.get("companion", {}).get("records", []),
                               sources.get("bpp", {}).get("records", []))
    nested_bpp = [r for r in sources.get("bpp", {}).get("records", [])
                  if r.get("is_route") is False and r.get("confirmed") and
                  any(catalog.get(o["template_id"], {}).get("is_shop") for o in r["offers"])]
    nested, nested_agreement = merge(nested_companion["records"], nested_bpp, nested=True)
    pages, day_rows, shop_rows = summarize(records, catalog, "map")
    subpages, _, second_shops = summarize(nested, catalog, "nested")
    data = {"start": local_time(a), "end_exclusive": local_time(z), "runs": runs,
            "databases": {k: str(getattr(args, k)) for k in sources},
            "crosscheck": agreement, "diagnostics": {k: v["diagnostics"] for k, v in sources.items()},
            "nested_crosscheck": nested_agreement, "nested_diagnostics": nested_companion["diagnostics"],
            "days": day_rows, "shops": shop_rows, "nested_shops": second_shops, "pages": pages + subpages}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if args.html:
        from render_report import render
        render(data, args.html)
    if not args.out and not args.html:
        print(json.dumps({k:v for k,v in data.items() if k not in ("runs","pages","diagnostics")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
