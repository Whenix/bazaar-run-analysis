"""Use the player's inventory and spawn rules to identify otherwise unattributed grants."""

from functools import cache
import json


def update_held(held, entities, ops, request):
    for code, v in ops:
        if code in (2, 4, 7):
            held.discard(v[0])
        elif code == 5:
            if v[1] == 0 and v[2] in (0, 1):
                held.add(v[0])
            else:
                held.discard(v[0])
        elif code == 6:
            if (v[4] == 0 and v[3] in (0, 1)) or (
                request.get("command") == "SendSelectSkill" and entities.get(v[0], (None, None))[1] == 1
            ):
                held.add(v[0])
        elif code in (8, 25, 26):
            if code == 25:
                held.discard(v[1])
            elif code == 26:
                held.difference_update(v[1])
            cards = [v] if code == 8 else v[2] if code == 25 else [v[0]]
            held.update(c[0] for c in cards if c[3] == 0 and (c[2] == 1 or c[2] == 0 and c[4] in (0, 1)))


def matches_query(query, product):
    kind = query.get("$type")
    if kind == "ConstraintAnd":
        return bool(query.get("Constraints")) and all(matches_query(q, product) for q in query["Constraints"])
    if kind == "ConstraintCardType":
        match = product.get("Type") in query.get("Types", [])
    elif kind == "ConstraintTag":
        match = bool(set(product.get("Tags") or []) & set(query.get("Tags") or []))
    else:
        return False
    return not match if query.get("IsNot") else match


def match_passive_origins(grants, game):
    @cache
    def card(tid):
        row = game.execute("SELECT Data FROM cards WHERE Id=?", (tid,)).fetchone()
        return json.loads(row[0]) if row else {}

    @cache
    def can_spawn(maker, trigger, tid, activated):
        template = card(maker)
        for key, ability in (template.get("Abilities") or {}).items():
            condition = ability.get("Trigger") or {}
            if (ability.get("ActiveIn") != "HandAndStash" or condition.get("$type") != trigger
                    or condition.get("CombatType") or condition.get("CombatOutcome")):
                continue
            tiers = (template.get("Tiers") or {}).values()
            if not tiers or any(key not in (tier.get("AbilityIds") or []) for tier in tiers):
                continue
            action = ability.get("Action") or {}
            if action.get("$type") != "TActionGameSpawnCards" or (ability.get("Prerequisites") and not activated):
                continue
            for group in (action.get("SpawnContext") or {}).get("Groups") or []:
                filters = group.get("Filters") or []
                if len(filters) != 1 or (group.get("Prerequisites") and not activated):
                    continue
                f = filters[0]
                if f.get("$type") == "TSpawnFilterIdList" and tid in (f.get("Ids") or []):
                    return True
                if f.get("$type") == "TSpawnFilterQuery" and matches_query(f.get("Constraints") or {}, card(tid)):
                    return True
        return False

    for row in grants.values():
        before = row["before"]
        if row["observed"] or row["choice"] or row["transformed"] or not before:
            continue
        triggers = []
        if before[2] in (1, 9):
            triggers.append(("TTriggerOnFightEnded", "战后生成"))
        if row["hour"] == 0 and before[0] + 1 == row["day"]:
            triggers.append(("TTriggerOnDayStarted", "日初生成"))
        matches = [(maker, method) for maker in row.get("held", ()) for trigger, method in triggers
                   if can_spawn(maker, trigger, row["tid"], maker in row.get("active", ()))]
        if len(matches) == 1:
            row["passive"] = matches.pop()
