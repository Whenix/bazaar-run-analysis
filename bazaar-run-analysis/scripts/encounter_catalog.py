"""Read local Bazaar templates and Simplified Chinese text for route and shop review."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path


CARD_TYPES = {
    "EventEncounter": "event",
    "CombatEncounter": "monster",
    "EncounterStep": "step",
    "PedestalEncounter": "pedestal",
    "Skill": "skill",
    "Item": "item",
}


def _readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _constraints(node):
    """Walk only the filter criteria, excluding conditions on existing possessions."""
    if not isinstance(node, dict):
        return
    yield node
    for child in node.get("Constraints", []):
        yield from _constraints(child)


def _inventory(context, cards):
    types, fixed_ids = set(), set()
    selects_merchants = False
    for group in (context.get("SpawnContext") or {}).get("Groups", []):
        for selector in group.get("Filters") or []:
            if selector.get("$type") == "TSpawnFilterIdList":
                fixed_ids.update(selector.get("Ids") or [])
            for test in _constraints(selector.get("Constraints")):
                if test.get("IsNot"):
                    continue
                if test.get("$type") == "ConstraintCardType":
                    types.update(test["Types"])
                if test.get("$type") == "ConstraintTag" and "Merchant" in test["Tags"]:
                    selects_merchants = True
    fixed = [cards[i] for i in fixed_ids if i in cards]
    tickets_only = bool(fixed) and not types and len(fixed) == len(fixed_ids) and all(
        "Ticket" in (item.get("HiddenTags") or []) for item in fixed
    )
    types.update(item["Type"] for item in fixed)
    return types, tickets_only, selects_merchants


def _classify(card, cards):
    card_type = card["Type"]
    if card_type != "EventEncounter":
        return CARD_TYPES.get(card_type, card_type), None, None

    context = card.get("SelectionContext") or {}
    types, tickets_only, selects_merchants = _inventory(context, cards)
    description = ((card.get("Localization") or {}).get("Description") or {}).get("Text") or ""
    if "Merchant" in (card.get("Tags") or []):
        evidence = "merchant_tag"
    elif description.lower().startswith("sells ") and (
        (context.get("Rules") or {}).get("SelectionIsFree") is False
    ):
        # Some vendors, especially skill vendors, are untagged in the game data.
        evidence = "seller_description"
    else:
        subtype = "merchant_selection" if selects_merchants else None
        return "event", subtype, None

    goods = types.intersection({"Skill", "Item"})
    if tickets_only or not goods:
        subtype = "special"
    elif len(goods) == 2:
        subtype = "mixed"
    else:
        subtype = next(iter(goods)).lower()
    return "merchant", subtype, evidence


def load_catalog(cache_dir=None):
    """Return template IDs mapped to name, type, is_shop, subtype and source fields.

    cache_dir is The Bazaar/prod/cache (contains GameData.db and translations/).
    Missing translations fall back to English. Runtime encounter instance IDs must
    first be joined to their template IDs using the run's stream messages.
    """
    if cache_dir is None:
        profile = Path(os.environ.get("USERPROFILE") or Path.home())
        cache_dir = profile / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache"
    cache = Path(cache_dir)
    translations = {}
    locale = cache / "translations" / "zh-CN.bytes"
    if locale.is_file():
        with closing(_readonly(locale)) as db:
            translations = dict(db.execute("SELECT hash, text FROM translation"))
    with closing(_readonly(cache / "GameData.db")) as db:
        cards = {key: json.loads(blob) for key, blob in db.execute("SELECT Id, Data FROM cards")}
        monsters = {
            key: json.loads(blob)["InternalName"]
            for key, blob in db.execute("SELECT Id, Data FROM monsters")
        }

    catalog = {}
    monster_names = {}
    for key, card in cards.items():
        loc = card.get("Localization") or {}
        title = loc.get("Title") or {}
        description = loc.get("Description") or {}
        internal = card.get("InternalName") or ""
        name = translations.get(title.get("Key")) or title.get("Text") or internal or key
        kind, subtype, evidence = _classify(card, cards)
        catalog[key] = {
            "name": name, "internal_name": internal, "card_type": card["Type"],
            "type": kind, "is_shop": kind == "merchant", "subtype": subtype,
            "description": translations.get(description.get("Key")) or description.get("Text") or "",
            "shop_evidence": evidence,
        }
        monster_id = (card.get("CombatantType") or {}).get("MonsterTemplateId")
        if monster_id and (monster_id not in monster_names or internal == monsters.get(monster_id)):
            monster_names[monster_id] = name
    for key, internal in monsters.items():
        catalog.setdefault(key, {
            "name": monster_names.get(key) or internal, "internal_name": internal,
            "card_type": "Monster", "type": "monster", "is_shop": False,
            "subtype": None, "description": "", "shop_evidence": None,
        })
    return catalog
