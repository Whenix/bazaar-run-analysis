"""Compare completed runs by voluntary choices of affordable, obtainable item instances."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import bpp_choices
from companion_card_choices import companion_offer_pages, _milliseconds
from encounter_catalog import load_catalog
from review_shops import ROAMING, connect, default_bpp

SIZES = {"Small": 1, "Medium": 2, "Large": 3}
TIERS = {"Bronze": 0, "Silver": 1, "Gold": 2, "Diamond": 3, "Legendary": 4}
PHASES = {"all": (1, 999), "d1_3": (1, 3), "d4_7": (4, 7), "d8_12": (8, 12), "d13_plus": (13, 999)}
REASONS = ("room", "gold", "price", "rules", "unresolved", "forced", "owned")


def rule(values):
    if isinstance(values, dict):
        values = [values.get(k) for k in ("CanSelectMultiple", "SelectionIsFree", "CanExit")]
    if isinstance(values, (tuple, list)) and len(values) >= 3 and all(type(v) is bool for v in values[:3]):
        return tuple(values[:3])


def card_rules(card):
    current = rule((card.get("SelectionContext") or {}).get("Rules"))
    if current:
        return current
    def embedded(obj):
        if isinstance(obj, dict):
            if obj.get("$type") == "TActionGameDealCards":
                yield rule(obj.get("SelectionContextRules"))
            for child in obj.values():
                yield from embedded(child)
        elif isinstance(obj, list):
            for child in obj:
                yield from embedded(child)
    rules = set(embedded(card.get("Abilities")))
    return rules.pop() if len(rules) == 1 else None


def chance(rules, alternatives, reroll, price, cash, card, owned, space):
    if not rules:
        return "rules"
    multiple, free, leave = rules
    if not (leave or reroll or (not multiple and alternatives > 1)):
        return "forced"
    if not free:
        if type(price) is not int or type(cash) is not int:
            return "price"
        if cash < price:
            return "gold"
    size = card.get("size")
    if type(size) is int and size > 0 and any(k >= size for k in space):
        return "available"
    # Same-template, same-tier, below diamond. Conflicting enchantments or a
    # fusion involving an unknown variant are not treated as a guaranteed slot.
    tier = card.get("tier")
    if isinstance(tier, int) and 0 <= tier < 3 and any(
        c.get("tid") == card["tid"] and c.get("tier") == tier and
        (not c.get("enchant") or not card.get("enchant") or c["enchant"] == card["enchant"])
        for c in owned):
        return "available"
    return "room"


class Ledger:
    def __init__(self, cards):
        self.cards = cards
        self.facts = {}
        self.ignored = Counter()

    def add(self, rid, day, hour, iid, tid, reason, source, *, picked=False, payment=None, price=None):
        meta = self.cards.get(tid, {})
        if meta.get("Type") != "Item" or "Core" in (meta.get("Tags") or []):
            return
        if not isinstance(day, int) or day < 1 or not iid:
            return
        key = rid, iid
        obj = self.facts.setdefault(key, dict(rid=rid, day=day, hour=hour, iid=iid, tid=tid, reasons=set(),
                                              sources=set(), picked=False, ambiguous=False, payment=None, price=None))
        if obj["tid"] != tid:
            raise ValueError("Inconsistent offer template: " + iid)
        if obj["day"] != day:
            self.ignored["instance_redisplayed_on_another_day"] += 1
            return
        obj["sources"].add(source)
        obj["reasons"].add(reason)
        if picked and reason not in ("forced", "owned"):
            if reason == "rules":
                obj["ambiguous"] = True
            else:
                obj["picked"] = True
                if payment and (obj["payment"] is None or source == "BPP"):
                    obj["payment"], obj["price"] = payment, price


def bpp_ledger(conn, runs, lo, hi, ledger):
    records = bpp_choices.extract(conn, lo, hi)["records"]
    decisions = {(r["run_id"],r["seq"]):r for r in records if r.get("confirmed") and not r.get("is_route")}
    actual_rules = defaultdict(set)
    for rid in runs:
        items, wallet = {}, None
        hand_limit, stash_limit, initialized = 4, 10, False
        scene = None
        for seq, tm, kind, raw in conn.execute("""
            SELECT seq,ts_at_ms,kind,payload_json FROM run_events WHERE run_id=?
             AND kind IN ('stream_message','stream_command') AND ts_at_ms<? ORDER BY seq""", (rid, hi)):
            msg = json.loads(raw)
            if kind == "stream_message":
                try:
                    packet = bpp_choices._unpack(msg["message"])
                except (KeyError,TypeError,ValueError,IndexError,OverflowError,RuntimeError,bpp_choices.msgpack.UnpackException):
                    scene,initialized=None,False
                    ledger.ignored["unreadable_bpp_message"]+=1
                    continue
                if packet[0] == 4:
                    _, state, player, cards = packet[1][0]
                    scene = [state[0],state[1],state[3],state[4],state[5],None,state[6]]
                    items = {c[0]:dict(tid=c[1],size=c[9],tier=c[7],enchant=c[3],owner=c[10],
                                       section=c[12],price=(c[2] or {}).get(37)) for c in cards}
                    wallet = (player[1] or {}).get(4)
                    hand_limit = player[2].bit_count()
                    initialized = True
                elif packet[0] == 3:
                    update = packet[1][0]
                    scene = update[5]
                    if update[1][0] == 0:
                        wallet = (update[1][1] or {}).get(4, wallet)
                    for op, a in update[0]:
                        iid = a[0] if a else None
                        if op == 1:
                            items.setdefault(iid, {})["tid"] = a[1]
                        elif op == 8:
                            items.setdefault(iid, {}).update(tid=a[1],owner=a[3],section=a[4])
                        elif op in (2,7,4):
                            items.pop(iid, None)
                            if op==4:
                                items.setdefault(a[1],{})["tier"]=a[2]
                        elif op == 5:
                            items.setdefault(iid, {}).update(owner=a[1],section=a[2])
                        elif op==6 and a[3] is not None and a[4] is not None:
                            items.setdefault(iid,{}).update(section=a[3],owner=a[4])
                        elif op==9:
                            items.setdefault(iid,{})["tier"]=a[1]
                        elif op == 19:
                            if a[2] == 0:
                                hand_limit = a[1].bit_count()
                            elif a[2] == 1:
                                stash_limit = a[1].bit_count()
                        elif op in (25,26):
                            removed,restored=([a[1]],a[2]) if op==25 else (a[1],[a[0]])
                            for old in removed:
                                items.pop(old,None)
                            for new in restored:
                                items.setdefault(new[0],{}).update(tid=new[1],owner=new[3],section=new[4])
                    for iid,delta in (update[3] or {}).items():
                        c = items.setdefault(iid,{})
                        if delta[1] and 37 in delta[1]:
                            c["price"] = delta[1][37][-1]
                        if delta[2] is not None:
                            c["enchant"] = delta[2]
                        if delta[5]:
                            owner, _, section = delta[5]
                            if owner is not None:
                                c["owner"] = owner
                            if section is not None:
                                c["section"] = section
                        if delta[6] is not None:
                            c["size"] = delta[6]
                        if delta[8] is not None:
                            c["tier"] = delta[8]
                continue
            rec = decisions.get((rid,seq))
            if not rec or not initialized or scene is None or scene[0] not in (2,5,6):
                continue
            offers = rec["offers"]
            ids = set(scene[4] or ())
            if ids != {x["id"] for x in offers}:
                continue
            rules = rule(scene[6])
            owned = {k:c for k,c in items.items() if c.get("owner")==0 and c.get("section") in (0,1)
                     and ledger.cards.get(c.get("tid"),{}).get("Type") in ("Item",None)}
            slots = []
            for section,limit in enumerate((hand_limit,stash_limit)):
                sizes=[c.get("size") or SIZES.get(ledger.cards.get(c.get("tid"),{}).get("Size"))
                       for c in owned.values() if c["section"]==section]
                slots.append(limit-sum(sizes) if all(type(s) is int for s in sizes) else 0)
            for o in offers:
                if o["type"]!="item":
                    continue
                iid,tid=o["id"],o["template_id"]
                if rules:
                    actual_rules[(rid,iid)].add(rules)
                chosen=(rec.get("chosen") or {}).get("id")==iid
                item=items.get(iid,{})
                if iid in owned or item.get("tid") != tid:
                    ledger.add(rid,rec["day"],rec["hour"],iid,tid,"owned" if iid in owned else "rules","BPP")
                    continue
                alternatives=len({opt["template_id"] for opt in offers if opt.get("template_id")})
                can_reroll=(bool(scene[3]) and type(scene[2]) is int and type(wallet) is int and wallet>=scene[2])
                reason=chance(rules,alternatives,can_reroll,item.get("price"),wallet,item,owned.values(),slots)
                paid=rec.get("price_paid") if chosen else None
                ledger.add(rid,rec["day"],rec["hour"],iid,tid,reason,"BPP",picked=chosen,
                           payment=("paid" if paid else "free") if paid is not None else None,price=paid)
    return actual_rules


def companion_ledger(conn,runs,lo,hi,ledger,actual_rules):
    aliases=[(rid,z[0]) for rid in runs for z in conn.execute("SELECT id FROM runs WHERE id=? OR realRunId=?",(rid,rid))]
    pages=companion_offer_pages(conn,(source for _,source in aliases),lo,hi)
    rule_by_host={k:card_rules(c) for k,c in ledger.cards.items()}
    for rid,source in aliases:
        available_pages={o["id"]:p for p in pages if p["run_id"]==source and p["evaluable"] for o in p["offers"]}
        page, cached, resolution = None, {}, False
        # Game containers start with 10 stash sockets. The opening hand unlocks
        # central sockets 3–6. Observed occupied hand sockets are a lower bound
        # when Companion omits the authoritative hand unlock bitmask.
        known_slots=set(range(3,7))

        def commit():
            if page is None:
                return
            for iid,history in cached.items():
                for reason,tid,picked,payment,price in history:
                    ledger.add(rid,page["day"],page["hour"],iid,tid,reason if resolution else "unresolved",
                               "Companion",picked=picked and resolution,payment=payment,price=price)

        rows=conn.execute("""SELECT seq,type,timestampUtc,payloadJson FROM events WHERE runId=? AND
            type IN ('OptionsPresented','Selected','Sold','Rerolled','RunEnded','CombatStart','CombatEnd')
            ORDER BY seq,id""",(source,))
        remaining, originals, options, initially_owned = set(),{},{},set()
        for seq,kind,timestamp,raw in rows:
            if _milliseconds(timestamp)>=hi:
                break
            e=json.loads(raw)
            board=e.get("Board") or {}
            if board:
                for c in (board.get("playerBoard") or []):
                    socket=(c.get("socketId") or "").removeprefix("Socket_")
                    size=SIZES.get(c.get("size"))
                    if socket.isdigit() and size:
                        known_slots.update(range(int(socket),int(socket)+size))
            if kind=="OptionsPresented":
                shown={o["InstanceId"]:o for o in (e.get("Options") or []) if o.get("InstanceId")}
                current=next((available_pages[i] for i in shown if i in available_pages),None)
                if current is not page:
                    if page and e.get("Context")=="ChoiceState" and page["closed_by"]=="next_page":
                        # Returning to the confirmed outer map with unclaimed stock is
                        # an exit. A redraw, overlay or still-open shop is insufficient.
                        resolution=True
                    commit()
                    page,cached,resolution=current,{},False
                    remaining=set(shown)
                    originals=shown
                    initially_owned={c.get("instanceId") for c in (board.get("playerBoard") or [])+
                                     (board.get("playerStash") or [])}
                options=shown
            elif kind=="Rerolled":
                resolution=True
                commit()
                page,cached,resolution=None,{},False
                continue
            elif kind in ("RunEnded","CombatStart","CombatEnd"):
                commit()
                page,cached,resolution=None,{},False
                continue
            if not page:
                continue
            selected=e.get("InstanceId") if kind=="Selected" else None
            if selected in remaining:
                resolution=True
                if selected in page["selected_ids"] and e.get("CardKind")=="Item":
                    expected=originals.get(selected,{})
                    target=e.get("MergedIntoInstanceId") or selected
                    held=(board.get("playerBoard") or [])+(board.get("playerStash") or [])
                    if any(z.get("instanceId")==target and z.get("templateId")==expected.get("TemplateId") for z in held):
                        prior=[s for s in (cached.get(selected) or []) if s[0]!="owned"]
                        if prior:
                            reason,tid,_,payment,price=prior[-1]
                            cached[selected].append((reason,tid,True,payment,price))
                remaining.discard(selected)
            if not board or e.get("Day")!=page["day"] or e.get("Hour")!=page["hour"]:
                continue
            if kind not in ("OptionsPresented","Selected","Sold"):
                continue
            opp={c.get("instanceId"):c for c in (board.get("opponentBoard") or [])}
            own=(board.get("playerBoard") or [])+(board.get("playerStash") or [])
            own_ids={c.get("instanceId") for c in own}
            owned=[dict(tid=c.get("templateId"),tier=TIERS.get(c.get("tier")),enchant=c.get("enchant")) for c in own]
            holdings=[]
            for key,limit in (("playerBoard",len(known_slots)),("playerStash",10)):
                sizes=[SIZES.get(c.get("size")) for c in (board.get(key) or [])]
                holdings.append(limit-sum(sizes) if key in board and all(sizes) else 0)
            host=board.get("currentEncounterId")
            for iid in remaining:
                option=options.get(iid) or originals.get(iid)
                if not option or option.get("Kind")!="Item":
                    continue
                tid=option.get("TemplateId")
                runtime=actual_rules.get((rid,iid),set())
                rules=next(iter(runtime)) if len(runtime)==1 else rule_by_host.get(host)
                fresh=opp.get(iid) or {}
                exact=fresh.get("templateId")==tid
                # A real, closed multi-option page is sufficient evidence of a
                # voluntary pick, but never of the cost or eligibility of its peers.
                reason="rules"
                price=(fresh.get("attributes") or {}).get("BuyPrice") if exact else None
                payment=None
                if iid in own_ids or iid in initially_owned:
                    reason="owned"
                elif rules:
                    item=dict(tid=tid,size=SIZES.get(fresh.get("size") or option.get("Size")),
                              tier=TIERS.get(fresh.get("tier") or option.get("Tier")),enchant=fresh.get("enchant"))
                    alternatives=len({originals[j].get("TemplateId") for j in remaining if j in originals
                                      and originals[j].get("TemplateId")})
                    reason=chance(rules,alternatives,False,price,board.get("gold"),item,owned,holdings)
                    if rules[1]:
                        payment,price="free",0
                    elif type(price) is int:
                        payment="paid" if price>0 else "free"
                cached.setdefault(iid,[]).append((reason,tid,False,payment,price))
        commit()


def aggregate(ledger,runs,early):
    cores={}
    carries=defaultdict(list)
    for case in early.get("cases",[]):
        receipt=ledger.facts.get((case["run_id"],case["iid"]),{})
        if (case["run_id"] in runs and runs[case["run_id"]]["victories"]==10 and case["buy_day"]<=3
                and case["all_days"] and receipt.get("picked") and receipt.get("payment")=="paid"):
            carries[case["core"],case["first"]["template_id"]].append(dict(
                rid=case["run_id"][:6],day=case["buy_day"],end=case["final_day"],cost=case["paid"],fights=len(case["seen_days"])))
    names=ledger.names
    diagnostics=Counter()
    for f in ledger.facts.values():
        if f["picked"]:
            state="picked"
        elif "available" in f["reasons"]:
            state="available"
        else:
            state=next((x for x in REASONS if x in f["reasons"]),"unresolved")
        f["state"]=state
        diagnostics[state]+=1
    for core in sorted({r["core"] for r in runs.values()}):
        ids={k:r for k,r in runs.items() if r["core"]==core}
        wins={k for k,r in ids.items() if r["victories"]==10}
        data=dict(runs=len(ids),ten=len(wins),phases={})
        for stage,(first,last) in PHASES.items():
            items=defaultdict(list)
            for f in ledger.facts.values():
                if f["rid"] in ids and first<=f["day"]<=last:
                    items[f["tid"]].append(f)
            rows=[]
            for tid,fs in items.items():
                picks=[f for f in fs if f["picked"]]
                offers=[f for f in fs if f["state"] in ("picked","available")]
                chosen={f["rid"] for f in picks}
                uncertain_picks={f["rid"] for f in fs if f["ambiguous"]}
                skipped={f["rid"] for f in offers}-chosen-uncertain_picks
                unknown=[f for f in fs if f["state"] not in ("picked","available")]
                if not offers and all(f["state"] in ("forced","owned") for f in fs):
                    continue
                payments=Counter(f["payment"] for f in picks)
                first_day=lambda events:{rid[:6]:min(f["day"] for f in events if f["rid"]==rid)
                                         for rid in sorted({f["rid"] for f in events})}
                row=dict(n=names[tid],id=tid,chosen=[len(chosen&wins),len(chosen)],
                         skipped=[len(skipped&wins),len(skipped)],offers=len(offers),picks=len(picks),
                         paid=payments["paid"],free=payments["free"],unpriced_picks=payments[None],
                         unknown=len(unknown),unknownReasons=dict(Counter(f["state"] for f in unknown)),
                         chosen_runs=sorted(k[:6] for k in chosen),skipped_runs=sorted(k[:6] for k in skipped),
                         uncertain_runs=sorted({f["rid"][:6] for f in unknown}),
                         unknown_only_runs=sorted(k[:6] for k in ({f["rid"] for f in unknown}-chosen-skipped)),
                         first_pick_day=first_day(picks),first_offer_day=first_day(offers),
                         carry=[c for c in carries[core,tid] if first<=c["day"]<=last])
                rows.append(row)
            data["phases"][stage]=dict(runs=sum(r["final_day"]>=first for r in ids.values()),
                                        ten=sum(ids[k]["final_day"]>=first for k in wins),rows=sorted(rows,key=lambda q:q["n"]))
        cores[core.removesuffix("核心")]=data
    return cores,dict(diagnostics)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-json",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--bpp",type=Path,default=default_bpp())
    parser.add_argument("--companion",type=Path,default=ROAMING/"BazaarDBCompanion/history.db")
    parser.add_argument("--cache",type=Path,default=Path.home()/"AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache")
    parser.add_argument("--early-json",type=Path,help="Optional audited same-instance early purchases")
    args=parser.parse_args()
    core=json.loads(args.core_json.read_bytes())
    runs={k:r for k,r in core["runs"].items() if r.get("core") and r.get("status")=="completed"}
    end=int(datetime.fromisoformat(core["end_exclusive"]).timestamp()*1000)
    lo=min((r["started_at_ms"] for r in runs.values()),default=end-1)
    with ExitStack() as stack:
        game=connect(stack,args.cache/"GameData.db")
        cards={tid:json.loads(raw) for tid,raw in game.execute("SELECT Id,Data FROM cards")}
        ledger=Ledger(cards)
        if not args.bpp.is_file() and not args.companion.is_file():
            raise FileNotFoundError("No game history database available")
        matched=bpp_ledger(connect(stack,args.bpp),runs,lo,end,ledger) if args.bpp.is_file() else {}
        if args.companion.is_file():
            companion_ledger(connect(stack,args.companion),runs,lo,end,ledger,matched)
    catalog=load_catalog(args.cache)
    tids={f["tid"] for f in ledger.facts.values()}
    base_names={tid:catalog.get(tid,{}).get("name") or tid for tid in tids}
    duplicates=Counter(base_names.values())
    titles=Counter((n,cards[t]["Localization"]["Title"]["Text"]) for t,n in base_names.items())
    ledger.names=base_names.copy()
    for tid,n in base_names.items():
        if duplicates[n]>1:
            card=cards[tid]
            label=card["Localization"]["Title"]["Text"]
            if titles[n,label]>1:
                label={"Small":"小型","Medium":"中型","Large":"大型"}.get(card.get("Size"),tid[:8])
            ledger.names[tid]=n+"（"+label+"）"
    remaining=Counter(ledger.names.values())
    ledger.names={tid:n if remaining[n]==1 else f"{n} · {tid[:8]}" for tid,n in ledger.names.items()}
    early=json.loads(args.early_json.read_bytes()) if args.early_json else {}
    if early and early["end_exclusive"]!=core["end_exclusive"]:
        raise ValueError("Early-item evidence uses a different cutoff")
    groups,diagnostics=aggregate(ledger,runs,early)
    reference={(p["run_id"],p["chosen"]["id"]) for p in core.get("pages",[])
               if p["run_id"] in runs and p.get("scope")=="item" and p.get("chosen")
               and "Core" not in (cards.get(p["chosen"]["template_id"],{}).get("Tags") or [])}
    confirmed={k for k,v in ledger.facts.items() if v["picked"]}
    matched_ref=reference & confirmed
    rejected_ref=Counter(ledger.facts[k]["state"] if k in ledger.facts else "no_matching_instance"
                         for k in reference-confirmed)
    sources=Counter("+".join(sorted(f["sources"])) for f in ledger.facts.values())
    result=dict(start=core["start"],end_exclusive=core["end_exclusive"],cores=groups,
                diagnostics=dict(instances=diagnostics,notes=dict(ledger.ignored),runs=len(runs),
                                 instance_sources=dict(sources),input_item_clicks=len(reference),
                                 matched_input_clicks=len(matched_ref),excluded_input_clicks=dict(rejected_ref),
                                 additional_receipts=len(confirmed-reference)),
                method="三级实际核心分组，全局覆盖开局至截止时已结算的最后一天。按实际物品和独立局计，真实主动领取优先。跳过必须在商店或奖励页有可核实选择、足够金币与可用位置或合成对象。未上阵、转卖不影响选择。无法证明能拿、只有展示或被迫领取另记。")
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile("w",dir=args.out.parent,encoding="utf8",delete=False) as out:
        temp=Path(out.name)
        try:
            json.dump(result,out,ensure_ascii=False,separators=(",",":"))
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    temp.replace(args.out)
    print(json.dumps(result["diagnostics"],ensure_ascii=False))


if __name__=="__main__":
    main()
