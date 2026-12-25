import items from '../assets/items.json' with { type: 'json' };
import { manual, openingBoard, panel, piece, skillIndex, tiers } from './engine.mjs';

export const gap = { ...manual, gap: true, id: 'gap', name: '空位' };
const statLimits = {
  cd: 180,
  damage: 1e8,
  shield: 1e8,
  heal: 1e8,
  regen: 1e7,
  burn: 1e7,
  poison: 1e7,
  multi: 20,
  crit: 1e4,
  ammo: 9999,
};
const setupLimits = { seconds: 120, hp: 1e8, maxHp: 1e8, startHp: 1e8, startShield: 1e8, startRegen: 1e7 };

function checkedStats(values, limits) {
  const result = {};
  for (const [key, n] of Object.entries(values)) {
    const min = ['multi', 'seconds', 'hp', 'maxHp', 'startHp'].includes(key) ? 1 : 0;
    if (!Object.hasOwn(limits, key) || !Number.isFinite(n) || n < min || n > limits[key]) throw Error();
    if (key !== 'cd' && key !== 'seconds' && !Number.isInteger(n)) throw Error();
    result[key] = n;
  }
  return result;
}

// Size modifiers belong to one copy. The catalog always keeps its base dimensions.
export function sizedItem(item, size = item.size) {
  if (![1, 2, 3].includes(size)) throw Error('无效的物品尺寸');
  return item.size === size ? item : { ...item, size };
}

export function replayLineup({ pieces, sizes }) {
  return pieces.map(([id, ...args], i) => {
    const item = items.find((x) => x.id === id);
    return piece(sizedItem(item, sizes?.[i]), ...args);
  });
}

// The recorder supplies final opening values. Only add the change in bonuses
// when a card moves or a skill changes. Two copies of the same item stay distinct.
export function calibration(original, cfg, bag = []) {
  const reference = new Map();
  function predicted(pieces, settings) {
    const bare = pieces.map((p) => (reference.has(p) ? { ...p, edits: {} } : p));
    return openingBoard(bare, settings).all;
  }
  for (const p of original) reference.set(p, null);
  // Stashed items get board and skill bonuses only when equipped.
  for (const p of bag) reference.set(p, panel({ ...p, edits: {} }));
  // Old day links omit extra types. In a matched replay, both sides of the
  // comparison must use the recorded types or opening bonuses get counted twice.
  let referenceTags = null;
  return (pieces, settings) => {
    if (referenceTags !== settings.extraTags) {
      referenceTags = settings.extraTags;
      for (const p of predicted(original, { ...cfg, extraTags: referenceTags }))
        reference.set(original[p.i], p);
    }
    const adjusted = pieces.slice();
    for (const after of predicted(pieces, settings)) {
      const input = pieces[after.i];
      const before = reference.get(input);
      if (!before) continue;
      const edits = { ...input.edits };
      for (const key of Object.keys(edits)) {
        if (after[key] === before[key] || key === 'ammo') continue;
        const value = edits[key] + after[key] - before[key];
        edits[key] = Math.max(key === 'multi' || key === 'cd' ? 1 : 0, +value.toFixed(3));
      }
      adjusted[after.i] = { ...input, edits };
    }
    return adjusted;
  };
}

// Samples number the first item zero. Day imports preserve empty slots at the left.
function replayAtOffset(cfg, offset) {
  if (!offset) return cfg;
  const aligned = { ...cfg };
  const slot = (i) => (Number.isInteger(i) && i >= 0 ? i + offset : i);
  for (const key of ['flyingOrder', 'tieOrder']) {
    if (cfg[key]) aligned[key] = cfg[key].map(slot);
  }
  for (const key of ['criticalUses', 'extraTags', 'hasteSeconds']) {
    if (cfg[key]) aligned[key] = Object.fromEntries(Object.entries(cfg[key]).map(([i, v]) => [slot(+i), v]));
  }
  for (const key of ['skillTargets', 'itemTargets']) {
    if (cfg[key])
      aligned[key] = Object.fromEntries(Object.entries(cfg[key]).map(([k, v]) => [k, v.map(slot)]));
  }
  for (const key of ['slows', 'freezes', 'itemEvents']) {
    if (cfg[key]) aligned[key] = cfg[key].map(([t, i, n]) => [t, slot(i), n]);
  }
  aligned.skills = cfg.skills.map(([k, t, i]) => (i === undefined ? [k, t] : [k, t, slot(i)]));
  return aligned;
}

// External events address exact board slots. Never bind them to a partial match.
export function matchingReplay(day, replays) {
  const offset = day?.board?.findIndex((p) => !p.item.gap) ?? -1;
  if (offset < 0) return null;
  const cards = day.board.slice(offset);
  if (cards.some((p) => p.item.gap)) return null;
  for (const [id, replay] of replays) {
    const { cfg, pieces, day: number } = replay;
    if (number !== undefined && number !== day.day) continue;
    if (!['seconds', 'maxHp', 'hp'].every((key) => cfg[key] === day.cfg[key])) continue;
    if (
      (cfg.startRegen ?? 0) !== (day.cfg.startRegen ?? 0) ||
      (day.cfg.startHp ?? day.cfg.maxHp) !== (cfg.startHp ?? cfg.maxHp) ||
      (cfg.startShield ?? 0) !== (day.cfg.startShield ?? 0)
    )
      continue;
    if (pieces.length !== cards.length || cfg.skills.length !== day.cfg.skills.length) continue;
    if (!cfg.skills.every(([key, tier]) => day.cfg.skills.some(([k, t]) => k === key && t === tier)))
      continue;
    if (
      !pieces.every(([key, tier, edits, enchant = ''], i) => {
        const p = cards[i];
        return (
          key === p.item.id &&
          tier === p.tier &&
          enchant === p.enchant &&
          Object.entries(edits).every(([k, v]) => p.edits[k] === v)
        );
      })
    )
      continue;
    // Compact samples omit default stats. Check those, too, before replaying
    // opponent actions or fixed critical rolls on a potentially different board.
    const original = replayLineup(replay);
    if (
      openingBoard(original, cfg).all.every((p) => {
        const card = cards[p.i];
        return card.item.size === p.item.size && Object.entries(card.edits).every(([k, v]) => p[k] === v);
      })
    )
      return { id, cfg: replayAtOffset(cfg, offset) };
  }
  return null;
}

export function readDayBoard(hash) {
  if (!hash.startsWith('#board=')) return null;
  try {
    if (hash.length > 32768) throw Error();
    const raw = JSON.parse(atob(hash.slice(7).replaceAll('-', '+').replaceAll('_', '/')));
    if (raw.v !== 1 || !Number.isInteger(raw.day) || raw.day < 1 || raw.day > 99) throw Error();
    if (!Array.isArray(raw.items) || raw.items.length > 10) throw Error();
    if (raw.skills !== null && (!Array.isArray(raw.skills) || raw.skills.length > 64)) throw Error();
    const catalog = new Map(items.map((item) => [item.uid, item]));
    const skillsByUid = new Map(Array.from(skillIndex.values(), (s) => [s.uid, s]));
    const notes = new Set();
    if (!raw.items.length) notes.add('当天开战时没有上阵物品');
    const board = [];
    const cfg = checkedStats(raw.cfg, setupLimits);
    function level(item, tier) {
      if (tier === '') {
        const fallback = Object.keys(item.levels)[0];
        notes.add(`${item.name}未记录品级，按${tiers[fallback]}估算`);
        return fallback;
      }
      if (!item || typeof tier !== 'string' || !Object.hasOwn(tiers, tier)) throw Error();
      if (Object.hasOwn(item.levels, tier)) return tier;
      const fallback = Object.keys(item.levels)[0];
      notes.add(`${item.name}缺少${tiers[tier]}版，按${tiers[fallback]}效果估算`);
      return fallback;
    }
    function readItem([uid, tier, stats, enchant, slot, size, tags = []], end) {
      let item = catalog.get(uid);
      if (
        !Number.isInteger(slot) ||
        slot < end ||
        !Number.isInteger(size) ||
        slot + size > 10 ||
        typeof enchant !== 'string' ||
        !Array.isArray(tags) ||
        tags.length > 32 ||
        tags.some((tag) => typeof tag !== 'string' || !/^[a-z]{1,32}$/i.test(tag))
      )
        throw Error();
      if (!item) {
        if (typeof uid !== 'string' || !/^[a-f0-9-]{36}$/.test(uid)) throw Error();
        const label = raw.labels?.[uid];
        item = {
          ...manual,
          uid,
          name: typeof label === 'string' && label.length <= 80 && label.trim() ? label : '图鉴外物品',
          levels: { [tier || 'bronze']: { ...manual.levels.bronze, cd: 0, damage: 0 } },
        };
        notes.add('图鉴外物品沿用开场面板，未模拟额外效果');
      }
      item = sizedItem(item, size);
      const edits = checkedStats(stats, statLimits);
      if (!('cd' in edits)) notes.add('缺少开场面板的物品使用图鉴数值');
      const p = piece(item, level(item, tier), edits, enchant);
      if (enchant !== p.enchant) notes.add(`${item.name}的附魔未匹配`);
      return p;
    }
    let end = 0;
    const types = new Map();
    for (const row of raw.items) {
      const p = readItem(row, end);
      const [, , , , slot, size, tags] = row;
      while (end < slot) {
        board.push(piece(gap));
        end++;
      }
      if (tags?.length) types.set(board.length, tags);
      board.push(p);
      end += size;
    }
    let bag;
    if (raw.bag !== undefined) {
      try {
        if (!Array.isArray(raw.bag) || raw.bag.length > 10) throw Error();
        let next = 0;
        bag = raw.bag.map((row) => {
          const p = readItem(row, next);
          next = row[4] + p.item.size;
          if (row[6]?.length) p.item = { ...p.item, tags: [...new Set([...p.item.tags, ...row[6]])] };
          return p;
        });
      } catch {
        notes.add('背包记录损坏，只导入上阵物品和技能');
      }
    }
    cfg.skills = [];
    if (raw.skills === null) notes.add('未记录技能');
    for (const [uid, tier] of raw.skills ?? []) {
      const skill = skillsByUid.get(uid);
      if (!skill || cfg.skills.some(([id]) => id === skill.id)) {
        notes.add('有未匹配或重复的技能，请核对');
        continue;
      }
      cfg.skills.push([skill.id, level(skill, tier)]);
    }
    if (types.size) {
      // Snapshot tags include auras. Bind only unexplained additions to this copy,
      // so a neighbor can still lose Relic when moved away from Primal Core.
      for (const { i, tags } of openingBoard(board, cfg).all) {
        const extra = types.get(i)?.filter((tag) => !tags.has(tag.toLowerCase()));
        if (!extra?.length) continue;
        const p = board[i];
        p.item = { ...p.item, tags: [...new Set([...p.item.tags, ...extra])] };
        notes.add('额外类型沿用开局记录，随物品移动');
      }
    }
    if (!cfg.hp || !cfg.maxHp) notes.add('缺失的生命值使用默认值');
    if (!cfg.seconds) notes.add('未记录时长，按 30 秒试算');
    const stamp = Number.isSafeInteger(raw.ended)
      ? new Date(raw.ended).toLocaleString('zh-CN', {
          timeZone: 'Asia/Shanghai',
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
        })
      : '';
    return {
      board,
      bag,
      cfg,
      day: raw.day,
      stamp,
      count: raw.items.length,
      notes: [...notes],
      adjust: calibration(board, cfg, bag),
    };
  } catch {
    return { error: '无法导入这天的阵容。请回到复盘重新打开，或检查计算器图鉴版本。' };
  }
}
