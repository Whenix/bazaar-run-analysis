"""Join local acquisition receipts, route decisions and opening PvP boards by item instance."""

import gzip
from collections import defaultdict
from contextlib import ExitStack
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bpp_choices
from companion_card_choices import _milliseconds
from encounter_catalog import load_catalog
from pve_monsters import join_evidence, read_fights
from review_shops import connect


def _board(cards):
    result = {}
    for c in cards:
        if c.get("type", "Item") != "Item" or c.get("section", "Hand") != "Hand":
            continue
        iid = c.get("instance_id") or c.get("instanceId")
        tid = c.get("template_id") or c.get("templateId")
        if not iid or not tid or iid in result:
            return None
        result[iid] = (tid, c.get("name"))
    return result


def _battles(db, rid, run, cutoff):
    legacy = run["bpp_schema"] == "legacy"
    clock = "recorded_at_utc" if legacy else "recorded_at_ms"
    wins = "NULL" if legacy else "player_victories"
    query = f"""SELECT day, result, {wins}, {clock}, player_hand_json FROM battles
                LEFT JOIN battle_snapshots USING(battle_id) WHERE run_id=? AND source='LOCAL'
                AND combat_kind='PVPCombat' ORDER BY {clock},battle_id"""
    for day, result, prior_wins, stamp, payload in db.execute(query, (rid,)):
        ts = _milliseconds(stamp) if legacy else stamp
        if ts >= cutoff or not day:
            continue
        data = json.loads(payload or "{}")
        cards = data.get("items")
        if data.get("status") not in ("Captured", "CapturedEmpty") or data.get("source") != "OpeningMessage":
            cards = None
        if cards is not None and not isinstance(cards, list):
            cards = None
        # Some recorder builds never set the schema's is_final_battle flag.
        last = result == "win" and day == run["final_day"] and prior_wins in (9, None)
        yield (day, _board(cards) if cards is not None else None, last, ts)


def _item(rid, iid, tid, cat, raw_name=None):
    return dict(
        run_id=rid,
        iid=iid,
        tid=tid,
        name=cat.get(tid, {}).get("name") or raw_name or tid,
        day=None,
        source=None,
        picked=None,
        route_iid=None,
        board_days=[],
        first_board_day=None,
        final=None,
        continuous=None,
        observed_continuous=None,
        merged_into=None,
    )


def _timeline(rid, run, cat, items, boards):
    # A PvP day has one opening hand. Contradictory captures cannot prove presence or absence.
    daily = {}
    finals = set()
    opened = {}
    for day, hand, last, stamp in boards:
        opened[day] = min(opened.get(day, stamp), stamp)
        if last:
            finals.add(day)
        if hand is None or (day in daily and daily[day] is None):
            continue
        if day in daily and {k: v[0] for k, v in daily[day].items()} != {k: v[0] for k, v in hand.items()}:
            daily[day] = None
        else:
            daily[day] = hand
    for day in sorted(daily):
        for iid, (tid, name) in (daily[day] or {}).items():
            obj = items.setdefault(iid, _item(rid, iid, tid, cat, name))
            if obj["tid"] != tid:
                raise ValueError(f"Conflicting template for {rid}/{iid}: {tid} and {obj['tid']}")
            obj["board_days"].append(day)
    final_day = run["final_day"]
    valid_days = {d for d, b in daily.items() if b is not None}
    final_ok = final_day in valid_days and finals == {final_day}
    for obj in items.values():
        days = obj["board_days"]
        obj["first_board_day"] = days[0] if days else None
        stash = obj.get("stash_observations", [])
        obj["stash_days"] = sorted({v["day"] for v in stash})
        obj["first_stash_day"] = min(obj["stash_days"], default=None)
        obj["stash_source"] = next((v["stage"] for v in stash if v["day"] == obj["first_stash_day"]), None)
        owned_days = [
            d
            for d in (obj["first_stash_day"], obj["first_board_day"], obj["day"], obj.get("held_day"))
            if d is not None
        ]
        obj["first_owned_day"] = min(owned_days, default=None)
        obj["day_bound"] = 1 if obj["first_owned_day"] == 1 and obj["day"] is None else None
        obj["final"] = obj["iid"] in daily[final_day] if final_ok else None
        for key, start in (("continuous", obj["day"]), ("observed_continuous", obj["first_board_day"])):
            if start is None or not final_ok:
                continue
            if key == "continuous" and start in opened and obj.get("selected_ms", 0) > opened[start]:
                start += 1
            if start > final_day:
                continue
            interval = set(range(start, final_day + 1))
            if (interval & valid_days) - set(days):
                obj[key] = False
            elif interval <= valid_days:
                obj[key] = True
    return dict(battle_days=sorted(valid_days), final_board=final_ok, final_day=final_day)


def collect(cohort, cache=None):
    cat = load_catalog(cache)
    result = {"items": [], "routes": [], "unconfirmed_pages": [], "coverage": {}, "monster_fights": {}}
    cutoff = cohort["cutoff_ms"]
    with ExitStack() as stack:
        dbs = {}
        rules = None
        for rid, run in cohort["runs"].items():
            items, routes, boards = {}, {}, []
            fights, loot, unreadable_fights = [], [], 0
            replays = {}
            shown_maps = {}
            for source in ("companion", "bpp"):
                path = run.get(source + "_path")
                if not path:
                    continue
                if path not in dbs:
                    dbs[path] = connect(stack, Path(path))
                db = dbs[path]
                if source == "bpp":
                    boards.extend(_battles(db, rid, run, cutoff))
                    replays = _read_replays(db, path, rid, run, cutoff, cat, items, shown_maps)
                    fights, unreadable_fights = read_fights(db, rid, run["bpp_schema"], cutoff, cat)
                    if run["bpp_schema"] != "legacy":
                        _bpp_choices(db, rid, cutoff, cat, items, routes, loot)
                else:
                    if rules is None:
                        rules = _card_rules(cache)
                    _companion(db, rid, run["companion_id"], run, cutoff, cat, items, routes, boards, rules)
            _link_routes(items, routes)
            join_evidence(fights, routes.values(), loot, cat)
            result["monster_fights"][rid] = fights
            chosen = {r["iid"] for r in routes.values() if r["scope"] == "map"}
            result["unconfirmed_pages"].extend(
                page for ids, page in shown_maps.items() if chosen.isdisjoint(ids)
            )
            coverage = _timeline(rid, run, cat, items, boards)
            coverage.update(
                has_choices=any(i["day"] is not None for i in items.values()),
                has_routes=bool(routes),
                unreadable_fights=unreadable_fights,
                **replays,
            )
            screen = run.get("reviewed_board")
            coverage.update(
                visual_board=bool(screen),
                visual_complete=bool(screen and screen.get("complete")),
                image_day=screen.get("day") if screen else None,
                screenshot_only=bool(screen and not coverage["battle_days"]),
            )
            if screen and not coverage["final_board"]:
                for slot in screen["items"]:
                    tid, socket = slot["template_id"], slot["socket"]
                    obj = _item(rid, f"visual:{socket}", tid, cat)
                    obj.update(
                        visual_only=True,
                        final=True,
                        socket=socket,
                        image_day=screen.get("day"),
                        first_stash_day=None,
                        stash_days=[],
                        stash_source=None,
                        first_owned_day=None,
                        day_bound=None,
                    )
                    result["items"].append(obj)
            result["coverage"][rid] = coverage
            result["items"].extend(items.values())
            result["routes"].extend(routes.values())
    return result


def _shop_description(entry):
    if not entry.get("is_shop"):
        return None
    desc = entry.get("description") or ""
    # The game's optional buyback sentence can contain an unresolved live aura value.
    return "。".join(part for part in desc.split("。") if "{" not in part).strip("。") or None


def _choice(rid, iid, tid, cat, day, hour, host, kind, picked, merged, items, stamp, price=None):
    obj = items.setdefault(iid, _item(rid, iid, tid, cat))
    if obj["tid"] != tid or (obj["day"] is not None and obj["day"] != day):
        raise ValueError(f"Conflicting acquisition for {rid}/{iid}")
    seller = cat.get(host, {})
    fallback = {"loot": "战利品", "level": "升级奖励"}.get(kind)
    obj.update(
        day=day,
        hour=hour,
        selected_ms=stamp,
        host=host,
        source=seller.get("name") or host or fallback,
        source_description=_shop_description(seller),
        picked=picked if picked is not None else obj["picked"],
        merged_into=merged or obj["merged_into"],
    )
    if price is not None:
        obj["price"] = price


def _route(rid, iid, tid, cat, day, hour, scope, offers, routes):
    def name(opt):
        return "玩家对战" if opt[0].startswith("pvp_") else cat.get(opt[1], {}).get("name") or opt[1]

    rows = list(dict.fromkeys(n for opt in offers if (n := name(opt))))
    chosen = name((iid, tid))
    if not chosen or chosen not in rows:
        return
    if iid.startswith("pvp_"):
        tid = None  # The two recorders use different PvP placeholder templates.
    before = routes.get(iid)
    if before and (before["tid"] != tid or before["day"] != day):
        raise ValueError(f"Conflicting map selection for {rid}/{iid}")
    routes[iid] = dict(
        run_id=rid,
        iid=iid,
        tid=tid,
        name=chosen,
        description=_shop_description(cat.get(tid, {})),
        day=day,
        hour=hour,
        scope=scope,
        offers=rows,
        monster_offers=list(dict.fromkeys(name(opt) for opt in offers if cat.get(opt[1], {}).get("type") == "monster")),
        voluntary=len(rows) > 1,
        parent_iid=None,
    )


def _link_routes(items, routes):
    by_slot = defaultdict(list)
    for row in routes.values():
        by_slot[(row["day"], row["hour"])].append(row)
    for entries in by_slot.values():
        outer = [r for r in entries if r["scope"] == "map"]
        if len(outer) == 1:
            for r in entries:
                if r["scope"] == "nested":
                    r["parent_iid"] = outer[0]["iid"]
    for i in items.values():
        if not i.get("host"):
            continue
        matches = [r for r in by_slot[i["day"], i["hour"]] if r["tid"] == i["host"]]
        if len(matches) == 1:
            i["route_iid"] = matches[0]["iid"]


def _pick_status(rules, option_count, can_reroll=False):
    if rules is None or len(rules) < 3 or any(type(v) is not bool for v in rules[:3]):
        return None
    multiple, _, leave = rules[:3]
    return leave or (not multiple and option_count > 1) or can_reroll


def _bpp_choices(db, rid, cutoff, cat, items, routes, loot):
    entities, pending, context, rules, owned = {}, {}, None, None, set()
    reroll, wallet = False, None
    state_kinds = {2: "encounter", 5: "level", 6: "loot"}
    for seq, ts, typ, raw in db.execute(
        """SELECT seq,ts_at_ms,kind,payload_json FROM run_events WHERE run_id=?
                    AND ts_at_ms<? AND kind IN ('stream_command','stream_message') ORDER BY seq""",
        (rid, cutoff),
    ):
        payload = json.loads(raw)
        if typ == "stream_command":
            args = payload.get("command_args") or {}
            iid = args.get("instanceId") or args.get("id")
            if (
                context
                and payload.get("command", "") in ("SendSelectItem", "SendSelectSkill", "SendSelectEncounter")
                and iid
                and iid in context[4]
                and iid not in owned
            ):
                day, hour, state, host, options = context
                pending[seq] = (
                    iid,
                    day,
                    hour,
                    state,
                    host,
                    [(i, entities.get(i, (None, None))[0]) for i in options],
                    rules,
                    reroll,
                    ts,
                )
            continue
        try:
            packet = bpp_choices._unpack(payload["message"])
            scene, ops = bpp_choices._state(packet, entities)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RuntimeError,
            bpp_choices.msgpack.UnpackException,
        ):
            context, rules = None, None
            wallet, reroll = None, False
            owned.clear()
            pending.clear()
            continue
        if scene is None:
            continue
        data = packet[1][0]
        if packet[0] == 4:
            wallet = (data[2][1] or {}).get(4)
            owned = {c[0] for c in data[3] if c[10] == 0 and c[12] in (0, 1)}
            pending.clear()
        else:
            if data[1][0] == 0:
                wallet = (data[1][1] or {}).get(4, wallet)
            for op, a in ops:
                if op in (2, 4, 7):
                    owned.discard(a[0])
                if op == 5:
                    if a[1] == 0 and a[2] in (0, 1):
                        owned.add(a[0])
                    else:
                        owned.discard(a[0])
                if op == 8 and a[3] == 0 and a[4] in (0, 1):
                    owned.add(a[0])
                if op == 6 and a[4] == 0 and a[3] in (0, 1):
                    owned.add(a[0])
                if op in (25, 26):
                    removed, restored = ([a[1]], a[2]) if op == 25 else (a[1], [a[0]])
                    owned.difference_update(removed)
                    owned.update(c[0] for c in restored if c[3] == 0 and c[4] in (0, 1))
        live = data[1] if packet[0] == 4 else data[5]
        cost, allowed = live[3:5] if packet[0] == 4 else live[2:4]
        reroll = bool(allowed) and type(cost) is int and type(wallet) is int and wallet >= cost
        context, rules = scene, live[6]
        selection = pending.pop(payload.get("responds_to_seq"), None)
        if not selection or packet[0] != 3:
            continue
        iid, day, hour, state, host, offers, old_rules, can_reroll, command_ms = selection
        tid, kind = entities.get(iid, (None, None))
        merged = next((a[1] for op, a in ops if op == 4 and a[0] == iid), None)
        ack = next((a for op, a in ops if op == 6 and a[0] == (merged or iid)), None)
        if ack is None:
            continue
        received_item = kind == 0 and ack[4] == 0 and ack[3] in (0, 1)
        if state == 6 and host and tid and ack[1] == 0 and (kind == 1 or received_item):
            loot.append(dict(day=day, hour=hour, ts_ms=command_ms, host=host, iid=iid, tid=tid,
                             kind="技能" if kind == 1 else "物品", name=cat.get(tid, {}).get("name") or tid))
        if state == 0:
            _route(rid, iid, tid, cat, *scene[:2], "map", offers, routes)
        elif tid and received_item and state in state_kinds:
            voluntary = _pick_status(old_rules, len({t for _, t in offers if t}), can_reroll)
            _choice(
                rid,
                iid,
                tid,
                cat,
                day,
                hour,
                host,
                state_kinds[state],
                voluntary,
                merged,
                items,
                stamp=command_ms,
                price=ack[1],
            )
        elif state == 2 and any(cat.get(t, {}).get("is_shop") for _, t in offers):
            _route(rid, iid, tid, cat, day, hour, "nested", offers, routes)


def _companion(db, rid, alias, run, cutoff, cat, items, routes, boards, card_rules):
    maps, shop_pages, inventory, starts = {}, {}, None, {}
    offered_items = {}
    for kind, stamp, raw in db.execute(
        """SELECT type,timestampUtc,payloadJson FROM events WHERE runId=? AND type IN
          ('OptionsPresented','Selected','Sold','CombatStart','CombatEnd','Rerolled','RunEnded')
          ORDER BY seq,id""",
        (alias,),
    ):
        ts = _milliseconds(stamp)
        if ts >= cutoff:
            continue
        e = json.loads(raw)
        day, hour = e.get("Day"), e.get("Hour")
        board = e.get("Board") or {}
        if isinstance(day, int) and day > 0:
            for c in (board.get("playerBoard") or []) + (board.get("playerStash") or []):
                iid, tid = c.get("instanceId"), c.get("templateId")
                if not iid or not tid or c.get("type") != "Item":
                    continue
                obj = items.setdefault(iid, _item(rid, iid, tid, cat))
                obj["held_day"] = min(obj.get("held_day", day), day)
        if kind == "CombatStart":
            offered_items.clear()
            if e.get("IsPvp") is True and e.get("EventId") and isinstance(e.get("PlayerBoard"), list):
                hand = _board(e["PlayerBoard"])
                starts[e["EventId"]] = (day, hand, ts)
                boards.append((day, hand, False, ts))
            inventory = None
        elif kind == "CombatEnd":
            start = starts.get(e.get("CombatStartEventId"))
            if (
                start
                and e.get("Outcome") == "Win"
                and e.get("VictoriesAfter") == 10
                and start[0] == run["final_day"]
            ):
                boards.append((start[0], start[1], True, start[2]))
        elif kind == "OptionsPresented":
            options = {o["InstanceId"]: o for o in (e.get("Options") or []) if o.get("InstanceId")}
            if len(options) != len(e.get("Options") or []):
                inventory = None
                continue
            context = e.get("Context")
            host = board.get("currentEncounterId")
            offers = [(iid, o.get("TemplateId")) for iid, o in options.items()]
            if context == "ChoiceState":
                for iid in options:
                    maps[iid] = offers
            elif context == "EncounterState" and any(cat.get(t, {}).get("is_shop") for _, t in offers):
                for iid in options:
                    shop_pages[iid] = offers
            inventory = None
            ctx = {"LootState": "loot", "LevelUpState": "level", "EncounterState": "encounter"}.get(context)
            if ctx and "playerBoard" in board and "playerStash" in board:
                owned = {c.get("instanceId") for c in board["playerBoard"] + board["playerStash"]}
                inventory = (options, host, ctx, day, hour)
                offered_items.update(
                    {
                        iid: inventory
                        for iid, opt in options.items()
                        if iid not in owned and opt.get("Kind") == "Item"
                    }
                )
        elif kind == "Rerolled":
            offered_items.clear()
            inventory = None
        elif kind == "Selected":
            iid, tid = e.get("InstanceId"), e.get("TemplateId")
            if not iid:
                continue
            for store, scope in [(maps, "map"), (shop_pages, "nested")]:
                old = store.pop(iid, None)
                if old is not None and (iid, tid) in old and e.get("CardKind") != "Item":
                    _route(rid, iid, tid, cat, day, hour, scope, old, routes)
            if e.get("CardKind") != "Item" or not tid:
                continue
            offered = offered_items.pop(iid, None)
            if offered is None:
                continue
            options, host, ctx, old_day, old_hour = offered
            same_slot = (day, hour) == (old_day, old_hour)
            overnight = isinstance(old_day, int) and old_hour == 6 and (day, hour) == (old_day + 1, 0)
            if not (same_slot or overnight):
                continue
            option_count = len({o.get("TemplateId") for o in options.values() if o.get("TemplateId")})
            opt = options.pop(iid, None)
            if not opt or opt.get("TemplateId") != tid or opt.get("Kind") != "Item":
                continue
            merged = e.get("MergedIntoInstanceId")
            held = (board.get("playerBoard") or []) + (board.get("playerStash") or [])
            if not any(c.get("instanceId") == (merged or iid) and c.get("templateId") == tid for c in held):
                continue
            # The displayed host supplies context when a live selection rule is absent.
            rules = card_rules.get(host)
            # A delayed companion callback also fires for each item in a bundle.
            # It proves receipt of the displayed item, but not a separate voluntary pick.
            picked = _pick_status(rules, option_count) if offered is inventory else None
            _choice(rid, iid, tid, cat, old_day, old_hour, host, ctx, picked, merged, items, ts)


def _replay_update(raw):
    opts = dict(raw=False, strict_map_key=False, use_list=False)
    packet = bpp_choices.msgpack.unpackb(raw, **opts)
    if isinstance(packet[0], bpp_choices.msgpack.ExtType):
        if packet[0].code != 98:
            raise ValueError("Unsupported replay compression")
        sizes = bpp_choices.msgpack.Unpacker(raw=False)
        sizes.feed(packet[0].data)
        lengths = list(sizes)
        if (
            len(lengths) != len(packet) - 1
            or any(type(n) is not int or n < 0 for n in lengths)
            or sum(lengths) > bpp_choices.MAX_MESSAGE
        ):
            raise ValueError("Invalid replay block sizes")
        data = b"".join(bpp_choices._lz4(chunk, n) for chunk, n in zip(packet[1:], lengths))
        packet = bpp_choices.msgpack.unpackb(data, **opts)
    return packet[0]


def _next_map(update, rid, bid, battle_day, catalog):
    day, hour = update[4][:2]
    scene = update[5]
    options = scene[4]
    if (
        scene[0] != 0
        or (day, hour) != (battle_day + 1, 0)
        or not options
        or len(set(options)) != len(options)
    ):
        return None
    spawned = {args[0]: args[1] for op, args in update[0] if op == 1}
    if any(not spawned.get(i) for i in options):
        return None
    templates = [spawned[i] for i in options]
    return dict(
        run_id=rid,
        battle_id=bid,
        day=day,
        hour=hour,
        offer_ids=list(options),
        offer_templates=templates,
        offers=[catalog.get(t, {}).get("name") or t for t in templates],
    )


def _read_replays(db, path, rid, run, cutoff, cat, items, shown_maps):
    readable = missing = damaged = 0
    clock = "recorded_at_utc" if run["bpp_schema"] == "legacy" else "recorded_at_ms"
    for bid, battle_day, stamp in db.execute(
        f"""SELECT battle_id,day,{clock} FROM battles
            WHERE run_id=? AND source='LOCAL' AND combat_kind='PVPCombat' ORDER BY {clock}""",
        (rid,),
    ):
        ts = _milliseconds(stamp) if isinstance(stamp, str) else stamp
        if ts >= cutoff:
            continue
        file = Path(path).parent / "CombatReplays" / (bid + ".payload.mpack.gz")
        if not file.is_file():
            missing += 1
            continue
        try:
            with gzip.open(file, "rb") as handle:
                replay = bpp_choices.msgpack.unpackb(handle.read(), raw=False, strict_map_key=False)
            if replay["BattleId"] != bid:
                raise ValueError("Replay battle ID mismatch")
            gained = []
            next_map = None
            for field in ("SpawnMessageBytes", "DespawnMessageBytes"):
                # End-of-run drops cannot have contributed to this victory.
                if field == "DespawnMessageBytes" and battle_day == run["final_day"]:
                    continue
                update = _replay_update(replay[field])
                day, hour = update[4][:2]
                if day not in (battle_day, battle_day + 1) or (run["final_day"] and day > run["final_day"]):
                    continue
                if field == "DespawnMessageBytes":
                    next_map = _next_map(update, rid, bid, battle_day, cat)
                stage = "玩家战开场" if field == "SpawnMessageBytes" else "玩家战收场"
                for op, args in update[0]:
                    # op 8 = place card; kind 0 = item, owner 0 = self, section 1 = stash.
                    if op == 8 and tuple(args[2:5]) == (0, 0, 1):
                        gained.append((args[0], args[1], day, hour, stage))
            readable += 1
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            OverflowError,
            RuntimeError,
            OSError,
            EOFError,
            bpp_choices.msgpack.UnpackException,
        ):
            damaged += 1
            continue
        if next_map:
            shown_maps.setdefault(frozenset(next_map["offer_ids"]), next_map)
        for iid, tid, day, hour, stage in gained:
            obj = items.setdefault(iid, _item(rid, iid, tid, cat))
            if obj["tid"] != tid:
                raise ValueError(f"Conflicting stash template for {rid}/{iid}")
            obj.setdefault("stash_observations", []).append(
                dict(day=day, hour=hour, stage=stage, battle_day=battle_day)
            )
    return dict(replays_read=readable, replays_missing=missing, replays_unreadable=damaged)


def _card_rules(cache):
    from contextlib import closing
    from encounter_catalog import _readonly
    from item_choices import card_rules

    base = Path(cache) if cache else Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
    with closing(_readonly(base / "GameData.db")) as db:
        return {tid: card_rules(json.loads(raw)) for tid, raw in db.execute("SELECT Id,Data FROM cards")}
