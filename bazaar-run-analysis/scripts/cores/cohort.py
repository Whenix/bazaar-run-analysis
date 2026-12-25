"""Find all settled Dooley ten-win runs through an inclusive Shanghai date."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bpp_choices
from bpp_cores import INITIAL_CORE_IDS, INIT_ID, _player_level, bpp_core_picks
from core_picks import companion_core_picks
from encounter_catalog import load_catalog
from review_shops import ROAMING, SHANGHAI, connect, default_bpp

STEAM_BOARDS = Path(__file__).resolve().parents[2] / "references/steam-boards.json"

def millis(value):
    if value is None or isinstance(value, int):
        return value
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError(f"Missing timezone in recorded timestamp {value}")
    return int(stamp.timestamp() * 1000)


def local(ms):
    return datetime.fromtimestamp(ms / 1000, SHANGHAI).strftime("%Y-%m-%d %H:%M:%S") if ms is not None else None


def source_rows(db, schema):
    if schema == "companion":
        return db.execute("""SELECT COALESCE(NULLIF(realRunId,''),id), id, hero, startedUtc, endedUtc,
            outcome IN ('Win','Loss'), victories, day FROM runs""")
    unit = "utc" if schema == "legacy" else "ms"
    return db.execute(f"""SELECT run_id,run_id,hero,started_at_{unit},ended_at_{unit},
        status='completed',victories,final_day FROM runs""")


def _companion_skips(db, rid):
    """Require an instance-confirmed alternative on the same level-up menu as Core Initialization."""
    offers = {}
    for kind, raw in db.execute("""SELECT type,payloadJson FROM events WHERE runId=?
            AND type IN ('OptionsPresented','Selected') ORDER BY seq,id""", (rid,)):
        event = json.loads(raw)
        level = (event.get("Board") or {}).get("level")
        if level is not None and level > 3:
            break
        if kind == "OptionsPresented":
            offers = {}
            if level == 3 and event.get("Context") == "LevelUpState":
                options = event.get("Options") or []
                if any(o.get("TemplateId") == INIT_ID for o in options):
                    offers = {o["InstanceId"]: o["TemplateId"] for o in options if o.get("InstanceId") and o.get("TemplateId")}
        elif level == 3 and event.get("InstanceId") in offers and offers[event["InstanceId"]] == event.get("TemplateId"):
            template = offers.pop(event["InstanceId"])
            offers = {}
            if template != INIT_ID:
                yield {"source": "Companion", "day": event.get("Day"), "ts_ms": millis(event["TimestampUtc"]),
                       "evidence": "等级3在含核心初始化的同一升级页实际选择其他选项"}


def _bpp_skips(db, records, winners):
    result = defaultdict(list)
    for row in records:
        rid = row["run_id"]
        if rid not in winners or not row.get("confirmed"):
            continue
        options = {o["id"]: o["template_id"] for o in row["offers"]}
        choice = row.get("chosen") or {}
        other = (row["game_state"] == 5 and INIT_ID in options.values() and
                 choice.get("id") in options and options[choice["id"]] == choice.get("template_id") and
                 choice["template_id"] not in (None, INIT_ID))
        exit_core = (row["game_state"] == 2 and row["context_template_id"] == INIT_ID and
                     row["action"] == "leave" and bool(INITIAL_CORE_IDS.intersection(options.values())))
        if (other or exit_core) and _player_level(db, rid, row["seq"]) == 3:
            result[rid].append({"day": row["day"], "ts_ms": row["ts_ms"], "source": "BPP",
                                "evidence": "等级3在含核心初始化的升级页选了其他选项" if other else "等级3在核心选项仍可选时退出，服务器已确认"})
    return result


def _legacy_core(db, rid, catalog):
    prior = False
    for level, day, stamp, raw in db.execute("""SELECT player_level, day, recorded_at_utc, player_hand_json
            FROM battles JOIN battle_snapshots USING(battle_id) WHERE run_id=? AND source='LOCAL'
            AND combat_kind='PVPCombat' AND player_hero='Dooley' AND player_level<=4
            ORDER BY day, recorded_at_utc""", (rid,)):
        board = json.loads(raw or "{}") or {}
        if board.get("source") != "OpeningMessage" or board.get("status") not in ("Captured", "CapturedEmpty"):
            continue
        cores = [card for card in board.get("items", []) if card.get("template_id") in INITIAL_CORE_IDS]
        if level < 3:
            if cores:
                return None
            prior = True
        elif cores:
            if not prior or len(cores) != 1:
                return None
            tid = cores[0]["template_id"]
            return {"evidence_type": "snapshot", "day": day, "ts_ms": millis(stamp), "template_id": tid,
                    "name": catalog.get(tid, {}).get("name") or tid, "evidence": f"3级前的本人开场盘面无候选核心，{level}级开场出现唯一候选核心"}
    return None


def _classify(run, direct, skips, snapshot):
    direct = [p for p in direct if p and p["ts_ms"] <= run["ended_at_ms"]]
    skips = [p for p in skips if p["ts_ms"] <= run["ended_at_ms"]]
    if direct and (skips or len({p["template_id"] for p in direct}) != 1):
        run["core_evidence"] = "三级选择记录冲突"
    elif direct:
        pick = direct[0]
        run.update(core=pick["name"], core_kind="direct", core_id=pick["template_id"],
                   core_instance=pick.get("id") or pick.get("instance_id"), core_pick_ms=pick["ts_ms"],
                   core_day=pick["day"], core_evidence="等级3核心初始化与选中实例吻合（" + "、".join(p["source"] for p in direct) + "）")
    elif skips:
        run.update(core="无核", core_kind="coreless", core_day=skips[0]["day"], core_pick_ms=skips[0]["ts_ms"],
                   core_evidence=skips[0]["evidence"])
    elif snapshot and snapshot.get("evidence_type") == "snapshot" and snapshot["ts_ms"] <= run["ended_at_ms"]:
        run.update(core=snapshot["name"], core_kind="snapshot", core_id=snapshot["template_id"],
                   core_day=snapshot["day"], core_evidence=snapshot["evidence"])


def _review_final_board(run, board, catalog):
    if not board or board["day"] != run["final_day"]:
        return
    run["reviewed_board"] = board
    if run["core_kind"] != "unknown" or "冲突" in run["core_evidence"] or "core_template_id" not in board:
        return
    items = {i["template_id"] for i in board["items"]}
    cores = items & INITIAL_CORE_IDS
    other = set(board.get("other_core_template_ids", []))
    template = board["core_template_id"]
    when = f"第{board['day']}天" if board.get("day") is not None else ""
    if template and cores == {template} and not other:
        run.update(core=catalog.get(template, {}).get("name") or template, core_kind="final_snapshot",
                   core_id=template, core_day=board["day"], core_evidence=f"仅在{when}十胜结算图上辨认到此核心，三级选择未记录")
    elif template is None and not cores and len(other) == 1 and other <= items:
        template = next(iter(other))
        run.update(core=catalog.get(template, {}).get("name") or template, core_kind="final_snapshot",
                   core_id=template, core_day=board["day"], core_evidence="十胜结算图可见此核心。它在三级初始化候选池之外，三级选择未记录")
    elif template is None and board["complete"] and not cores and not other:
        run.update(core="终战无核（三级未知）", core_kind="final_coreless", core_day=board["day"],
                   core_evidence="十胜结算图的完整盘面无核心，三级选择未记录")


def _final_battle_core(db, run, core_ids, catalog):
    rows = db.execute("""SELECT s.player_hand_json,b.player_hand_item_count FROM battles b JOIN battle_snapshots s USING(battle_id)
        WHERE b.run_id=? AND b.day=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat' AND b.player_hero='Dooley'
        AND b.player_victories=9 AND b.result='win' AND b.recorded_at_ms<=?""",
                      (run["run_id"], run["final_day"], run["ended_at_ms"])).fetchall()
    if len(rows) != 1:
        return
    board = json.loads(rows[0][0] or "{}") or {}
    items = board.get("items")
    if (board.get("status") not in ("Captured", "CapturedEmpty") or board.get("source") != "OpeningMessage"
            or not isinstance(items, list) or (rows[0][1] is not None and rows[0][1] != len(items))):
        return
    templates = {i.get("template_id") for i in items}
    if not templates <= catalog.keys():
        return
    found = templates & core_ids
    if len(found) == 1:
        template = next(iter(found))
        run.update(core=catalog[template]["name"], core_kind="final_battle", core_id=template,
                   core_day=run["final_day"], core_evidence="九胜后获胜的本人玩家战开场盘面上只有这一种核心，三级选择未记录")
    elif not found:
        run.update(core="终战无核（三级未知）", core_kind="final_battle_coreless", core_day=run["final_day"],
                   core_evidence="取得第十胜的本人完整开场盘面无核心，三级选择未记录")


def _steam_finals(bpp, cutoff, runs, sources, catalog, start_ms=0):
    # Only ingest reviewed images. A badge, filename, or screenshot of a single fight cannot certify a ten-win run.
    userdata = next((p.parent / "userdata" for p in bpp.parents if p.name.lower() == "steamapps"), None)
    if not userdata or not userdata.is_dir() or not STEAM_BOARDS.is_file():
        return
    reviewed = json.loads(STEAM_BOARDS.read_text(encoding="utf-8-sig"))
    stamps, included = [], set()
    for folder in userdata.glob("*/760/remote/1617400/screenshots"):
        for filename, entry in reviewed.items():
            image = folder / filename
            if not image.is_file():
                continue
            shot = datetime.strptime(filename.split("_", 1)[0], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
            ms = int(shot.timestamp() * 1000)
            stamps.append(ms)
            if not start_ms <= ms < cutoff or hashlib.sha256(image.read_bytes()).hexdigest() != entry["sha256"]:
                continue
            rid = entry.get("run_id") or "steam-" + entry["sha256"][:16]
            if rid in included:
                continue
            included.add(rid)
            board = dict(entry, day=entry.get("day"), path=str(image))
            run = runs.setdefault(rid, dict(run_id=rid, core="核心未确认", core_kind="unknown", core_id=None,
                                  core_day=None, core_pick_ms=None, core_instance=None,
                                  core_evidence="Steam十胜结算图缺少三级选择记录", started_at_ms=None,
                                  ended_at_ms=ms, final_day=board["day"], victories=10, screenshot=str(image),
                                  screenshot_db_path=None, reviewed_board=None, screenshot_only=True,
                                  bpp_path=None, bpp_schema=None, companion_id=None, companion_path=None))
            _review_final_board(run, board, catalog)
    if stamps:
        sources.append(dict(name="Steam 已核杜利十胜结算图", path=str(userdata), exists=True,
                            first_start=local(min(stamps)), last_start=local(max(stamps)),
                            eligible_completed=len(included), wins=len(included)))


def collect(end, bpp_path=None, companion_path=None, legacy_path=None, cache=None, *, start=None, as_of=None):
    """Return runs keyed by canonical ID; core_pick_ms is populated for direct level-up decisions only."""
    cutoff = int(datetime.combine(end + timedelta(days=1), time.min, SHANGHAI).timestamp() * 1000)
    if as_of is not None and as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone, for example +08:00")
    cutoff = min(cutoff, int((as_of or datetime.now(SHANGHAI)).timestamp() * 1000))
    start_ms = int(datetime.combine(start, time.min, SHANGHAI).timestamp() * 1000) if start else 0
    if cutoff <= start_ms:
        raise ValueError("The settlement window is empty")
    bpp = Path(bpp_path or default_bpp())
    paths = {"v6": bpp, "legacy": Path(legacy_path or (bpp.parent.parent / "BazaarPlusPlus/bazaarplusplus.db")),
             "companion": Path(companion_path or ROAMING / "BazaarDBCompanion/history.db")}
    names = {"v6": "BazaarPlusPlus V6", "legacy": "BazaarPlusPlus 旧库", "companion": "BazaarDB Companion"}
    catalog = load_catalog(cache)
    sources, conflicts, runs, screenshots = [], [], {}, {}
    histories = defaultdict(dict)
    upload_index_only = []
    with ExitStack() as stack:
        dbs = {}
        for schema, path in paths.items():
            info = dict(name=names[schema], path=str(path), exists=path.is_file(), first_start=None,
                        last_start=None, eligible_completed=0, wins=0)
            sources.append(info)
            if not info["exists"]:
                continue
            dbs[schema] = connect(stack, path)
            if schema == "legacy" and not dbs[schema].execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1"
            ).fetchone():
                continue
            starts = []
            for rid, row_id, hero, first, stop, settled, wins, day in source_rows(dbs[schema], schema):
                began, ended = millis(first), millis(stop)
                starts.append(began)
                if hero != "Dooley" or began >= cutoff:
                    continue
                eligible = bool(settled and ended is not None and start_ms <= ended < cutoff)
                info["eligible_completed"] += int(eligible)
                info["wins"] += int(eligible and wins == 10)
                histories[rid][schema] = (row_id, began, ended, eligible, wins, day,
                                          bool(settled and ended is not None and ended < cutoff))
            if starts:
                info.update(first_start=local(min(starts)), last_start=local(max(starts)))
            if schema == "companion":
                continue
            # End-of-run metadata can survive cleanup of the runs and battles tables.
            stamp = "captured_at_utc" if schema == "legacy" else "captured_at_ms"
            photos = dbs[schema].execute(f"""SELECT s.run_id,s.hero_name,s.day,s.victories_at_capture,
                s.{stamp},s.image_relative_path,r.status FROM run_screenshots s LEFT JOIN runs r USING(run_id)
                WHERE s.capture_source='end_of_run_auto' AND s.is_primary=1 ORDER BY s.{stamp}""")
            extra = {}
            dated = []
            for rid, hero, day, wins, when, relative, status in photos:
                captured = millis(when)
                if hero != "Dooley" or captured is None or not rid:
                    continue
                if status != "completed":
                    dated.append(captured)
                if captured >= cutoff:
                    continue
                screenshots[rid] = (str(path), str(path.parent / "Screenshots" / relative))
                if status != "completed" and wins is not None:
                    if captured >= start_ms and rid in extra and extra[rid][4] != wins:
                        conflicts.append(rid)
                    extra[rid] = (rid, None, captured, captured >= start_ms, wins, day, True)
            for rid, row in extra.items():
                histories[rid][schema + "_screen"] = row
            if dated:
                sources.append(dict(name=names[schema] + " 独立结算截图", path=str(path.parent / "Screenshots"),
                                    exists=True, first_start=local(min(dated)), last_start=local(max(dated)),
                                    eligible_completed=sum(r[3] for r in extra.values()),
                                    wins=sum(r[3] and r[4] == 10 for r in extra.values())))
            if schema == "v6" and dbs[schema].execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bundle_outbox'").fetchone():
                for rid, ms in dbs[schema].execute("""SELECT b.run_id,MIN(b.sealed_at_ms) FROM bundle_outbox b
                    WHERE b.sealed_at_ms>=? AND b.sealed_at_ms<? AND b.run_id IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.run_id=b.run_id)
                    AND NOT EXISTS (SELECT 1 FROM run_screenshots s WHERE s.run_id=b.run_id)
                    GROUP BY b.run_id ORDER BY MIN(b.sealed_at_ms)""", (start_ms, cutoff)):
                    upload_index_only.append(dict(run_id=rid, sealed_at=local(ms)))

        for rid, history in histories.items():
            settled = [row for row in history.values() if row[6]]
            if not settled or min(r[2] for r in settled) < start_ms:
                continue
            outcomes = {row[4] for row in settled if row[4] is not None}
            if 10 not in outcomes or rid in conflicts:
                continue
            if outcomes != {10}:
                conflicts.append(rid)
                continue
            bpp_schema = next((s for s in ("v6", "legacy") if s in history), None)
            winning = [r for r in settled if r[4] == 10]
            screen_db, screen_path = screenshots.get(rid, (None, None))
            runs[rid] = dict(run_id=rid, core="核心未确认", core_kind="unknown", core_id=None, core_day=None,
                             core_pick_ms=None, core_instance=None, core_evidence="缺少三级选择或可配对的早期阵容",
                             started_at_ms=min((r[1] for r in history.values() if r[1] is not None), default=None),
                             ended_at_ms=min(r[2] for r in winning),
                             final_day=next((r[5] for r in winning if r[5] is not None), None), victories=10,
                             screenshot=screen_path, screenshot_db_path=screen_db, reviewed_board=None,
                             screenshot_only=all(s.endswith("_screen") for s in history),
                             bpp_path=str(paths[bpp_schema]) if bpp_schema else None, bpp_schema=bpp_schema,
                             companion_id=history["companion"][0] if "companion" in history else None,
                             companion_path=str(paths["companion"]) if "companion" in history else None)
        v6_ids = [key for key, r in runs.items() if r["bpp_schema"] == "v6"]
        comp_ids = [r["companion_id"] for r in runs.values() if r["companion_id"]]
        bpp_picks, skips, comp_picks = {}, {}, {}
        if v6_ids:
            db = dbs["v6"]
            raw = bpp_choices.extract(db, min(runs[k]["started_at_ms"] for k in v6_ids), cutoff)["records"]
            bpp_picks = bpp_core_picks(db, catalog, v6_ids, records=raw)
            skips = _bpp_skips(db, raw, set(v6_ids))
        if comp_ids:
            comp_picks = companion_core_picks(dbs["companion"], catalog, comp_ids)
        tagged_cores = None
        for rid, run in runs.items():
            companion_id = run["companion_id"]
            zero = list(skips.get(rid, []))
            if companion_id:
                zero.extend(_companion_skips(dbs["companion"], companion_id))
            pick = bpp_picks.get(rid) or {}
            direct = [comp_picks.get(companion_id)]
            if pick.get("evidence_type") == "direct" and pick.get("level") == 3:
                direct.append(pick)
            snapshot = _legacy_core(dbs["legacy"], rid, catalog) if run["bpp_schema"] == "legacy" else pick
            if pick.get("evidence_type") == "unknown" and any(mark in pick.get("evidence","") for mark in
                    ("多次核心初始化", "与3级不符", "3级前已有", "首次看到的核心不唯一")):
                run["core_evidence"] = "早期证据冲突或不唯一。" + pick["evidence"]
            else:
                _classify(run, direct, zero, snapshot)
            if run["core_kind"] == "unknown" and "冲突" not in run["core_evidence"] and run["bpp_schema"] == "v6":
                if tagged_cores is None:
                    from card_art import core_templates
                    tagged_cores = set(core_templates(cache))
                _final_battle_core(dbs["v6"], run, tagged_cores, catalog)
            if run["screenshot"] and Path(run["screenshot"]).is_file():
                from screen_boards import load_board
                _review_final_board(run, load_board(rid, Path(run["screenshot_db_path"])), catalog)
        _steam_finals(bpp, cutoff, runs, sources, catalog, start_ms)
    return {"start_ms": start_ms if start else None, "cutoff_ms": cutoff, "runs": runs, "sources": sources, "conflicts": conflicts,
            "upload_index_only": [x for x in upload_index_only if x["run_id"] not in histories and x["run_id"] not in runs],
            "cores": {k: catalog.get(k, {}).get("name") or k
                      for k in sorted(INITIAL_CORE_IDS | {r["core_id"] for r in runs.values() if r["core_id"]})}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(collect(args.end, start=args.start, as_of=args.as_of), ensure_ascii=False), encoding="utf-8")
