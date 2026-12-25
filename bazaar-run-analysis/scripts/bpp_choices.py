"""Read BazaarPlusPlus V6 decision snapshots. extract() uses a half-open Unix-ms window."""

import base64
import json
from collections import Counter

try:
    import msgpack
except ImportError:
    from pip._vendor import msgpack

try:
    from lz4.block import LZ4BlockError
    from lz4.block import decompress as _native_lz4
except ImportError:
    _native_lz4 = None


TYPES = {
    0: "item", 1: "skill", 2: "combat", 3: "step", 4: "encounter",
    5: "pedestal", 6: "pvp",
}
ACTIONS = {
    "SendSelectEncounter": "select", "SendSelectItem": "select", "SendSelectSkill": "select",
    "SendReRollSelection": "reroll", "SendExitCurrentState": "leave",
}
MAX_MESSAGE = 32 * 1024 * 1024


def _lz4(data, size):
    if _native_lz4:
        try:
            return _native_lz4(data, uncompressed_size=size)
        except LZ4BlockError as exc:
            raise ValueError("invalid LZ4 block") from exc
    # Raw LZ4 blocks use nibble lengths with 255-byte extensions, and overlapping matches.
    pos = 0
    output = bytearray()

    def length(nibble):
        nonlocal pos
        if nibble == 15:
            while True:
                amount = data[pos]
                pos += 1
                nibble += amount
                if amount < 255:
                    break
        return nibble

    while pos < len(data):
        token = data[pos]
        pos += 1
        literals = length(token >> 4)
        if pos + literals > len(data) or len(output) + literals > size:
            raise ValueError("invalid LZ4 literal length")
        output.extend(data[pos:pos + literals])
        pos += literals
        if pos == len(data):
            break
        distance = data[pos] | (data[pos + 1] << 8)
        pos += 2
        count = length(token & 15) + 4
        if distance == 0 or distance > len(output) or len(output) + count > size:
            raise ValueError("invalid LZ4 match")
        pattern = output[-distance:][:count]
        output.extend((pattern * ((count + len(pattern) - 1) // len(pattern)))[:count])
    if len(output) != size:
        raise ValueError("truncated LZ4 block")
    return bytes(output)


def _unpack(encoded):
    return unpack_message_bytes(base64.b64decode(encoded, validate=True))


def unpack_message_bytes(message):
    packet = msgpack.unpackb(message, raw=False, strict_map_key=False)
    if isinstance(packet, list) and packet and isinstance(packet[0], msgpack.ExtType):
        if packet[0].code != 98:
            raise ValueError("unknown MessagePack extension")
        sizes = msgpack.Unpacker(raw=False)
        sizes.feed(packet[0].data)
        lengths = list(sizes)
        if (len(lengths) != len(packet) - 1 or any(type(n) != int or n < 0 for n in lengths)
                or sum(lengths) > MAX_MESSAGE):
            raise ValueError("invalid LZ4 block array")
        raw = b"".join(_lz4(block, n) for block, n in zip(packet[1:], lengths))
        packet = msgpack.unpackb(raw, raw=False, strict_map_key=False)
    return packet


def _context(clock, scene, offer_index):
    offers = scene[offer_index]
    if offers is None:
        offers = []
    if not isinstance(offers, list) or not all(isinstance(x, str) for x in offers):
        raise ValueError("unrecognized offer list")
    return (clock[0], clock[1], scene[0], scene[1], offers)


def _state(packet, entities):
    # Type 4 is a full session snapshot. Type 3 is an authoritative post-command update.
    if packet[0] == 4:
        clock, scene, _, cards = packet[1][0]
        for card in cards:
            entities[card[0]] = (card[1], card[8])
        return _context(clock[1:3], scene, 5), []
    if packet[0] == 3:
        update = packet[1][0]
        operations = update[0]
        for op, args in operations:
            if op == 1:
                entities[args[0]] = (args[1], args[2])
        return _context(update[4], update[5], 4), operations
    return None, []


def _option(instance, entities):
    template, kind = entities.get(instance, (None, None))
    return {"id": instance, "template_id": template, "type": TYPES.get(kind, "unknown")}


def _acknowledge(record, after, operations):
    action = record["action"]
    if action == "select":
        instance = record["requested"]["id"]
        # A duplicate purchase can merge into an existing instance. Its select op uses the
        # surviving ID, while the merge references both the original and surviving IDs.
        matching = {instance}
        for op, args in operations:
            if op == 4 and instance in args[:2]:
                matching.update(args[:2])
        selection = next((args for op, args in operations if op == 6 and args[0] in matching), None)
        if selection is None:
            return
        record["chosen"] = record["requested"]
        record["price_paid"] = selection[1]
    else:
        before = [offer["id"] for offer in record["offers"]]
        if after[2:4] == (record["game_state"], record["context_template_id"]) and before == after[4]:
            return
    record["confirmed"] = True
    if record["is_route"]:
        record["day"], record["hour"] = after[:2]


def extract(conn, start_ms, end_ms):
    """Return records and coverage diagnostics, without modifying the SQLite database.

    ts_ms is the actual command time. day/hour refer to the hour entered for a confirmed
    outer-route selection and the current decision hour elsewhere. before_hour preserves
    the protocol clock before the choice. An unconfirmed request has chosen=None.
    context_template_id identifies the hosting encounter/shop when present.
    """
    if start_ms >= end_ms:
        raise ValueError("end_ms must be greater than start_ms")
    run_ids = {row[0] for row in conn.execute(
        "SELECT DISTINCT run_id FROM run_events WHERE ts_at_ms >= ? AND ts_at_ms < ?",
        (start_ms, end_ms),
    )}
    # Include older recorder versions with matches but no decision events at all.
    run_ids.update(row[0] for row in conn.execute(
        "SELECT run_id FROM runs WHERE started_at_ms < ? AND COALESCE(ended_at_ms,last_seen_at_ms) >= ?",
        (end_ms, start_ms),
    ))
    records = []
    counts = Counter()
    per_run = {}
    for run_id in sorted(run_ids):
        entities = {}
        context = None
        pending = {}
        observed_commands = 0
        rows = conn.execute(
            "SELECT seq,ts_at_ms,kind,payload_json FROM run_events WHERE run_id=? "
            "AND kind IN ('stream_message','stream_command') ORDER BY seq", (run_id,),
        )
        for seq, ts, kind, raw in rows:
            # Process earlier messages for mappings, and a later reply for an in-window command.
            if ts >= end_ms and not pending:
                break
            try:
                payload = json.loads(raw)
                if kind == "stream_message":
                    packet = _unpack(payload["message"])
                    after, operations = _state(packet, entities)
                    if after is not None:
                        context = after
                        linked = pending.get(payload.get("responds_to_seq"))
                        if linked is not None and packet[0] == 3:
                            _acknowledge(linked, after, operations)
                            if linked["confirmed"]:
                                del pending[payload["responds_to_seq"]]
                    continue
                if not start_ms <= ts < end_ms:
                    continue
                observed_commands += 1
                command = payload["command"]
                if command not in ACTIONS:
                    continue
                args = payload.get("command_args") or {}
                instance = args.get("id") or args.get("instanceId")
                day, hour, state, host, offers = context or (None, None, None, None, [])
                if ACTIONS[command] in ("leave", "reroll") and not offers:
                    counts["empty_leave_or_reroll"] += 1
                    continue
                rec = {
                    "run_id": run_id, "seq": seq, "ts_ms": ts, "day": day, "hour": hour,
                    "before_day": day, "before_hour": hour, "game_state": state,
                    "is_route": state == 0 if state is not None else None,
                    "context_template_id": host, "command": command, "action": ACTIONS[command],
                    "offers": [_option(i, entities) for i in offers],
                    "requested": _option(instance, entities) if instance else None,
                    "chosen": None, "confirmed": False,
                }
                if rec["action"] == "select" and not instance:
                    counts["missing_requested_id"] += 1
                    continue
                records.append(rec)
                pending[seq] = rec
            except (ValueError, TypeError, KeyError, IndexError, OverflowError, RuntimeError,
                    msgpack.UnpackException):
                counts["unreadable_events"] += 1
                context = None
        per_run[run_id] = observed_commands
    records.sort(key=lambda r: (r["ts_ms"], r["run_id"], r["seq"]))
    counts["records"] = len(records)
    counts["unconfirmed"] = sum(not r["confirmed"] for r in records)
    counts["selections_without_offered_id"] = sum(
        r["action"] == "select" and r["requested"]["id"] not in [o["id"] for o in r["offers"]]
        for r in records
    )
    counts["unidentified_offers"] = sum(not o["template_id"] for r in records for o in r["offers"])
    return {"records": records, "diagnostics": {
        **counts, "runs_in_window": len(run_ids),
        "runs_with_stream_commands": sum(n > 0 for n in per_run.values()),
        "runs_without_stream_commands": [rid for rid, n in per_run.items() if n == 0],
    }}
