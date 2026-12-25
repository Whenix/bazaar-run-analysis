"""Read PvP simulation durations and opening-board item use for a core review."""

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
import gzip
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from bpp_choices import _lz4, msgpack
from encounter_catalog import load_catalog
from review_shops import connect, default_bpp


STAT_IDS = {"uses": 9, "damage": 0, "shield": 1, "heal": 2, "poison": 4, "burn": 5}
TICKS_PER_SECOND = 20


def read_replay(path):
    with gzip.open(path, "rb") as handle:
        return msgpack.unpackb(handle.read(), raw=False, strict_map_key=False)


def _combat_packet(path):
    return decode_combat(read_replay(path)["CombatMessageBytes"])


def decode_combat(message):
    # Array-valued map keys are common in the simulation. Decode arrays as tuples.
    unpack = {"raw": False, "strict_map_key": False, "use_list": False}
    packet = msgpack.unpackb(message, **unpack)
    if isinstance(packet[0], msgpack.ExtType):
        extension = packet[0]
        if extension.code != 98:
            raise ValueError("unknown combat compression format")
        lengths = msgpack.Unpacker(raw=False)
        lengths.feed(extension.data)
        sizes = list(lengths)
        if len(sizes) != len(packet) - 1 or any(type(n) is not int or n < 0 for n in sizes):
            raise ValueError("invalid combat block sizes")
        data = b"".join(_lz4(block, size) for block, size in zip(packet[1:], sizes))
        packet = msgpack.unpackb(data, **unpack)
    combat = packet[0]
    if not combat[0] or combat[1] not in (0, 1) or not isinstance(combat[5], dict):
        raise ValueError("unrecognized combat frame, result, or statistics")
    return combat


def _opening_items(snapshot, stats, catalog):
    items = []
    for card in snapshot.get("items") or []:
        instance = card["instance_id"]
        template = card["template_id"]
        counts = stats.get(instance, {})
        items.append({
            "id": instance, "template_id": template,
            "name": catalog.get(template, {}).get("name") or card.get("name") or template,
            "tier": card.get("tier"),
            **{name: counts.get(key, 0) for name, key in STAT_IDS.items()},
        })
    return items


def collect(report, bpp_path, cache=None):
    """Use completed, confirmed-core runs and the source report's half-open time window."""
    begin, end = (int(datetime.fromisoformat(report[key]).timestamp() * 1000)
                  for key in ("start", "end_exclusive"))
    runs = {rid: r for rid, r in report["runs"].items() if r.get("status") == "completed" and r.get("core")}
    catalog = load_catalog(cache)
    replay_dir = bpp_path.parent / "CombatReplays"
    battles, missing, conflicts, unreadable = [], [], [], {}
    snapshots = Counter()
    query = """
        SELECT b.battle_id,b.day,b.result,b.player_level,b.recorded_at_ms,s.player_hand_json
        FROM battles b LEFT JOIN battle_snapshots s USING(battle_id)
        WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
          AND b.recorded_at_ms>=? AND b.recorded_at_ms<?
        ORDER BY b.day,b.recorded_at_ms,b.battle_id
    """
    with ExitStack() as stack:
        db = connect(stack, bpp_path)
        for rid, run in runs.items():
            for row in db.execute(query, (rid, begin, end)):
                bid = row["battle_id"]
                replay = replay_dir / (bid + ".payload.mpack.gz")
                if not replay.is_file():
                    missing.append(bid)
                    continue
                try:
                    combat = _combat_packet(replay)
                    won = combat[1] == 0
                    if row["result"] != ("win" if won else "loss"):
                        conflicts.append(bid)
                        continue
                    snapshot = json.loads(row["player_hand_json"] or "{}")
                    items = _opening_items(snapshot, combat[5], catalog)
                except (ValueError, TypeError, KeyError, IndexError, OSError, EOFError,
                        msgpack.UnpackException) as exc:
                    unreadable[bid] = type(exc).__name__ + ": " + str(exc)
                    continue
                frames = len(combat[0])
                status = snapshot.get("status")
                snapshots[status or "missing"] += 1
                battles.append({
                    "run_id": rid, "battle_id": bid, "day": row["day"], "win": won,
                    "seconds": (frames - 1) / TICKS_PER_SECOND, "frame_count": frames,
                    "recorded_at_ms": row["recorded_at_ms"], "core": run["core"],
                    "level": row["player_level"], "snapshot_status": status, "items": items,
                })
    return {
        "battles": battles,
        "diagnostics": {
            "runs": len(runs), "count": len(battles), "missing_replays": missing,
            "result_conflicts": conflicts, "unreadable_replays": unreadable,
            "snapshot_status": dict(snapshots),
            "duration": "(frame_count - 1) / 20 seconds, last simulation frame timestamp",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-json", type=Path, required=True, help="JSON produced by review_cores.py")
    parser.add_argument("--out", type=Path, required=True, help="Destination JSON")
    parser.add_argument("--bpp", type=Path, help="BazaarPlusPlus history database beside CombatReplays")
    parser.add_argument("--cache", type=Path, help="Game's prod/cache directory")
    args = parser.parse_args()
    report = json.loads(args.core_json.read_text(encoding="utf-8-sig"))
    result = collect(report, args.bpp or default_bpp(), args.cache)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=args.out.parent, delete=False) as f:
            temp = Path(f.name)
            json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
        temp.replace(args.out)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    print(json.dumps(result["diagnostics"], ensure_ascii=False))


if __name__ == "__main__":
    main()
