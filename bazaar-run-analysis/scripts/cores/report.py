"""Create a single-file offline report of Dooley's ten-win runs through a Shanghai date."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import card_art
import cohort
import evidence
from screen_boards import board_image


def item_rank(group, own):
    rows = group["copies"]
    def runs_where(predicate):
        return len({r["run_id"] for r in rows if predicate(r)})
    return (group["tid"] == own,
            -runs_where(lambda r: r["strong"] and r["continuous"] is True),
            -runs_where(lambda r: r["strong"]),
            -runs_where(lambda r: r["final"] and not r["visual_only"]),
            -runs_where(lambda r: r["visual_only"]),
            -runs_where(lambda r: r["observed_continuous"]),
            -sum(len(r["board_days"]) for r in rows),
            group["name"], group["tid"])


def summarize(data, ev, *, by_final=None, core_ids=None):
    runs = data["runs"]
    labels = by_final if by_final is not None else {
        rid: ("无核" if r["core_kind"] == "final_coreless" else r["core"]) for rid, r in runs.items()}
    counts = Counter(labels.values())
    names = list(dict.fromkeys([*counts, *data["cores"].values(), "无核"]))
    names.sort(key=lambda n: (not counts[n], -counts[n], n != "无核", n))
    columns = {n: {"name": n, "runs": [], "items": {}, "routes": {}, "shown": {}} for n in names}
    monster_pages = defaultdict(list)
    if by_final is None:
        for page in ev["routes"]:
            if page["scope"] == "map" and page.get("monster_offers"):
                monster_pages[page["run_id"]].append({k: page[k] for k in
                    ("day", "hour", "name", "offers", "monster_offers", "voluntary")})
    for rid, r in sorted(runs.items(), key=lambda kv: kv[1]["ended_at_ms"]):
        local = datetime.fromtimestamp(r["ended_at_ms"] / 1000, timezone(timedelta(hours=8)))
        run = {
            "id": rid, "ended": local.strftime("%Y-%m-%d %H:%M"), "kind": r["core_kind"],
            "proof": r["core_evidence"], **ev["coverage"][rid]}
        if by_final is None:
            run["monster_fights"] = ev.get("monster_fights", {}).get(rid, [])
            run["monster_pages"] = monster_pages[rid]
        if by_final is None and r.get("reviewed_board") and r.get("screenshot_only"):
            run["screen"] = board_image(r["reviewed_board"])
        columns[labels[rid]]["runs"].append(run)
    route_index = {(r["run_id"], r["iid"]): r for r in ev["routes"]}
    route_goods = defaultdict(list)
    for obj in ev["items"]:
        rid, tid = obj["run_id"], obj["tid"]
        col = columns[labels[rid]]
        group = col["items"].setdefault(tid, {"tid": tid, "name": obj["name"], "copies": []})
        route = route_index.get((rid, obj["route_iid"]))
        parent = route_index.get((rid, route["parent_iid"])) if route else None
        row = {k: obj.get(k) for k in ("run_id", "iid", "day", "source", "picked", "day_bound",
               "first_board_day", "board_days", "first_owned_day", "first_stash_day", "stash_days",
               "visual_only", "image_day", "socket", "stash_source", "stash_observations", "price",
               "source_description",
               "final", "continuous", "observed_continuous", "merged_into")}
        row["route"] = " → ".join(r["name"] for r in (parent, route) if r)
        row["strong"] = bool(route and (route["voluntary"] or (parent and parent["voluntary"]))
                             and obj["source"] and obj["day"] and obj["picked"] is True and obj["final"] is True)
        for visit in (parent, route):
            if visit:
                route_goods[rid, visit["iid"]].append((row, obj["name"]))
        group["copies"].append(row)
    for page in ev["routes"]:
        if not page["voluntary"]:
            continue
        rid = page["run_id"]
        groups = columns[labels[rid]]["routes"]
        for name in dict.fromkeys(page["offers"]):
            key = (page["scope"], name)
            g = groups.setdefault(key, dict(scope=page["scope"], name=name, seen=0, visits=[], goods=[]))
            g["seen"] += 1
            if name == page["name"]:
                g["description"] = page.get("description")
                g["visits"].append([rid, page["day"]])
                for row, item_name in route_goods[rid, page["iid"]]:
                    if row["strong"]:
                        g["goods"].append(item_name)
    for page in ev.get("unconfirmed_pages", []):
        rid = page["run_id"]
        offers = list(dict.fromkeys(page["offers"]))
        shown = columns[labels[rid]]["shown"]
        for name in offers:
            shown.setdefault(name, []).append([rid, page["day"], offers])
    for col in columns.values():
        own = next((r["core_id"] for r in runs.values()
                    if r["core"] == col["name"] and r["core_id"]), None)
        if by_final is not None:
            own = next((tid for tid, name in core_ids.items() if name == col["name"]), None)
        col["own"] = own
        col["items"] = sorted(col["items"].values(), key=lambda g: item_rank(g, own))
        col["routes"] = sorted(col["routes"].values(),
                               key=lambda g: (-len(g["goods"]), -len(g["visits"]), -g["seen"], g["name"]))
        col["shown"] = sorted(col["shown"].items(), key=lambda pair: (-len(pair[1]), pair[0]))
    return list(columns.values())


def final_groups(data, ev, cols, core_ids):
    seen = defaultdict(set)
    for item in ev["items"]:
        if item["final"] and item["tid"] in core_ids:
            seen[item["run_id"]].add(core_ids[item["tid"]])
    labels = {}
    for rid, cov in ev["coverage"].items():
        if cov["final_board"] or cov.get("visual_complete"):
            labels[rid] = "＋".join(sorted(seen[rid])) or "无核"
        else:
            labels[rid] = "终战阵容未确认"
    groups = summarize(data, ev, by_final=labels, core_ids=core_ids)
    pool = {(r["run_id"], r["iid"]): index for index, r in enumerate(
        r for col in cols for g in col["items"] for r in g["copies"])}
    for col in groups:
        col["runs"] = [r["id"] for r in col["runs"]]
        for g in col["items"]:
            g["copies"] = [pool[r["run_id"], r["iid"]] for r in g["copies"]]
    return groups


def generate(end, output, bpp=None, companion=None, legacy=None, cache=None, game_dir=None, *, start=None, as_of=None):
    if start and start > end:
        raise ValueError("起始日须早于或等于截止日")
    zone = timezone(timedelta(hours=8))
    now = datetime.now(zone) if as_of is None else as_of
    if now.tzinfo is None:
        raise ValueError("--as-of 需要时区，例如 2026-12-04T21:04:06+08:00")
    data = cohort.collect(end, bpp, companion, legacy, cache, start=start, as_of=now)
    ev = evidence.collect(data, cache=cache)
    cols = summarize(data, ev)
    final_cols = final_groups(data, ev, cols, card_art.core_templates(cache=cache))
    tids = {i["tid"] for i in ev["items"]}
    art = card_art.load_art(tids, cache=cache, game_dir=game_dir)
    stop = datetime.fromtimestamp(data["cutoff_ms"] / 1000, zone)
    until = stop.strftime("%Y-%m-%d %H:%M:%S") if stop.date() <= end else end.isoformat()
    sources = [{key: row[key] for key in ("name", "exists", "eligible_completed", "wins")}
               for row in data["sources"] if row["eligible_completed"] or row["wins"] or not row["exists"]]
    report = dict(start=start.isoformat() if start else None, end=until, columns=cols, final_columns=final_cols,
                  art=art, templates=len(tids),
                  pending_pages=len(ev.get("unconfirmed_pages", [])), sources=sources,
                  index_only=data.get("upload_index_only", []), conflicts=data.get("conflicts", []))
    text = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    payload = json.dumps(report, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    output = Path(output).resolve()
    from dashboard import public_topic
    if public_topic(output, text.replace("{{REPORT_DATA}}", payload)):
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf-8") as f:
        path = Path(f.name)
        try:
            f.write(text.replace("{{REPORT_DATA}}", payload))
        except BaseException:
            f.close()
            path.unlink(missing_ok=True)
            raise
    try:
        path.replace(output)
    finally:
        path.unlink(missing_ok=True)
    print(f"{output} | {len(data['runs'])} 局，{len(tids)} 种物品，{len(art)} 张卡图")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, help="包含的首个上海结算日期")
    parser.add_argument("--end", required=True, type=date.fromisoformat, help="包含当天，按上海结算时间")
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="查询时刻，ISO 8601，须含时区")
    parser.add_argument("--html", required=True, type=Path)
    for key in ("bpp", "companion", "legacy", "cache", "game-dir"):
        parser.add_argument("--" + key, type=Path)
    args = parser.parse_args()
    generate(args.end, args.html, args.bpp, args.companion, args.legacy, args.cache, args.game_dir,
             start=args.start, as_of=args.as_of)
