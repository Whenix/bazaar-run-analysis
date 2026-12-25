"""Read BazaarDB Companion map routes and encounter-internal shop offers."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SOURCE = "companion"


def _iso_utc(milliseconds):
    return (EPOCH + timedelta(milliseconds=milliseconds)).strftime(
        "%Y-%m-%dT%H:%M:%S.%f"
    )


def _milliseconds(timestamp):
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return (parsed - EPOCH) // timedelta(milliseconds=1)


def _route_type(offers):
    if not offers:
        return "unknown"
    if all((option["id"] or "").startswith("pvp_") for option in offers):
        return "pvp"
    if all(option["type"] == "Combat" for option in offers):
        return "pve"
    return "route"


def _finish(record, status, start_ms, end_ms, records):
    if record is not None and start_ms <= record["ts_ms"] < end_ms:
        record["status"] = status
        records.append(record)


def extract(conn, start_ms, end_ms):
    """Read choices in [start_ms, end_ms), using pick time or unpicked offer time.

    Each record retains both clocks. Companion generally records selection in the
    following game hour. The caller owns the read-only SQLite connection.
    """
    return _extract(conn, start_ms, end_ms, nested_catalog=None)


def extract_nested(conn, start_ms, end_ms, catalog):
    """Read non-map pages that offered an actual merchant, including rerolled pages.

    A reroll counts as a witnessed decision. A page without a selection or a
    reroll uses the offer timestamp and its status distinguishes pending records.
    parent_id is the instance of the selected containing encounter, if observed.
    """
    return _extract(conn, start_ms, end_ms, nested_catalog=catalog)


def _extract(conn, start_ms, end_ms, nested_catalog):
    if end_ms <= start_ms:
        raise ValueError("end_ms must be greater than start_ms")
    records = []
    run_query = """
        SELECT id, endedUtc FROM runs
        WHERE startedUtc < ? AND (endedUtc IS NULL OR endedUtc >= ?)
        ORDER BY startedUtc, id
    """
    event_query = """
        SELECT seq, timestampUtc, type, payloadJson FROM events
        WHERE runId = ? AND type IN ('OptionsPresented', 'Selected', 'Rerolled')
        ORDER BY seq, id
    """
    for run_id, ended in conn.execute(run_query, (_iso_utc(end_ms), _iso_utc(start_ms))):
        pending = None
        parent = None
        parent_candidates = {}
        interrupted = []
        for seq, timestamp, event_type, raw in conn.execute(event_query, (run_id,)):
            event = json.loads(raw)
            if event_type == "Rerolled":
                if nested_catalog is not None and pending:
                    ts = _milliseconds(timestamp)
                    pending.update(action="reroll", action_ts_ms=ts, ts_ms=ts)
                    _finish(pending, "rerolled", start_ms, end_ms, records)
                    pending = None
                continue
            if event_type == "OptionsPresented":
                context = event.get("Context")
                raw_offers = event.get("Options") or []
                day, hour = event.get("Day"), event.get("Hour")
                if nested_catalog is None:
                    if context != "ChoiceState":
                        continue
                else:
                    if pending:
                        # The tracker can publish the new vendor's stock before
                        # the Selected event for the vendor itself.
                        interrupted.append(pending)
                        pending = None
                    if context in ("ChoiceState", "LevelUpState", "LootState"):
                        parent = None
                    parent_candidates = {
                        o["InstanceId"]: o for o in raw_offers
                        if o.get("InstanceId") and
                        nested_catalog.get(o.get("TemplateId"), {}).get("type")
                        in ("event", "merchant", "pedestal")
                    }
                    if context == "ChoiceState" or not any(
                        nested_catalog.get(o.get("TemplateId"), {}).get("is_shop")
                        for o in raw_offers
                    ):
                        continue
                if pending:
                    same_slot = (pending["offered_day"], pending["offered_hour"]) == (day, hour)
                    _finish(pending, "superseded" if same_slot else "unmatched",
                            start_ms, end_ms, records)
                offers = [
                    {"id": o.get("InstanceId"), "template_id": o.get("TemplateId"),
                     "type": o.get("Kind")}
                    for o in raw_offers
                ]
                ts = _milliseconds(timestamp)
                pending = {
                    "source": SOURCE, "run_id": run_id, "offer_seq": seq,
                    "offered_ts_ms": ts, "offered_day": day, "offered_hour": hour,
                    "selected_ts_ms": None, "selected_day": None, "selected_hour": None,
                    "selected_seq": None, "ts_ms": ts, "day": day, "hour": hour,
                    "route_type": _route_type(offers), "single_option": len(offers) == 1,
                    "offers": offers, "chosen": None,
                }
                if nested_catalog is not None:
                    entry = nested_catalog.get((parent or {}).get("TemplateId"), {})
                    pending.update(
                        route_type="nested_shop", context=context, action=None, action_ts_ms=None,
                        parent_id=(parent or {}).get("InstanceId"),
                        parent_template_id=(parent or {}).get("TemplateId"),
                        parent_name=entry.get("name"),
                    )
            else:
                instance_id = event.get("InstanceId")
                if nested_catalog is not None and instance_id in parent_candidates:
                    parent = parent_candidates[instance_id]
                if not instance_id:
                    continue
                record = pending
                chosen = next((o for o in (record or {}).get("offers", []) if o["id"] == instance_id), None)
                if chosen is None and interrupted:
                    for old in reversed(interrupted):
                        chosen = next((o for o in old["offers"] if o["id"] == instance_id), None)
                        if chosen:
                            record = old
                            interrupted.remove(old)
                            break
                if chosen is None:
                    continue
                ts = _milliseconds(timestamp)
                day, hour = event.get("Day"), event.get("Hour")
                record.update(
                    chosen=chosen, selected_seq=seq, ts_ms=ts, day=day, hour=hour,
                    selected_ts_ms=ts, selected_day=day, selected_hour=hour,
                )
                if nested_catalog is not None:
                    record.update(action="select", action_ts_ms=ts)
                    if nested_catalog.get(chosen["template_id"], {}).get("type") in ("event", "merchant"):
                        parent = {"InstanceId": chosen["id"], "TemplateId": chosen["template_id"]}
                _finish(record, "selected", start_ms, end_ms, records)
                if pending is record:
                    pending = None
        for old in interrupted:
            _finish(old, "unmatched", start_ms, end_ms, records)
        _finish(pending, "unmatched" if ended else "pending", start_ms, end_ms, records)

    records.sort(key=lambda r: (r["ts_ms"], r["run_id"], r["offer_seq"]))
    return {
        "records": records,
        "diagnostics": {
            "source": SOURCE, "run_count": len({r["run_id"] for r in records}),
            "record_count": len(records), "offer_count": sum(len(r["offers"]) for r in records),
            "status_counts": dict(Counter(r["status"] for r in records)),
            "route_type_counts": dict(Counter(r["route_type"] for r in records)),
        },
    }
