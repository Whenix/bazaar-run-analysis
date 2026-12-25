"""Read confirmed player skill receipts from the BazaarPlusPlus stream."""

from bpp_choices import _state


TIERS = ("青铜", "白银", "黄金", "钻石", "传奇")


def skill_observer(catalog):
    entities, learned, upgrades = {}, {}, {}
    previous = None

    def observe(packet, request, ops):
        nonlocal previous
        before = previous
        previous, _ = _state(packet, entities)
        for code, a in ops:
            if code == 8:
                entities[a[0]] = a[1], a[2]
        command = request.get("command")
        if packet[0] != 3 or not before or command == "SendInitializeRun":
            return
        day, hour, state, host, offers = before
        args = request.get("command_args") or {}
        clicked = args.get("id") or args.get("instanceId")
        sold = args.get("cardId")
        price = {a[0]: a[1] for code, a in ops if code == 6}
        attached = {a[0] for code, a in ops if code == 21 and a[1] == 0}
        source = catalog.get(host, {}).get("name") or {5: "升级", 6: "打野战利品"}.get(state, "来源未录")

        def add(iid, tid, method):
            entry = catalog.get(tid, {})
            if entry.get("type") == "skill" and iid not in learned:
                learned[iid] = dict(id=iid, tid=tid, name=entry["name"], kind="技能", day=day,
                                    hour=hour, source=source, method=method)

        if command == "SendSelectSkill" and clicked in offers:
            tid = entities.get(clicked, (None,))[0]
            merge = next((a for code, a in ops if code == 4 and a[0] == clicked), None)
            if merge and merge[1] in price and entities.get(merge[1], (tid,))[0] == tid:
                tier = merge[2]
                entry = catalog.get(tid, {})
                if entry.get("type") == "skill" and type(tier) is int and 0 <= tier < len(TIERS):
                    upgrades[clicked] = dict(day=day, hour=hour, name=f"{entry['name']}升至{TIERS[tier]}", source=source)
            elif clicked in price and clicked in attached:
                method = (f"购买（{price[clicked]} 金）" if price[clicked] else
                          {5: "升级奖励", 6: "打野战利品"}.get(state, "学习"))
                add(clicked, tid, method)
        # A direct grant has both an owned skill placement and an attachment.
        # Offers, opponent skills and session restoration are distinct packets.
        acknowledged_sale = command == "SendSellCard" and any(code == 7 and a[0] == sold for code, a in ops)
        selected = clicked in price and clicked in offers
        for code, a in ops:
            if code == 8 and a[2:4] == [1, 0] and a[0] in attached and (acknowledged_sale or selected):
                sold_name = catalog.get(entities.get(sold, (None,))[0], {}).get("name")
                method = f"出售{sold_name}时获得" if acknowledged_sale and sold_name else "获得技能"
                add(a[0], a[1], method)

    def apply(result):
        known = {row["id"] for row in result["gains"]}
        existing = {(e["day"], e["hour"], e["name"]) for e in result["effects"]}
        for record in learned.values():
            if record["id"] not in known:
                result["gains"].append(record)
                result["origins"][record["id"]] = {k: record[k] for k in ("day", "hour", "source", "method")}
        # Companion may represent a merged copy as a newly acquired skill.
        # Keep the attachment of the original skill and display this later change once.
        result["gains"][:] = [row for row in result["gains"] if row["id"] not in upgrades]
        for effect in upgrades.values():
            if (effect["day"], effect["hour"], effect["name"]) not in existing:
                result["effects"].append(effect)

    return observe, apply
