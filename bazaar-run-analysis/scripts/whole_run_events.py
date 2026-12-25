"""Compare complete Dooley runs when an event was offered, grouped by level-three core."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def page_key(page):
    return (page["chosen"]["id"], frozenset(o.get("id") for o in page["offers"]))


def group_stats(records):
    wins = [r["victories"] for r in records]
    return {
        "runs": len(records), "ten": wins.count(10), "victories": wins,
        "victory_total": sum(wins), "encounters": sum(r["encounters"] for r in records),
        "selected": sum(r["selected"] for r in records),
        "multiple_visits": sum(r["selected"] >= 2 for r in records),
        "repeat_picks": sum(max(0, r["selected"] - 1) for r in records),
        "independent_run_ids": [r["run"] for r in records],
    }


def split(records, field):
    yes = [r for r in records if r[field]]
    no = [r for r in records if not r[field]]
    return group_stats(yes), group_stats(no)


def summarize_event(histories, runs, core_runs, intervals):
    records = []
    daily = defaultdict(lambda: defaultdict(list))
    templates = set()
    for rid, visits in histories.items():
        r = runs[rid]
        visits.sort(key=lambda v: (v["day"], v["hour"]))
        picks = [v for v in visits if v["selected"]]
        records.append({
            "run": rid, "victories": r["victories"], "final_day": r["final_day"],
            "encounters": len(visits), "selected": len(picks),
            "first": visits[0], "first_selected": visits[0]["selected"],
            "first_pick": picks[0] if picks else None, "opportunities": visits,
        })
        for v in visits:
            templates.update(v["template_ids"])
            daily[v["day"]][rid].append(v)

    ever, never = split(records, "selected")
    first_yes, first_no = split(records, "first_selected")
    stages = {}
    for lo, hi in intervals:
        subset = []
        for r in records:
            visits = [v for v in r["opportunities"] if v["day"] >= lo and (hi is None or v["day"] <= hi)]
            if visits:
                subset.append(dict(r, encounters=len(visits), selected=sum(v["selected"] for v in visits)))
        picked, missed = split(subset, "selected")
        stages[f"D{lo}-D{hi}" if hi is not None else f"D{lo}+"] = {"ever": picked, "never": missed}

    by_day = {}
    for day, present in sorted(daily.items()):
        groups = {}
        for label, ten in (("ten", True), ("below_ten", False)):
            seen = [visits for rid, visits in present.items() if (runs[rid]["victories"] == 10) == ten]
            groups[label] = {
                "reached": sum((r["victories"] == 10) == ten and r["final_day"] >= day for r in core_runs),
                "offered_runs": len(seen), "selected_runs": sum(any(v["selected"] for v in visits) for visits in seen),
                "encounters": sum(map(len, seen)), "selected": sum(v["selected"] for visits in seen for v in visits),
            }
        by_day[day] = groups

    return {
        "template_ids": sorted(templates), "ever": ever, "never": never,
        "first_selected": first_yes, "first_skipped": first_no,
        "first_skipped_then_selected": sum(not r["first_selected"] and bool(r["selected"]) for r in records),
        "stage_regrouped": stages, "daily_by_final_outcome": by_day, "records": records,
    }


def analyze(data):
    runs = {rid: r for rid, r in data["runs"].items()
            if r.get("status") == "completed" and r.get("core") and r.get("victories") is not None}
    slots = defaultdict(dict)
    conflicts = set()
    for p in data["pages"]:
        rid = p["run_id"]
        if rid not in runs or p.get("scope") != "map" or p.get("status") != "selected":
            continue
        choice = p.get("chosen") or {}
        offers = p.get("offers") or []
        if not choice.get("id") or not any(o.get("id") == choice["id"] for o in offers):
            continue
        slot = (p.get("day"), p.get("hour"))
        old = slots[rid].get(slot)
        if old is not None and page_key(old) != page_key(p):
            conflicts.add(rid)
        slots[rid][slot] = p

    excluded = {}
    by_core = defaultdict(list)
    events = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    page_counts = Counter()
    for rid, r in runs.items():
        days = r.get("final_day")
        if not isinstance(days, int) or days < 1:
            excluded[rid] = "missing final day"
            continue
        expected = {(d, hour) for d in range(1, days + 1) for hour in range(1, 7)}
        if rid in conflicts or set(slots[rid]) != expected:
            excluded[rid] = "conflicting or incomplete map slots"
            continue
        core = r["core"]
        by_core[core].append(r)
        for (day, hour), p in slots[rid].items():
            chosen, offers = p["chosen"], p["offers"]
            if p.get("single_option") or len({o["id"] for o in offers if o.get("id")}) < 2:
                continue
            names = defaultdict(list)
            for o in offers:
                if o.get("type") == "event":
                    names[o.get("name") or o["template_id"]].append(o)
            page_counts[core] += bool(names)
            for name, options in names.items():
                events[core][name][rid].append({
                    "day": day, "hour": hour, "ts_ms": p.get("ts_ms"),
                    "selected": any(o["id"] == chosen["id"] for o in options),
                    "went_to": chosen.get("name") or chosen["template_id"],
                    "template_ids": sorted({o["template_id"] for o in options}),
                })

    result, supported, common_last = {}, {}, {}
    for core, group in sorted(by_core.items()):
        common_last[core] = min(r["final_day"] for r in group)
        intervals = [(1, common_last[core]), (1, 3), (4, 7), (8, 12), (13, None)]
        result[core] = {name: summarize_event(history, runs, group, intervals)
                        for name, history in sorted(events[core].items())}
        supported[core] = [name for name, row in result[core].items()
                           if min(row["ever"]["runs"], row["never"]["runs"]) >= 2]
    return {
        "meta": {"start": data.get("start"), "end_exclusive": data.get("end_exclusive"),
                 "core_runs": {core: len(group) for core, group in by_core.items()},
                 "common_last_day": common_last, "event_map_pages": dict(page_counts),
                 "excluded_incomplete_runs": excluded, "events_with_both_groups_at_least_two": supported},
        "cores": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-json", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = analyze(json.loads(args.core_json.read_text(encoding="utf-8-sig")))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
