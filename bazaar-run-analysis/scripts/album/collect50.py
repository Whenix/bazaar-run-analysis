"""Collect the 50 latest settled ten-win runs from the player's local recorders."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

WORK = Path(__file__).resolve().parent
SCRIPTS = WORK.parent
sys.path.insert(0, str(SCRIPTS))
import bpp_choices
from bazaar_paths import ROOT
from bpp_cores import INIT_ID
from combat_items import STAT_IDS, _combat_packet, decode_combat
from encounter_catalog import load_catalog
from core_picks import companion_core_picks
from legacy_shops import shelves as companion_shelves
from review_shops import ROAMING, SHANGHAI, connect, default_bpp, local_time

import shop_stream as reader
from web_replays import read_web_replays

COLUMNS = """SELECT b.day,b.hour,b.battle_id,b.result,b.player_victories,b.player_name,
 s.player_hand_json,s.player_skills_json,b.player_hand_item_count,b.player_level
 FROM battles b JOIN battle_snapshots s USING(battle_id)
 WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
 AND b.result IN ('win','loss') ORDER BY b.day,b.recorded_at_ms,b.battle_id"""


def cohort(archive, sources, companion, end):
    archive_runs = list(
        archive.execute(
            "SELECT * FROM runs WHERE wins=10 AND ended_ms<=? ORDER BY ended_ms DESC,run_id LIMIT 50",
            (end,),
        )
    )
    recorded = {}
    for db in sources:
        for rid, ms in db.execute(
            "SELECT run_id,ended_at_ms FROM runs WHERE status='completed' AND victories=10 AND ended_at_ms<=?",
            (end,),
        ):
            recorded.setdefault(rid, ms)
    companion_wins = companion.execute(
        "SELECT COALESCE(NULLIF(realRunId,''), id),endedUtc FROM runs WHERE victories=10 AND outcome='Win' AND endedUtc IS NOT NULL"
    ) if companion else ()
    for rid, utc in companion_wins:
        ms = int(datetime.fromisoformat(utc.replace("Z", "+00:00")).timestamp() * 1000)
        if ms <= end:
            recorded.setdefault(rid, ms)
    # Recorders retain earlier seasons even when the archive has fewer than 50 wins.
    archived = {rid for rid, in archive.execute("SELECT run_id FROM runs")}
    selected = sorted(recorded.keys() & archived, key=lambda k: (-recorded[k], k))[:50]
    assert selected == [r["run_id"] for r in archive_runs], (
        "Local sources disagree on the last 50"
    )
    return archive_runs


def snapshot(raw, kind):
    snap = json.loads(raw or "{}")
    if snap.get("source") != "OpeningMessage" or snap.get("status") not in (
        "Captured",
        "CapturedEmpty",
    ):
        return None
    cards = snap.get("items", [])
    assert all(
        c["type"] in (("Item", "SocketEffect") if kind == "Item" else ("Skill",))
        for c in cards
    )
    return (
        sorted(cards, key=lambda c: int(c["socket"].rsplit("_", 1)[1]))
        if kind == "Item"
        else cards
    )


def summarize_shelves(records, views, encode):
    by_page = defaultdict(list)
    for r in records:
        by_page[r["page"]].append(r)
    zero_at_purchase = {
        (r["page"], r["picked"])
        for r in records
        if r["action"] == "select"
        and r["paid"] == 0
        and r["rules"]
        and not r["rules"][1]
        and any(o["id"] == r["picked"] and o["quote"] == 0 for o in r["offers"])
    }
    shelves = {}
    closed = {p for p, rs in by_page.items() if any(r["closed"] for r in rs)}
    for v in views:
        p = v["page"]
        if p not in closed or not v["rules"]:
            continue
        held = {encode(c[1]) for c in v["owned"] + v["skills"] if c[1]}
        if p not in shelves:
            shelves[p] = dict(
                seq=p,
                day=v["day"],
                hour=v["hour"],
                host=encode(v["host"]),
                gold=v["gold"],
                held=held.copy(),
                always=held.copy(),
                ever=held.copy(),
                offers={},
            )
        s = shelves[p]
        s["always"] &= held
        s["ever"] |= held
        for o in v["offers"]:
            if (
                o["kind"] != 0
                or o["tid"] not in reader.ITEMS
                or o.get("available") in ("owned", "unmapped")
            ):
                continue
            waived = (p, o["id"]) in zero_at_purchase
            if waived and o["quote"] != 0:
                continue
            free = v["rules"][1] or waived
            if not free and (type(o["quote"]) is not int or o["quote"] <= 0):
                continue
            k = (encode(o["tid"]), free)
            offer = s["offers"].setdefault(
                k,
                dict(
                    item=k[0],
                    free=free,
                    available=False,
                    instances=set(),
                    receipts=[],
                    reasons=set(),
                ),
            )
            offer["instances"].add(o["id"])
            offer["reasons"].add(o.get("available") or "unknown")
            offer["available"] |= o.get("available") == "available"
    result = []
    for p, s in shelves.items():
        for r in by_page[p]:
            if r["action"] != "select":
                continue
            opt = next((o for o in r["offers"] if o["id"] == r["picked"]), None)
            if (
                not opt
                or opt["kind"] != 0
                or opt["tid"] not in reader.ITEMS
                or opt.get("available") in ("forced", "owned", "unmapped")
            ):
                continue
            free = (
                (r["rules"][1] or (p, opt["id"]) in zero_at_purchase)
                if r["rules"]
                else None
            )
            item = s["offers"].get((encode(opt["tid"]), free))
            price = 0 if free else opt["quote"]
            if (
                item
                and opt["id"] in item["instances"]
                and type(price) is int
                and price == r["paid"]
            ):
                item["available"] = True
                item["receipts"].append([r["seq"], opt["id"], price])
        if not s["offers"]:
            continue
        for key in ("held", "always", "ever"):
            s[key] = sorted(s[key])
        s["offers"] = [
            {**o, "instances": sorted(o["instances"]), "reasons": sorted(o["reasons"])}
            for o in s["offers"].values()
        ]
        result.append(s)
    return result


def main(as_of=None, output=None):
    as_of = as_of or datetime.now(SHANGHAI)
    if as_of.tzinfo is None:
        raise ValueError("--as-of 需要包含时区，例如 +08:00")
    as_of = as_of.astimezone(SHANGHAI)
    cutoff_ms = int(as_of.timestamp() * 1000)
    cache = reader.CACHE
    catalog = load_catalog(cache)
    data_dir = ROOT / "数据"
    by_tid, cards = {}, []
    with ExitStack() as stack:
        def optional(path):
            return connect(stack, path) if path.is_file() else None

        bpp = optional(default_bpp())
        web = optional(data_dir / "网页战绩/records.sqlite3")
        comp = optional(ROAMING / "BazaarDBCompanion/history.db")
        archive = connect(stack, data_dir / "history.sqlite3")
        game = connect(stack, cache / "GameData.db")
        translations = optional(cache / "translations/zh-CN.bytes")
        loc = {
            str(k): v
            for k, v in translations.execute("SELECT hash,text FROM translation")
        } if translations else {}
        meta = {k: json.loads(v) for k, v in game.execute("SELECT Id,Data FROM cards")}
        sizes = {k: reader.CARD_SIZE.get(c.get("Size")) for k, c in meta.items()}
        pool = meta[INIT_ID]["SelectionContext"]["SpawnContext"]["Groups"][0][
            "Filters"
        ][0]["Ids"]
        reader.ITEMS = {
            k for k, c in meta.items() if c.get("Type") in ("Item", "Skill")
        } - set(pool)

        def idx(tid):
            if not tid:
                return None
            if tid not in by_tid:
                by_tid[tid] = len(cards)
                cm = meta.get(tid, {})
                name = catalog.get(tid, {}).get("name") or tid
                tips = [
                    t.get("Content") or {}
                    for t in (cm.get("Localization") or {}).get("Tooltips") or []
                ]
                attrs = {
                    str(key): (value.get("Action") or {}).get("AttributeType")
                    for key, value in (cm.get("Auras") or {}).items()
                }
                acts = {
                    str(key): (value.get("Action") or {}).get("AttributeType")
                    for key, value in (cm.get("Abilities") or {}).items()
                }
                cards.append(
                    dict(
                        id=tid,
                        name=name,
                        type=cm.get("Type"),
                        size=sizes.get(tid),
                        tags=cm.get("Tags", []),
                        auraAttributes=attrs,
                        abilityAttributes=acts,
                        hasAction=bool(cm.get("Abilities") or cm.get("Auras")),
                        text=[
                            loc.get(str(t.get("Key"))) or t.get("Text") or ""
                            for t in tips[:6]
                        ],
                    )
                )
            return by_tid[tid]

        out = dict(
            cutoff=as_of.isoformat(),
            pool=[idx(k) for k in pool],
            cards=cards,
            runs=[],
            shelfUnit="每局每次已结束的同一货架、同名道具及支付类型只计一次。再次刷新算新货架。主动拿取必须有回执。",
        )
        sources = [db for db in (bpp, web) if db is not None]
        aids = cohort(archive, sources, comp, cutoff_ms)
        for ar in aids:
            rid = ar["run_id"]
            db = next((db for db in sources if db.execute(
                "SELECT 1 FROM runs WHERE run_id=?", (rid,)).fetchone()), None)
            if db is None:
                raise ValueError(f"缺少十胜局 {rid} 的 BazaarPlusPlus 战斗快照。")
            rr = db.execute("SELECT * FROM runs WHERE run_id=?", (rid,)).fetchone()
            start = json.loads(
                db.execute(
                    "SELECT payload_json FROM run_events WHERE kind='run_started' AND run_id=? ORDER BY seq LIMIT 1",
                    (rid,),
                ).fetchone()[0]
            )
            stream = reader.read_stream(
                db, rid, sizes, reader.companion_balances(comp, rid) if comp else {}
            )
            opening, recs, _, errors, views, menus = stream
            assert not errors, (rid, errors[:2])
            rows = list(db.execute(COLUMNS, (rid,)))
            final = [
                r
                for r in rows
                if r["day"] == ar["final_day"]
                and r["player_victories"] == 9
                and r["result"] == "win"
            ]
            assert len(final) == 1 and final[0]["battle_id"] == rows[-1]["battle_id"]
            observed_menus = [
                r
                for r in recs
                if r["host"] == INIT_ID
                and r["level"] == 3
                and r["state"] == 2
                and r["action"] in ("select", "leave")
                and len(r["offers"]) == 5
                and len({o["tid"] for o in r["offers"] if o["tid"] in pool}) == 5
            ]
            core = None
            if observed_menus:
                assert len(observed_menus) == 1
                m = observed_menus[0]
                shown = menus[m["page"]]
                assert {o["id"] for o in shown["offers"]} == {
                    o["id"] for o in m["offers"]
                }
                picked = reader.picked(m)
                assert picked == ar["core_id"]
                core = dict(
                    day=shown["day"],
                    hour=shown["hour"],
                    seq=shown["observed"],
                    ack=m["ack"],
                    gold=shown["gold"],
                    held=[idx(c[1]) for c in shown["owned"]],
                    hand=[idx(c[1]) for c in shown["owned"] if c[2] == 0],
                    offers=[idx(o["tid"]) for o in shown["offers"]],
                    pick=idx(picked),
                    skills=[idx(c[1]) for c in shown["skills"] if c[1]],
                )
            source_alias = comp.execute(
                "SELECT id FROM runs WHERE id=? OR realRunId=? ORDER BY eventCount DESC LIMIT 1",
                (rid, rid),
            ).fetchone() if comp else None
            if core:
                core["source"] = "游戏消息"
            elif source_alias:
                alias = source_alias[0]
                cp = companion_core_picks(comp, catalog, [alias]).get(alias)
                if cp:
                    shown = json.loads(
                        comp.execute(
                            "SELECT payloadJson FROM events WHERE runId=? AND seq=? AND type='OptionsPresented'",
                            (alias, cp["offer_seq"]),
                        ).fetchone()[0]
                    )
                    own = shown["Board"]
                    hand = [
                        idx(c["templateId"])
                        for c in own["playerBoard"]
                        if c.get("type") == "Item"
                    ]
                    stash = [
                        idx(c["templateId"])
                        for c in own["playerStash"]
                        if c.get("type") == "Item"
                    ]
                    assert (
                        len(cp["offers"])
                        == len(
                            {
                                o["template_id"]
                                for o in cp["offers"]
                                if o["template_id"] in pool
                            }
                        )
                        == 5
                    )
                    assert cp["template_id"] == ar["core_id"]
                    core = dict(
                        source="Companion",
                        day=shown["Day"],
                        hour=shown["Hour"],
                        seq=cp["offer_seq"],
                        ack=cp["selected_seq"],
                        gold=own.get("gold"),
                        held=hand + stash,
                        hand=hand,
                        skills=[
                            idx(c["templateId"])
                            for c in own.get("playerSkills", [])
                            if c.get("templateId")
                        ],
                        offers=[idx(o["template_id"]) for o in cp["offers"]],
                        pick=idx(cp["template_id"]),
                    )
            assert bool(core) == bool(ar["core_id"]), rid
            early_views = []
            if core and core["source"] == "游戏消息":
                groups = {}
                for v in views:
                    if v["observed"] >= core["seq"]:
                        continue
                    owned_ids = {z[0] for z in v["owned"] + v["skills"]}
                    offers = {
                        idx(o["tid"])
                        for o in v["offers"]
                        if o["kind"] in (0, 1)
                        and o["tid"]
                        and o["id"] not in owned_ids
                        and o["tid"] not in pool
                    }
                    if offers:
                        entry = groups.setdefault(
                            v["page"],
                            dict(
                                seq=v["page"], day=v["day"], hour=v["hour"], ids=set()
                            ),
                        )
                        entry["ids"] |= offers
                early_views = [{**v, "ids": sorted(v["ids"])} for v in groups.values()]
            elif core and source_alias:
                for seq, raw in comp.execute(
                    "SELECT seq,payloadJson FROM events WHERE runId=? AND type='OptionsPresented' AND seq<? ORDER BY seq,id",
                    (source_alias[0], core["seq"]),
                ):
                    e = json.loads(raw)
                    b = e.get("Board") or {}
                    ownids = {
                        c.get("instanceId")
                        for c in b.get("playerBoard", [])
                        + b.get("playerStash", [])
                        + b.get("playerSkills", [])
                    }
                    ids = {
                        idx(o["TemplateId"])
                        for o in e.get("Options", [])
                        if o.get("Kind") in ("Item", "Skill")
                        and o.get("InstanceId") not in ownids
                        and o.get("TemplateId")
                        and o["TemplateId"] not in pool
                    }
                    if ids:
                        early_views.append(
                            dict(seq=seq, day=e["Day"], hour=e["Hour"], ids=sorted(ids))
                        )
                first = comp.execute(
                    "SELECT payloadJson FROM events WHERE runId=? AND type='RunStarted' ORDER BY seq LIMIT 1",
                    (source_alias[0],),
                ).fetchone()
                if first:
                    e = json.loads(first[0])
                    opening = e.get("Day") == 1 and e.get("Hour") == 0
            early_owned = set()
            if core and core["source"] == "游戏消息":
                for v in views + recs:
                    if v.get("observed", v.get("seq")) < core["seq"]:
                        early_owned.update(
                            idx(c[1]) for c in v["owned"] + v["skills"] if c[1]
                        )
            elif core and source_alias:
                for (raw,) in comp.execute(
                    "SELECT payloadJson FROM events WHERE runId=? AND seq<? AND type IN ('OptionsPresented','Selected','Sold','CombatStart')",
                    (source_alias[0], core["seq"]),
                ):
                    e = json.loads(raw)
                    b = e.get("Board") or {}
                    for k in ("playerBoard", "playerStash", "playerSkills"):
                        early_owned.update(
                            idx(c["templateId"])
                            for c in b.get(k, [])
                            if c.get("type") in ("Item", "Skill")
                            and c.get("templateId")
                        )
            route = []
            for r in recs:
                if (
                    not core
                    or r["seq"] >= core["seq"]
                    or r["action"] != "select"
                    or r["state"] not in (0, 2, 5, 6)
                ):
                    continue
                tid = reader.picked(r)
                if (
                    not tid
                    or tid == INIT_ID
                    or tid == "00000000-0000-0000-0000-000000000000"
                ):
                    continue
                route.append(
                    dict(
                        seq=r["seq"],
                        day=r["day"],
                        hour=r["hour"],
                        state=r["state"],
                        host=idx(r["host"]),
                        held=sorted({idx(c[1]) for c in r["owned"]}),
                        gold=r["gold"],
                        offers=[idx(o["tid"]) for o in r["offers"] if o["tid"]],
                        pick=idx(tid),
                        paid=r["paid"],
                    )
                )
            if core and core["source"] == "Companion":
                choices, view = [], None
                for seq, ty, raw in comp.execute(
                    "SELECT seq,type,payloadJson FROM events WHERE runId=? AND seq<? AND type IN ('OptionsPresented','Selected','Rerolled') ORDER BY seq,id",
                    (source_alias[0], core["seq"]),
                ):
                    e = json.loads(raw)
                    if ty == "OptionsPresented":
                        view = e
                    elif ty == "Rerolled":
                        view = None
                    elif view:
                        match = next(
                            (
                                o
                                for o in view["Options"]
                                if o.get("InstanceId") == e.get("InstanceId")
                                and o.get("TemplateId") == e.get("TemplateId")
                            ),
                            None,
                        )
                        b = view.get("Board") or {}
                        if match and match["TemplateId"] != INIT_ID:
                            old_gold = b.get("gold")
                            choices.append(
                                dict(
                                    seq=seq,
                                    day=e["Day"],
                                    hour=e["Hour"],
                                    state={
                                        "ChoiceState": 0,
                                        "EncounterState": 2,
                                        "LevelUpState": 5,
                                        "LootState": 6,
                                    }.get(view.get("Context")),
                                    host=idx(b.get("currentEncounterId")),
                                    held=sorted(
                                        {
                                            idx(c["templateId"])
                                            for c in b.get("playerBoard", [])
                                            + b.get("playerStash", [])
                                            if c.get("type") == "Item"
                                        }
                                    ),
                                    gold=old_gold,
                                    offers=[
                                        idx(o["TemplateId"])
                                        for o in view["Options"]
                                        if o.get("TemplateId")
                                    ],
                                    pick=idx(match["TemplateId"]),
                                    paid=None,
                                )
                            )
                        view = None
                route = choices
            run = dict(
                id=rid,
                end=local_time(ar["ended_ms"])[:16],
                build=str(start["server_build_id"]),
                etag=start.get("game_data_etag"),
                hero=rr["hero"],
                mode=rr["game_mode"],
                player=final[0]["player_name"],
                source="BazaarPlusPlus V6" if db is bpp else "本机留存的网页战绩",
                finalDay=ar["final_day"],
                core=core,
                opening=opening,
                pre=route,
                earlyOffers=early_views,
                earlyOwned=sorted(early_owned),
                shelves=summarize_shelves(recs, views, idx),
                days=[],
            )
            run["shopSource"] = "游戏消息"
            if not views and source_alias:
                run["shopSource"] = "Companion 商店快照"
                run["shelves"] = companion_shelves(
                    comp,
                    source_alias[0],
                    cutoff_ms,
                    catalog,
                    idx,
                )
            for row in rows:
                board = snapshot(row["player_hand_json"], "Item")
                sk = snapshot(row["player_skills_json"], "Skill")
                if board is None:
                    continue
                effects = [
                    idx(c["template_id"]) for c in board if c["type"] == "SocketEffect"
                ]
                board = [c for c in board if c["type"] == "Item"]
                if row["player_hand_item_count"] is not None:
                    assert len(board) == row["player_hand_item_count"]
                day = dict(
                    day=row["day"],
                    id=row["battle_id"],
                    win=(row["result"] == "win"),
                    winsBefore=row["player_victories"],
                    level=row["player_level"],
                    board=[
                        dict(
                            c=idx(c["template_id"]),
                            iid=c["instance_id"],
                            slot=int(c["socket"].rsplit("_", 1)[1]),
                            size=reader.CARD_SIZE[c["size"]],
                            tier=c["tier"],
                            enchant=c.get("enchant") or "",
                        )
                        for c in board
                    ],
                    effects=effects,
                    skills=[idx(c["template_id"]) for c in sk]
                    if sk is not None
                    else None,
                )
                if row["battle_id"] == final[0]["battle_id"]:
                    rp = (
                        default_bpp().parent
                        / "CombatReplays"
                        / (day["id"] + ".payload.mpack.gz")
                    )
                    packet = _combat_packet(rp) if rp.is_file() else None
                    if packet is None and db is web:
                        sr = read_web_replays(data_dir / "网页战绩", rid).get(day["id"])
                        packet = decode_combat(sr[2]) if sr else None
                    if packet is not None:
                        assert packet[1] == 0
                        day["seconds"] = (len(packet[0]) - 1) / 20
                        for c in day["board"]:
                            stats = packet[5].get(c["iid"], {})
                            c["stats"] = {
                                k: stats[v] for k, v in STAT_IDS.items() if stats.get(v)
                            }
                day["board"].sort(key=lambda c: (cards[c["c"]]["name"], c["iid"]))
                run["days"].append(day)
            assert run["days"][-1]["id"] == final[0]["battle_id"]
            assert len({d["day"] for d in run["days"]}) == len(run["days"])
            out["runs"].append(run)
        path = output or data_dir / "最近50个十胜-组合证据.json"
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(out, handle, ensure_ascii=False, separators=(",", ":"))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        print(path)
        print(
            "runs, pvp, menus, shelves, replay:",
            len(aids),
            sum(len(r["days"]) for r in out["runs"]),
            sum(bool(r["core"]) for r in out["runs"]),
            sum(len(r["shelves"]) for r in out["runs"]),
            sum("seconds" in r["days"][-1] for r in out["runs"]),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="截止时间，含时区。默认本次查询时刻")
    parser.add_argument("--out", type=Path, help="输出证据 JSON，默认更新最近50个十胜-组合证据.json")
    args = parser.parse_args()
    main(args.as_of, args.out)
