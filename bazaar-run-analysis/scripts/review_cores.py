"""Compare Dooley decisions by the observed level-three core pick, using local histories."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path

import bpp_choices
import companion_choices
from bpp_cores import bpp_core_picks
from companion_card_choices import companion_card_choices, companion_offer_pages
from core_picks import INITIALIZATION_TEMPLATE, companion_core_picks
from encounter_catalog import load_catalog
from review_shops import SHANGHAI, ROAMING, connect, default_bpp, local_time, merge, normalize


def join_picks(runs, primary, secondary, cutoff, catalog):
    for rid, run in runs.items():
        one = primary.get(rid)
        two = secondary.get(rid)
        if one and one["ts_ms"] >= cutoff:
            one = None
        if two and (two.get("ts_ms") or 0) >= cutoff:
            two = None
        direct = two if two and two["evidence_type"] == "direct" and two.get("level") == 3 else None
        conflict = bool(one and direct and one["template_id"] != direct["template_id"])
        pick = None if conflict else one or direct
        run.update(core=None, core_source=None, core_evidence=None, core_pick_ms=None,
                   core_day=None, core_hour=None, core_options=[])
        if pick:
            run.update(core=pick["name"], core_source="双源" if (one and direct) else pick["source"],
                       core_evidence="等级 3 的核心初始化选项与实际选中实例匹配",
                       core_pick_ms=pick["ts_ms"], core_day=pick["day"], core_hour=pick["hour"],
                       core_id=pick["template_id"], core_instance=pick.get("id") or pick.get("instance_id"),
                       core_options=[(o.get("name") or o.get("template_id")) if isinstance(o,dict)
                                     else catalog.get(o,{}).get("name",o) for o in pick.get("offers", [])])
        elif conflict:
            run["core_evidence"] = "两份直接选择记录不一致，归入未确认。"
        elif two and two.get("name"):
            run["core_evidence"] = f"缺少直接选择记录。战前快照见到{two['name']}，未据此归入核心组。"
        else:
            run["core_evidence"] = "缺少可确认的等级 3 核心选择。"


def join_cards(companion, bpp):
    """Prefer the authoritative live stock for a matched BPP purchase."""
    by_key = {}
    for record in companion:
        chosen = record["chosen"]
        by_key[(record["run_id"], chosen["id"])] = dict(record, source="Companion")
    for record in bpp:
        choice = record.get("chosen")
        if (not choice or not record.get("confirmed") or record.get("is_route") is not False or
                choice.get("type") not in {"item", "skill", "step", "encounter", "pedestal"}):
            continue
        key = (record["run_id"], choice["id"])
        prior = by_key.get(key)
        if prior and prior["chosen"]["template_id"] != choice["template_id"]:
            raise ValueError("Conflicting item template in the same selection")
        if not any(o["id"] == choice["id"] for o in record["offers"]):
            continue
        by_key[key] = dict(record, source="双源" if prior else "BPP",
                           context=(prior or {}).get("context") or {2:"Encounter",5:"LevelUp",6:"Loot"}.get(record.get("game_state"), "其他"))
    return list(by_key.values())


def read_battles(db, runs, a, z):
    result = defaultdict(list)
    for r in db.execute("""SELECT run_id,day,result,recorded_at_ms FROM battles WHERE source='LOCAL'
            AND combat_kind='PVPCombat' AND recorded_at_ms>=? AND recorded_at_ms<? ORDER BY recorded_at_ms""", (a,z)):
        if r["run_id"] in runs:
            result[(r["run_id"],r["day"])].append(dict(r))
    return result


def decisions(records, cards, runs, catalog, battles):
    pages = []
    for scope, iterable in [("map", records), ("card", cards)]:
        for r in iterable:
            key = r["run_id"]
            choice = r.get("chosen")
            if key not in runs or not choice or r.get("day") is None:
                continue
            started = r["ts_ms"]
            chosen = normalize(choice, catalog)
            known = runs[key].get("core_pick_ms")
            # The selection of the core itself is the grouping criterion, never evidence of later play.
            if scope == "card" and (choice.get("template_id") == INITIALIZATION_TEMPLATE or
                                    (known and choice["id"] == runs[key].get("core_instance"))):
                continue
            offers = [normalize(o,catalog) for o in r["offers"]]
            following = [b for b in battles.get((key,r["day"]), []) if b["recorded_at_ms"] >= started]
            kind = scope
            if scope == "card":
                kind = chosen["type"] if chosen["type"] in {"item","skill"} else (
                    "upgrade" if r.get("context") == "LevelUp" else "inside")
            page = {"time":local_time(started),"ts_ms":started,"run_id":key,"day":r["day"],"hour":r.get("hour"),
                    "source":r["source"],"scope":kind,"context":r.get("context"),
                    "status":"selected","after_core":(started > known if known else None),
                    "pvp_result":following[0]["result"] if following else None,
                    "chosen":chosen,"offers":offers,"single_option":len(offers)==1}
            pages.append(page)
    return sorted(pages, key=lambda p:p["ts_ms"])


def collect(start, end, as_of, bpp_path, companion_path, cache=None):
    a = int(datetime.combine(start,time.min,SHANGHAI).timestamp()*1000)
    end_utc = min(as_of, datetime.combine(end+timedelta(days=1),time.min,SHANGHAI), datetime.now(SHANGHAI))
    z = int(end_utc.timestamp()*1000)
    if z <= a:
        raise ValueError("The time window is empty")
    catalog = load_catalog(cache) if cache else load_catalog()
    companion_maps, companion_cards, companion_picks, card_diag = [], [], {}, {}
    inventory, stock_diag = [], {}
    with ExitStack() as stack:
        db = connect(stack,bpp_path)
        rows = db.execute("""SELECT run_id,hero,game_mode,started_at_ms,ended_at_ms,status,victories,losses,final_day
                FROM runs WHERE hero='Dooley' AND started_at_ms<? AND COALESCE(ended_at_ms,last_seen_at_ms)>=?
                ORDER BY started_at_ms""", (z,a))
        runs = {r["run_id"]:dict(r) for r in rows}
        for run in runs.values():
            if run["ended_at_ms"] is not None and run["ended_at_ms"] >= z:
                run.update(status="active", ended_at_ms=None, victories=None, losses=None, final_day=None)
        raw = bpp_choices.extract(db,a,z)
        stream = [r for r in raw["records"] if r["run_id"] in runs]
        if companion_path.is_file():
            comp = connect(stack,companion_path)
            companion_maps = [r for r in companion_choices.extract(comp,a,z)["records"] if r["run_id"] in runs]
            companion_cards = companion_card_choices(comp,runs,a,z,diagnostics=card_diag,include_event_steps=True)
            inventory = companion_offer_pages(comp,runs,a,z,diagnostics=stock_diag)
            companion_picks = companion_core_picks(comp,catalog,runs)
        # For runs that cross the start boundary, the level-three pick can precede the report's first decision.
        earliest = min((r["started_at_ms"] for r in runs.values()),default=a)
        core_stream = bpp_choices.extract(db,earliest,z)["records"] if earliest < a else stream
        bpp_picks = bpp_core_picks(db,catalog,runs,records=core_stream)
        join_picks(runs,companion_picks,bpp_picks,z,catalog)
        battles = read_battles(db,runs,a,z)
        maps, agreement = merge(companion_maps,stream)
        cards = join_cards(companion_cards,stream)
        pages = decisions(maps,cards,runs,catalog,battles)
    stock_pages = []
    for r in inventory:
        run = runs[r["run_id"]]
        if not r["evaluable"] or any(o["id"] == run.get("core_instance") for o in r["offers"]):
            continue
        row = {k:r[k] for k in ("run_id","day","hour","ts_ms","selected_ids","context")}
        row["after_core"] = r["ts_ms"] > run["core_pick_ms"] if run["core_pick_ms"] else None
        row["offers"] = [{k:v for k,v in normalize(o,catalog).items() if k in {"id","name","type"}}
                         for o in r["offers"] if o["type"] in ("Item","Skill")]
        stock_pages.append(row)
    return {"start":local_time(a),"end_exclusive":local_time(z),"runs":runs,"pages":pages,
            "stock_pages":stock_pages,"stock_diagnostics":stock_diag,
            "card_diagnostics":card_diag,"map_crosscheck":agreement,
            "pvp_battles":sum(len(v) for v in battles.values()),"findings":[]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    parser.add_argument("--bpp",type=Path,default=default_bpp())
    parser.add_argument("--companion",type=Path,default=ROAMING/"BazaarDBCompanion/history.db")
    parser.add_argument("--cache",type=Path)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--html",type=Path)
    parser.add_argument("--findings",type=Path,help="Optional analyst-reviewed findings JSON for this window")
    args = parser.parse_args()
    when = args.as_of or datetime.now(SHANGHAI)
    if when.tzinfo is None:
        when = when.replace(tzinfo=SHANGHAI)
    data = collect(args.start,args.end,when,args.bpp,args.companion,args.cache)
    if args.findings:
        findings = json.loads(args.findings.read_text(encoding="utf-8-sig"))
        if findings["start"] != data["start"] or findings["end_exclusive"] != data["end_exclusive"]:
            raise ValueError("The findings were prepared for a different window")
        data["findings"] = findings["findings"]
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
    if args.html:
        from core_report import render
        render(data,args.html)
    if not args.out and not args.html:
        print(Counter((r.get("core"), r["status"]) for r in data["runs"].values()))


if __name__ == "__main__":
    main()
