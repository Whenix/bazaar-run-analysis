"""Recover paid merchant shelves from Companion when older runs lack raw game messages."""

from collections import defaultdict
import json
from companion_card_choices import companion_offer_pages
from item_choices import SIZES, TIERS, chance


def shelves(conn, alias, end, catalog, idx):
    pages = companion_offer_pages(conn, [alias], 0, end)
    start = {
        p["offer_seq"]: p
        for p in pages
        if p["evaluable"] and p["closed_by"] != "open_at_cutoff"
    }
    ranges, active, slots = [], None, set(range(3, 7))
    for seq, typ, raw in conn.execute(
        "SELECT seq,type,payloadJson FROM events WHERE runId=? AND type IN ('OptionsPresented','Selected','Sold','Rerolled','RunEnded','CombatStart') ORDER BY seq,id",
        (alias,),
    ):
        e = json.loads(raw)
        b = e.get("Board") or {}
        own = (b.get("playerBoard") or []) + (b.get("playerStash") or [])
        for c in b.get("playerBoard", []):
            sock = (c.get("socketId") or "").removeprefix("Socket_")
            if sock.isdigit() and c.get("type") == "Item" and c.get("size") in SIZES:
                slots.update(range(int(sock), int(sock) + SIZES[c["size"]]))
        if typ == "OptionsPresented":
            shown = {c.get("InstanceId") for c in e.get("Options", [])}
            if active and (
                not shown
                or not shown <= active["ids"]
                or (e["Day"], e["Hour"]) != (active["day"], active["hour"])
            ):
                if e.get("Context") == "ChoiceState":
                    active["resolved"] = True
                active = None
            p = start.get(seq)
            host = b.get("currentEncounterId")
            if (
                p
                and catalog.get(host, {}).get("is_shop")
                and b.get("playerBoard") is not None
                and b.get("playerStash") is not None
            ):
                options = {o["id"]: o for o in p["offers"] if o["type"] == "Item"}
                active = dict(
                    seq=seq,
                    day=p["day"],
                    hour=p["hour"],
                    host=idx(host),
                    gold=b.get("gold"),
                    ids={o["id"] for o in p["offers"]},
                    options=options,
                    selected=set(p["selected_ids"]),
                    resolved=False,
                    balances={},
                    offers={},
                    sets=[],
                    receipts={},
                )
                ranges.append(active)
        elif typ in ("Rerolled", "RunEnded", "CombatStart"):
            if active and typ == "Rerolled":
                active["resolved"] = True
            active = None
        if (
            not active
            or not b
            or (e.get("Day"), e.get("Hour")) != (active["day"], active["hour"])
        ):
            continue
        iid = e.get("InstanceId")
        own_ids = {c.get("instanceId"): c.get("templateId") for c in own}
        if typ == "Selected" and iid in active["selected"]:
            prior = active["balances"].get(iid)
            target = e.get("MergedIntoInstanceId") or iid
            if (
                prior
                and own_ids.get(target) == e.get("TemplateId")
                and type(b.get("gold")) is int
                and prior[0] - b["gold"] == prior[1]
            ):
                active["receipts"][iid] = [seq, iid, prior[1]]
                active["resolved"] = True
        held = {
            idx(c["templateId"])
            for c in own + b.get("playerSkills", [])
            if c.get("type") in ("Item", "Skill") and c.get("templateId")
        }
        active["sets"].append(held)
        spaces = []
        for key, limit in (("playerBoard", len(slots)), ("playerStash", 10)):
            sizes = [
                SIZES.get(c.get("size"))
                for c in b.get(key, [])
                if c.get("type") == "Item"
            ]
            spaces.append(limit - sum(sizes) if key in b and all(sizes) else 0)
        owned = [
            dict(
                tid=c["templateId"],
                tier=TIERS.get(c.get("tier")),
                enchant=c.get("enchant"),
            )
            for c in own
            if c.get("templateId")
        ]
        active["balances"] = {}
        for c in b.get("opponentBoard", []):
            iid = c.get("instanceId")
            o = active["options"].get(iid)
            price = (c.get("attributes") or {}).get("BuyPrice")
            cash = b.get("gold")
            if (
                not o
                or c.get("templateId") != o["template_id"]
                or iid in own_ids
                or type(price) is not int
                or price <= 0
                or type(cash) is not int
            ):
                continue
            active["balances"][iid] = (cash, price)
            info = dict(
                tid=o["template_id"],
                size=SIZES.get(c.get("size")),
                tier=TIERS.get(c.get("tier")),
                enchant=c.get("enchant"),
            )
            why = chance(
                (True, False, True),
                len(active["options"]),
                False,
                price,
                cash,
                info,
                owned,
                spaces,
            )
            active["offers"].setdefault(iid, set()).add(why)
    out = []
    for p in ranges:
        if not p["resolved"] or not p["sets"]:
            continue
        items = defaultdict(list)
        for iid, reason in p["offers"].items():
            items[idx(p["options"][iid]["template_id"])].append((iid, reason))
        offers = []
        for item, entries in items.items():
            iids = [a for a, _ in entries]
            if any(i in p["selected"] and i not in p["receipts"] for i in iids):
                continue
            reasons = set.union(*(v for _, v in entries))
            paid = [p["receipts"][i] for i in iids if i in p["receipts"]]
            offers.append(
                dict(
                    item=item,
                    free=False,
                    available=("available" in reasons or bool(paid)),
                    instances=iids,
                    receipts=paid,
                    reasons=sorted(reasons),
                )
            )
        if offers:
            out.append(
                dict(
                    seq=p["seq"],
                    day=p["day"],
                    hour=p["hour"],
                    host=p["host"],
                    gold=p["gold"],
                    held=sorted(p["sets"][0]),
                    always=sorted(set.intersection(*p["sets"])),
                    ever=sorted(set.union(*p["sets"])),
                    offers=offers,
                )
            )
    return out
