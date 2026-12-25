"""Audit player-side Ignition Core positioning using opening boards and PvP replay frames."""

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from bpp_choices import msgpack
from combat_items import TICKS_PER_SECOND, _combat_packet
from encounter_catalog import load_catalog
from review_shops import connect, default_bpp


CORE = "9b9ea23a-408c-4e08-9b09-9f791285d16c"
DEFAULT_CACHE = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
# ECardAttributeType in BazaarGameShared.dll
COOLDOWN, CHARGE_AMOUNT, BURN_APPLY_AMOUNT, CUSTOM_0 = 4, 6, 18, 40


class Unverified(ValueError):
    """A specific replay, board, or trigger cannot support a position claim."""


def _validate_rules(db):
    row = db.execute("SELECT Data FROM cards WHERE Id=?", (CORE,)).fetchone()
    if not row:
        raise ValueError("Ignition Core missing from local GameData.db")
    effects = json.loads(row[0])["Abilities"]
    burn, growth, charge = (effects[key] for key in ("0", "1", "2"))
    target, subject = growth["Action"]["Target"], charge["Trigger"]["Subject"]
    if not all((
        burn["Trigger"]["$type"] == growth["Trigger"]["$type"] == "TTriggerOnCardFired",
        burn["Action"]["$type"] == "TActionPlayerBurnApply",
        burn["Action"]["Target"]["TargetMode"] == "Opponent",
        growth["Action"]["$type"] == "TActionCardModifyAttribute",
        growth["Action"]["AttributeType"] == "BurnApplyAmount",
        growth["Action"]["Operation"] == "Add",
        growth["Action"]["Value"]["AttributeType"] == "Custom_0",
        target["TargetMode"] == "AllRightCards" and target["IncludeOrigin"],
        "Burn" in target["Conditions"]["Tags"],
        charge["Trigger"]["$type"] == "TTriggerOnItemUsed",
        subject["TargetMode"] == "AllLeftCards" and not subject["IncludeOrigin"],
        charge["Action"]["$type"] == "TActionCardCharge",
        charge["Action"]["Target"]["$type"] == "TTargetCardSelf",
    )):
        raise ValueError("Local Ignition Core rules differ from the supported replay interpretation")


def _opening(snapshot, catalog, stats):
    if snapshot.get("source") != "OpeningMessage" or snapshot.get("status") not in {"Captured", "CapturedEmpty"}:
        raise Unverified("missing_verified_opening_snapshot")
    items = snapshot.get("items")
    if not isinstance(items, list):
        raise Unverified("missing_opening_item_list")
    cores = [i for i in items if i.get("template_id") == CORE]
    if not cores:
        raise Unverified("core_off_opening_board")
    if len(cores) != 1:
        raise Unverified("multiple_opening_ignition_cores")
    core = cores[0]
    details = {}
    for item in items:
        iid, template = item.get("instance_id"), item.get("template_id")
        socket = item.get("socket") or ""
        if (not iid or iid in details or item.get("section") != "Hand"
                or not socket.startswith("Socket_") or not socket[7:].isdigit()):
            raise Unverified("unverified_opening_layout")
        item_stats = stats.get(iid, {})
        details[iid] = {
            "template_id": template, "name": catalog.get(template, {}).get("name") or item.get("name") or template,
            "tier": item.get("tier"), "slot": int(socket[7:]), "size": item.get("size"), "enchant": item.get("enchant"),
            "uses": item_stats.get(9, 0), "burn_added": item_stats.get(5, 0),
        }
    if len({i["slot"] for i in details.values()}) != len(details):
        raise Unverified("duplicate_opening_socket")
    position = details[core["instance_id"]]["slot"]
    for item in details.values():
        item["side"] = "left" if item["slot"] < position else "right" if item["slot"] > position else "core"
    return core, details


def _changes(updates, instance):
    card = updates.get((instance,))
    return (card[1] or {}) if card else {}


def _amount_at_event(changes, key, known):
    # A frame gives pre/post values without sub-event ordering for this attribute.
    delta = changes.get(key)
    return known if delta is None else delta[1] if delta[1] == delta[2] else None


def _frame_events(packet, core, cards):
    iid = core["instance_id"]
    charges, fire, buffs = [], [], []
    attrs = core.get("attributes") or {}
    charge, bonus = attrs.get("ChargeAmount"), attrs.get("Custom_0")
    matched = iid in packet[5]
    for tick, frame in enumerate(packet[0]):
        sec = tick / TICKS_PER_SECOND
        updates = frame[3] or {}
        matched = matched or (iid,) in updates
        changes = _changes(updates, iid)
        for kind, event in frame[0]:
            if kind != 5 or event[4] != (iid,):
                continue
            matched = True
            effect, action, target = event[1], event[2], event[6]
            if effect == "2":
                if action != 4 or target != (1, ((iid,),)) or not event[5]:
                    raise Unverified("unverified_left_charge_action")
                source = event[5][0]
                if cards.get(source, {}).get("side") != "left":
                    raise Unverified("charge_source_not_on_opening_left")
                cooldown = changes.get(COOLDOWN)
                charges.append({"sec": sec, "source": source, "charge_ms": _amount_at_event(changes, CHARGE_AMOUNT, charge),
                                "cd_before_ms": cooldown[1] if cooldown else None,
                                "cd_after_ms": cooldown[2] if cooldown else None})
            elif effect == "0":
                if action != 22 or target != (2, (1,)):
                    raise Unverified("unverified_enemy_burn_action")
                fire.append(sec)
            elif effect == "1":
                if action != 10 or target[0] != 1:
                    raise Unverified("unverified_burn_growth_action")
                for target_id, in target[1]:
                    if cards.get(target_id, {}).get("side") not in ("core", "right"):
                        raise Unverified("growth_recipient_not_on_opening_right_or_core")
                    delta = _changes(updates, target_id).get(BURN_APPLY_AMOUNT)
                    buffs.append({"sec": sec, "target": target_id, "bonus": _amount_at_event(changes, CUSTOM_0, bonus),
                                  "frame_burn_before_after": list(delta[1:]) if delta else None})
        if CHARGE_AMOUNT in changes:
            charge = changes[CHARGE_AMOUNT][2]
        if CUSTOM_0 in changes:
            bonus = changes[CUSTOM_0][2]
    if not matched:
        raise Unverified("opening_core_instance_missing_from_replay")
    return charges, fire, buffs


def _median(values):
    known = [v for v in values if v is not None]
    return median(known) if known else None


def summarize(rows):
    result = {}
    for outcome in ("win", "loss"):
        group = [r for r in rows if r["result"] == outcome]
        charges = [a for r in group for a in r["charges"]]
        known = [a["charge_ms"] for a in charges if a["charge_ms"] is not None]
        clipped = []
        for row in group:
            per_frame = Counter(a["sec"] for a in row["charges"])
            for a in row["charges"]:
                before, after, amount = a["cd_before_ms"], a["cd_after_ms"], a["charge_ms"]
                if (None not in (amount, before, after) and per_frame[a["sec"]] == 1
                        and before < amount and after > before):
                    clipped.append(amount - before)
        result[outcome] = {
            "battles": len(group), "runs": len({r["run_id"] for r in group}),
            "tier_counts": dict(Counter(r["core_tier"] or "unknown" for r in group)),
            "charge_events": len(charges), "unknown_charge_amounts": len(charges) - len(known),
            "nominal_seconds": sum(known) / 1000 if len(known) == len(charges) and group else None,
            "charge_median": _median(len(r["charges"]) for r in group),
            "charge_by_10s_median": _median(sum(a["sec"] <= 10 for a in r["charges"]) for r in group),
            "clipped_resets": len(clipped), "minimum_clipped_seconds": sum(clipped) / 1000 if group else None,
            "duration_median": _median(r["seconds"] for r in group),
            "fights_with_enemy_burn": sum(bool(r["fire"]) for r in group),
            "first_core_burn_median": _median(r["fire"][0] for r in group if r["fire"]),
            "uses_total": sum(r["uses"] for r in group) if group else None,
            "uses_median": _median(r["uses"] for r in group),
            "burn_added_median": _median(r["burn_added"] for r in group),
        }
    return result


def collect(report, bpp_path=None, cache=None, min_day=None, max_day=None):
    if ((min_day is not None and min_day < 1) or (max_day is not None and max_day < 1)
            or (min_day is not None and max_day is not None and min_day > max_day)):
        raise ValueError("game-day bounds must be positive and ordered")
    begin, end = (int(datetime.fromisoformat(report[key]).timestamp() * 1000) for key in ("start", "end_exclusive"))
    bpp_path, cache = Path(bpp_path or default_bpp()), Path(cache or DEFAULT_CACHE)
    eligible = {rid: run for rid, run in report["runs"].items()
                if run.get("status") == "completed" and run.get("core_id") == CORE}
    battles, skipped, missing_pick = [], [], []
    query = """
        SELECT b.battle_id,b.day,b.result,b.recorded_at_ms,b.player_level,s.player_hand_json
        FROM battles b LEFT JOIN battle_snapshots s USING(battle_id)
        WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
        AND b.recorded_at_ms>=? AND b.recorded_at_ms<? AND b.day>=? AND (? IS NULL OR b.day<=?)
        ORDER BY b.day,b.recorded_at_ms,b.battle_id"""
    if eligible:
        catalog = load_catalog(cache)
        with ExitStack() as stack:
            _validate_rules(connect(stack, cache / "GameData.db"))
            db = connect(stack, bpp_path)
            for rid, run in eligible.items():
                if type(run.get("core_pick_ms")) is not int:
                    missing_pick.append(rid)
                    continue
                start = max(begin, run["core_pick_ms"] + 1)
                for row in db.execute(query, (rid, start, end, min_day or 1, max_day, max_day)):
                    bid = row["battle_id"]
                    identity = {"run_id": rid, "battle_id": bid, "day": row["day"], "result": row["result"],
                                "recorded_at_ms": row["recorded_at_ms"], "level": row["player_level"]}
                    try:
                        replay = bpp_path.parent / "CombatReplays" / (bid + ".payload.mpack.gz")
                        if not replay.is_file():
                            raise Unverified("missing_replay")
                        packet = _combat_packet(replay)
                        if row["result"] != ("win" if packet[1] == 0 else "loss"):
                            raise Unverified("replay_result_conflict")
                        snapshot = json.loads(row["player_hand_json"] or "{}")
                        core, cards = _opening(snapshot, catalog, packet[5])
                        charges, fire, buffs = _frame_events(packet, core, cards)
                    except Unverified as exc:
                        skipped.append(dict(identity, reason=str(exc)))
                        continue
                    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, EOFError,
                            msgpack.UnpackException) as exc:
                        skipped.append(dict(identity, reason="unreadable_replay_or_snapshot", detail=str(exc)))
                        continue
                    iid = core["instance_id"]
                    uses = cards[iid]["uses"]
                    battles.append({
                        **identity, "core_id": iid, "core_tier": core.get("tier"),
                        "is_picked_instance": iid == run["core_instance"] if run.get("core_instance") else None,
                        "burn_bonus_per_fire": (core.get("attributes") or {}).get("Custom_0"),
                        "seconds": (len(packet[0]) - 1) / TICKS_PER_SECOND,
                        "uses": uses, "burn_added": cards[iid]["burn_added"],
                        "fire_status": "enemy_burn_recorded" if fire else "used_no_enemy_burn" if uses else "not_used",
                        "cards": cards, "charges": charges, "fire": fire, "buffs": buffs,
                    })
    return {
        "start": report["start"], "end_exclusive": report["end_exclusive"],
        "min_day": min_day, "max_day": max_day, "summary": summarize(battles), "battles": battles,
        "diagnostics": {
            "eligible_runs": len(eligible), "missing_pick_time": missing_pick,
            "matched_battles": len(battles) + len(skipped), "verified_battles": len(battles),
            "skipped_counts": dict(Counter(b["reason"] for b in skipped)), "skipped_battles": skipped,
            "timing": "Frame zero is 0 s; frames are 50 ms. fire records enemy burn applications; uses is replay stat 9.",
            "charge": "charge_ms is nominal charge. Cooldown before/after is the entire frame. A reset with less cooldown remaining than a single nominal charge marks nominal excess over pre-frame cooldown, not guaranteed wall-clock time saved.",
            "growth": "buffs lists actual action targets. bonus is the rule amount; frame_burn_before_after can include other effects in the same frame. Burn-added stats measure stacks applied, not damage dealt.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-json", type=Path, required=True, help="JSON from review_cores.py")
    parser.add_argument("--out", type=Path, required=True, help="Destination JSON")
    parser.add_argument("--min-day", type=int, help="First included game day")
    parser.add_argument("--max-day", type=int, help="Last included game day")
    parser.add_argument("--bpp", type=Path, help="BazaarPlusPlus DB beside CombatReplays")
    parser.add_argument("--cache", type=Path, help="Game prod/cache directory")
    args = parser.parse_args()
    result = collect(json.loads(args.core_json.read_bytes()), args.bpp, args.cache, args.min_day, args.max_day)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=args.out.parent, delete=False) as handle:
            temp = Path(handle.name)
            json.dump(result, handle, ensure_ascii=False, separators=(",", ":"))
        temp.replace(args.out)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    diag = result["diagnostics"]
    print(json.dumps({k: diag[k] for k in ("eligible_runs", "matched_battles", "verified_battles", "skipped_counts")}))


if __name__ == "__main__":
    main()
