"""Recover an explicit level-three Core Initialization pick from Companion history."""

from datetime import datetime, timedelta, timezone
import json


INITIALIZATION_TEMPLATE = "1596d1df-e943-48b4-bfc6-df2edb9dfe55"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _option(option, catalog):
    template = option.get("TemplateId")
    entry = catalog.get(template, {})
    return {
        "id": option.get("InstanceId"), "template_id": template,
        "name": entry.get("name") or entry.get("internal_name") or template,
        "tier": option.get("Tier"),
    }


def _confirmed_pick(conn, catalog, run_id):
    events = conn.execute(
        """SELECT seq, type, timestampUtc, payloadJson FROM events
           WHERE runId = ? AND type IN ('OptionsPresented', 'Selected')
           ORDER BY seq, id""", (run_id,),
    )
    initialization = {}
    entered = None
    choices = {}
    for seq, kind, timestamp, raw in events:
        event = json.loads(raw)
        board = event.get("Board") or {}
        level = board.get("level")
        if level is not None and level > 3:
            break
        if level != 3:
            continue
        if kind == "OptionsPresented":
            context = event.get("Context")
            options = event.get("Options") or []
            if context == "LevelUpState":
                initialization = {
                    opt["InstanceId"]: opt for opt in options if opt.get("InstanceId") and
                    (opt.get("TemplateId") == INITIALIZATION_TEMPLATE or
                     catalog.get(opt.get("TemplateId"), {}).get("internal_name") == "Core Initialization")
                }
                level_offer_seq = seq
                entered = None
                choices = {}
            elif context == "EncounterState" and entered is not None and not choices:
                if options and all(o.get("Kind") == "Item" and o.get("InstanceId") for o in options):
                    choices = {opt["InstanceId"]: _option(opt, catalog) for opt in options}
                    core_offer_seq = seq
                    offer_day, offer_hour = event.get("Day"), event.get("Hour")
                else:
                    entered = None
            elif context == "ChoiceState" and not choices:
                initialization = {}
                entered = None
            continue

        instance = event.get("InstanceId")
        template = event.get("TemplateId")
        if instance in initialization and initialization[instance].get("TemplateId") == template:
            entered = instance
            initialization_seq = seq
            initialization_template = template
            continue
        pick = choices.get(instance)
        if not pick or pick["template_id"] != template or event.get("CardKind") != "Item":
            continue
        stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        inventory = (board.get("playerBoard") or []) + (board.get("playerStash") or [])
        return {
            **pick, "run_id": run_id, "source": "Companion", "level": level,
            "ts": timestamp, "ts_ms": (stamp - EPOCH) // timedelta(milliseconds=1),
            "day": event.get("Day"), "hour": event.get("Hour"), "selected_seq": seq,
            "offered_day": offer_day, "offered_hour": offer_hour,
            "level_offer_seq": level_offer_seq, "initialization_seq": initialization_seq,
            "initialization_id": entered, "initialization_template_id": initialization_template,
            "offer_seq": core_offer_seq, "offers": list(choices.values()),
            "in_selected_snapshot": any(card.get("instanceId") == instance for card in inventory),
        }
    return None


def companion_core_picks(conn, catalog, run_ids):
    """Return only verified picks keyed by run ID, using the caller's read-only connection.

    The level-up menu, selected initialization encounter, core menu and item pick
    must agree by level and instance. Later inventory cannot supply a missing pick.
    """
    result = {}
    for run_id in dict.fromkeys(run_ids):
        pick = _confirmed_pick(conn, catalog, run_id)
        if pick is not None:
            result[run_id] = pick
    return result
