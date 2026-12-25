"""Join the transaction receipts to Companion's before/after wallet snapshots."""

import json
import sys

from paths import ANALYSIS_SCRIPTS
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path

sys.path.append(str(ANALYSIS_SCRIPTS))
from bpp_choices import _state, _unpack, msgpack
from encounter_catalog import load_catalog
from passive_items import update_held
from paths import WEB_BPP, bpp_for_run
from review_shops import ROAMING, connect, default_bpp


def _issued_items(ops, entities, grants, clock, before, request, held=()):
    """Record instance identities even when an item was granted or transformed off the shelf."""
    args = request.get("command_args") or {}
    clicked = args.get("id") or args.get("instanceId")
    if grants is not None:
        triggers = {v[0]: v[4] for op, v in ops if op == 10}
        ack = next((v for op, v in ops if op == 6 and v[0] == clicked), None)
        quantity = sum(1 for code, v in ops if code == 8 and v[2:4] == [0, 0])
        observed_only = request.get("command") in {"SendInitializeRun", "ReestablishSession"}
    for op, data in ops:
        if op == 8:
            cards = [data]
        elif op == 25:
            cards = data[2]
        elif op == 26:
            cards = [data[0]]
        else:
            continue
        for iid, tid, kind, owner, section, _ in cards:
            entities[iid] = tid, kind
            if grants is None or kind != 0 or owner != 0 or section not in (0, 1) or iid in grants:
                continue
            casters = (triggers.get(data[0]) or []) if op == 25 else []
            grants[iid] = dict(tid=tid, day=clock[0], hour=clock[1], before=before,
                               held=tuple(entities[k][0] for k in held if k in entities and entities[k][0]),
                               active={entities[k][0] for ids in triggers.values() for k in ids or [] if k in entities},
                               observed=observed_only or op == 26, transformed=op == 25,
                               from_tid=entities.get(data[1], (None,))[0] if op == 25 else None,
                               maker=entities.get(casters[0], (None,))[0] if len(casters) == 1 else None,
                               choice=entities.get(clicked, (None,))[0] if ack else None,
                               price=ack[1] if ack else None,
                               quantity=quantity)


def _read_receipts(db, run_id, observe=None, *, grants=None, day_openings=None):
    sales, payouts, buys, hunts = {}, {}, {}, {}
    commands, entities = {}, {}
    spent, daily_rerolls = Counter(), defaultdict(list)
    previous = None
    before = None
    wallet = None
    held = set()
    broken = False
    if db is not None:
        rows = db.execute("SELECT seq,kind,payload_json FROM run_events WHERE run_id=? "
                          "AND kind IN ('stream_command','stream_message','pve_combat_recorded') "
                          "ORDER BY seq", (run_id,))
        for seq, kind, raw in rows:
            try:
                record = json.loads(raw)
                if kind == "pve_combat_recorded":
                    key = record["day"], record["hour"], record["encounter_id"]
                    hunts[key] = record.get("gold_thresholds_hit")
                    continue
                if kind == "stream_command":
                    commands[seq] = record
                    continue
                packet = _unpack(record["message"])
                context, ops = _state(packet, entities)
                request = commands.get(record.get("responds_to_seq"), {})
                if day_openings is not None and context is not None:
                    data = packet[1][0]
                    day, hour = context[:2]
                    if packet[0] == 4:
                        wallet = (data[2][1] or {}).get(4)
                        if (day, hour) == (1, 0) and request.get("command") == "SendInitializeRun" and type(wallet) is int:
                            day_openings.setdefault(1, wallet)
                    elif packet[0] == 3:
                        # The day-change packet can credit income and other effects together.
                        # The wallet before applying its delta is the amount carried into the day.
                        if (hour == 0 and before and before[:2] == (day - 1, 6) and type(wallet) is int
                                and any(code == 17 and values[0] == day for code, values in ops)):
                            day_openings.setdefault(day, wallet)
                        if data[1][0] == 0:
                            wallet = (data[1][1] or {}).get(4, wallet)
                if packet[0] == 4 and grants is not None:
                    held = {c[0] for c in packet[1][0][3] if c[10] == 0 and
                            (c[8] == 1 or c[8] == 0 and c[12] in (0, 1))}
                if packet[0] == 3:
                    _issued_items(ops, entities, grants, context, before, request, held)
                    if grants is not None:
                        update_held(held, entities, ops, request)
                if context is not None:
                    before = context
                if observe is not None and context is not None:
                    observe(packet, commands.get(record.get("responds_to_seq"), {}), ops)
                if packet[0] == 4:
                    previous = None
                if packet[0] != 3:
                    continue
                day, hour = context[:2]
                scene = packet[1][0][5]
                args = request.get("command_args") or {}
                for code, values in ops:
                    if code == 6:
                        # A merge receipt may name the surviving card instead of the clicked copy.
                        iid = args.get("instanceId") or args.get("id") or values[0]
                        price = values[1]
                        buys[iid] = price
                        spent[day] += price
                    elif code == 7:
                        iid, amount = values[:2]
                        sales[iid] = day, hour, entities.get(iid, (None,))[0], amount
                    elif code == 15:
                        payouts[day] = values[0]
                if request.get("command") == "SendReRollSelection" and previous:
                    if (previous[:2] == scene[:2] and scene[4] and
                            set(previous[4] or []).isdisjoint(scene[4])):
                        cost = previous[2] or 0
                        spent[day] += cost
                        daily_rerolls[day, hour].append(cost)
                previous = scene
            except (KeyError, ValueError, IndexError, TypeError, msgpack.UnpackException):
                broken = True
                previous = None
                before = None
                wallet = None
                held.clear()
    return sales, payouts, buys, hunts, spent, daily_rerolls, broken


def load_income(run_id, *, catalog=None):
    if catalog is None:
        catalog = load_catalog()

    def name(tid):
        return catalog.get(tid, {}).get("name") or tid or "道具名未记录"

    entries, notes, end_gold = [], defaultdict(set), {}
    day_openings = {}

    def credit(day, hour, kind, source, amount, **detail):
        if amount > 0 or (kind == "daily" and amount == 0):
            entries.append(dict(day=day, hour=hour, kind=kind, source=source, amount=amount, **detail))

    with ExitStack() as stack:
        bpp_path = bpp_for_run(run_id, default_bpp())
        companion_path = ROAMING / "BazaarDBCompanion/history.db"
        bpp = connect(stack, bpp_path) if bpp_path.is_file() else None
        if bpp_path == WEB_BPP:
            row = bpp.execute("SELECT income FROM web_records WHERE run_id=?", (run_id,)).fetchone()
            if row and row[0]:
                ledger = json.loads(row[0])
                _read_receipts(bpp, run_id, day_openings=day_openings)
                if ledger.get("opening_gold") is not None:
                    day_openings.setdefault(1, ledger["opening_gold"])
                return dict(ledger, day_openings=day_openings)
        db = connect(stack, companion_path) if companion_path.is_file() else None
        run = db.execute("SELECT id,realRunId FROM runs WHERE id=? OR realRunId=? "
                         "ORDER BY eventCount DESC LIMIT 1", (run_id, run_id)).fetchone() if db else None
        companion_id = run[0] if run else run_id
        server_id = (run[1] or companion_id) if run else run_id
        sales, payouts, buys, hunts, spent, rerolls, broken = _read_receipts(bpp, server_id, day_openings=day_openings)
        sale_values = {iid: receipt[3] for iid, receipt in sales.items()}
        seen_sales, seen_payouts = set(), set()
        previous = {}
        previous_gold = opening = None
        rolling = started = ended = False
        start_without_clock = False
        days = set()
        rows = db.execute("SELECT type,payloadJson FROM events WHERE runId=? AND type IN "
                          "('RunStarted','RunEnded','Sold','OptionsPresented','Selected','Rerolled') "
                          "ORDER BY seq,id", (companion_id,)) if db is not None else ()
        for kind, raw in rows:
            event = json.loads(raw)
            board = event.get("Board") or {}
            day = event.get("Day", board.get("day"))
            hour = event.get("Hour", board.get("hour"))
            if not isinstance(day, int) or not isinstance(hour, int):
                # Earlier Companion builds emitted RunStarted before the first board.
                if kind == "RunStarted":
                    start_without_clock = True
                continue
            days.add(day)
            if kind == "RunStarted":
                started = (day, hour) == (1, 0)
            if kind == "RunEnded":
                ended = True
            if kind == "Rerolled":
                rolling = True
                continue
            gold = board.get("gold", event.get("Gold"))
            if not isinstance(gold, int):
                continue
            end_gold[day] = gold
            if previous_gold is None:
                if (start_without_clock and kind == "OptionsPresented" and (day, hour) == (1, 0)
                        and board.get("runState") == "Choice"):
                    started = True
                if (day, hour) == (1, 0) and started:
                    opening = gold
                    day_openings.setdefault(1, gold)
                previous, previous_gold = board, gold
                continue
            delta = gold - previous_gold
            if (hour == 0 and previous.get("day") == day - 1 and previous.get("hour") == 6
                    and delta == payouts.get(day, previous.get("income"))):
                day_openings.setdefault(day, previous_gold)
            iid, tid = event.get("InstanceId"), event.get("TemplateId")
            prehost = previous.get("currentEncounterId")
            if rolling:
                costs = rerolls[day, hour]
                if costs:
                    delta += costs.pop(0)
                else:
                    notes[day].add("部分刷新缺少价格回执")
            rolling = False
            if day != previous.get("day") and day in payouts and day not in seen_payouts:
                credit(day, 0, "daily", "每日自动收入", payouts[day])
                delta -= payouts[day]
                seen_payouts.add(day)
            elif (previous.get("day") == day - 1 and hour == 0 and
                  previous.get("income") == delta and delta >= 0):
                credit(day, 0, "daily", "每日自动收入", delta)
                delta = 0
                seen_payouts.add(day)
            if kind == "Sold":
                if not tid:
                    cards = (previous.get("playerBoard") or []) + (previous.get("playerStash") or [])
                    tid = sales.get(iid, (None, None, None))[2] or next(
                        (c.get("templateId") for c in cards if c.get("instanceId") == iid), None)
                if iid in sales:
                    amount = sales[iid][3]
                else:
                    cards = (previous.get("playerBoard") or []) + (previous.get("playerStash") or [])
                    quote = next(((c.get("attributes") or {}).get("SellPrice")
                                  for c in cards if c.get("instanceId") == iid), None)
                    amount = delta if delta >= 0 and quote == delta else 0
                    if delta >= 0 and quote == delta:
                        sale_values[iid] = delta
                    else:
                        notes[day].add("部分售出缺少实收金额")
                credit(day, hour, "sale", "卖出 · " + name(tid), amount, id=iid, tid=tid)
                seen_sales.add(iid)
                delta -= amount
            # Stock sometimes advances before the matching click reaches Companion.
            # Add a paid cost back only for an option that itself grants gold.
            gold_option = kind == "Selected" and "金币" in catalog.get(tid, {}).get("description", "")
            if gold_option:
                delta += buys.get(iid, 0)
            if delta > 0:
                if previous.get("runState") == "Combat" and (day, hour) == (
                        previous.get("day"), previous.get("hour")):
                    hit = hunts.get((day, hour, prehost))
                    source = "打野 · " + name(prehost)
                    if hit is not None and hit != delta:
                        source += "（含其他战后收益）"
                    credit(day, hour, "monster", source, delta)
                elif gold_option:
                    host = name(prehost) if prehost else "升级" if previous.get("runState") == "LevelUp" else ""
                    source = " · ".join(s for s in (host, name(tid)) if s)
                    credit(day, hour, "event", source, delta)
                else:
                    credit(day, hour, "other", "其他入账（来源待核）", delta)
                    notes[day].add("部分入账只记录了余额变化")
            previous, previous_gold = board, gold

    for iid, (day, hour, tid, amount) in sales.items():
        if iid not in seen_sales:
            days.add(day)
            credit(day, hour, "sale", "卖出 · " + name(tid), amount, id=iid, tid=tid)
            notes[day].add("部分交易缺少余额快照")
    for day, amount in payouts.items():
        if day not in seen_payouts:
            days.add(day)
            credit(day, 0, "daily", "每日自动收入", amount)
            notes[day].add("日结缺少余额快照")
    totals = Counter()
    for row in entries:
        totals[row["day"]] += row["amount"]
    for day in days:
        begin = opening if day == 1 else end_gold.get(day - 1)
        if (broken or not buys or begin is None or day not in end_gold or
                begin + totals[day] - spent[day] != end_gold[day]):
            notes[day].add("当日收支未对平，仅列已确认收入")
            # A late notification can display the same receipt in two snapshots.
            entries = [r for r in entries if r["day"] != day or r["kind"] != "other"]
    if days and not ended:
        notes[max(days)].add("缺少结算余额")
    entries.sort(key=lambda row: (row["day"], row["hour"]))
    return dict(entries=entries, complete=bool(days) and not notes and started and ended,
                day_openings=day_openings, opening_gold=day_openings.get(1, opening), sale_values=sale_values, notes={str(day): "；".join(sorted(reasons))
                                             for day, reasons in notes.items()},
                incomplete_days=sorted(notes))
