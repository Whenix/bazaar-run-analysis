"""Decode BPP shop inventories and selection receipts for a run."""

import json
from pathlib import Path

import bpp_choices as protocol
from bpp_cores import INIT_ID
from item_choices import chance, rule

CACHE = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
CARD_SIZE = {"Small": 1, "Medium": 2, "Large": 3}
ITEMS = set()


def fresh(tid=None, kind=None):
    return dict(
        tid=tid,
        kind=kind,
        size=None,
        tier=None,
        enchant=None,
        price=None,
        owner=None,
        section=None,
        slot=None,
    )


def full_cards(rows):
    cards = {}
    for c in rows:
        card = fresh(c[1], c[8])
        card.update(
            price=(c[2] or {}).get(37),
            enchant=c[3],
            tier=c[7],
            size=c[9],
            owner=c[10],
            slot=c[11],
            section=c[12],
        )
        cards[c[0]] = card
    return cards


def update_cards(cards, update):
    for op, a in update[0]:
        if op == 1:
            cards[a[0]] = fresh(a[1], a[2])
        elif op in (2, 7):
            cards.pop(a[0], None)
        elif op == 4:
            cards.pop(a[0], None)
            if a[1] in cards:
                cards[a[1]]["tier"] = a[2]
        elif op == 5 and a[0] in cards:
            cards[a[0]].update(owner=a[1], section=a[2], slot=a[3])
        elif op == 6 and a[0] in cards and a[4] is not None:
            cards[a[0]].update(owner=a[4], section=a[3], slot=a[2])
        elif op == 9 and a[0] in cards:
            cards[a[0]]["tier"] = a[1]
        elif op == 21 and a[0] in cards:
            cards[a[0]]["owner"] = a[1]
        elif op in (8, 25, 26):
            removed = [a[1]] if op == 25 else a[1] if op == 26 else []
            restored = a[2] if op == 25 else [a[0]] if op == 26 else [a]
            for iid in removed:
                cards.pop(iid, None)
            for iid, tid, kind, owner, section, slot in restored:
                card = cards.setdefault(iid, fresh(tid, kind))
                card.update(tid=tid, kind=kind, owner=owner, section=section, slot=slot)
    for iid, delta in (update[3] or {}).items():
        if iid not in cards:
            continue
        card = cards[iid]
        if 37 in (delta[1] or {}):
            card["price"] = delta[1][37][-1]
        for index, key in ((2, "enchant"), (6, "size"), (8, "tier")):
            if delta[index] is not None:
                card[key] = delta[index]
        if delta[5]:
            for key, value in zip(("owner", "slot", "section"), delta[5]):
                if value is not None:
                    card[key] = value


def compact_owned(cards):
    return sorted(
        (
            [iid, c["tid"], c["section"], c["slot"], c["tier"]]
            for iid, c in cards.items()
            if c["kind"] == 0 and c["owner"] == 0 and c["section"] in (0, 1)
        ),
        key=lambda c: (c[2], c[3] if c[3] is not None else 99, c[0]),
    )


def same_stock(before, after):
    return (
        before[:4] == after[:4] and bool(after[4]) and set(after[4]) <= set(before[4])
    )


def view(state, live, full, cards, entities, sizes, limits, wallet, level, page):
    day, hour, scene, host, offered = state
    options = [
        dict(
            id=i,
            tid=entities.get(i, (None, None))[0],
            kind=entities.get(i, (None, None))[1],
            quote=cards.get(i, {}).get("price"),
            tier=cards.get(i, {}).get("tier"),
        )
        for i in offered
    ]
    owned = compact_owned(cards)
    rules = rule(live[6])
    if rules and any(o["tid"] in ITEMS for o in options):
        spaces = list(limits)
        held = [cards[c[0]] for c in owned]
        for c in held:
            size = c["size"] or sizes.get(c["tid"])
            spaces[c["section"]] -= size if size else 10
        cost, reroll = live[3:5] if full else live[2:4]
        can_reroll = (
            bool(reroll)
            and isinstance(cost, int)
            and isinstance(wallet, int)
            and cost <= wallet
        )
        for opt in options:
            if opt["tid"] in ITEMS:
                c = cards.get(opt["id"])
                if not c or any(x[0] == opt["id"] for x in owned):
                    opt["available"] = "owned" if c else "unmapped"
                    continue
                opt["available"] = chance(
                    rules,
                    len({o["tid"] for o in options}),
                    can_reroll,
                    c["price"],
                    wallet,
                    c,
                    held,
                    spaces,
                )
    skills = [
        [i, c["tid"]] for i, c in cards.items() if c["kind"] == 1 and c["owner"] == 0
    ]
    return dict(
        page=page,
        day=day,
        hour=hour,
        state=scene,
        host=host,
        gold=wallet,
        level=level,
        owned=owned,
        skills=skills,
        offers=options,
        rules=rules,
    )


def companion_balances(db, rid):
    alias = db.execute(
        "SELECT id FROM runs WHERE id=? OR realRunId=? ORDER BY eventCount DESC LIMIT 1",
        (rid, rid),
    ).fetchone()
    balances = {}
    if alias:
        for (raw,) in db.execute(
            "SELECT payloadJson FROM events WHERE runId=? AND type='OptionsPresented' "
            "ORDER BY seq,id",
            (alias[0],),
        ):
            event = json.loads(raw)
            gold = (event.get("Board") or {}).get("gold")
            ids = tuple(
                sorted(
                    o["InstanceId"]
                    for o in event.get("Options") or []
                    if o.get("InstanceId")
                )
            )
            if ids and isinstance(gold, int):
                balances.setdefault(ids, gold)
    return balances


def read_stream(db, rid, sizes, balances):
    cards, entities, pending = {}, {}, {}
    state, live, wallet, level = None, None, None, None
    limits = [4, 10]
    decisions, pvp, errors = [], [], []
    opening = False
    initialized = False
    has_full_layout = False
    began = set()
    watched_pages = set()
    stock_views, first_core_view = [], {}
    active_stock, page_seq = None, None
    for seq, kind, raw in db.execute(
        "SELECT seq,kind,payload_json FROM run_events WHERE run_id=? AND kind IN "
        "('stream_command','stream_message','pvp_combat_recorded','pve_combat_recorded') ORDER BY seq",
        (rid,),
    ):
        payload = json.loads(raw)
        if kind in ("pvp_combat_recorded", "pve_combat_recorded"):
            if kind == "pvp_combat_recorded":
                pvp.append((seq, payload["battle_id"]))
            continue
        if kind == "stream_command":
            command = payload["command"]
            if command == "SendInitializeRun":
                began.add(seq)
            if command not in protocol.ACTIONS or not initialized or not state:
                continue
            day, hour, scene, host, offered = state
            if not offered:
                continue
            if level is None or (level > 3 and page_seq not in watched_pages):
                continue
            args = payload.get("command_args") or {}
            picked = args.get("id") or args.get("instanceId")
            if command.startswith("SendSelect") and picked not in offered:
                continue
            rec = view(
                state,
                live,
                has_full_layout,
                cards,
                entities,
                sizes,
                limits,
                wallet,
                level,
                page_seq,
            )
            rec.update(
                seq=seq,
                action=protocol.ACTIONS[command],
                picked=picked,
                command=command,
            )
            pending[seq] = (rec, state)
            continue
        try:
            pkt = protocol._unpack(payload["message"])
            if pkt[0] not in (3, 4):
                continue
            ref = payload.get("responds_to_seq")
            data = pkt[1][0]
            has_full_layout = pkt[0] == 4
            if has_full_layout:
                entities = {}
                cards = full_cards(data[3])
                for k in (0, 1):
                    limits[k] = data[2][2].bit_count() if k == 0 else 10
                attrs = data[2][1] or {}
                wallet, level = attrs.get(4), attrs.get(15)
                if (
                    data[0][1:3] == [1, 0]
                    and level == 1
                    and began
                    and not compact_owned(cards)
                ):
                    opening = True
                initialized = True
                pending.clear()
                live = data[1]
            else:
                if not initialized:
                    continue
                update_cards(cards, data)
                if data[1][0] == 0:
                    attrs = data[1][1] or {}
                    wallet, level = attrs.get(4, wallet), attrs.get(15, level)
                for op, a in data[0]:
                    if op == 19 and a[2] in (0, 1):
                        limits[a[2]] = a[1].bit_count()
                live = data[5]
            state, ops = protocol._state(pkt, entities)
            # Combat can award gold without echoing the balance in the despawn delta.
            # The PvP audit row can arrive after the next day's authoritative deposit.
            if state[2] in (1, 9):
                wallet = None
            shown_gold = (
                balances.pop(tuple(sorted(state[4])), None) if state[4] else None
            )
            if wallet is None and shown_gold is not None:
                wallet = shown_gold
            linked = pending.pop(ref, None)
            if linked and not has_full_layout:
                rec, before = linked
                probe = dict(
                    action=rec["action"],
                    requested={"id": rec["picked"]},
                    game_state=rec["state"],
                    context_template_id=rec["host"],
                    is_route=rec["state"] == 0,
                    offers=rec["offers"],
                    confirmed=False,
                )
                protocol._acknowledge(probe, state, ops)
                if probe["confirmed"]:
                    rec["day"], rec["hour"] = (
                        probe.get("day", rec["day"]),
                        probe.get("hour", rec["hour"]),
                    )
                    rec.update(
                        paid=probe.get("price_paid"),
                        after_gold=wallet,
                        closed=not same_stock(before, state),
                        ack=seq,
                    )
                    decisions.append(rec)
            if not active_stock or not same_stock(active_stock, state):
                page_seq = seq
            active_stock = state
            targeted = any(entities.get(i, (None,))[0] in ITEMS for i in state[4])
            if state[2] in (2, 5, 6) and (targeted or state[3] == INIT_ID):
                snap = view(
                    state,
                    live,
                    has_full_layout,
                    cards,
                    entities,
                    sizes,
                    limits,
                    wallet,
                    level,
                    page_seq,
                )
                if targeted:
                    watched_pages.add(page_seq)
                    stock_views.append(dict(snap, observed=seq))
                elif state[3] == INIT_ID:
                    first_core_view.setdefault(page_seq, dict(snap, observed=seq))
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            OverflowError,
            protocol.msgpack.UnpackException,
        ) as exc:
            errors.append([seq, type(exc).__name__])
            state, initialized, active_stock = None, False, None
            pending.clear()
    return opening, decisions, pvp, errors, stock_views, first_core_view


def picked(r):
    return next((o["tid"] for o in r["offers"] if o["id"] == r["picked"]), None)
