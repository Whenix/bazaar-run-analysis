"""Daily PvP benchmarks from settled runs and the two sides of their replays."""

from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from combat_items import TICKS_PER_SECOND, decode_combat, read_replay
from review_shops import connect, default_bpp, local_time
from web_replays import REPLAY_ERRORS, read_web_replays


def _self_share(old, new, fraction, sources, burned, heals):
    if not new:
        return 0
    if not sources:
        return fraction
    # The replay merges stacks. Attribute decay and cleansing proportionally.
    if burned:
        old = max(0, old - max(1, old * 3 // 100))
    for amount in heals:
        old = max(0, round(old - max(1, amount / 20)))
    retained = min(old, new)
    return (fraction * retained + (new - retained) * sum(sources) / len(sources)) / new


def _side(frames, side, owners):
    damage_taken = defense = 0
    shares = {0: 0, 16: 0}
    estimated = False
    for frame in frames:
        state = frame[side + 1]
        if not state:
            continue
        events, changes = state[1], state[2] or {}
        # Direct hits include both debits. For fire 1 shield can block 2 damage.
        damage_taken -= sum(v for kind, _, v, *_ in events if kind == 0)
        defense += sum(v for kind, bar, v, *_ in events if (kind, bar) == (5, 2))
        heals = [v for kind, _, v, *_ in events if kind == 4]
        if 10 in changes:
            _, before, after = changes[10]
            _, old_max, new_max = changes.get(11, (11, 0, 0))
            lost = -sum(v for _, bar, v, *_ in events if bar == 0 and v < 0)
            # HP balance also captures lifesteal, which can lack a heal event.
            restored = after - before + lost - (new_max - old_max)
            if heals and before < lost and after == heals[-1]:
                # A rescue can cancel lethal overkill before healing from zero.
                restored = min(restored, sum(heals) + sum(v for k, _, v, *_ in events if k == 7))
            defense += max(0, restored)

        for attr, action, kind in ((0, 22, 1), (16, 32, 2)):
            debits = -sum(v * (2 if bar == 2 else 1) for k, bar, v, *_ in events if k == kind)
            if not debits and attr not in changes:
                continue
            _, old, new = changes.get(attr, (attr, 0, 0))
            sources = []
            for code, effect in frame[0]:
                if code == 5 and effect[2] == action and effect[6][0] == 2 and side in effect[6][1]:
                    owner = owners.get(effect[4][0]) if effect[4] else None
                    estimated |= owner is None
                    sources.append(owner == side)
            share = shares[attr]
            if attr in changes:
                shares[attr] = _self_share(old, new, share, sources, kind == 1 and debits, heals)
            if debits:
                # Opening effects can tick on frame zero. Later ticks precede new applications.
                if not old and sources:
                    share = sum(sources) / len(sources)
                amount = old if kind == 1 and old else debits
                damage_taken += amount * (1 - share)
                estimated |= 0 < share < 1
    return damage_taken, defense, estimated


def measure(combat, result, snapshots):
    frames, winner = combat[:2]
    if result != ('win' if winner == 0 else 'loss') or len(frames) < 2:
        raise ValueError('回放胜负或时长不符')
    owners = {}
    for i, raw in enumerate(snapshots):
        snap = json.loads(raw or '{}')
        if not isinstance(snap, dict) or snap.get('status') not in ('Captured', 'CapturedEmpty'):
            raise ValueError('缺少开场快照')
        for item in snap.get('items') or []:
            owners[item['instance_id']] = i // 2
    seconds = (len(frames) - 1) / TICKS_PER_SECOND
    mine, theirs = (_side(frames, n, owners) for n in (0, 1))
    return dict(win=winner == 0, seconds=seconds, estimated=mine[2] or theirs[2],
                me=[theirs[0] / seconds, mine[1] / seconds, mine[1]],
                foe=[mine[0] / seconds, theirs[1] / seconds, theirs[1]])


BATTLES = """
SELECT b.day, b.battle_id, b.result, b.opponent_hero, s.player_hand_json, s.player_skills_json,
       s.opponent_hand_json, s.opponent_skills_json
FROM battles b LEFT JOIN battle_snapshots s USING(battle_id)
WHERE b.run_id=? AND b.source='LOCAL' AND b.combat_kind='PVPCombat'
ORDER BY b.day,b.recorded_at_ms DESC
"""


def _window(rows, run_id):
    """Rows are eligible runs, newest first. Never benchmark a run against itself or later runs."""
    if run_id is None:
        return rows[:50]
    for row in rows:
        if run_id in ('latest', row[0]):
            return [row] + [prior for prior in rows if prior[1] < row[1]]
    raise ValueError('未找到本版本已收录的杜利排位结算，请核对完整局号或先更新战绩')


def _read_cache(path):
    try:
        data = json.loads(path.read_text('utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def collect(history, state, *, run_id=None, update_cache=True):
    from archive import _write
    from history import SINCE_MS
    from paths import WEB_BPP

    cache_path = state / '逐日攻防.json'
    cached = _read_cache(cache_path)
    if run_id is not None:
        # A one-run review can reach further back than the dashboard's rolling window.
        cache_path = state / '逐日攻防-复盘.json'
        cached.update(_read_cache(cache_path))
    version = Path(__file__).stat().st_mtime_ns
    cache, runs = {}, []
    with ExitStack() as stack:
        sources = {}
        for path in (default_bpp(), WEB_BPP):
            if not path.is_file():
                continue
            db = connect(stack, path)
            for rid, in db.execute("""SELECT run_id FROM runs WHERE hero='Dooley'
                    AND game_mode='Ranked' AND status='completed'"""):
                sources.setdefault(rid, []).append((path, db))
        rows = history.execute("""SELECT run_id,ended_ms,wins,final_day FROM runs
                WHERE hero='Dooley' AND started_ms>=? AND wins BETWEEN 0 AND 10
                ORDER BY ended_ms DESC,run_id""", (SINCE_MS,))
        for rid, end, wins, final in _window([r for r in rows if r[0] in sources], run_id):
            fights, issues = {}, {}
            for path, db in sources[rid]:
                web = None
                for day, bid, result, hero, *snapshots in db.execute(BATTLES, (rid,)):
                    if day in fights or not day:
                        continue
                    if not bid or Path(bid).name != bid or result not in ('win', 'loss'):
                        issues.setdefault(day, '战斗编号或胜负不完整')
                        continue
                    try:
                        if path == WEB_BPP:
                            if Path(rid).name != rid:
                                issues.setdefault(day, '局号无效')
                                continue
                            file = path.parent / (rid + '.msgpack.gz')
                        else:
                            file = path.parent / 'CombatReplays' / (bid + '.payload.mpack.gz')
                        key = sha256(json.dumps([version, rid, day, bid, result, file.stat().st_mtime_ns,
                                                 snapshots]).encode()).hexdigest()
                        if isinstance(cached.get(key), dict) and cached[key].keys() == {'win', 'me', 'foe', 'seconds', 'estimated'}:
                            sample = cached[key]
                        else:
                            if path == WEB_BPP:
                                if web is None:
                                    web = read_web_replays(path.parent, rid)
                                message = web[bid][2]
                            else:
                                replay = read_replay(file)
                                if replay['BattleId'] != bid:
                                    issues[day] = '回放与战斗编号不符'
                                    continue
                                message = replay['CombatMessageBytes']
                            sample = measure(decode_combat(message), result, snapshots)
                        cache[key] = sample
                        fights[day] = dict(sample, battle_id=bid, opponent=hero)
                    except FileNotFoundError:
                        issues.setdefault(day, '缺少回放文件')
                    except REPLAY_ERRORS + (AttributeError, OverflowError) as error:
                        message = str(error)
                        issues[day] = message if message in ('缺少开场快照', '回放胜负或时长不符') else '回放读取失败'
            last = final or max([*fights, *issues], default=0)
            missing = {day: issues.get(day, '没有战斗记录') for day in range(1, last + 1) if day not in fights}
            runs.append(dict(run_id=rid, ended=local_time(end)[:16].replace('T', ' '), wins=wins,
                             final=last, fights=fights, missing_reasons=missing))
    if update_cache and cache != cached and (run_id is None or cache.keys() - cached.keys()):
        _write(cache_path, json.dumps(cache, allow_nan=False, separators=(',', ':')).encode())
    return runs


def _medians(values):
    return [median(column) for column in zip(*values)] if values else None


def summarize(runs):
    days = defaultdict(list)
    for run in runs:
        for day, fight in run['fights'].items():
            days[int(day)].append(fight)
    rows = {}
    for day, fights in sorted(days.items()):
        won = [f['me'] for f in fights if f['win']]
        lost = [f for f in fights if not f['win']]
        opponents = [f['foe'] for f in lost]
        rows[day] = dict(w=len(won), l=len(lost), win_rate=100 * len(won) / len(fights),
                         win=_medians(won), foe=_medians(opponents),
                         winner=_medians(won + opponents), loss=_medians([f['me'] for f in lost]))
    missing = Counter(reason for r in runs for reason in r.get('missing_reasons', {}).values())
    return dict(n=len(runs), expected=sum(r['final'] for r in runs),
                missing_reasons=dict(missing),
                wins=sum(d['w'] for d in rows.values()), losses=sum(d['l'] for d in rows.values()),
                estimated=sum(f['estimated'] for group in days.values() for f in group), days=rows)


def report(runs):
    defeats = [r for r in runs if r['wins'] < 10]
    date = defeats[0]['ended'][:10] if defeats else ''
    recent = [r for r in defeats if r['ended'][:10] == date]
    return dict(ended=runs[0]['ended'] if runs else '', date=date,
                recent=summarize(recent), defeats=summarize(defeats), total=summarize(runs))


def _percentiles(values, winners):
    if not winners:
        return None
    # Equal results share the midpoint of their ranks.
    return [100 * sum((v < x) + 0.5 * (v == x) for v in column) / len(winners)
            for x, column in zip(values, zip(*winners))]


def review(runs):
    current, *prior = runs
    fights = {}
    for day, fight in current['fights'].items():
        winners = [f['me' if f['win'] else 'foe'] for r in prior if (f := r['fights'].get(day))]
        baseline = _medians(winners)
        fights[day] = dict(fight, prior_count=len(winners), winner_median=baseline,
                           me_delta=[v - base for v, base in zip(fight['me'], baseline)] if baseline else None,
                           foe_delta=[v - base for v, base in zip(fight['foe'], baseline)] if baseline else None,
                           me_pct=_percentiles(fight['me'], winners),
                           foe_pct=_percentiles(fight['foe'], winners))
    missing = sorted(set(range(1, current['final'] + 1)) - fights.keys())
    return dict(run=dict(current, fights=fights, missing=missing), prior=summarize(prior))


if __name__ == '__main__':
    import argparse
    import sqlite3
    import sys
    from dashboard import ARCHIVE

    parser = argparse.ArgumentParser(description='逐日攻防中位数，或单局双方实测值与历史胜方分位')
    parser.add_argument('--run', help='latest 或完整局号，省略时汇总本版本最近 50 局杜利排位')
    args = parser.parse_args()
    sys.path.insert(0, str(ARCHIVE))
    from history import DATABASE

    try:
        with ExitStack() as stack:
            runs = collect(connect(stack, DATABASE), DATABASE.parent, run_id=args.run,
                           update_cache=args.run is not None)
        result = review(runs) if args.run is not None else report(runs)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, str(error) + '\n')
