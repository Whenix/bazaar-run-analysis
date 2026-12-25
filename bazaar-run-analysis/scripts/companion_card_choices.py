"""Read confirmed item and skill selections from the current Companion offer page."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
CONTEXTS = {"EncounterState": "Encounter", "LootState": "Loot", "LevelUpState": "LevelUp"}
CARD_KINDS = {"Item", "Skill"}
EVENT_KINDS = {"EncounterStep", "Encounter", "Pedestal"}


def _milliseconds(timestamp):
    return (datetime.fromisoformat(timestamp.replace("Z", "+00:00")) - EPOCH) // timedelta(milliseconds=1)


def _offers(event):
    options = [
        {"id": o.get("InstanceId"), "template_id": o.get("TemplateId"),
         "type": o.get("Kind"), "tier": o.get("Tier")}
        for o in (event.get("Options") or [])
    ]
    ids = [option["id"] for option in options]
    if not all(ids) or len(set(ids)) != len(ids):
        return {}
    return {option["id"]: option for option in options}


def _merge_confirmed(event, target):
    board = event.get("Board") or {}
    cards = (board.get("playerBoard") or []) + (board.get("playerStash") or []) + (board.get("playerSkills") or [])
    identified = [c for c in cards if c.get("instanceId") == target]
    return len(identified) == 1 and identified[0].get("templateId") == event.get("TemplateId")


def _button_kind(kind, instance_id):
    if kind == "PedestalEncounter" or (kind == "Unknown" and (instance_id or "").startswith("ped_")):
        return "Pedestal"
    return kind


def companion_card_choices(conn, run_ids, start_ms, end_ms, *, diagnostics=None, include_event_steps=False):
    """Return clicks in [start_ms, end_ms) with choices still available at each click.

    Use (run_id, offer_seq) for a count of distinct pages that produced a click.
    On a multi-pick page, a later click must not count as a skipped earlier offer.
    The optional event-step mode also returns verified encounter buttons from
    non-map menus. Its diagnostics are separate from item/skill acquisition.
    """
    if end_ms <= start_ms:
        raise ValueError("end_ms must be greater than start_ms")
    records, totals = [], Counter()
    for run_id in dict.fromkeys(run_ids):
        active = {}
        context = None
        consumed = set()
        map_instances = set()
        events = conn.execute(
            """SELECT seq, type, timestampUtc, payloadJson FROM events
               WHERE runId = ? AND type IN ('OptionsPresented', 'Selected', 'Rerolled')
               ORDER BY seq, id""", (run_id,),
        )
        for seq, kind, timestamp, raw in events:
            if kind == "Rerolled":
                context, active = None, {}
                continue
            event = json.loads(raw)
            if kind == "OptionsPresented":
                context = CONTEXTS.get(event.get("Context"))
                if include_event_steps and event.get("Context") == "ChoiceState":
                    map_instances.update(o.get("InstanceId") for o in (event.get("Options") or []))
                active = _offers(event) if context else {}
                for taken in consumed.intersection(active):
                    del active[taken]
                offer_seq = seq
                offer_day, offer_hour = event.get("Day"), event.get("Hour")
                offered_at = _milliseconds(timestamp)
                continue

            iid = event.get("InstanceId")
            card_kind = event.get("CardKind")
            before_click = list(active.values())
            chosen = active.pop(iid, None)
            is_card = card_kind in CARD_KINDS
            selected_kind = _button_kind(card_kind, iid)
            is_button = (include_event_steps and selected_kind in EVENT_KINDS and
                         context is not None and iid not in map_instances)
            if not (is_card or is_button):
                continue
            ts = _milliseconds(timestamp)
            within = start_ms <= ts < end_ms
            if within:
                totals["item_skill_clicks" if is_card else "event_button_clicks"] += 1
            if (not chosen or chosen["template_id"] != event.get("TemplateId")
                    or _button_kind(chosen["type"], iid) != selected_kind):
                if within:
                    totals["unmatched_current_offer" if is_card else "unmatched_event_button"] += 1
                continue
            consumed.add(iid)
            target = event.get("MergedIntoInstanceId")
            if target and not _merge_confirmed(event, target):
                if within:
                    totals["unconfirmed_merge"] += 1
                continue
            if not within:
                continue
            if is_button and selected_kind != chosen["type"]:
                chosen = dict(chosen, type=selected_kind)
                before_click = [chosen if opt["id"] == iid else opt for opt in before_click]
            records.append({
                "run_id": run_id, "source": "Companion", "ts_ms": ts, "ts": timestamp,
                "day": event.get("Day"), "hour": event.get("Hour"), "context": context,
                "offer_seq": offer_seq, "selected_seq": seq, "offered_ts_ms": offered_at,
                "offered_day": offer_day, "offered_hour": offer_hour,
                "chosen": chosen, "offers": before_click, "merged_into_id": target,
            })
            totals["confirmed" if is_card else "confirmed_event_buttons"] += 1
            if target:
                totals["confirmed_merges"] += 1
    records.sort(key=lambda r: (r["ts_ms"], r["run_id"], r["selected_seq"]))
    if diagnostics is not None:
        diagnostics.update(totals)
        diagnostics["pages_with_confirmed_click"] = len({
            (r["run_id"], r["offer_seq"]) for r in records if r["chosen"]["type"] in CARD_KINDS
        })
        if include_event_steps:
            diagnostics["event_pages_with_confirmed_click"] = len({
                (r["run_id"], r["offer_seq"]) for r in records if r["chosen"]["type"] in EVENT_KINDS
            })
    return records


def companion_offer_pages(conn, run_ids, start_ms, end_ms, *, diagnostics=None):
    """Return item/skill inventories shown in the window, including zero-purchase pages.

    Count a template at most once per page. selected_ids contains strictly
    matched instances, in click order. For picked/declined rates, filter
    evaluable=True; a late click, uncertain merge, or still-open inventory may
    otherwise look like a refusal. Future events never settle an as-of window.
    """
    if end_ms <= start_ms:
        raise ValueError("end_ms must be greater than start_ms")
    pages = []
    for run_id in dict.fromkeys(run_ids):
        active = None
        previously_offered = {}
        events = conn.execute(
            """SELECT seq, type, timestampUtc, payloadJson FROM events
               WHERE runId = ? AND type IN ('OptionsPresented', 'Selected', 'Rerolled', 'RunEnded')
               ORDER BY seq, id""", (run_id,),
        )
        for seq, kind, timestamp, raw in events:
            ts = _milliseconds(timestamp)
            if ts >= end_ms:
                continue
            if kind == "Selected":
                event = json.loads(raw)
                iid = event.get("InstanceId")
                if not iid or event.get("CardKind") not in CARD_KINDS:
                    continue
                page = previously_offered.get(iid)
                if page is None or iid in page["selected_ids"]:
                    continue
                if page is not active:
                    page["uncertainty"] = "late_selection"
                    continue
                option = next(o for o in page["offers"] if o["id"] == iid)
                if option["type"] != event["CardKind"] or option["template_id"] != event.get("TemplateId"):
                    page["uncertainty"] = "mismatched_selection"
                    continue
                merge = event.get("MergedIntoInstanceId")
                if merge and not _merge_confirmed(event, merge):
                    page["uncertainty"] = "unconfirmed_merge"
                    continue
                page["selected_ids"].append(iid)
                continue

            event = json.loads(raw) if kind == "OptionsPresented" else {}
            context = CONTEXTS.get(event.get("Context"))
            offers = _offers(event) if context else {}
            if active and offers and context == active["context"]:
                previous = {o["id"]: o for o in active["offers"]}
                remaining = {i: o for i, o in previous.items() if i not in active["selected_ids"]}
                if (event.get("Day"), event.get("Hour")) == (active["day"], active["hour"]) and (
                    offers == previous or offers == remaining
                ):
                    continue
            if active:
                active["closed_by"] = {
                    "OptionsPresented": "next_page", "Rerolled": "reroll", "RunEnded": "run_end",
                }[kind]
                active["closed_ms"] = ts
                active = None
            if not any(o["type"] in CARD_KINDS for o in offers.values()):
                continue
            active = {
                "run_id": run_id, "source": "Companion", "day": event.get("Day"),
                "hour": event.get("Hour"), "ts_ms": ts, "offer_seq": seq,
                "context": context, "offers": list(offers.values()), "selected_ids": [],
                "closed_by": "open_at_cutoff", "closed_ms": None, "uncertainty": None,
            }
            for iid in offers:
                prior = previously_offered.get(iid)
                if prior:
                    prior["uncertainty"] = "reused_offer_instance"
                    active["uncertainty"] = "reused_offer_instance"
                previously_offered[iid] = active
            if ts >= start_ms:
                pages.append(active)
    for page in pages:
        if page["closed_by"] == "open_at_cutoff" and len(page["selected_ids"]) < len(page["offers"]):
            page["uncertainty"] = page["uncertainty"] or "open_at_cutoff"
        page["evaluable"] = page["uncertainty"] is None
    pages.sort(key=lambda p: (p["ts_ms"], p["run_id"], p["offer_seq"]))
    if diagnostics is not None:
        diagnostics.update(
            pages=len(pages), evaluable=sum(p["evaluable"] for p in pages),
            censored=dict(Counter(p["uncertainty"] for p in pages if not p["evaluable"])),
            closure_counts=dict(Counter(p["closed_by"] for p in pages)),
        )
    return pages
