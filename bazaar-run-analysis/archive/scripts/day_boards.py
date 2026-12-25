"""Export only the player's opening loadout, without player names, accounts or replay data."""

from base64 import urlsafe_b64encode
from contextlib import ExitStack
import json
from math import isfinite
from pathlib import Path

import bpp_choices
from combat_items import read_replay
from paths import WEB_BPP
from review_shops import connect, default_bpp
from web_replays import REPLAY_ERRORS


# Only public item types belong in links, including types gained during a run.
ITEM_TAGS = frozenset(
    "Apparel Aquatic Core Dinosaur Dragon Drone Food Friend Instrument Loot Potion "
    "Property Ray Reagent Relic Tech Tool Toy Trap Vehicle Weapon".split()
)
STATS = {
    "DamageAmount": "damage", "BurnApplyAmount": "burn", "PoisonApplyAmount": "poison",
    "ShieldApplyAmount": "shield", "HealAmount": "heal", "RegenApplyAmount": "regen",
    "Multicast": "multi", "CritChance": "crit",
}
SIZES = {"Small": 1, "Medium": 2, "Large": 3}


def _cards(raw):
    snapshot = json.loads(raw or "{}")
    if snapshot.get("status") in ("Captured", "CapturedEmpty"):
        return snapshot.get("items") or []


def _stats(card):
    attrs = card.get("attributes") or {}
    values = {key: attrs[name] for name, key in STATS.items() if name in attrs}
    if "CooldownMax" in attrs:
        values["cd"] = attrs["CooldownMax"] / 1000
    if attrs.get("AmmoMax", 0) > 0:
        values["ammo"] = attrs.get("Ammo", attrs["AmmoMax"])
    return values


def replay_stash(replay, bid):
    """Normalize the local replay's opening stash for the route and calculator."""
    if not isinstance(replay, dict) or not bid or replay.get("BattleId") != bid:
        return None
    stash = replay.get("PlayerStash")
    if not isinstance(stash, list) or len(stash) > 10:
        return None
    cards = []
    occupied = set()
    for c in stash:
        if (not isinstance(c, dict) or c.get("Type") != "Item" or c.get("Section") != "Stash"
                or not all(isinstance(c.get(k), str) and c[k] for k in ("InstanceId", "TemplateId", "Socket", "Size"))):
            return None
        slot = c["Socket"].removeprefix("Socket_")
        size = SIZES.get(c["Size"])
        if not size or len(slot) != 1 or not slot.isdecimal() or int(slot) + size > 10:
            return None
        slots = range(int(slot), int(slot) + size)
        if not occupied.isdisjoint(slots):
            return None
        occupied.update(slots)
        cards.append(dict(type="Item", instance_id=c["InstanceId"], template_id=c["TemplateId"],
                          socket=c["Socket"], size=c["Size"], tier=c.get("Tier"), name=c.get("Name"),
                          enchant=c.get("Enchant"), tags=c.get("Tags"), attributes=c.get("Attributes")))
    return cards


def _opening(folder, bid):
    if not bid or Path(bid).name != bid:
        return {}, None
    cfg, stash = {}, None
    try:
        replay = read_replay(folder / "CombatReplays" / (bid + ".payload.mpack.gz"))
        if not isinstance(replay, dict) or replay.get("BattleId") != bid:
            return cfg, None
        stash = replay_stash(replay, bid)
        attrs = replay.get("PlayerAttributes") or {}
        for key, field in (("HealthMax", "maxHp"), ("Health", "startHp"),
                           ("Shield", "startShield"), ("HealthRegen", "startRegen")):
            if key in attrs:
                cfg[field] = attrs[key]
        spawn = bpp_choices.unpack_message_bytes(replay["SpawnMessageBytes"])[0]
        # Combatant 1, Health (10) at spawn. No opponent events are replayed.
        if spawn[2][0] == 1 and spawn[2][1].get(10):
            cfg["hp"] = spawn[2][1][10]
    except REPLAY_ERRORS + (AttributeError,):
        pass
    return cfg, stash


def _item_rows(hand):
    if hand is None:
        return None
    pieces = []
    end = 0
    for card in hand:
        if card.get("type") != "Item":
            continue
        slot = str(card.get("socket")).rsplit("_", 1)[-1]
        if not slot.isdigit():
            return None
        pieces.append((int(slot), card))
    items = []
    for slot, card in sorted(pieces, key=lambda pair: pair[0]):
        if slot < end:
            return None
        size = SIZES[card["size"]]
        end = slot + size
        item = [card["template_id"], (card.get("tier") or "").lower(), _stats(card),
                card.get("enchant") or "", slot, size]
        raw_tags = card.get("tags")
        if isinstance(raw_tags, list):
            tags = list(dict.fromkeys(tag for tag in raw_tags if isinstance(tag, str) and tag in ITEM_TAGS))
            if tags:
                item.append(tags)
        items.append(item)
    return items


def encode_board(day, hand, skills, cfg, ended_ms=None, *, stash=None, labels=None):
    items = _item_rows(hand)
    if items is None:
        return None
    selected = None if skills is None else [
        [s["template_id"], (s.get("tier") or "").lower()] for s in skills if s.get("type") == "Skill"]
    payload = dict(v=1, day=day, items=items, skills=selected, cfg=cfg, ended=ended_ms)
    if stash is not None:
        try:
            bag = _item_rows(stash)
            if bag is not None and all(isinstance(row[3], str) and all(map(isfinite, row[2].values())) for row in bag):
                payload["bag"] = bag
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            pass  # A bad stash panel must not discard the fight.
    if labels:
        payload["labels"] = {row[0]: labels[row[0]] for row in items + payload.get("bag", []) if row[0] in labels}
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("ascii")
    return urlsafe_b64encode(raw).decode("ascii")


def boards_for_run(rid, days, sources, ended_ms):
    fights = {d["day"]: f for d in days for f in d.get("fights", []) if f["kind"] == "PVP"}
    if not fights:
        return {}
    bpp = default_bpp()
    paths = {"bpp": bpp, "legacy": bpp.parent.parent / "BazaarPlusPlus/bazaarplusplus.db", "bpp_web": WEB_BPP}
    result = {}
    with ExitStack() as stack:
        for source, path in paths.items():
            if source not in sources or not path.is_file():
                continue
            db = connect(stack, path)
            for day, hour, bid, hand, skills in db.execute("""
                SELECT b.day, b.hour, b.battle_id, s.player_hand_json, s.player_skills_json
                FROM battles b JOIN battle_snapshots s USING(battle_id)
                WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
            """, (rid,)):
                fight = fights.get(day)
                if not fight or fight["hour"] != hour or str(day) in result:
                    continue
                cfg, stash = _opening(path.parent, bid)
                if fight.get("duration_s"):
                    cfg["seconds"] = fight["duration_s"]
                try:
                    labels = {c["tid"]: c["name"] for field in ("items", "stash") for c in fight.get(field) or []
                              if c.get("tid") and isinstance(c.get("name"), str)}
                    encoded = encode_board(day, _cards(hand), _cards(skills), cfg, ended_ms, stash=stash, labels=labels)
                except (KeyError, TypeError, AttributeError, ValueError):
                    continue
                if encoded:
                    result[str(day)] = encoded
    return result
