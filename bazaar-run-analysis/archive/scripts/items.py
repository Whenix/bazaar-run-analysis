"""Recover item and skill receipts from the selected local Companion run."""

from contextlib import closing
from functools import cache
import json
import os
from pathlib import Path
import sys

from paths import ANALYSIS_SCRIPTS

sys.path.append(str(ANALYSIS_SCRIPTS))
from encounter_catalog import _readonly, load_catalog
from item_choices import card_rules
from paths import bpp_for_run
from review_shops import default_bpp


TIERS = {"Bronze": "青铜", "Silver": "白银", "Gold": "黄金", "Diamond": "钻石"}


def held_cards(board):
    return {card["instanceId"]: card
            for section in ("playerBoard", "playerStash", "playerSkills")
            for card in board.get(section) or []
            if card.get("instanceId") and card.get("templateId")}


def spawn_actions(card, trigger, tier=None):
    abilities = card.get("Abilities") or {}
    active = (card.get("Tiers") or {}).get(tier, {}).get("AbilityIds", abilities)
    return [ability["Action"] for key, ability in abilities.items() if key in active
            if (ability.get("Trigger") or {}).get("$type") == trigger
            and (ability.get("Action") or {}).get("$type") == "TActionGameSpawnCards"]


def explicit_hour_product(card, product, tier):
    for action in spawn_actions(card, "TTriggerOnHourStarted", tier):
        for group in (action.get("SpawnContext") or {}).get("Groups") or []:
            if any(product in (f.get("Ids") or []) for f in group.get("Filters") or []
                   if f.get("$type") == "TSpawnFilterIdList"):
                return True
    return False


def effect_observer():
    """Keep only immediate changes acknowledged for a single selection."""
    current, receipts = {}, {}

    def observe(packet, request, ops):
        body = packet[1][0]
        if packet[0] == 4:
            current.clear()
            current.update(body[2][1] or {})
        elif packet[0] == 3 and body[1][0] == 0:
            changed = body[1][1] or {}
            if request.get("command") == "SendSelectEncounter":
                args = request.get("command_args") or {}
                iid = args.get("instanceId") or args.get("id")
                fired = {str(v[1]) for code, v in ops if code == 10 and iid in (v[4] or [])}
                if any(code == 6 and v[0] == iid for code, v in ops):
                    xp = [v for code, v in ops if code == 14 and (v[2] is None or v[2] == iid)]
                    receipts[iid] = (current.copy(), changed, fired, xp)
            current.update(changed)
    return observe, receipts


def _attributes(template, receipt):
    old, changed, fired, xp = receipt
    base = template.get("ExperienceAwardUponSelection") or 0
    if base > 1 and any(amount == base and cause == 2 for amount, cause, _ in xp):
        yield f"经验 +{base}"
    stats = {"HealthMax": (11, "最大生命"), "HealthRegen": (12, "生命再生"), "Income": (5, "每日收入")}
    for key, a in (template.get("Abilities") or {}).items():
        if key not in fired or (a.get("Trigger") or {}).get("$type") != "TTriggerOnCardSelected":
            continue
        action = a.get("Action") or {}
        attr = action.get("AttributeType")
        if action.get("$type") == "TActionPlayerRegenApply":
            attr = "HealthRegen"
            expected = (template.get("Attributes") or {}).get("RegenApplyAmount")
        elif action.get("$type") == "TActionPlayerModifyAttribute" and action.get("Operation") == "Add":
            if attr == "Experience":
                amount = sum(v[0] for v in xp if v[1] == 3 and v[2])
                if amount:
                    yield f"经验 +{amount}"
                continue
            value = action.get("Value") or {}
            expected = value.get("Value") if value.get("$type") == "TFixedValue" else None
            if value.get("$type") in {"TReferenceValuePlayerAttribute", "TReferenceValuePlayerAttributeUnscaled"}:
                ref = old.get({"Level": 15, "HealthMax": 11}.get(value.get("AttributeType")))
                modifier = value.get("Modifier") or {}
                scale = (modifier.get("Value") or {}).get("Value")
                if ref is not None and modifier.get("ModifyMode") == "Multiply" and isinstance(scale, (float, int)):
                    expected = round(ref * scale) if modifier.get("ShouldRound") else ref * scale
        else:
            continue
        if attr not in stats:
            continue
        index, label = stats[attr]
        duration = (action.get("Duration") or {}).get("DurationType")
        suffix = "（当天）" if duration == "UntilEndOfDay" else ""
        if index in old and index in changed and expected == changed[index] - old[index] and expected > 0:
            prefix = "永久" if attr == "HealthRegen" and not duration else ""
            yield f"{prefix}{label} +{expected:g}{suffix}"
        elif (attr == "HealthMax" and duration == "UntilEndOfDay" and value.get("AttributeType") == "HealthMax"
              and modifier.get("ModifyMode") == "Multiply" and isinstance(scale, (float, int))):
            yield f"最大生命 +{scale:.0%}{suffix}"


def load_items(run_id, *, catalog=None):
    directory = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
    companion = Path(os.environ["APPDATA"]) / "BazaarDBCompanion/history.db"
    if catalog is None:
        catalog = load_catalog(directory)
    if not companion.is_file():
        return _bpp_partial(run_id, catalog)
    with closing(_readonly(companion)) as db, closing(_readonly(directory / "GameData.db")) as game:
        db.execute("BEGIN")
        match = db.execute("SELECT id,realRunId FROM runs WHERE id=? OR realRunId=? "
                           "ORDER BY eventCount DESC LIMIT 1", (run_id, run_id)).fetchone()
        if not match:
            return _bpp_partial(run_id, catalog)
        alias, real_id = match

        @cache
        def card(tid):
            row = game.execute("SELECT Data FROM cards WHERE Id=?", (tid,)).fetchone()
            return json.loads(row[0]) if row else {}

        events = ((k, json.loads(raw)) for k, raw in db.execute(
            "SELECT type,payloadJson FROM events WHERE runId=? AND type IN "
            "('OptionsPresented','Selected','Sold','Rerolled') ORDER BY seq,id", (alias,)))
        prices = {}
        observe, effect_receipts = effect_observer()
        bpp_path = bpp_for_run(real_id or run_id, default_bpp())
        if bpp_path.is_file():
            from income import _read_receipts
            with closing(_readonly(bpp_path)) as server:
                server.execute("BEGIN")
                prices = _read_receipts(server, real_id or run_id, observe)[2]
        result = _collect(events, catalog, card, prices, effect_receipts)
        start, end, contiguous = db.execute(
            "SELECT max(type='RunStarted' AND json_extract(payloadJson,'$.Day')=1), "
            "max(type='RunEnded'), count(DISTINCT seq)=max(seq)-min(seq)+1 "
            "FROM events WHERE runId=?", (alias,)).fetchone()
        known = {g["id"] for g in result["gains"]}
        result["available"] = (bool(start and end and contiguous)
                               and known == result["origins"].keys()
                               and all(s["id"] in known for s in result["sales"]))
        return result if result["available"] else _bpp_partial(real_id or run_id, catalog, result)


def _bpp_partial(run_id, catalog, result=None):
    """Supplement partial logs. The receipts do not cover all passive grants."""
    from income import _read_receipts
    from passive_items import match_passive_origins
    from skill_rewards import skill_observer
    result = result or {"gains": [], "sales": [], "origins": {}}
    result.setdefault("effects", [])
    result["available"] = False
    path = bpp_for_run(run_id, default_bpp())
    if not path.is_file():
        return result
    affinity = str(ANALYSIS_SCRIPTS / "cores")
    if affinity not in sys.path:
        sys.path.append(affinity)
    from evidence import _bpp_choices
    with closing(_readonly(path)) as db:
        db.execute("BEGIN")
        owned, routes, loot = {}, {}, []
        _bpp_choices(db, run_id, 2**63-1, catalog, owned, routes, loot)
        issued = {}
        observe, apply_skills = skill_observer(catalog)
        sold = _read_receipts(db, run_id, observe, grants=issued)[0]
    game_path = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache/GameData.db"
    if issued and game_path.is_file():
        with closing(_readonly(game_path)) as game:
            match_passive_origins(issued, game)
    got = {g["id"] for g in result["gains"]}
    loot_ids = {g["iid"] for g in loot}
    for pick in [*owned.values(), *(g for g in loot if g["iid"] not in owned)]:
        iid, tid = pick["iid"], pick["tid"]
        if iid in got:
            continue
        source = catalog.get(pick["host"], {}).get("name") or pick.get("source") or "来源未录"
        price = pick.get("price")
        method = "打野战利品" if iid in loot_ids else (f"购买（{price} 金）" if price else "领取")
        if pick.get("merged_into"):
            method += "，并入同名道具"
        origin = dict(day=pick["day"], hour=pick["hour"], source=source, method=method)
        if pick.get("merged_into"):
            origin["merged_into"] = pick["merged_into"]
        result["origins"][iid] = origin
        result["gains"].append(dict(origin, id=iid, tid=tid, name=pick["name"],
                                    kind="技能" if pick.get("kind") == "技能" else "道具"))
        got.add(iid)
    for iid, row in issued.items():
        if iid in got:
            continue
        source, method = _grant_origin(row, catalog)
        tid = row["tid"]
        origin = dict(id=iid, tid=tid, name=catalog.get(tid, {}).get("name") or tid, kind="道具",
                      day=row["day"], hour=row["hour"], source=source, method=method)
        if row["observed"]:
            result["origins"].setdefault(iid, origin)
        else:
            result["origins"][iid] = origin
            result["gains"].append(origin)
    sold_ids = {s["id"] for s in result["sales"]}
    for iid, (day, hour, tid, amount) in sold.items():
        if iid not in sold_ids:
            result["sales"].append(dict(day=day, hour=hour, id=iid, tid=tid,
                                        name=catalog.get(tid, {}).get("name") or tid or "道具名未录"))
    apply_skills(result)
    return result


def _grant_origin(row, catalog):
    def label(tid):
        return catalog.get(tid, {}).get("name") or tid

    before = row["before"]
    host = label(before[3]) if before else None
    if row["observed"]:
        return "来源未录", "首次见于持有记录"
    if row["transformed"]:
        old = label(row["from_tid"]) or "原道具"
        return label(row["maker"]) or host or "道具转化", f"由{old}转化"
    if row.get("passive"):
        maker, when = row["passive"]
        return label(maker), f"{when}（按持有物效果推定）"
    if row["choice"]:
        choice = label(row["choice"])
        source = " · ".join(dict.fromkeys(s for s in (host, choice) if s))
        if row["price"] and row["quantity"] == 1:
            return source, f"付 {row['price']} 金兑换"
        if row["price"]:
            return source, f"共付 {row['price']} 金领取 {row['quantity']} 件"
        return source, "随选择获得"
    if before and before[2] == 9 and row["hour"] == 0 and row["day"] == before[0] + 1:
        return "日初结算", "日初发放"
    if before and before[2] == 1 and host:
        return host, "野怪战后发放"
    return host or "来源未录", "收到道具"


def _collect(events, catalog, card, prices, effect_receipts):
    def name(tid):
        return catalog.get(tid, {}).get("name") or tid or "来源未录"

    receipts, sales, origins, offers = {}, [], {}, {}
    first_seen, map_paths = {}, {}
    last_board, last_slot = {}, None
    chain, area = [], ""
    paid_step = False
    fees = {}
    effects, last_event = [], None

    def priced_source():
        parts = []
        for i, part in enumerate(chain, 1):
            fee = fees.get(tuple(chain[:i]))
            parts.append(f"{part}（共付 {fee} 金）" if fee else part)
        return " · ".join(parts)

    def add(slot, iid, tid, kind, source, method, **extra):
        day, hour = slot
        if iid in receipts:
            return
        origin = dict(day=day, hour=hour, source=source, method=method)
        origins[iid] = origin
        receipts[iid] = dict(origin, id=iid, tid=tid, name=name(tid), kind=kind, **extra)

    for event_type, e in events:
        slot = e.get("Day"), e.get("Hour")
        if not all(type(x) is int for x in slot):
            continue
        board = e.get("Board") or {}
        owned = held_cards(board)
        iid, tid = e.get("InstanceId"), e.get("TemplateId")
        host = board.get("currentEncounterId")
        kind = e.get("CardKind")
        if event_type == "OptionsPresented":
            ctx = e.get("Context")
            if ctx == "ChoiceState":
                chain = []
                paid_step = False
                fees.clear()
            elif ctx == "LevelUpState" and not host:
                chain = ["升级"]
                paid_step = False
                fees.clear()
            if host and (not chain or chain[-1] != name(host)):
                chain.append(name(host))
            source = " · ".join(chain) or name(host)
            shelf = {c.get("instanceId"): c for c in (board.get("opponentBoard") or [])
                     + (board.get("opponentSkills") or [])}
            for opt in e.get("Options") or []:
                oi, ot = opt.get("InstanceId"), opt.get("TemplateId")
                if not oi or not ot:
                    continue
                if ctx == "ChoiceState":
                    map_paths[oi] = ot
                if oi not in owned:
                    price = (shelf.get(oi, {}).get("attributes") or {}).get("BuyPrice")
                    offers[oi] = (ot, slot, ctx, host, source, price, priced_source() or source)
        elif event_type == "Rerolled":
            offers.clear()
        elif event_type == "Selected" and iid and tid:
            page = offers.get(iid)
            matched = page and page[0] == tid
            is_map = map_paths.get(iid) == tid
            if is_map:
                chain = ["玩家战" if iid.startswith("pvp_") else name(tid)]
                area = chain[0]
            elif matched and kind not in ("Item", "Skill"):
                parent = page[4] if page[4] != "来源未录" else ""
                chain = list(dict.fromkeys(x for x in [*parent.split(" · "), name(tid)] if x))
                fees.pop(tuple(chain), None)
                if prices.get(iid, 0) > 0:
                    fees[tuple(chain)] = prices[iid]
                    paid_step = True
                elif last_slot == slot and type(last_board.get("gold")) is int and type(board.get("gold")) is int:
                    paid_step |= last_board["gold"] > board["gold"]
            elif kind in ("Item", "Skill"):
                merged = e.get("MergedIntoInstanceId")
                if owned.get(merged or iid, {}).get("templateId") == tid:
                    source, method, when = "来源未录", "取得", slot
                    overnight = matched and page[1] == (slot[0]-1, 6) and slot[1] == 0
                    if matched and (page[1] == slot or overnight):
                        _, when, ctx, source_tid, _, price, source = page
                        rules = card_rules(card(source_tid))
                        if prices.get(iid, 0) > 0:
                            method = f"购买（{prices[iid]} 金）"
                        elif ctx == "LootState":
                            method = "打野战利品" if catalog.get(source_tid, {}).get("type") == "monster" else "战利品"
                        elif ctx == "LevelUpState":
                            method = "升级奖励"
                        elif rules and rules[1]:
                            method = "领取" if paid_step else "免费领取"
                        elif rules and rules[1] is False and type(price) is int:
                            method = "免费领取" if price == 0 else "购买"
                            if price > 0 and last_slot == slot and type(board.get("gold")) is int and last_board.get("gold") == board["gold"] + price:
                                method = f"购买（{price} 金）"
                    if merged:
                        method += "，并入同名道具" if kind == "Item" else "，并入同名技能"
                    add(when, iid, tid, "道具" if kind == "Item" else "技能", source, method,
                        **({"merged_into": merged} if merged else {}))
        elif event_type == "Sold" and iid and tid:
            sales.append(dict(day=slot[0], hour=slot[1], id=iid, tid=tid, name=name(tid)))

        if board:
            if event_type == "Selected" and kind not in ("Item", "Skill") and tid:
                source = " · ".join(chain) or name(tid)
                last_event = (slot, source, catalog.get(tid, {}).get("description") or "")
                if iid in effect_receipts:
                    for label in _attributes(card(tid), effect_receipts[iid]):
                        effects.append(dict(day=slot[0], hour=slot[1], name=label, source=source))
            previous_owned = held_cards(last_board)
            for key in owned.keys() & previous_owned.keys():
                old, new = previous_owned[key], owned[key]
                if key == e.get("MergedIntoInstanceId") or old["templateId"] != new["templateId"]:
                    continue
                item = name(new["templateId"])
                diff, marker = None, None
                if (old.get("tier") in TIERS and new.get("tier") in TIERS and
                        tuple(TIERS).index(new["tier"]) > tuple(TIERS).index(old["tier"])):
                    diff, marker = f"{item}升至{TIERS[new['tier']]}", "升级"
                enchant = new.get("enchantment")
                if enchant and enchant != old.get("enchantment"):
                    label = {"Shielded": "护盾", "Mossy": "长青"}.get(enchant, enchant)
                    diff, marker = f"{item}获得{label}附魔", "附魔"
                if diff and last_event and marker in last_event[2] and (
                        last_event[0] == slot or (slot[1] == 0 and last_event[0] == (slot[0]-1, 6))):
                    when, source, _ = last_event
                    effects.append(dict(day=when[0], hour=when[1], name=diff, source=source))
            granted = set(e.get("GrantedInstanceIds") or [])
            for new_id, c in owned.items():
                if new_id in first_seen and new_id not in granted:
                    continue
                first_seen.setdefault(new_id, (slot, c))
                if new_id == iid or not last_board or new_id in offers or new_id in receipts:
                    continue
                product = c["templateId"]
                source = method = None
                if slot != last_slot and event_type == "Selected":
                    makers = {h["templateId"] for h in held_cards(last_board).values()
                              if explicit_hour_product(card(h["templateId"]), product, h.get("tier"))}
                    if len(makers) == 1:
                        source, method = area or "时段开始", f"{name(makers.pop())}每小时生成"
                elif event_type == "Sold" and spawn_actions(card(tid), "TTriggerOnCardSold"):
                    source, method = " · ".join(chain) or area or "来源未录", f"出售{name(tid)}时生成"
                if not method and new_id in granted:
                    if kind in ("Item", "Skill") and spawn_actions(card(tid), "TTriggerOnCardPurchased"):
                        source, method = " · ".join(chain) or area or "来源未录", f"买入{name(tid)}时生成"
                    elif kind == "EncounterStep" and spawn_actions(card(tid), "TTriggerOnCardSelected"):
                        source, method = " · ".join(chain), "事件发放"
                        if prices.get(iid, 0) > 0:
                            if len(granted) == 1:
                                method = f"付 {prices[iid]} 金兑换"
                            else:
                                source = priced_source()
                    else:
                        source, method = "来源未录", "随时段开始获得" if slot != last_slot else "随选择获得"
                if method:
                    add(slot, new_id, product, "技能" if c.get("type") == "Skill" else "道具", source, method)
            last_board, last_slot = board, slot

    for iid, (slot, c) in first_seen.items():
        if iid not in receipts:
            tid = c["templateId"]
            origins[iid] = dict(id=iid, tid=tid, name=name(tid), kind="技能" if c.get("type") == "Skill" else "道具",
                                day=slot[0], hour=slot[1], source="来源未录", method="首次见于持有记录")
    gains = sorted(receipts.values(), key=lambda g: (g["day"], g["hour"]))
    return {"gains": gains, "sales": sales, "origins": origins, "effects": effects}
