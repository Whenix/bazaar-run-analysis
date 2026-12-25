"""Build an offline album from the saved tenth-win openings and local artwork."""

from collections import Counter
from base64 import urlsafe_b64decode
from pathlib import Path
import json

from PIL import Image

from album_art import CORE_ORDER, encode_picture, skill_pictures


# First matching signature gives each run one editable starting home.
SIGNATURES = [
    ("saw", ("恐龙小锯",)),
    ("ruler", ("脉冲步枪", "赛博铁尺")),
    ("farm", ("太阳能农场",)),
    ("fang", ("冲锋枪", "獠牙")),
    ("pulse", ("脉冲步枪",)),
    ("carbon", ("焰碳体",)),
    ("smg", ("冲锋枪",)),
    ("clock", ("原子钟",)),
    ("foil", ("干扰箔",)),
    ("screen", ("显示屏蜥蜴",)),
    ("cannon", ("动能加农炮", "套娃")),
    ("pants", ("热裤", "火绒盒")),
    ("barrier", ("主板", "时流屏障")),
    ("cora", ("C.O.R.A", "木马病毒")),
    ("marble", ("巨怪弹珠", "感流盾")),
    ("shelter", ("掩体", "宇宙护符")),
    ("thrust", ("推进器", "Z-护盾")),
    ("ice", ("冰能球", "冰锥")),
    ("antimatter", ("反物质舱", "深渊日冕")),
    ("blade", ("失落之刃", "弱点探测器")),
    ("puffer", ("河豚", "船骸")),
    ("vine", ("葡萄园", "鲜肉")),
    ("wagon", ("蒲公英马车", "发射台")),
]

MODULE_TEMPLATE = "0860d2ef-fb1d-47a3-9373-3f1593952285"  # 内存狂暴模块
MODULE_BUILDS = {
    "module-rod": ("模块避雷针", "0930fbea-e3ae-45d4-a1c7-a26c5abb63aa"),
    "module-dragon": ("模块风龙", "36bfcfc2-c510-4e58-b6a1-83bdae4be265"),
}


def picture_catalog(root, evidence, ids, cache):
    records = evidence["cards"]
    cached = json.loads(cache.read_text("utf-8")) if cache.is_file() else {}
    # Numeric card indexes belong to one cohort. Other cohorts use template-guided artwork.
    old = cached["cards"] if cached.get("runs") == [r["id"] for r in evidence["runs"]] else {}
    cards = {}
    missing_skills = []
    for i in sorted(ids):
        source = records[i]
        skill = source["type"] == "Skill"
        previous = old.get(str(i), {})
        if (previous.get("name"), previous.get("skill")) == (source["name"], skill):
            art = previous["art"]
        elif skill:
            missing_skills.append(i)
            art = None
        else:
            folder = root / "对局收录/art"
            path = next(
                (
                    p
                    for variant in ("board", "item")
                    if (p := folder / f"{source['id']}-{variant}.webp").is_file()
                ),
                None,
            )
            if path is None:
                raise ValueError(f"缺少道具卡图 {source['name']}")
            with Image.open(path) as image:
                art = encode_picture(image)
        cards[i] = {"name": source["name"], "skill": skill, "art": art}
    if missing_skills:
        for i, art in skill_pictures(missing_skills, records).items():
            cards[i]["art"] = art
    return cards


def board_layout(board):
    """Return actual [template, tier, enchant, slot, width] entries, never alphabetical positions."""
    slots = set()
    result = []
    for card in board:
        start, width = card.get("slot"), card.get("size")
        if type(start) is not int or type(width) is not int or width not in (1, 2, 3) or start < 0 or start + width > 10:
            return None
        occupied = range(start, start + width)
        if not slots.isdisjoint(occupied):
            return None
        slots.update(occupied)
        result.append([card["c"], card["tier"], card["enchant"], start, width])
    return sorted(result, key=lambda item: item[3])


def archived_layout(encoded, day, catalog, items):
    """An older album may lack slots. Only reuse an archived board if its full lineup matches."""
    try:
        payload = json.loads(urlsafe_b64decode(encoded))
        if payload["v"] != 1 or payload["day"] != day:
            return None
        board = [dict(c=catalog[tid], tier=tier.title(), enchant=enchant, slot=slot, size=size)
                 for tid, tier, _, enchant, slot, size, *_ in payload["items"]]
        if Counter((c["c"], c["tier"], c["enchant"]) for c in board) == Counter(map(tuple, items)):
            return board_layout(board)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def first_seen(days, final_ids):
    seen = {}
    for day in sorted(days, key=lambda d: d["day"]):
        for idx in [*(c["c"] for c in day["board"]), *(day.get("skills") or [])]:
            if idx in final_ids:
                seen.setdefault(idx, day["day"])
    return seen


def build_album(root: Path, evidence, cache: Path):
    catalog = evidence["cards"]
    name_ids = {
        card["name"]: i for i, card in enumerate(catalog) if card["type"] == "Item"
    }
    # S21 renamed Z-护盾 to Z盾. Keep the same group for both catalog versions.
    template_ids = {card["id"]: i for i, card in enumerate(catalog)}
    if (shield := template_ids.get("e0420e4b-b53b-4b05-8074-1622200ca9ce")) is not None:
        name_ids["Z-护盾"] = shield
    pool = set(evidence["pool"])
    groups = [
        {
            "id": key,
            "name": " · ".join(catalog[name_ids[n]]["name"] for n in names),
            "anchors": [name_ids[n] for n in names],
            "runs": [],
        }
        for key, names in SIGNATURES
        if all(name in name_ids for name in names)
    ]
    module = template_ids.get(MODULE_TEMPLATE)
    if module is not None:
        for key, (name, partner) in MODULE_BUILDS.items():
            if partner in template_ids:
                groups.append(dict(id=key, name=name, anchors=[module, template_ids[partner]], runs=[]))
    inbox = {"id": "inbox", "name": "待归类", "anchors": [], "runs": []}
    runs, used, run_ids = [], set(), set()
    skill_counts = Counter()
    for source in evidence["runs"]:
        final = source["days"][-1]
        if not final["win"] or final["winsBefore"] != 9 or source["id"] in run_ids:
            raise ValueError(f"十胜终战记录异常 {source['id']}")
        run_ids.add(source["id"])
        # Sort by template instead of location, preserving repeated instances and their variants.
        items = sorted(
            ([x["c"], x["tier"], x["enchant"]] for x in final["board"]),
            key=lambda x: (catalog[x[0]]["name"], x[1], x[2]),
        )
        item_ids = {x[0] for x in items}
        skills = sorted(final.get("skills") or [], key=lambda i: catalog[i]["name"])
        group = next((g for g in groups if set(g["anchors"]) <= item_ids), inbox)
        group["runs"].append(source["id"])
        run_cores = item_ids & pool
        if group["id"] in MODULE_BUILDS:
            run_cores.add(module)
        used.update(item_ids)
        used.update(skills)
        skill_counts.update(set(skills))
        runs.append(
            dict(
                id=source["id"],
                end=source["end"],
                day=final["day"],
                hero=source.get("hero"),
                seconds=final.get("seconds"),
                layout=board_layout(final["board"]),
                first=first_seen(source["days"], item_ids | set(skills)),
                skillsKnown=final.get("skills") is not None,
                cores=sorted(run_cores),
                items=items,
                skills=skills,
            )
        )
    cores = [
        {"key": key, "name": name, "card": name_ids[name]}
        for key, name in CORE_ORDER
        if name in name_ids and any(name_ids[name] in r["cores"] for r in runs)
    ]
    if any(module in r["cores"] for r in runs):
        cores.append({"key": "module", "name": "异常模块", "card": module})
    if any(not r["cores"] for r in runs):
        cores.append({"key": "none", "name": "终盘无核", "card": None})
    return dict(
        cutoff=evidence["cutoff"],
        runs=runs,
        cards=picture_catalog(root, evidence, used, cache),
        cores=cores,
        metas=[g for g in groups if g["runs"]] + [inbox],
        skills=sorted(
            skill_counts.items(), key=lambda x: (-x[1], catalog[x[0]]["name"])
        ),
    )
