"""Read recorded PvE battles and join their verified map choices and loot receipts."""

from collections import defaultdict
import json

from companion_card_choices import _milliseconds


def read_fights(db, run_id, schema, cutoff_ms, catalog):
    """Return (fights, unreadable rows) for the run, before the exclusive cutoff."""
    legacy = schema == "legacy"
    clock = "ts_utc" if legacy else "ts_at_ms"
    if legacy and not db.execute("SELECT 1 FROM sqlite_master WHERE name='run_events' AND type='table'").fetchone():
        return [], 0
    where = "" if legacy else " AND ts_at_ms<?"
    params = (run_id,) if legacy else (run_id, cutoff_ms)
    rows = db.execute(
        f"SELECT seq,{clock},payload_json FROM run_events WHERE run_id=? "
        f"AND kind='pve_combat_recorded'{where} ORDER BY seq", params,
    )
    fights = []
    unreadable = 0
    for seq, stamp, raw in rows:
        try:
            ts = _milliseconds(stamp) if legacy else stamp
            if ts >= cutoff_ms:
                continue
            battle = json.loads(raw)
            tid, day, hour = battle["encounter_id"], battle["day"], battle["hour"]
            if not tid or type(day) is not int or type(hour) is not int:
                raise ValueError("missing encounter or clock")
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            unreadable += 1
            continue
        winner, loser = battle.get("winner"), battle.get("loser")
        result = {"Player": "胜", "Opponent": "负", "Draw": "平"}.get(winner, "未确认")
        expected_loser = {"Player": "Opponent", "Opponent": "Player", "Draw": "Draw"}.get(winner)
        if loser is not None and loser != expected_loser:
            result = "未确认"
        fight = dict(seq=seq, ts_ms=ts, tid=tid, day=day, hour=hour, result=result,
                     name=catalog.get(tid, {}).get("name") or tid,
                     source="未确认", route=None, loot=[])
        for metric in ("gold", "xp"):
            hit = battle.get(metric + "_thresholds_hit")
            limits = battle.get("opponent_health_thresholds_for_" + metric)
            fight[metric] = hit if type(hit) is int and hit >= 0 else None
            fight[metric + "_max"] = len(limits) if isinstance(limits, list) else None
        fights.append(fight)
    return fights, unreadable


def join_evidence(fights, routes, loot, catalog):
    """Mutate one run's fights. Loot must come from an acknowledged LootState selection."""
    outer = defaultdict(list)
    for row in routes:
        if row["scope"] == "map":
            outer[row["day"], row["hour"]].append(row)
    by_encounter = defaultdict(list)
    for fight in fights:
        slot = (fight["day"], fight["hour"])
        page = outer[slot]
        if len(page) == 1:
            route = page[0]
            if route["tid"] == fight["tid"]:
                fight["source"] = "地图直选" if route["voluntary"] else "地图单选"
            elif catalog.get(route["tid"], {}).get("type") == "event":
                fight["source"] = "事件内"
            if fight["source"] != "未确认":
                fight["route"] = route["name"]
        by_encounter[(*slot, fight["tid"])].append(fight)
    for pick in loot:
        matches = by_encounter[pick["day"], pick["hour"], pick["host"]]
        if len(matches) == 1 and pick["ts_ms"] >= matches[0]["ts_ms"]:
            matches[0]["loot"].append({k: pick[k] for k in ("iid", "tid", "name", "kind")})
