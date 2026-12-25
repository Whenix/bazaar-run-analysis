"""Read the map and combat loadouts for one local Bazaar run."""

import argparse
from collections import defaultdict, deque
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
from math import isfinite
import sys

from paths import ANALYSIS_SCRIPTS

sys.path.append(str(ANALYSIS_SCRIPTS))
import bpp_choices
import companion_choices
from combat_items import TICKS_PER_SECOND, decode_combat, read_replay
from daily_combat import measure
from day_boards import replay_stash
from encounter_catalog import load_catalog
from web_replays import REPLAY_ERRORS, read_web_replays as _web_replays
from event_steps import attach_steps, companion_steps
from paths import WEB_BPP, bpp_for_run, page_route
from review_shops import ROAMING, SHANGHAI, connect, default_bpp, merge, normalize

COMPANION = ROAMING / "BazaarDBCompanion/history.db"
HEROES = {"Dooley": "杜利", "Vanessa": "凡妮莎", "Pygmalien": "皮格马利翁",
          "Mak": "马克", "Stelle": "斯黛尔", "Jules": "朱尔斯", "Karnok": "卡尔诺克"}


def _db(stack, path):
    return connect(stack, path) if path.is_file() else None


def _stamp(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def list_runs(limit=12, *, bpp=None, companion=COMPANION):
    """Most recent local runs; paired sources appear once."""
    runs = {}
    with ExitStack() as stack:
        comp = _db(stack, Path(companion))
        if comp:
            for row in comp.execute("""
                SELECT COALESCE(NULLIF(realRunId,''),id),startedUtc,hero,victories,endedUtc
                FROM runs ORDER BY startedUtc DESC LIMIT ?
            """, (limit,)):
                rid, start, hero, wins, ended = row
                runs[rid] = (_stamp(start), hero, wins, bool(ended))
        sources = (WEB_BPP, default_bpp()) if bpp is None else (Path(bpp),)
        for path in sources:
            db = _db(stack, path)
            if db is None:
                continue
            for rid, start, hero, wins, status in db.execute("""
                SELECT run_id,started_at_ms,hero,victories,status FROM runs
                ORDER BY started_at_ms DESC LIMIT ?
            """, (limit,)):
                runs[rid] = (start, hero, wins, status == "completed")
    return [dict(id=rid, start=datetime.fromtimestamp(stamp / 1000, SHANGHAI).strftime("%Y-%m-%d %H:%M"),
                 hero=hero, wins=wins, completed=ended)
            for rid, (stamp, hero, wins, ended) in sorted(runs.items(), key=lambda p: p[1][0], reverse=True)[:limit]]


def _items(raw, catalog):
    if not isinstance(raw, list):
        return None
    cards = []
    for card in raw:
        if card.get("type") != "Item":
            continue
        tid = card.get("templateId") or card.get("template_id")
        iid = card.get("instanceId") or card.get("instance_id")
        socket = str(card.get("socketId") or card.get("socket") or "").rsplit("_", 1)[-1]
        slot = int(socket) if socket.isdigit() else None
        cards.append({
            "id": iid, "tid": tid, "name": catalog.get(tid, {}).get("name") or card.get("name") or tid or "未识别道具",
            "slot": slot, "span": {"Small": 1, "Medium": 2, "Large": 3}.get(card.get("size")),
            "tier": card.get("tier"),
            **({"enchant": card["enchant"]} if card.get("enchant") else {}),
        })
    return sorted(cards, key=lambda card: card["slot"] if card["slot"] is not None else float("inf"))


def _opening_cards(row, field, catalog, *, skills=False):
    if field not in row.keys():
        return None
    try:
        snap = json.loads(row[field] or "{}")
        if snap.get("status") not in ("Captured", "CapturedEmpty"):
            return None
        cards = snap.get("items", [])
        if not skills:
            items = _items(cards, catalog)
            for item in items or []:
                item.setdefault("enchant", "")
            return items
        return [dict(tid=c.get("template_id"), tier=c.get("tier"),
                     name=catalog.get(c.get("template_id"), {}).get("name") or c.get("name") or "未识别技能")
                for c in cards if c.get("type") == "Skill"]
    except (TypeError, ValueError, AttributeError):
        return None


def _health_drop(frames, side):
    """Largest peak-to-trough HP drop up to two seconds apart. Ignore lethal overkill."""
    peaks = deque()
    best = None
    for tick, frame in enumerate(frames):
        state = frame[side + 1]
        change = (state[2] or {}).get(10) if state else None
        if not change:
            continue
        _, before, after = change
        if not all(isinstance(v, (int, float)) and isfinite(v) for v in (before, after)):
            continue
        while peaks and tick - peaks[0][0] > 2 * TICKS_PER_SECOND:
            peaks.popleft()
        while peaks and peaks[-1][1] <= before:
            peaks.pop()
        peaks.append((tick, before))
        start, hp = peaks[0]
        loss = hp - max(0, after)
        if loss > (best["loss"] if best else 0):
            best = dict(start=start / TICKS_PER_SECOND, end=tick / TICKS_PER_SECOND,
                        before=hp, after=max(0, after), loss=loss)
    return best


def _pvp_result(fight, outcome, frames=None):
    outcome = (outcome or "").lower()
    if outcome in {"win", "loss", "draw"}:
        previous = fight.get("result")
        fight["result"] = outcome if previous in (None, outcome) else "conflict"
    if type(frames) is int and frames > 0:
        fight["duration_s"] = (frames - 1) / TICKS_PER_SECOND


def _companion_fights(db, alias, cat):
    fights = defaultdict(list)
    pending = {}
    for kind, raw in db.execute("SELECT type,payloadJson FROM events WHERE runId=? AND type IN "
                                "('CombatStart','CombatEnd') ORDER BY seq,id", (alias,)):
        e = json.loads(raw)
        if kind == "CombatEnd":
            fight = pending.pop(e.get("CombatStartEventId"), None)
            if fight is not None:
                _pvp_result(fight, e.get("Outcome"), e.get("ExpectedSimFrames") or e.get("SimFrames"))
            continue
        if type(e.get("IsPvp")) is not bool:
            continue
        pvp = e["IsPvp"]
        tid = next((c.get("templateId") for c in e.get("OpponentBoard") or [] if c.get("type") == "CombatEncounter"), None)
        label = "玩家对战" if pvp else cat.get(tid, {}).get("name") or "野怪战"
        fight = dict(hour=e["Hour"], kind="PVP" if pvp else "PVE", label=label, tid=tid,
                     items=_items(e.get("PlayerBoard"), cat), stash=_items(e.get("PlayerStash"), cat))
        fights[e["Day"]].append(fight)
        if pvp and e.get("EventId"):
            pending[e["EventId"]] = fight
    return fights


def _opening_after_fight(message, next_day, battle_gold):
    if not message or type(battle_gold) is not int:
        return None
    update = bpp_choices.unpack_message_bytes(message)[0]
    if update[4][:2] != [next_day, 0] or update[1][0] != 0:
        return None
    ops = update[0]
    if not any(code == 17 and args == [next_day] for code, args in ops):
        return None
    payouts = [args[0] for code, args in ops if code == 15]
    after = (update[1][1] or {}).get(4)
    # A replay only covers the two ends of the fight. Confirm the intervening deposit.
    if len(payouts) == 1 and type(after) is int and after - payouts[0] == battle_gold:
        return battle_gold
    return None


def _add_bpp_fights(db, path, rid, fights, cat, *, legacy=False):
    clock = "recorded_at_utc" if legacy else "recorded_at_ms"
    web = _web_replays(path.parent, rid) if path == WEB_BPP else {}
    openings = {}
    query = f"""
        SELECT b.*,s.* FROM battles b LEFT JOIN battle_snapshots s USING(battle_id)
        WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
        ORDER BY b.{clock},b.battle_id
    """
    for row in db.execute(query, (rid,)):
        day, hour, bid = row["day"], row["hour"], row["battle_id"]
        items = _opening_cards(row, "player_hand_json", cat)
        match = next((f for f in fights[day] if f["hour"] == hour and f["kind"] == "PVP"), None)
        if match is None:
            match = dict(hour=hour, kind="PVP", label="玩家对战", items=items, stash=None)
            fights[day].append(match)
        elif match["items"] is None:
            match["items"] = items
        if "opponent_hero" in row.keys() and row["opponent_hero"]:
            match["opponent"] = HEROES.get(row["opponent_hero"], row["opponent_hero"])
        for key, field in (("opponent_items", "opponent_hand_json"), ("skills", "player_skills_json"),
                           ("opponent_skills", "opponent_skills_json")):
            if match.get(key) is None:
                match[key] = _opening_cards(row, field, cat, skills=key.endswith("skills"))
        _pvp_result(match, row["result"] if "result" in row.keys() else None)
        if not bid or Path(bid).name != bid:
            continue
        gold = row["player_gold"] if "player_gold" in row.keys() else None
        try:
            if bid in web:
                replay = web[bid]
                message, despawn = replay[2], replay[3] if len(replay) > 3 else None
            else:
                replay = read_replay(path.parent / "CombatReplays" / (bid + ".payload.mpack.gz"))
                if not isinstance(replay, dict) or replay.get("BattleId", bid) != bid:
                    continue
                if match.get("stash") is None:
                    match["stash"] = _items(replay_stash(replay, bid), cat)
                message, despawn = replay.get("CombatMessageBytes"), replay.get("DespawnMessageBytes")
                if gold is None:
                    gold = (replay.get("PlayerAttributes") or {}).get("Gold")
        except REPLAY_ERRORS:
            continue
        if message:
            try:
                combat = decode_combat(message)
                _pvp_result(match, "win" if combat[1] == 0 else "loss", len(combat[0]))
                if match["result"] in ("win", "loss") and (bid in web or replay.get("BattleId") == bid):
                    snapshots = [row[name] for name in ("player_hand_json", "player_skills_json",
                                                        "opponent_hand_json", "opponent_skills_json")]
                    stats = measure(combat, match["result"], snapshots)
                    match["damage"] = round(stats["me"][0] * stats["seconds"])
                    match["estimated"] = stats["estimated"]
                    match["duel"] = dict(me=stats["me"], foe=stats["foe"],
                                         drops=[_health_drop(combat[0], side) for side in (0, 1)])
            except REPLAY_ERRORS + (AttributeError, OverflowError):
                pass
        if hour == 6:
            try:
                opening = _opening_after_fight(despawn, day + 1, gold)
                if opening is not None:
                    openings[day + 1] = opening
            except REPLAY_ERRORS:
                pass
    # Match the nth day/hour occurrence; an event can contain an extra monster fight.
    seen = defaultdict(int)
    for raw, in db.execute("SELECT payload_json FROM run_events WHERE run_id=? AND kind='pve_combat_recorded' ORDER BY seq", (rid,)):
        e = json.loads(raw)
        day, hour, tid = e["day"], e["hour"], e.get("encounter_id")
        existing = [f for f in fights[day] if f["hour"] == hour and f["kind"] == "PVE"]
        index = seen[day, hour]
        seen[day, hour] += 1
        label = cat.get(tid, {}).get("name") or "野怪战"
        if index >= len(existing):
            fights[day].append(dict(hour=hour, kind="PVE", label=label, tid=tid, items=None, stash=None))
        elif existing[index]["label"] == "野怪战":
            existing[index]["label"] = label
            existing[index]["tid"] = tid
    return openings


def _run_header(rid, hero, stamp, wins, losses, mode, *, ended=False):
    hero = HEROES.get(hero, hero or "未知英雄")
    mode = {"Ranked": "排位", "Normal": "普通"}.get(mode, mode)
    date = datetime.fromtimestamp(stamp / 1000, SHANGHAI).strftime("%Y-%m-%d %H:%M")
    if ended:
        date = "结算 " + date
    result = " ".join(s for s in (f"{wins} 胜" if wins is not None else "",
                                  f"{losses} 负" if losses is not None else "") if s)
    return dict(id=rid, title=f"{hero}的对局路线", meta=" · ".join(filter(None, (date, mode, result))))


def _archived_route(stack, archived, bpp, current, cat):
    rid = archived["run_id"]
    fights = defaultdict(list)
    openings = {}
    image = mode = losses = None
    old = bpp.parent.parent / "BazaarPlusPlus/bazaarplusplus.db"
    for db, path, legacy in ((current, bpp, False), (_db(stack, old), old, True)):
        if db is None:
            continue
        openings.update(_add_bpp_fights(db, path, rid, fights, cat, legacy=legacy))
        record = db.execute("SELECT game_mode,losses FROM runs WHERE run_id=? AND status='completed'", (rid,)).fetchone()
        if record:
            mode, losses = record
        screen = db.execute("""SELECT image_relative_path FROM run_screenshots WHERE run_id=?
                               AND capture_source='end_of_run_auto' AND is_primary=1""", (rid,)).fetchone()
        if screen and screen[0]:
            folder = (path.parent / "Screenshots").resolve()
            target = (folder / screen[0]).resolve()
            if target.is_relative_to(folder) and target.is_file():
                image = target.as_uri()
    start = archived["started_ms"]
    data = _run_header(rid, archived["hero"], start or archived["ended_ms"], archived["wins"], losses, mode, ended=start is None)
    data["days"] = [dict(day=day, opening_gold=openings.get(day), hours=[], fights=rows)
                    for day, rows in sorted(fights.items()) if rows]
    if data["days"]:
        data["record_note"] = "留有玩家战记录，逐时路线和收支未记录。"
    elif image:
        data.update(record_note="仅有结算截图。", settlement_image=image)
    else:
        data["record_note"] = "仅有结算记录。"
    return data


def load_route(run_id, *, bpp=None, companion=COMPANION, cache=None, catalog=None, archived=None):
    cat = catalog if catalog is not None else load_catalog(cache)
    pages, server, child_picks = [], [], []
    fights = defaultdict(list)
    openings = {}
    web_source = None
    with ExitStack() as stack:
        comp = _db(stack, Path(companion))
        bpp = Path(bpp or bpp_for_run(run_id, default_bpp()))
        db = _db(stack, bpp)
        if db is not None and bpp == WEB_BPP:
            saved = page_route(db, run_id)
            if saved is not None:
                return saved
        if archived is not None and not archived["renderable"]:
            return _archived_route(stack, archived, bpp, db, cat)
        cr = comp.execute("SELECT * FROM runs WHERE id=? OR realRunId=? ORDER BY eventCount DESC LIMIT 1",
                          (run_id, run_id)).fetchone() if comp else None
        rid = (cr["realRunId"] or cr["id"]) if cr else run_id
        br = db.execute("SELECT * FROM runs WHERE run_id=?", (rid,)).fetchone() if db else None
        if not (cr or br) and archived is not None:
            return _archived_route(stack, archived, bpp, db, cat)
        if not (cr or br):
            raise ValueError(f"本机没有这局记录：{run_id}")
        if cr:
            alias = cr["id"]
            # A boundary based on stream timestamps retains the last selection of unfinished runs.
            start, end = comp.execute("SELECT MIN(timestampUtc),MAX(timestampUtc) FROM events WHERE runId=?", (alias,)).fetchone()
            if start:
                for p in companion_choices.extract(comp, min(_stamp(start), _stamp(cr["startedUtc"])) - 1, _stamp(end) + 1)["records"]:
                    if p["run_id"] == alias:
                        p["run_id"] = rid
                        pages.append(p)
            fights = _companion_fights(comp, alias, cat)
            child_picks = companion_steps(comp, alias)
        if br:
            start, end = db.execute("""SELECT MIN(ts_at_ms),MAX(ts_at_ms) FROM run_events WHERE run_id=?
                                       AND kind IN ('stream_message','stream_command')""", (rid,)).fetchone()
            if start is not None:
                server = [p for p in bpp_choices.extract(db, start, end + 1)["records"] if p["run_id"] == rid]
            openings = _add_bpp_fights(db, bpp, rid, fights, cat)
            if bpp == WEB_BPP:
                web_source = db.execute("SELECT platform,source_url,boards FROM web_records WHERE run_id=?", (rid,)).fetchone()
                if web_source:
                    boards = defaultdict(list)
                    for snap in reversed(json.loads(web_source["boards"])):
                        boards[snap["day"], snap["hour"], snap["kind"], snap.get("tid")].append(snap)
                    for day, combats in fights.items():
                        for fight in combats:
                            matches = boards.get((day, fight["hour"], fight["kind"], fight.get("tid")))
                            if matches:
                                snap = matches.pop()
                                for section in ("items", "stash"):
                                    if fight.get(section) is None:
                                        fight[section] = _items(snap[section], cat)

    hours = defaultdict(list)
    map_pages = merge(pages, server)[0]
    attach_steps(map_pages, server, child_picks, cat)
    for p in map_pages:
        chosen = p.get("chosen")
        if chosen:
            day, hour = p["day"], p["hour"]
        else:
            day, hour = p["offered_day"], p["offered_hour"] + 1
        choices = []
        for offer in p["offers"]:
            opt = normalize(offer, cat)
            pvp = opt["type"] == "pvp"
            choices.append(dict(name="玩家对战" if pvp else opt["name"], tid="" if pvp else opt["template_id"],
                                kind=opt["type"], selected=bool(chosen and chosen["id"] == opt["id"])))
        row = dict(hour=hour, choices=choices)
        if p.get("steps"):
            row["steps"] = p["steps"]
        if not chosen:
            row["label"] = "选择未记录"
        hours[day].append(row)

    day_num = (br["final_day"] or br["day"]) if br else cr["day"]
    final_day = max([day_num or 1, *hours, *fights])
    last_hour = (br["final_hour"] or br["hour"]) if br else None
    days = []
    for day in range(1, final_day + 1):
        rows = hours[day]
        observed = {p["hour"] for p in rows}
        fight_hours = [f["hour"] for f in fights[day]]
        latest = max([last_hour or 0, *observed, *fight_hours]) if day == final_day else 6
        for hour in range(1, latest + 1) if map_pages else ():
            if hour not in observed:
                rows.append(dict(hour=hour, choices=[], label="路线未记录"))
        if map_pages or fights[day]:
            days.append(dict(day=day, opening_gold=openings.get(day), hours=sorted(rows, key=lambda p: p["hour"]),
                             fights=sorted(fights[day], key=lambda f: f["hour"])))
    stamp = br["started_at_ms"] if br else _stamp(cr["startedUtc"])
    hero = (br["hero"] if br else cr["hero"]) or "未知英雄"
    wins = br["victories"] if br else cr["victories"]
    losses = br["losses"] if br else cr["losses"]
    data = _run_header(rid, hero, stamp, wins, losses, br["game_mode"] if br else "")
    data["days"] = days
    if web_source:
        data["meta"] += " · " + {"android": "手机（Android）", "ios": "手机（iOS）"}.get(web_source["platform"], "网页收录")
        data["source_url"] = web_source["source_url"]
    if not map_pages and fights:
        data["record_note"] = "逐时路线未记录，以下为留存的战斗记录。"
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", type=int, metavar="N", help="列出最近 N 局")
    parser.add_argument("run_id", nargs="?")
    args = parser.parse_args()
    if args.list is None and not args.run_id:
        parser.error("需要对局 ID 或 --list N")
    print(json.dumps(list_runs(args.list) if args.list is not None else load_route(args.run_id), ensure_ascii=False, indent=2))
