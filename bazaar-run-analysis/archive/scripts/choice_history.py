"""Choice opportunities in settled runs, with independent map and fight evidence."""

from collections import Counter, defaultdict
import json
from statistics import fmean


SCHEMA = """
CREATE TABLE IF NOT EXISTS route_objects(
  tid TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS route_evidence(
  run_id TEXT NOT NULL REFERENCES runs(run_id), source TEXT NOT NULL,
  pages TEXT NOT NULL, fights TEXT NOT NULL, PRIMARY KEY(run_id,source));
"""

KINDS = {"event": "event", "pedestal": "event", "merchant": "shop", "monster": "monster"}


def save_evidence(db, rid, sources, pages, fights, catalog):
    ids = set()
    for source in ("comp", "bpp", "bpp_web", "legacy"):
        if source not in sources and source + "_screen" not in sources:
            continue
        selections = pages.get(source, [])
        combats = [[*key, count] for key, count in fights.get(source, {}).items()]
        ids.update(tid for _, _, _, options in selections for tid in options)
        ids.update(c[2] for c in combats)
        # Some older runs survive in the recorder only as an end screenshot.
        # Keep previously confirmed evidence when the recorder drops its stream.
        db.execute("""INSERT INTO route_evidence VALUES(?,?,?,?) ON CONFLICT(run_id,source) DO UPDATE SET
                   pages=CASE WHEN excluded.pages='[]' THEN route_evidence.pages ELSE excluded.pages END,
                   fights=CASE WHEN excluded.fights='[]' THEN route_evidence.fights ELSE excluded.fights END""",
                   (rid, source, json.dumps(selections), json.dumps(combats)))
    objects = []
    for tid in ids:
        entry = catalog.get(tid, {})
        if entry.get("type") in KINDS:
            objects.append((tid, KINDS[entry["type"]], entry["name"]))
    db.executemany("INSERT OR REPLACE INTO route_objects VALUES(?,?,?)", objects)


def _counts(db, rid, objects):
    # Both trackers can log the same hour. Require agreement on the chosen
    # destination and the complete set of named options before counting it.
    slots = defaultdict(set)
    combats = Counter()
    for pages, fights in db.execute("SELECT pages,fights FROM route_evidence WHERE run_id=?", (rid,)):
        for day, hour, chosen, options in json.loads(pages):
            if chosen in objects and all(tid in objects for tid in options):
                slots[day, hour].add((objects[chosen], frozenset(objects[tid] for tid in options)))
        source_combats = Counter()
        for day, hour, tid, count in json.loads(fights):
            if tid in objects and objects[tid][0] == "monster":
                source_combats[day, hour, objects[tid]] += count
        combats |= source_combats
    offers, picks, fought = Counter(), Counter(), Counter()
    for choices in slots.values():
        if len(choices) == 1:
            chosen, options = next(iter(choices))
            if len(options) >= 2 and chosen in options:
                offers.update(options)
                picks[chosen] += 1
    for (_, _, obj), count in combats.items():
        fought[obj] += count
    return offers, picks, fought


def compare_choices(db, rid, refs, won):
    objects = {}
    templates = {}
    for tid, kind, name in db.execute("SELECT tid,kind,name FROM route_objects ORDER BY tid"):
        objects[tid] = (kind, name)
        templates.setdefault((kind, name), tid)
    # Use the current game's illustration if historical templates share a name.
    current_fights, current_offers, current_picks = [], [], []
    for pages, fights in db.execute("SELECT pages,fights FROM route_evidence WHERE run_id=?", (rid,)):
        current_fights.extend(c[2] for c in json.loads(fights))
        for _, _, chosen, options in json.loads(pages):
            current_offers.extend(options)
            current_picks.append(chosen)
    for tid in current_fights + current_offers + current_picks:
        if tid in objects:
            templates[objects[tid]] = tid
    offers, picks, fought = _counts(db, rid, objects)
    historical = {"ten": [], "under": []}
    ten_offers, ten_picks = Counter(), Counter()
    for other in refs:
        group = "ten" if other["wins"] == 10 else "under"
        counts = _counts(db, other["run_id"], objects)
        historical[group].append(counts)
        if group == "ten":
            ten_offers.update(counts[0])
            ten_picks.update(counts[1])
    reference = "under" if won else "ten"
    events, monsters = [], []
    for obj in offers.keys() | fought.keys():
        kind, name = obj
        groups = {}
        for group, counts in historical.items():
            rates = [100 * selected[obj] / offered[obj] for offered, selected, _ in counts if offered[obj]]
            groups[group + "_mean"] = fmean(rates) if rates else None
            groups[group + "_n"] = len(rates)
        value = 100 * picks[obj] / offers[obj] if offers[obj] else None
        mean = groups[reference + "_mean"]
        row = dict(tid=templates[obj], kind=kind, name=name, offers=offers[obj], picks=picks[obj], fights=fought[obj],
                   value=value, mean=mean, delta=value - mean if value is not None and mean is not None else None,
                   n=groups[reference + "_n"], ten_picks=ten_picks[obj], ten_offers=ten_offers[obj], **groups)
        (monsters if kind == "monster" else events).append(row)
    for rows in (events, monsters):
        rows.sort(key=lambda r: (r["delta"] is None, -abs(r["delta"] or 0), -r["picks"], r["name"]))
    return events, monsters
