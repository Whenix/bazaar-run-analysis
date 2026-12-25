"""Publish selectable offline runs, one route per file, with a shared illustration library."""

import base64
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import urlsplit
from urllib.request import url2pathname

from history import SINCE_MS, _compare
from paths import ANALYSIS_SCRIPTS

SCRIPTS = Path(__file__).resolve().parent
FOLDER = "对局收录"
INDEX = "bazaarRunArchive"
ROUTE = "bazaarArchiveRun"
ART = "bazaarArchiveArt"
COMPARISON = "bazaarArchiveHistory"


def _filename(key):
    if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", key):
        return key
    # Some recorder-generated IDs have a colon, which Windows cannot use in a filename.
    return sha256(key.encode()).hexdigest()


def _digest(parts):
    return sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            os.replace(temporary, path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def _script(path, name, obj, key=None):
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    script = ("window." + name + "=" + data + ";\n").encode()
    if key:
        script += ("// " + key + "\n").encode()
    if path.exists() and path.read_bytes() == script:
        return
    _write(path, script)


def _read(path, name):
    text = path.read_text(encoding="utf-8")
    prefix = "window." + name + "="
    if not text.startswith(prefix):
        raise ValueError(f"Invalid offline file: {path}")
    return json.JSONDecoder().raw_decode(text[len(prefix):])[0]


def archived_boards(output, run_id):
    path = Path(output) / FOLDER / "history" / (_filename(run_id) + ".js")
    return _read(path, COMPARISON).get("boards", {}) if path.exists() else {}


def _matches(path, key):
    footer = ("// " + key + "\n").encode()
    try:
        with path.open("rb") as stream:
            if stream.seek(0, os.SEEK_END) < len(footer):
                return False
            stream.seek(-len(footer), os.SEEK_END)
            return stream.read() == footer
    except FileNotFoundError:
        return False


def _retain_recorded(previous, data):
    """When a recorder prunes its stream, keep already witnessed choices and transactions."""
    by_day = {d["day"]: d for d in data["days"]}
    for old in previous["days"]:
        day = by_day.setdefault(old["day"], {"day": old["day"], "hours": [], "fights": []})
        if day.get("opening_gold") is None and old.get("opening_gold") is not None:
            day["opening_gold"] = old["opening_gold"]
        for field in ("hours", "fights"):
            def groups(rows):
                slots = defaultdict(list)
                for row in rows:
                    slots[(row["hour"], row.get("kind", ""))].append(row)
                return slots

            now = groups(day[field])
            for slot, rows in groups(old[field]).items():
                if field == "hours":
                    if (not any(o.get("selected") for h in now[slot] for o in h["choices"])
                            and any(h["choices"] for h in rows)):
                        now[slot] = rows
                else:
                    for i, fight in enumerate(rows):
                        if i >= len(now[slot]):
                            now[slot].append(fight)
                        else:
                            for field_name in ("items", "stash", "result", "duration_s", "damage", "estimated",
                                               "opponent", "opponent_items", "skills", "opponent_skills", "duel"):
                                if now[slot][i].get(field_name) is None and fight.get(field_name) is not None:
                                    now[slot][i][field_name] = fight[field_name]
            day[field] = [r for slot in sorted(now) for r in now[slot]]
        for field in ("gains", "sales"):
            current = {r["id"]: r for r in day.get(field, [])}
            for r in old.get(field, []):
                if r["id"] in current:
                    old_source = previous["origins"].get(r["id"], {})
                    new_source = data["origins"].get(r["id"], {})
                    missing_source = new_source.get("source") in (None, "", "来源未录")
                    if field == "gains" and old_source.get("source") and missing_source:
                        current[r["id"]] = r
                    else:
                        current[r["id"]] = {**r, **{k: v for k, v in current[r["id"]].items() if v is not None}}
                else:
                    current[r["id"]] = r
            if current:
                day[field] = sorted(current.values(), key=lambda r: r["hour"])
        old_effects = old.get("effects", [])
        if old_effects:
            effects = {(e["hour"], e["name"], e.get("source")): e for e in old_effects + day.get("effects", [])}
            day["effects"] = list(effects.values())
    data["days"] = [by_day[d] for d in sorted(by_day)]
    for iid, origin in previous["origins"].items():
        if iid not in data["origins"] or data["origins"][iid].get("source") in (None, "", "来源未录"):
            data["origins"][iid] = origin
    def credits(run):
        return Counter((d["day"], r["hour"], r.get("id"), r["kind"], r["source"], r["amount"])
                       for d in run["days"] for r in d.get("credits", []))
    if credits(previous) - credits(data) and not data["income"]["complete"]:
        # The income ledger reconciles sales, rewards and wallet deltas as a unit.
        old_days = {d["day"]: d for d in previous["days"]}
        for d in data["days"]:
            d["credits"] = old_days.get(d["day"], {}).get("credits", [])
        data["income"] = previous["income"]
    if previous.get("itemsAvailable"):
        data["itemsAvailable"] = True
    data["settlement_image"] = data.get("settlement_image") or previous.get("settlement_image")
    if data.get("record_note") and _coverage(previous) != "settlement":
        if previous.get("record_note"):
            data["record_note"] = previous["record_note"]
        else:
            data.pop("record_note")


def _cache_run(job):
    from report import build_archive_run

    directory, row, key, pruned = job
    stem = _filename(row["run_id"])
    data = build_archive_run(row["run_id"], row)
    if uri := data.get("settlement_image"):
        url = urlsplit(uri)
        if url.scheme == "file":
            source = Path(url2pathname(url.path))
            target = directory / "结算图" / (stem + source.suffix.lower())
            if source.is_file():
                if not target.exists() or target.stat().st_size != source.stat().st_size:
                    with source.open("rb") as stream:
                        _write(target, stream.read())
            data["settlement_image"] = f"{FOLDER}/结算图/{target.name}" if target.exists() else None
    path = directory / "runs" / (stem + ".js")
    if path.exists() and (pruned or not row["renderable"]):
        previous = _read(path, ROUTE)
        _retain_recorded(previous, data)
    _script(path, ROUTE, data, key)


def _coverage(data):
    if any(h["choices"] for d in data["days"] for h in d["hours"]):
        return "route"
    return "battle" if any(d["fights"] for d in data["days"]) else "settlement"


def _bundle_complete(directory, entries, art):
    routes = {p.name for p in (directory / "runs").iterdir()}
    reports = {p.name for p in (directory / "history").iterdir()}
    images = {p.name for p in (directory / "art").iterdir()}
    snapshots = {p.name for p in (directory / "结算图").iterdir()}
    return (all(Path(e["route"]).name in routes and Path(e["history"]).name in reports and
                (not e.get("settlement_image") or Path(e["settlement_image"]).name in snapshots) for e in entries)
            and all(Path(uri).name in images for uri in art.values()))


def _export_art(directory, events, items, boards, previous):
    from artwork import illustrations

    images = {tid: uri for tid, uri in previous.items() if (directory.parent / uri).is_file()}
    available = set(images)
    events = events - available
    items = items - available
    boards = boards - {tid for tid in available if images[tid].endswith("-board.webp")}
    # A broad initial backfill extracts every distinct template once. Later jobs only
    # need new templates and thumbnails graduating to board-size illustrations.
    if events or items or boards:
        art = illustrations(events, items, boards)
        for tid, uri in art.items():
            level = "board" if tid in boards else "event" if tid in events else "item"
            filename = _filename(tid) + "-" + level + ".webp"
            _write(directory / "art" / filename, base64.b64decode(uri.split(",", 1)[1], validate=True))
            images[tid] = f"{FOLDER}/art/{filename}"
    _script(directory / "art.js", ART, images)


def sync_archive(output, database, summary, *, progress=None, workers=3):
    from day_boards import boards_for_run
    from report import artwork_ids

    directory = Path(output) / FOLDER
    for name in ("runs", "history", "art", "结算图"):
        (directory / name).mkdir(parents=True, exist_ok=True)
    files = ("report", "route", "items", "income", "skill_rewards", "passive_items", "event_steps", "day_boards")
    sources = [SCRIPTS / (name + ".py") for name in files] + [ANALYSIS_SCRIPTS / "daily_combat.py"]
    route_version = _digest([(p.name, p.stat().st_mtime_ns) for p in sources])
    version = _digest([summary["revision"], route_version,
                       *((SCRIPTS / (name + ".py")).stat().st_mtime_ns for name in
                         ("archive", "history", "choice_history", "artwork"))])
    index = directory / "index.js"
    old_index = _read(index, INDEX) if index.exists() else {}
    old_entries = {e["id"]: e for e in old_index.get("runs", [])}
    art_path = directory / "art.js"
    old_art = _read(art_path, ART) if art_path.exists() else {}
    if art_path.exists() and _matches(index, version) and _bundle_complete(directory, old_entries.values(), old_art):
        return False

    with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        rows = [dict(row) for row in db.execute(
            "SELECT * FROM runs ORDER BY COALESCE(started_ms,ended_ms) DESC,ended_ms DESC,run_id"
        )]
        comparisons = {row["run_id"]: _compare(db, row["run_id"]) for row in rows}

    jobs, entries = [], []
    for row in rows:
        rid = row["run_id"]
        filename = _filename(rid) + ".js"
        key = _digest([route_version, row])
        source_rows = json.loads(row["signature"])[1]
        counts = {source: record[6][0] or 0 for source, record in source_rows.items()
                  if not source.endswith("_screen") and record[6]}
        old = old_entries.get(rid, {})
        photo = old.get("settlement_image")
        photo_missing = photo and not (directory.parent / photo).exists()
        if photo_missing or not _matches(directory / "runs" / filename, key):
            pruned = any(counts.get(k, -1) < n for k, n in old.get("source_counts", {}).items())
            jobs.append((directory, row, key, pruned))
        entries.append(dict(id=rid, hero=row["hero"], started_ms=row["started_ms"], ended_ms=row["ended_ms"],
                            wins=row["wins"], core=row["core"], core_id=row["core_id"], core_state=row["core_state"],
                            final_day=row["final_day"], current_version=(row["started_ms"] or 0) >= SINCE_MS, source_counts=counts,
                            route=f"{FOLDER}/runs/{filename}", history=f"{FOLDER}/history/{filename}"))
    if progress:
        progress(f"收录 {len(rows)} 局，本次重建 {len(jobs)} 局")
    if workers > 1 and len(jobs) > 4:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for i, _ in enumerate(pool.map(_cache_run, jobs), 1):
                if progress and (i % 10 == 0 or i == len(jobs)):
                    progress(f"已保存路线 {i}/{len(jobs)}")
    else:
        for job in jobs:
            _cache_run(job)

    events, items, boards = set(), set(), set()
    for row, entry in zip(rows, entries):
        data = _read(Path(output) / entry["route"], ROUTE)
        entry["hero_label"] = data["title"].removesuffix("的对局路线")
        entry["coverage"] = _coverage(data)
        if data.get("settlement_image"):
            entry["settlement_image"] = data["settlement_image"]
        event_ids, item_ids, board_ids = artwork_ids(data, row["core_id"])
        events.update(event_ids)
        items.update(item_ids)
        boards.update(board_ids)
        stats = comparisons[row["run_id"]]
        events.update(r["tid"] for group in ("events", "monsters") for r in stats[group])
        path = Path(output) / entry["history"]
        try:
            previous = _read(path, COMPARISON)
        except (FileNotFoundError, ValueError):
            previous = {}
        key = _digest([route_version, row])
        loadouts = previous.get("boards", {})
        if previous.get("board_key") != key:
            # Keep already archived openings if the recorder has pruned old battles.
            sources = {name.removesuffix("_screen") for name in json.loads(row["signature"])[1]}
            loadouts.update(boards_for_run(row["run_id"], data["days"], sources, row["ended_ms"]))
        stats.update(boards=loadouts, board_key=key)
        _script(path, COMPARISON, stats)
    _export_art(directory, events, items, boards, old_art)
    # Publish the index last: every newly listed run already has a route, art map and comparison.
    _script(index, INDEX, dict(runs=entries, latest_id=summary["latest_id"]), version)
    return True
