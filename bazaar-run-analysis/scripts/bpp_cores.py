"""Identify Dooley's level-3 Core Initialization selection from local BazaarPlusPlus V6 evidence."""

from collections import defaultdict
import json

import bpp_choices


INIT_ID = "1596d1df-e943-48b4-bfc6-df2edb9dfe55"
# Actual item templates in Core Initialization's game-data TSpawnFilterIdList.
# Other items can acquire the Core tag (including Hot Pants); that tag alone is insufficient.
INITIAL_CORE_IDS = {
    "eeeb02b5-9e8d-4af8-9902-2a77b1f838e7", "44366f1e-a46b-4b41-9bf7-a1dec75bb6d6",
    "88ca9279-a62c-4bdb-ba2c-06871a7c5b7d", "9b9ea23a-408c-4e08-9b09-9f791285d16c",
    "a5fda359-ceb0-4b00-bcac-810c9cecef8e", "9131cedf-e5e7-4a23-a90e-2576048419e8",
    "bfa28eec-84de-41cb-bc5c-8de700a5d21f", "9fafc0a5-6675-4e17-9457-590f13354a39",
    "55a80f10-8dac-42d8-9a29-ce1858c3792a",
}


def _unknown(reason):
    return {"source": "BPP", "evidence_type": "unknown", "evidence": reason,
            "name": None, "template_id": None, "level": None, "observed_level": None,
            "day": None, "hour": None, "ts_ms": None, "offers": []}


def _player_level(conn, run_id, command_seq):
    rows = conn.execute(
        "SELECT payload_json FROM run_events WHERE run_id=? AND kind='stream_message' "
        "AND seq<? ORDER BY seq DESC", (run_id, command_seq),
    )
    try:
        for raw, in rows:
            packet = bpp_choices._unpack(json.loads(raw)["message"])
            if packet[0] == 4:  # Session reset. Do not carry a previous session's delta through it.
                break
            if packet[0] == 3:
                side, attributes = packet[1][0][1]
                if side == 0 and type(attributes.get(15)) is int:
                    return attributes[15]
    except (ValueError, KeyError, IndexError, TypeError, bpp_choices.msgpack.UnpackException):
        pass
    return None


def _confirmed_choices(records, init_ids, wanted):
    found = defaultdict(list)
    for record in records:
        choice = record.get("chosen")
        if (record["run_id"] in wanted and record.get("confirmed") and choice
                and record["context_template_id"] in init_ids and record["game_state"] == 2
                and record["command"] == "SendSelectItem" and choice["type"] == "item"
                and any(o["id"] == choice["id"] for o in record["offers"])):
            found[record["run_id"]].append(record)
    return found


def _from_snapshot(conn, run_id, catalog):
    rows = conn.execute(
        "SELECT b.day,b.hour,b.player_level,b.recorded_at_ms,b.battle_id,s.player_hand_json "
        "FROM battles b JOIN battle_snapshots s USING(battle_id) WHERE b.run_id=? AND b.source='LOCAL' "
        "AND b.combat_kind='PVPCombat' AND b.player_hero='Dooley' AND b.player_level<=4 "
        "ORDER BY b.recorded_at_ms,b.day,b.hour", (run_id,),
    )
    observed_before = False
    for day, hour, level, ts_ms, battle_id, raw in rows:
        try:
            snapshot = json.loads(raw or "{}")
        except (ValueError, TypeError):
            continue
        if (not isinstance(snapshot, dict) or snapshot.get("source") != "OpeningMessage"
                or snapshot.get("status") not in ("Captured", "CapturedEmpty")):
            continue
        items = snapshot.get("items") or []
        cores = {i["template_id"]: i for i in items if i.get("template_id") in INITIAL_CORE_IDS}
        if level < 3:
            if cores:
                return _unknown("3级前已有候选核心，快照无法判断升级选择")
            observed_before = True
        elif level in (3, 4) and cores:
            if not observed_before or len(cores) != 1:
                return _unknown("缺少升级前本人快照，或首次看到的核心不唯一")
            template_id, item = next(iter(cores.items()))
            return {
                "source": "BPP", "evidence_type": "snapshot",
                "evidence": f"本人3级前的玩家战开场阵容无候选核心，{level}级首次上场见此核心",
                "name": catalog.get(template_id, {}).get("name") or item.get("name") or template_id,
                "template_id": template_id, "level": None, "observed_level": level,
                "day": day, "hour": hour, "ts_ms": ts_ms, "battle_id": battle_id, "offers": [],
            }
    return _unknown("缺少核心初始化选择记录，且没有可配对的升级前后本人开场阵容")


def bpp_core_picks(conn, catalog, run_ids, records=None):
    """Return one result per requested run ID. Use full-run evidence across civil-date boundaries.

    level is the observed level at an actual selection. For snapshot inferences, only
    observed_level is populated and day/hour/ts_ms refer to the opening-board observation.
    offers on a direct pick are the actual candidate item template IDs in screen order.
    """
    run_ids = list(dict.fromkeys(run_ids))
    result = {}
    dooley = set()
    for rid in run_ids:
        hero = conn.execute("SELECT hero FROM runs WHERE run_id=?", (rid,)).fetchone()
        if hero and hero[0] == "Dooley":
            dooley.add(rid)
        else:
            result[rid] = _unknown("未找到杜利对局")
    init_ids = {INIT_ID} | {key for key, c in catalog.items() if c.get("internal_name") == "Core Initialization"}
    if isinstance(records, dict):
        records = records.get("records", [])
    found = _confirmed_choices(records or [], init_ids, dooley)

    # A caller's extracted window can start after the level-up of a cross-midnight run.
    # Recover full-run commands for those IDs before falling back to battle snapshots.
    missing = dooley - set(found)
    windows = []
    for rid in missing:
        bounds = conn.execute(
            "SELECT MIN(ts_at_ms),MAX(ts_at_ms) FROM run_events WHERE run_id=? AND kind='stream_command'",
            (rid,),
        ).fetchone()
        if bounds[0] is not None:
            windows.append(bounds)
    if windows:
        start = min(w[0] for w in windows)
        end = max(w[1] for w in windows) + 1
        full = bpp_choices.extract(conn, start, end)["records"]
        found.update(_confirmed_choices(full, init_ids, missing))
    for rid in dooley:
        direct = {r["seq"]: r for r in found.get(rid, [])}
        if not direct:
            result[rid] = _from_snapshot(conn, rid, catalog)
            continue
        if len(direct) != 1:
            result[rid] = _unknown("同一局出现多次核心初始化选择，归属不唯一")
            continue
        choice = next(iter(direct.values()))
        level = _player_level(conn, rid, choice["seq"])
        if level is not None and level != 3:
            result[rid] = _unknown(f"核心初始化命令对应的本人等级是{level}，与3级不符")
            continue
        template = choice["chosen"]["template_id"]
        result[rid] = {
            "source": "BPP", "evidence_type": "direct",
            "evidence": "核心初始化内选中并获服务器回执" + ("，本人等级3" if level == 3 else "，未记录当时等级"),
            "name": catalog.get(template, {}).get("name") or template, "template_id": template,
            "level": level, "observed_level": level, "seq": choice["seq"],
            "instance_id": choice["chosen"]["id"], "day": choice["day"], "hour": choice["hour"],
            "ts_ms": choice["ts_ms"], "offers": [o["template_id"] for o in choice["offers"]],
        }
    return {rid: result[rid] for rid in run_ids}
