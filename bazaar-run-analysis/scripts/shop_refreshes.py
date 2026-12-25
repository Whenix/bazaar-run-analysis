"""Audit paid merchant rerolls in the exact time window and settled core cohorts of review_cores.py."""

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path

from bpp_choices import _unpack, msgpack
from encounter_catalog import load_catalog
from review_shops import ROAMING, connect, default_bpp, local_time


def _ms(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _companion_batches(conn, rid):
    # Require a positive wallet difference across the actual reroll. A card purchase,
    # sale or another selection inserted between those two snapshots invalidates the pair.
    rows = conn.execute("""
        SELECT type, timestampUtc, json_extract(payloadJson,'$.Day'), json_extract(payloadJson,'$.Hour'),
               json_extract(payloadJson,'$.Board.gold'), json_extract(payloadJson,'$.Context'),
               json_extract(payloadJson,'$.Board.currentEncounterId'), json_extract(payloadJson,'$.Options')
        FROM events WHERE runId=? AND type IN ('Selected','OptionsPresented','Sold','Rerolled')
        ORDER BY seq,id""", (rid,))
    previous = current = None
    for after in rows:
        if previous is not None and current[0] == "Rerolled" and after[0] == "OptionsPresented":
            day, hour = current[2:4]
            before_gold, after_gold = previous[4], after[4]
            if (after[5] == "EncounterState" and previous[2:4] == after[2:4] == (day, hour)
                    and before_gold is not None and after_gold is not None and before_gold > after_gold):
                offers = json.loads(after[7] or "[]")
                if offers and all(o.get("Kind") in ("Item", "Skill") and o.get("InstanceId") for o in offers):
                    yield (_ms(current[1]), day, hour, after[6], [o["InstanceId"] for o in offers],
                           before_gold - after_gold, before_gold, after_gold)
        previous, current = current, after


def _bpp_batches(conn, rid, diagnostics):
    rows = conn.execute("""
        SELECT seq,ts_at_ms,kind,payload_json FROM run_events
        WHERE run_id=? AND kind IN ('stream_command','stream_message') ORDER BY seq""", (rid,))
    previous = None
    pending = {}
    for seq, ts_ms, kind, raw in rows:
        try:
            payload = json.loads(raw)
            if kind == "stream_command":
                if payload.get("command") == "SendReRollSelection" and previous is not None:
                    pending[seq] = (ts_ms, previous)
                continue
            packet = _unpack(payload["message"])
            if packet[0] == 4:
                previous = None
                pending.clear()
            if packet[0] != 3:
                continue
            update = packet[1][0]
            after = update[5]
            linked = pending.get(payload.get("responds_to_seq"))
            previous = after
            if not linked:
                continue
            at, before = linked
            fresh = after[4] or []
            if (before[0] != 2 or after[0] != 2 or before[1] != after[1] or not fresh
                    or not set(fresh).isdisjoint(before[4] or [])
                    or not all(i.startswith(("itm_", "skl_")) for i in fresh)):
                continue
            # The successful confirmation and replaced stock establish a reroll. The
            # precommand price is explicit. Earlier wallet deltas may predate an income award.
            cost = before[2]
            if type(cost) is int and cost > 0:
                side, attrs = update[1]
                gold_after = attrs.get(4) if side == 0 else None
                yield at, update[4][0], update[4][1], after[1], fresh, cost, None, gold_after
            del pending[payload["responds_to_seq"]]
        except (ValueError, TypeError, IndexError, KeyError, msgpack.UnpackException):
            previous = None
            pending.clear()
            diagnostics["unreadable_stream_events"] += 1


def extract(core_data, catalog, *, bpp=None, companion=None):
    """Return rows and a reconciled summary. Callers own the read-only SQLite connections.

    Empty means no confirmed selection of *this new stock*, including purchases merged
    into an existing item. Historical offers, free rerolls, and rerolls of destinations
    are outside this measure. The core report supplies matched inventory selections.
    """
    if bpp is None and companion is None:
        raise ValueError("A Companion or BazaarPlusPlus database is required")
    a, z = map(_ms, (core_data["start"], core_data["end_exclusive"]))
    runs = {rid: r for rid, r in core_data["runs"].items() if r.get("core") and r["status"] == "completed"}
    purchases, direct, route_hours = {}, set(), set()
    for page in core_data["pages"]:
        rid, choice = page["run_id"], page.get("chosen")
        if rid not in runs or not choice:
            continue
        if page["scope"] in ("item", "skill"):
            purchases[rid, choice["id"]] = page
        elif page["scope"] == "map":
            slot = (rid, page["day"], page["hour"])
            route_hours.add(slot)
            direct.add((*slot, choice["template_id"]))
    batches, conflicts = {}, set()
    diagnostics = Counter()
    for rid, run in runs.items():
        sources = []
        if companion is not None:
            sources.append(("Companion", _companion_batches(companion, rid)))
        if bpp is not None:
            sources.append(("BPP", _bpp_batches(bpp, rid, diagnostics)))
        for source, batches_for_source in sources:
            for at, day, hour, host, ids, cost, before, after in batches_for_source:
                merchant = catalog.get(host) or {}
                if not (a <= at < z and merchant.get("is_shop")):
                    continue
                key = (rid, tuple(sorted(ids)))
                if key in conflicts:
                    continue
                old = batches.get(key)
                if old is not None:
                    if (old["day"], old["hour"], old["template_id"], old["cost"]) != (day, hour, host, cost):
                        diagnostics["conflicting_stock_batches"] += 1
                        conflicts.add(key)
                        del batches[key]
                        continue
                    if old["source"] != source:
                        source_label = "双源"
                        before, after = old["gold_before"], old["gold_after"]
                    else:
                        continue
                else:
                    source_label = source
                # Instance IDs belong to this run and to one stock generation. This also
                # handles a recorder writing its click notification slightly out of order.
                taken = [purchases[rid, i]["chosen"] for i in key[1] if (rid, i) in purchases]
                slot = (rid, day, hour)
                batches[key] = {
                    "run_id": rid, "day": day, "hour": hour, "time": local_time(at), "ts_ms": at,
                    "merchant": merchant["name"], "template_id": host, "cost": cost, "empty": not taken,
                    "items": [o["name"] for o in taken], "item_ids": [o["id"] for o in taken],
                    "source": source_label, "direct": ((*slot, host) in direct) if slot in route_hours else None,
                    "gold_before": before, "gold_after": after,
                    "evidence": "成功刷新回执及刷新按钮标价" if source_label == "BPP" else "相邻金币快照与Rerolled事件",
                    "core": run["core"], "victories": run["victories"],
                }
    rows = sorted(batches.values(), key=lambda r: (r["ts_ms"], r["run_id"]))
    summary = {
        "start": core_data["start"], "end_exclusive": core_data["end_exclusive"], "runs": len(runs),
        "events": len(rows), "total_cost": sum(r["cost"] for r in rows),
        "empty": sum(r["empty"] for r in rows), "cost_empty": sum(r["cost"] for r in rows if r["empty"]),
        "by_source": dict(Counter(r["source"] for r in rows)),
    }
    return {"rows": rows, "summary": summary, "diagnostics": dict(diagnostics)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-json", type=Path, required=True, help="Full JSON produced by review_cores.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bpp", type=Path, default=default_bpp())
    parser.add_argument("--companion", type=Path, default=ROAMING / "BazaarDBCompanion/history.db")
    parser.add_argument("--cache", type=Path, help="Override the game's prod/cache directory")
    args = parser.parse_args()
    core = json.loads(args.core_json.read_bytes())
    catalog = load_catalog(args.cache)
    with ExitStack() as stack:
        bpp = connect(stack, args.bpp) if args.bpp.is_file() else None
        companion = connect(stack, args.companion) if args.companion.is_file() else None
        data = extract(core, catalog, bpp=bpp, companion=companion)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
