"""Match confirmed encounter-internal picks to the map encounter that hosted them."""

from collections import defaultdict
import json

from companion_choices import _milliseconds


ENCOUNTERS = {"encounter", "event", "merchant", "monster", "combat", "step", "pedestal"}


def companion_steps(db, alias):
    offered, selected = {}, []
    for kind, timestamp, raw in db.execute(
        """SELECT type,timestampUtc,payloadJson FROM events WHERE runId=?
           AND type IN ('OptionsPresented','Selected') ORDER BY seq,id""", (alias,)
    ):
        e = json.loads(raw)
        if kind == "OptionsPresented":
            host = (e.get("Board") or {}).get("currentEncounterId")
            if host and e.get("Context") == "EncounterState":
                for option in e.get("Options") or []:
                    if option.get("InstanceId"):
                        offered[option["InstanceId"]] = (option.get("TemplateId"), e["Day"], e["Hour"], host)
        else:
            iid = e.get("InstanceId")
            page = offered.pop(iid, None)
            if page and page[0] and page[0] == e.get("TemplateId"):
                tid, day, hour, host = page
                selected.append((day, hour, _milliseconds(timestamp), iid, tid, host, None))
    return selected


def attach_steps(map_pages, server_pages, companion, catalog):
    by_slot = defaultdict(list)
    for day, hour, ts, iid, tid, host, price in companion:
        by_slot[day, hour].append((ts, iid, tid, host, price))
    for page in server_pages:
        pick = page.get("chosen")
        if (page.get("game_state") != 2 or not page.get("confirmed") or not pick
                or pick["id"] not in {o["id"] for o in page["offers"]}):
            continue
        by_slot[page["day"], page["hour"]].append(
            (page["ts_ms"], pick["id"], pick["template_id"], page["context_template_id"], page.get("price_paid"))
        )

    roots = defaultdict(list)
    for page in map_pages:
        if pick := page.get("chosen"):
            roots[page["day"], page["hour"]].append((pick["template_id"], page))
    for slot, pages in roots.items():
        hosts = defaultdict(set)
        for index, (tid, _) in enumerate(pages):
            hosts[tid].add(index)
        placed = {}
        for _, iid, tid, host, price in sorted(by_slot[slot], key=lambda e: e[0]):
            card = catalog.get(tid, {})
            if card.get("type") not in ENCOUNTERS or len(hosts.get(host, ())) != 1:
                continue
            index = next(iter(hosts[host]))
            if iid in placed:
                existing = placed[iid]
                if existing["tid"] == tid and price is not None:
                    existing["price"] = price
                continue
            step = dict(tid=tid, name=card["name"], price=price)
            pages[index][1].setdefault("steps", []).append(step)
            placed[iid] = step
            hosts[tid].add(index)
