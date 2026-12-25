"""Archive settled local Bazaar runs and compare routes within the current game version."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
import sys

from paths import ANALYSIS_SCRIPTS

import choice_history
from paths import OUTPUT_ROOT, WEB_BPP, has_page_routes
from route import COMPANION, _stamp
import bpp_choices
import companion_choices
from bpp_cores import INITIAL_CORE_IDS, INIT_ID, _confirmed_choices, bpp_core_picks
from core_picks import companion_core_picks
from encounter_catalog import load_catalog
from review_shops import connect, default_bpp

sys.path.append(str(ANALYSIS_SCRIPTS / "cores"))
from cohort import _bpp_skips, _companion_skips

DATABASE = OUTPUT_ROOT / "数据/history.sqlite3"
VERSION = 3
# First local S21 activity was observed late on Dec 22 (Shanghai time).
SINCE = "2026-12-22 23:00"
SINCE_MS = _stamp(SINCE + ":00+08:00")
CORE_SUMMARY = f"""
CREATE VIEW IF NOT EXISTS core_summary AS
 SELECT hero,core_id,COALESCE(core,'核心未确认') AS core,COUNT(*) AS runs,
        COUNT(CASE WHEN wins=10 THEN 1 END) AS ten_wins,
        COUNT(CASE WHEN wins<10 THEN 1 END) AS under_ten,
        COUNT(CASE WHEN core_state='直接点选' THEN 1 END) AS direct_picks,
        COUNT(CASE WHEN core_state='三级战前快照' THEN 1 END) AS level_three_snapshots
 FROM runs WHERE started_ms >= {SINCE_MS} AND wins BETWEEN 0 AND 10 GROUP BY hero,core_id,core;
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, hero TEXT, core_id TEXT, core TEXT, core_state TEXT NOT NULL,
  wins INTEGER, final_day INTEGER, ended_ms INTEGER NOT NULL, renderable INTEGER NOT NULL,
  signature TEXT NOT NULL, started_ms INTEGER);
CREATE INDEX IF NOT EXISTS by_core ON runs(core_id,wins);
CREATE TABLE IF NOT EXISTS days(
  run_id TEXT NOT NULL REFERENCES runs(run_id), day INTEGER NOT NULL, stats TEXT NOT NULL,
  PRIMARY KEY(run_id,day));
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
""" + CORE_SUMMARY + choice_history.SCHEMA


def _earliest_start(sources, previous=None):
    # A recorder may join a run late. Keep the earliest recorded start, even if
    # that source later discards its run row and retains only an end screenshot.
    starts = [row[2] for row in sources.values() if isinstance(row[2], int) and 0 < row[2] <= row[3]]
    if previous is not None:
        starts.append(previous)
    return min(starts, default=None)


def _migrate_run_starts(db):
    if "started_ms" in {col[1] for col in db.execute("PRAGMA table_info(runs)")}:
        return
    db.execute("ALTER TABLE runs ADD COLUMN started_ms INTEGER")
    # v3 already kept each source's timestamps in its change signature.
    for rid, raw in db.execute("SELECT run_id,signature FROM runs WHERE json_valid(signature)"):
        _, sources = json.loads(raw)
        db.execute("UPDATE runs SET started_ms=? WHERE run_id=?", (_earliest_start(sources), rid))
    db.execute("DROP VIEW IF EXISTS core_summary")
    db.execute(CORE_SUMMARY)
    db.execute("INSERT INTO meta VALUES('revision',1) ON CONFLICT(key) DO UPDATE SET value=value+1")


def _metadata(dbs):
    runs = defaultdict(dict)
    for source, db in dbs.items():
        battle_marks = {}
        page_revisions = {}
        if source == "bpp_web" and has_page_routes(db):
            page_revisions = {rid: (digest, first) for rid, digest, first in
                              db.execute("SELECT run_id,digest,observed_start_ms FROM web_page_routes")}
        if source == "comp":
            query = """
                SELECT COALESCE(NULLIF(realRunId,''),id),id,hero,startedUtc,endedUtc,victories,day,eventCount
                FROM runs WHERE outcome IN ('Win','Loss') AND endedUtc IS NOT NULL"""
        else:
            clock = "utc" if source == "legacy" else "ms"
            # Late battle snapshots can arrive without another run command.
            battle_marks = {
                rid: (count, most_recent, hand_bytes, skill_bytes)
                for rid, count, most_recent, hand_bytes, skill_bytes in db.execute(f"""SELECT run_id,COUNT(*),MAX(recorded_at_{clock}),
                                         SUM(length(player_hand_json)),SUM(length(player_skills_json))
                                         FROM battles LEFT JOIN battle_snapshots USING(battle_id)
                                         WHERE source='LOCAL' AND combat_kind='PVPCombat' GROUP BY run_id""")
            }
            query = f"""SELECT run_id,run_id,hero,started_at_{clock},ended_at_{clock},victories,final_day,last_seq
                FROM runs WHERE status='completed' AND ended_at_{clock} IS NOT NULL"""
            # A completed run may have lost its run row during recorder migration.
            for rid, hero, ended, wins, day in db.execute(f"""
                SELECT s.run_id,s.hero_name,s.captured_at_{clock},s.victories_at_capture,s.day
                FROM run_screenshots s LEFT JOIN runs r USING(run_id)
                WHERE s.capture_source='end_of_run_auto' AND s.is_primary=1 AND s.run_id IS NOT NULL
                AND COALESCE(r.status,'')<>'completed' AND s.victories_at_capture BETWEEN 0 AND 10
                ORDER BY s.captured_at_{clock}"""):
                end = ended if isinstance(ended, int) else _stamp(ended)
                runs[rid][source + "_screen"] = (rid, hero, None, end, wins, day, battle_marks.get(rid))
        for rid, alias, hero, start, end, wins, day, count in db.execute(query):
            if not isinstance(end, int):
                end = _stamp(end)
            if start and not isinstance(start, int):
                start = _stamp(start)
            mark = (count, battle_marks.get(rid))
            if rid in page_revisions:
                digest, start = page_revisions[rid]
                mark += (digest,)
            runs[rid][source] = (alias, hero, start, end, wins, day, mark)
    return runs


def _decisions(dirty, records, dbs, catalog):
    pages = defaultdict(lambda: defaultdict(set))
    opportunities = defaultdict(lambda: defaultdict(list))
    picks = defaultdict(set)
    for source in ("bpp", "bpp_web", "comp"):
        db = dbs.get(source)
        if not db:
            continue
        members = {rid: records[rid][source] for rid in dirty if source in records[rid]}
        if not members:
            continue
        aliases = {r[0]: rid for rid, r in members.items()}
        lo = min(r[2] or r[3] for r in members.values()) - 1
        hi = max(r[3] for r in members.values()) + 1
        dooley = {rid for rid, r in members.items() if r[1] == "Dooley"}
        if source == "bpp_web" and has_page_routes(db):
            for rid, core, raw_pages in db.execute("SELECT run_id,core_id,decisions FROM web_page_routes"):
                if rid not in members:
                    continue
                if rid in dooley and core:
                    picks[rid].add(core)
                for day, hour, chosen, offers in json.loads(raw_pages):
                    pages[rid][day, hour].add(chosen)
                    if len(offers) > 1 and chosen in offers:
                        opportunities[rid][source].append((day, hour, chosen, offers))
        if source != "comp":
            raw = [p for p in bpp_choices.extract(db, lo, hi)["records"] if p["run_id"] in members]
            direct = _confirmed_choices(raw, {INIT_ID}, dooley)
            for rid, p in bpp_core_picks(db, catalog, direct, records=raw).items():
                if p.get("level") == 3 and p["evidence_type"] == "direct":
                    picks[rid].add(p["template_id"])
            for rid in _bpp_skips(db, raw, dooley - set(direct)):
                picks[rid].add("no-core")
            raw = (p for p in raw if p.get("is_route") and p.get("confirmed"))
        else:
            targets = [members[rid][0] for rid in dooley]
            confirmed = companion_core_picks(db, catalog, targets)
            for alias, p in confirmed.items():
                picks[aliases[alias]].add(p["template_id"])
            for alias in set(targets) - confirmed.keys():
                if next(_companion_skips(db, alias), None):
                    picks[aliases[alias]].add("no-core")
            raw = companion_choices.extract(db, lo, hi)["records"]
        for p in raw:
            chosen = p.get("chosen") or {}
            rid = aliases.get(p["run_id"])
            if rid and chosen.get("id") in {o["id"] for o in p["offers"]} and chosen.get("template_id"):
                pages[rid][p["day"], p["hour"]].add(chosen["template_id"])
                if p.get("day") and p.get("hour") and len(p["offers"]) > 1:
                    opportunities[rid][source].append(
                        (p["day"], p["hour"], chosen["template_id"], [o.get("template_id") for o in p["offers"]])
                    )
    return picks, pages, opportunities


def _card_values(hand, skills):
    stats = {}
    if isinstance(hand, list):
        items = [i for i in hand if i.get("type") == "Item"]
        stats["items"] = len(items)
        if all(i.get("tier") in {"Bronze", "Silver", "Gold", "Diamond", "Legendary"} for i in items):
            stats["premium"] = sum(i["tier"] in {"Gold", "Diamond", "Legendary"} for i in items)
    if isinstance(skills, list):
        stats["skills"] = sum(i.get("type") == "Skill" for i in skills)
    return stats


def _snapshot(raw):
    board = json.loads(raw or "{}") or {}
    return board.get("items") if board.get("status") in {"Captured", "CapturedEmpty"} else None


def _early_core(boards):
    """A clean pre-level-three loadout followed by the same unique candidate on level-three loadouts."""
    empty_before = []
    candidates = []
    for day, level, raw in boards:
        if day is None or level is None or level > 3:
            continue
        board = json.loads(raw or "{}") or {}
        items = board.get("items")
        if board.get("source") != "OpeningMessage" or board.get("status") not in {"Captured", "CapturedEmpty"}:
            continue
        if not isinstance(items, list) or any(
            not i.get("template_id") for i in items if i.get("type") == "Item"
        ):
            continue
        cores = {i.get("template_id") for i in items if i.get("type") == "Item"} & INITIAL_CORE_IDS
        if level < 3:
            if cores:
                return None, True
            empty_before.append(day)
        elif cores:
            candidates.append((day, cores))
    found = set().union(*(cores for _, cores in candidates))
    if len(found) == 1 and empty_before and min(empty_before) < min(day for day, _ in candidates):
        return found.pop(), False
    return None, len(found) > 1


def _read_days(rid, sources, dbs, choices, catalog):
    observations = defaultdict(lambda: defaultdict(set))
    boards = []
    fights = defaultdict(Counter)

    def record(day, values):
        if day is None:
            return
        for k, v in values.items():
            if v is not None:
                observations[day][k].add(v)

    for day in {day for day, _ in choices}:
        slots = [choices.get((day, h), set()) for h in range(1, 6)]
        if all(len(slot) == 1 and next(iter(slot)) in catalog for slot in slots):
            record(day, {"shops": sum(bool(catalog[next(iter(slot))]["is_shop"]) for slot in slots)})
    for source in ("bpp", "bpp_web", "legacy"):
        if source not in sources and source + "_screen" not in sources:
            continue
        db = dbs[source]
        extra = "NULL,NULL" if source == "legacy" else "player_gold,player_income"
        for day, res, lvl, gold, income, hand, skills in db.execute(
            f"""SELECT day,result,player_level,{extra},
            player_hand_json,player_skills_json FROM battles LEFT JOIN battle_snapshots USING(battle_id)
            WHERE source='LOCAL' AND combat_kind='PVPCombat' AND run_id=?""",
            (rid,),
        ):
            record(
                day,
                dict(
                    level=lvl,
                    gold=gold,
                    income=income,
                    pvp={"win": 100, "loss": 0}.get(res),
                    **_card_values(_snapshot(hand), _snapshot(skills)),
                ),
            )
            if lvl is not None and lvl <= 3:
                boards.append((day, lvl, hand))
        for (raw,) in db.execute(
            "SELECT payload_json FROM run_events WHERE run_id=? AND kind='pve_combat_recorded'", (rid,)
        ):
            e = json.loads(raw)
            if e.get("day") and e.get("hour") and e.get("encounter_id"):
                fights[source][e["day"], e["hour"], e["encounter_id"]] += 1
            if e.get("hour") == 3:
                record(e.get("day"), {"hunt": {"Player": 100, "Opponent": 0, "Draw": 0}.get(e.get("winner"))})
    if "comp" in sources:
        combat = {}
        seen_starts = set()
        for kind, raw in dbs["comp"].execute(
            """SELECT type,payloadJson FROM events WHERE runId=?
             AND (type IN ('CombatStart','CombatEnd') OR (type='Selected'
                  AND json_extract(payloadJson,'$.Board.runState')='PVPCombat'))
             ORDER BY seq,id""",
            (sources["comp"][0],),
        ):
            e = json.loads(raw)
            if kind == "Selected" and str(e.get("InstanceId", "")).startswith("pvp_"):
                board = e["Board"]
                if (board.get("day"), board.get("hour")) == (e["Day"], e["Hour"]):
                    record(e["Day"], {k: board.get(k) for k in ("level", "gold", "income")})
            elif kind == "CombatStart":
                if e.get("IsPvp") is True:
                    record(e["Day"], _card_values(e.get("PlayerBoard"), e.get("PlayerSkills")))
                    combat[e["EventId"]] = (e["Day"], "pvp")
                elif e.get("IsPvp") is False and e.get("EventId") not in seen_starts:
                    seen_starts.add(e["EventId"])
                    if e.get("Hour") == 3:
                        combat[e["EventId"]] = (e["Day"], "hunt")
                    opponents = {c.get("templateId") for c in e.get("OpponentBoard") or []
                                 if c.get("type") == "CombatEncounter" and c.get("templateId")}
                    if len(opponents) == 1 and e.get("Day") and e.get("Hour"):
                        fights["comp"][e["Day"], e["Hour"], opponents.pop()] += 1
            elif battle := combat.pop(e.get("CombatStartEventId"), None):
                record(battle[0], {battle[1]: {"Win": 100, "Loss": 0, "Draw": 0}.get(e.get("Outcome"))})
    return (
        {
            day: {k: next(iter(values)) if len(values) == 1 else None for k, values in data.items()}
            for day, data in observations.items()
        },
        _early_core(boards),
        fights,
    )


def _summary(db, updated=0):
    total = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    latest = db.execute(
        "SELECT run_id FROM runs WHERE renderable ORDER BY ended_ms DESC,run_id LIMIT 1"
    ).fetchone()
    rev = db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()
    return {
        "updated": updated,
        "total": total,
        "latest_id": latest[0] if latest else None,
        "revision": int(rev[0]) if rev else 0,
    }


def sync_history(path=DATABASE):
    """Incrementally index local settlements. Serialize a whole import, including its input snapshot."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    bpp = default_bpp()
    locations = {
        "bpp": bpp,
        "bpp_web": WEB_BPP,
        "legacy": bpp.parent.parent / "BazaarPlusPlus/bazaarplusplus.db",
        "comp": COMPANION,
    }
    with closing(sqlite3.connect(path, timeout=120)) as out, out, ExitStack() as stack:
        out.row_factory = sqlite3.Row
        # This private cache also lives on Windows EFS volumes. Use a rollback
        # journal: it needs no cross-process shared-memory index.
        out.execute("PRAGMA journal_mode=DELETE")
        out.execute("PRAGMA foreign_keys=ON")
        out.executescript(SCHEMA)
        out.execute("BEGIN IMMEDIATE")
        _migrate_run_starts(out)
        # Capture stamps before opening the source read views: a concurrent commit will trigger the next scan.
        files = [p for v in locations.values() for p in (v, Path(str(v) + "-wal"))]
        marks = []
        for p in files:
            try:
                stat = p.stat()
                marks.append([str(p), stat.st_mtime_ns, stat.st_size])
            except FileNotFoundError:
                pass
        token = json.dumps([VERSION, SINCE_MS, marks])
        old = out.execute("SELECT value FROM meta WHERE key='sources'").fetchone()
        if old and old[0] == token:
            return _summary(out)
        dbs = {name: connect(stack, p) for name, p in locations.items() if p.is_file()}
        # Older seasons remain in the source databases. Screenshots may only record the end.
        records = {rid: src for rid, src in _metadata(dbs).items()
                   if (_earliest_start(src) or min(row[3] for row in src.values())) >= SINCE_MS}
        prior = {r["run_id"]: r for r in out.execute("SELECT * FROM runs")}
        signatures = {rid: json.dumps([VERSION, row], sort_keys=True) for rid, row in records.items()}
        dirty = [rid for rid, s in signatures.items() if rid not in prior or prior[rid]["signature"] != s]
        if dirty:
            catalog = load_catalog()
            picks, pages, opportunities = _decisions(dirty, records, dbs, catalog)
            for rid in dirty:
                src = records[rid]
                origin = next((k for k in ("bpp", "comp", "bpp_web", "legacy") if k in src), next(iter(src)))
                _, hero, _, end, _, day, _ = src[origin]
                results = {a[4] for a in src.values() if a[4] is not None}
                wins = next(iter(results)) if len(results) == 1 else None
                if wins is not None and not 0 <= wins <= 10:
                    wins = None
                measured, (inferred, invalid_early), fights = _read_days(rid, src, dbs, pages[rid], catalog)
                candidates = picks.get(rid, set())
                previous = prior.get(rid)
                if len(candidates) > 1:
                    core, state = None, "冲突"
                elif candidates:
                    core, state = next(iter(candidates)), "直接点选"
                elif previous and previous["core_state"] in {"直接点选", "已确认", "冲突"}:
                    core, state = previous["core_id"], "直接点选" if previous["core_id"] else "冲突"
                elif inferred and hero == "Dooley":
                    core, state = inferred, "三级战前快照"
                elif (
                    previous
                    and previous["core_state"] == "三级战前快照"
                    and not invalid_early
                ):
                    core, state = previous["core_id"], previous["core_state"]
                else:
                    core, state = None, "未确认"
                label = "三级未选核心" if core == "no-core" else catalog.get(core, {}).get("name")
                out.execute(
                    """INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET
                    hero=excluded.hero,core_id=excluded.core_id,core=excluded.core,core_state=excluded.core_state,
                    wins=excluded.wins,final_day=excluded.final_day,ended_ms=excluded.ended_ms,
                    renderable=excluded.renderable,signature=excluded.signature,started_ms=excluded.started_ms""",
                    (
                        rid,
                        hero,
                        core,
                        label,
                        state,
                        wins,
                        day,
                        end,
                        int(origin in {"bpp", "bpp_web", "comp"}),
                        signatures[rid],
                        _earliest_start(src, previous["started_ms"] if previous else None),
                    ),
                )
                choice_history.save_evidence(out, rid, src, opportunities[rid], fights, catalog)
                for d, values in measured.items():
                    old_day = out.execute(
                        "SELECT stats FROM days WHERE run_id=? AND day=?", (rid, d)
                    ).fetchone()
                    data = json.loads(old_day[0]) if old_day else {}
                    data.update(values)
                    out.execute("INSERT OR REPLACE INTO days VALUES(?,?,?)", (rid, d, json.dumps(data)))
            out.execute(
                """INSERT INTO meta VALUES('revision',1) ON CONFLICT(key) DO UPDATE SET value=value+1"""
            )
        out.execute("INSERT OR REPLACE INTO meta VALUES('sources',?)", (token,))
        return _summary(out, len(dirty))


def _compare(db, rid):
    current = db.execute("SELECT * FROM runs WHERE run_id=?", (rid,)).fetchone()
    result = dict(
        core=None,
        core_id=None,
        outcome=None,
        reference_label=None,
        reference_count=0,
        cohort_counts=dict(ten=0, under=0),
        since=SINCE,
        events=[],
        monsters=[],
        current_core_evidence=None,
        reference_evidence={},
    )
    if not current:
        return dict(result, reason="本局尚无结算记录")
    result.update(core_id=current["core_id"], core=current["core"],
                  has_core_system=current["hero"] == "Dooley" if current["hero"] else None,
                  current_core_evidence=current["core_state"])
    wins = current["wins"]
    if wins is None:
        return dict(result, reason="本局最终胜场未确认")
    won = wins == 10
    result.update(
        core=current["core"], outcome="十胜" if won else "未十胜", reference_label="未十胜" if won else "十胜"
    )
    if result["has_core_system"] is False:
        return result
    if not current["core_id"]:
        return dict(
            result,
            reason="本局三级核心的选择记录" + ("有冲突" if current["core_state"] == "冲突" else "未确认"),
        )
    refs = db.execute(
        """SELECT run_id,wins,core_state FROM runs WHERE core_id=? AND hero=? AND wins BETWEEN 0 AND 10
              AND started_ms>=? AND run_id<>? ORDER BY ended_ms,run_id""",
        (current["core_id"], current["hero"], SINCE_MS, rid),
    ).fetchall()
    ten = sum(r["wins"] == 10 for r in refs)
    result["cohort_counts"] = dict(ten=ten, under=len(refs) - ten)
    opposite = [r for r in refs if (r["wins"] == 10) != won]
    result["reference_count"] = len(opposite)
    result["reference_evidence"] = {
        s: sum(r["core_state"] == s for r in opposite) for s in ("直接点选", "三级战前快照")
    }
    if not refs:
        result["reason"] = "此版本暂无其他同核心对局"
    result["events"], result["monsters"] = choice_history.compare_choices(db, rid, refs, won)
    return result


def history_comparison(run_id, path=DATABASE):
    sync_history(path)
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return _compare(db, run_id)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--sync", action="store_true")
    group.add_argument("--run")
    args = ap.parse_args()
    print(json.dumps(sync_history() if args.sync else history_comparison(args.run), ensure_ascii=False))
