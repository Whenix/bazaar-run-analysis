import skills from '../assets/skills.json' with { type: 'json' };
import { applyEnchant, enchantEffects, enchantRule } from './enchants.mjs';

export const skillIndex = new Map(skills.map((s) => [s.id, s]));
export const labels = {
  damage: '直伤',
  burn: '灼烧',
  poison: '剧毒',
  shield: '护盾',
  heal: '治疗',
  regen: '再生',
  crit: '暴击',
  multi: '多重触发',
};
export const tiers = { bronze: '青铜', silver: '白银', gold: '黄金', diamond: '钻石', legendary: '传说' };
export const manual = {
  id: 'custom',
  name: '自定义物品',
  en: 'Custom',
  size: 1,
  tags: [],
  hero: 'Common',
  levels: {
    bronze: {
      cd: 3,
      multi: 1,
      ammo: null,
      crit: 0,
      damage: 10,
      burn: 0,
      poison: 0,
      shield: 0,
      heal: 0,
      regen: 0,
      effects: [],
    },
  },
};
export function piece(item, tier = Object.keys(item.levels)[0], edits = {}, enchant = '') {
  const selected = enchantRule(item, enchant) ? enchant : '';
  return { item, tier, edits: { ...edits }, enchant: selected };
}
export function panel(p) {
  return applyEnchant(p);
}
const attributes = ['damage', 'burn', 'poison', 'shield', 'heal', 'regen'];
const ticks = 20;
const clamp = (n, lo, hi) => Math.min(hi, Math.max(n, lo));
const tags = new Set(
  'tech friend weapon aquatic apparel core ray tool vehicle relic dinosaur property potion dragon loot drone food toy instrument trap reagent merchant small medium large flying enchanted burn shield poison heal regen ammo'.split(
    ' ',
  ),
);
function has(p, tag) {
  if (!p) return false;
  if (tag === 'flying') return p.flying;
  if (tag === 'enchanted') return Boolean(p.enchant);
  if (tag === 'ammo') return p.ammo !== null;
  if (attributes.includes(tag)) return p.kinds.has(tag);
  return p.tags.has(tag);
}
function classify(raw) {
  const tagsToMatch = raw
    .replace(/\b(?:a|an|any|another|your|other|all|the|size)\b/g, ' ')
    .replace(/\bitems?\b(?:\(s\))?/g, ' ')
    .trim();
  if (!tagsToMatch) return () => true;
  const tests = tagsToMatch.split(/\s*(?:, | or | and )\s*/).map((v) => v.trim().replace(/s$/, ''));
  if (!tests.every((t) => tags.has(t.replace(/^non-/, '')))) return null;
  return (p) => tests.some((t) => (t.startsWith('non-') ? !has(p, t.slice(4)) : has(p, t)));
}
function targets(desc) {
  if (desc === 'your lifesteal weapons')
    return (_, all) => all.filter((q) => q.lifesteal && has(q, 'weapon'));
  if (desc === 'this' || desc === 'it') return (p) => [p];
  if (desc === 'items adjacent to this') return targets('adjacent items');
  if (desc === 'your largest item')
    return (p, all) => {
      const active = all.filter((q) => q !== p && !q.destroyed && q.cd > 0);
      const largest = Math.max(...active.map((q) => q.item.size));
      return active.filter((q) => q.item.size === largest);
    };
  if (desc === 'your leftmost item') return (_, all) => all.slice(0, 1);
  if (desc === 'your rightmost item') return (_, all) => all.slice(-1);
  const adjacent = desc.includes('adjacent');
  const include = desc.startsWith('this and ');
  const opposite = desc.includes('other adjacent');
  const others = /\b(another|other)\b/.test(desc);
  const side = desc.endsWith('to the left') ? -1 : desc.endsWith('to the right') ? 1 : 0;
  const single = side && desc.startsWith('the ');
  const test = classify(
    desc
      .replace(/^this and /, '')
      .replace('adjacent', '')
      .replace(/to the (left|right)$/, ''),
  );
  if (!test) return null;
  return (p, all, source) =>
    all.filter((q) => {
      if (include && p === q) return true;
      const delta = q.i - p.i;
      if ((others && p === q) || (opposite && q === source)) return false;
      if (adjacent && Math.abs(delta) !== 1) return false;
      if (side && (single ? delta !== side : Math.sign(delta) !== side)) return false;
      return test(q);
    });
}
function watch(condition) {
  if (condition === 'when any item is frozen') return ['freeze incomingFreeze', () => true];
  if (condition === 'when you use your rightmost item') return ['use', (_, q) => q.rightmost];
  if (condition === 'when your dinosaurs or relics deal damage')
    return ['damage', (_, q) => has(q, 'dinosaur') || has(q, 'relic')];
  if (condition === 'when you use a non-weapon item') return ['use', (p, q) => p !== q && !has(q, 'weapon')];
  if (condition === 'when an enemy uses an item') return ['opponentUse', () => true];
  if (condition === 'when another item is used') return ['use', (p, q) => p !== q];
  if (condition === 'when any tech item is used') return ['use', (_, q) => has(q, 'tech')];
  if (condition === 'when any weapon or burn item is used')
    return ['use', (_, q) => has(q, 'weapon') || has(q, 'burn')];
  if (condition === 'when you use the non-core item to the left')
    return ['use', (p, q) => p.i === q.i + 1 && !has(q, 'core')];
  if (condition === 'at the start of each fight' || condition === 'at the start of combat')
    return ['start', () => true];
  if (condition === 'when this is destroyed') return ['destroy', (p, q) => p === q];
  if (condition === 'when you destroy an item') return ['destroy', () => true];
  if (condition === 'when you haste this') return ['haste', (p, _q, target) => p === target];
  if (
    condition === 'when you use any item to the left' ||
    condition === 'when you use any item to the right'
  ) {
    return ['use', (p, q) => (condition.endsWith('left') ? q.i < p.i : q.i > p.i)];
  }
  if (condition === 'when you use the item to the left') return ['use', (p, q) => q.i === p.i - 1];
  if (condition === 'when you use the item to the right') return ['use', (p, q) => q.i === p.i + 1];
  if (condition === 'when you use your leftmost item') return ['use', (_, q) => q.leftmost];
  if (condition === 'when you crit or use any item to the left')
    return ['use crit', (p, q, _, event) => event === 'crit' || q.i < p.i];
  if (condition === 'when you crit with another item') return ['crit', (p, q) => p !== q];
  if (condition === 'when you crit with an item') return ['crit', (_, q) => q.i >= 0];
  if (condition === 'when you crit with an adjacent item')
    return ['crit', (p, q) => Math.abs(p.i - q.i) === 1];
  if (condition === 'when you crit with a shield item') return ['crit', (_, q) => has(q, 'shield')];
  if (condition === 'when your items start flying') return ['fly', () => true];
  if (condition.startsWith('when you use ')) {
    const raw = condition.slice(13);
    const test = classify(raw.replace('adjacent', ''));
    if (test)
      return [
        'use',
        (p, q) =>
          test(q) &&
          (!raw.includes('another') || p !== q) &&
          (!raw.includes('adjacent') || Math.abs(p.i - q.i) === 1),
      ];
  }
  if (condition.startsWith('when an adjacent item ')) {
    const parts = condition
      .slice(22)
      .split(' or ')
      .map((k) => k.replace(/s$/, ''));
    if (parts.every((k) => ['burn', 'poison', 'haste', 'slow', 'freeze'].includes(k)))
      return [parts.join(' '), (p, q) => Math.abs(p.i - q.i) === 1];
  }
  const states = condition.replace(/^when you /, '').split(/,\s*(?:or )?| or /);
  if (
    states.every((s) =>
      ['haste', 'slow', 'freeze', 'burn', 'poison', 'crit', 'shield', 'heal', 'regen'].includes(s),
    )
  )
    return [states.join(' '), () => true];
  return null;
}

function action(text, keys) {
  let m;
  const kind = keys.split(',')[0];
  if (text === 'freeze this and adjacent items 1 second(s)')
    return { op: 'freeze', friendly: true, amount: 1 };
  m = text.match(/^(\d+) : (charge .+|deal \d+ damage|this gains \+?\d+% crit chance)$/);
  if (m) {
    const charge = action(m[2], keys);
    return charge && { ...charge, tempo: +m[1] };
  }
  if (/^deal [\d.]+ damage$/.test(text)) return { op: 'damage' };
  m = text.match(/^(burn|poison|shield|heal|regen) (?:both players )?[\d.]+$/);
  if (m) return { op: m[1], both: text.includes('both players') };
  m = text.match(
    /^(burn|poison|shield) equal to (?:(\d+)% of |([\d.]+) times |(half) of )?this item's damage$/,
  );
  if (m) return { op: m[1], factor: m[2] ? +m[2] / 100 : m[4] ? 0.5 : +(m[3] || 1) };
  if (text === "deal damage equal to this item's crit chance") return { op: 'damage', from: 'crit' };
  if (text === "reduce this item's cooldown by 1 second") return { op: 'flatCooldown', amount: 1 };
  if (text === 'this and another item start flying')
    return {
      op: 'pair',
      actions: [
        { op: 'fly', sel: targets('this'), count: 1 },
        { op: 'fly', sel: targets('another item'), count: 1 },
      ],
    };
  if (text === 'deal damage equal to your shield') return { op: 'damage', from: 'shield' };
  if (text === 'shield equal to its damage') return { op: 'shield', from: 'sourceDamage' };
  m = text.match(/^deal damage equal to ([\d.]+) times an enemy's poison$/);
  if (m) return { op: 'damage', from: 'poison', multiplier: +m[1] };
  m = text.match(/^deal damage equal to ([\d.]+)% of an enemy's max health( and destroy this)?$/);
  if (m) return { op: 'damage', from: 'hp', multiplier: +m[1] / 100, destroy: !!m[2] };
  if (text === 'destroy this') return { op: 'destroy' };
  if (text === "double this item's damage") return { op: 'doubleDamage' };
  m = text.match(/^reduce its cooldown by (\d+)%$/);
  if (m) return { op: 'reduceCd', sel: (_, _all, source) => [source], amount: +m[1] };
  m = text.match(/^repair (\d+) small items$/);
  if (m) return { op: 'repairSmall', count: +m[1] };
  if (text === 'use this') return { op: 'use' };
  if (text === 'use all of your medium size cores') return { op: 'useCores' };
  if (text === 'charge adjacent large items for half their cooldown')
    return { op: 'charge', sel: targets('adjacent large items'), count: Infinity, half: true };
  if (text === 'reload this') return { op: 'reload' };
  m = text.match(
    /^(charge (?:a core|this) [\d.]+ second\(s\)) and (haste a large item [\d.]+ second\(s\)|this starts flying)$/,
  );
  if (m) return { op: 'pair', actions: [action(m[1], keys), action(m[2], keys)] };
  m = text.match(/^haste the item to the right ([\d.]+) second\(s\) and it starts flying$/);
  if (m) {
    const sel = targets('the item to the right');
    return {
      op: 'pair',
      actions: [
        { op: 'haste', sel, amount: +m[1] },
        { op: 'fly', sel },
      ],
    };
  }
  m = text.match(/^haste the item to the left ([\d.]+) second\(s\) and it gains (\d+)% crit chance$/);
  if (m) {
    const sel = targets('the item to the left');
    return {
      op: 'pair',
      actions: [
        { op: 'haste', sel, amount: +m[1] },
        { op: 'gain', sel, amount: +m[2], stat: 'crit' },
      ],
    };
  }
  m = text.match(/^reload this (\d+) ammo$/);
  if (m) return { op: 'reload', amount: +m[1] };
  m = text.match(/^(.+?) gain ([\d.]+) and ([\d.]+)$/);
  if (m && keys.split(',').every((k) => attributes.includes(k)) && keys.includes(',')) {
    const sel = targets(m[1]);
    if (sel)
      return {
        op: 'pair',
        actions: keys.split(',').map((stat, i) => ({ op: 'gain', stat, amount: +m[2 + i], sel })),
      };
  }
  m = text.match(/^charge your core ([\d.]+) seconds? and this gains ([\d.]+)$/);
  if (m)
    return {
      op: 'pair',
      actions: [
        { op: 'charge', amount: +m[1], sel: targets('your core'), count: 1 },
        { op: 'gain', sel: targets('this'), stat: 'damage', amount: +m[2] },
      ],
    };
  m = text.match(/^your dinosaur and relic weapons gain (\d+)$/);
  if (m)
    return {
      op: 'gain',
      stat: 'damage',
      amount: +m[1],
      sel: (_p, all) => all.filter((q) => has(q, 'weapon') && (has(q, 'dinosaur') || has(q, 'relic'))),
    };
  m = text.match(/^increase an enemy item's cooldown by ([\d.]+) seconds?(?:\(s\))?$/);
  if (m) return { op: 'delay', amount: +m[1] };
  m = text.match(/^freeze an item with a cooldown of [\d.]+ seconds or less ([\d.]+) second\(s\)$/);
  if (m) return { op: 'freeze', count: 1, amount: +m[1] };
  m = text.match(
    /^(slow|freeze) (?:an item|an enemy's largest item|it|(\d+) items?(?:\(s\))?) ([\d.]+) seconds?(?:\(s\))?$/,
  );
  if (m) return { op: m[1], count: +(m[2] || 1), amount: +m[3] };
  m = text.match(/^(haste|charge) (.+) ([\d.]+) seconds?(?:\(s\))?$/);
  if (m) {
    const sel =
      m[1] === 'charge' && m[2] === 'your rightmost item'
        ? (_, all) => all.filter((q) => q.cd > 0 && !q.destroyed).slice(-1)
        : targets(m[2].replace(/^\d+ /, ''));
    const count = /^(?:an?|another|your largest) /.test(m[2]) ? 1 : parseInt(m[2], 10) || Infinity;
    if (sel && +m[3] > 0) return { op: m[1], sel, count, amount: +m[3] };
  }
  m = text.match(/^(.+) starts? flying$/);
  if (m) {
    const sel = targets(m[1].replace(/^\d+ /, ''));
    const count = m[1].startsWith('an ') ? 1 : parseInt(m[1], 10) || Infinity;
    if (sel) return { op: 'fly', sel, count };
  }
  m = text.match(/^this loses (\d+)% crit chance$/);
  if (m) return { op: 'gain', sel: targets('this'), stat: 'crit', amount: -Number(m[1]) };
  m = text.match(/^(.+?) gains? \+?([\d.]+)(?:% crit chance| damage)?( and reload it)?$/);
  if (m) {
    const sel = targets(m[1]);
    const stat = text.includes('crit chance') ? 'crit' : kind;
    if (sel && (attributes.includes(stat) || stat === 'crit'))
      return { op: 'gain', sel, stat, amount: +m[2], reload: !!m[3], single: /^(?:an?|another) /.test(m[1]) };
  }
  return null;
}
function aura(p, s, all) {
  if (s === 'the weapon to the right has lifesteal' || s === 'the weapon to the left has lifesteal') {
    const neighbor = all.find((q) => q.i === p.i + (s.includes('right') ? 1 : -1));
    if (has(neighbor, 'weapon')) neighbor.lifesteal = true;
    return true;
  }
  if (s === 'this has double crit damage') {
    p.doubleCritDamage = true;
    return true;
  }
  if (s === 'your dooltron has the core type') {
    for (const q of all) if (q.item.id === 'dooltron') q.tags.add('core');
    return true;
  }
  if (s === 'when you enrage, this freezes an additional item') {
    p.enrageFreeze = true;
    return true;
  }
  if (s === 'your items are affected by freeze for half as long') {
    for (const q of all) q.freezeReduction = (q.freezeReduction ?? 0) + 0.5;
    return true;
  }
  if (s === 'when an enemy freezes or slows your items, this is targeted instead') {
    p.redirectControl = true;
    return true;
  }
  if (s === 'this has + multicast equal to its ammo') {
    p.multiAmmo = p.ammo;
    if (!('multi' in p.edits)) p.multi += p.ammo;
    return true;
  }
  if (s === 'while you are enraged, this has double charge') {
    p.rageCharge = true;
    return true;
  }
  const water = s.match(/^this item's cooldown is reduced by (\d+) seconds? for each adjacent aquatic item$/);
  if (water) {
    const count = targets('adjacent aquatic items')(p, all).length;
    if (!('cd' in p.edits)) p.cd = Math.max(1, p.cd - count * Number(water[1]));
    return true;
  }
  const shielded = s.match(/^while you are shielded, this item's cooldown is reduced by ([\d.]+) seconds?$/);
  if (shielded) {
    p.shieldReduction = +shielded[1];
    return true;
  }
  const pack = s.match(
    /^this item's cooldown is reduced by ([\d.]+) seconds? if you have at least (\d+) other dinosaurs, tools or relics$/,
  );
  if (pack) {
    const other = all.filter((q) => q !== p && (has(q, 'dinosaur') || has(q, 'tool') || has(q, 'relic')));
    if (!('cd' in p.edits) && other.length >= +pack[2]) p.cd = Math.max(1, p.cd - +pack[1]);
    return true;
  }
  const vehicle = s.match(/^the item to the left is a vehicle and its cooldown is reduced by (\d+)%$/);
  if (vehicle) {
    const q = all.find((q) => q.i === p.i - 1);
    if (q) {
      q.tags.add('vehicle');
      if (!('cd' in q.edits)) q.cd *= 1 - Number(vehicle[1]) / 100;
    }
    return true;
  }
  if (s.startsWith('this has +') && s.endsWith('crit chance for each day of the run') && 'crit' in p.edits)
    return true;
  const flyingCrit = s.match(/^your flying items have \+(\d+)% crit chance$/);
  if (flyingCrit) {
    p.flightCrit = Number(flyingCrit[1]);
    return true;
  }
  const delay = s.match(/^non-tech item cooldowns are increased by ([\d.]+) second\(s\)$/);
  if (delay) {
    for (const q of all)
      if (q.cd && !has(q, 'tech') && !('cd' in q.edits) && !q.rule?.immune) q.cd += +delay[1];
    return true;
  }
  const resist = s.match(/^(.+) (?:is|are) affected by freeze and slow for half as long$/);
  if (resist) {
    const select = targets(resist[1]);
    if (!select) return false;
    for (const q of select(p, all)) q.controlReduction = Math.min(1, (q.controlReduction ?? 0) + 0.5);
    return true;
  }
  if (s === 'adjacent items are relics' || s === 'adjacent items are dinosaurs') {
    for (const q of all)
      if (Math.abs(q.i - p.i) === 1) q.tags.add(s.endsWith('relics') ? 'relic' : 'dinosaur');
    return true;
  }
  let m = s.match(/^(.+) (?:has|have) \+(\d+)(% crit chance| multicast)$/);
  if (m) {
    const sel = targets(m[1]);
    if (!sel) return false;
    const key = m[3].includes('crit') ? 'crit' : 'multi';
    for (const q of sel(p, all)) if (!(key in q.edits)) q[key] += +m[2];
    return true;
  }
  m = s.match(/^(.+?)'?s?'? cooldowns are reduced by (\d+)%$/);
  if (m) {
    const sel = targets(m[1]);
    if (!sel || m[1].includes('flying')) return false;
    for (const q of sel(p, all)) if (!('cd' in q.edits)) q.cd *= 1 - m[2] / 100;
    return true;
  }
  m = s.match(/^this has \+(\d+) multicast if it is adjacent to a (\w+)(.*)$/);
  if (m && tags.has(m[2])) {
    if (!('multi' in p.edits) && all.some((q) => Math.abs(q.i - p.i) === 1 && has(q, m[2]))) {
      p.multi +=
        +m[1] * (m[3].includes('double') && all.filter((q) => has(q, 'friend')).length === 1 ? 2 : 1);
    }
    return true;
  }
  if (s.startsWith('this has +1 multicast if you have a large item')) {
    if (!('multi' in p.edits) && all.some((q) => q.item.size === 3)) p.multi++;
    return true;
  }
  if (p.item.id === 'sniper-rifle' && s.includes('only weapon')) {
    if (!('damage' in p.edits) && all.filter((q) => has(q, 'weapon')).length === 1) p.damage *= 10;
    return true;
  }
  return false;
}

function compile(p, all) {
  const actions = [];
  for (const [active, english, zh, kw] of [...p.effects, ...enchantEffects(p)]) {
    const s = english.toLowerCase().trim().replace(/\.$/, '');
    const airborne = s.match(/^your flying items' cooldowns are reduced by (\d+)%$/);
    if (!active && airborne) {
      p.flightReduction = +airborne[1];
      continue;
    }
    if (!active && aura(p, s, all)) continue;
    if (
      !active &&
      /^(when you (?:sell|buy|visit|level up)|at the (?:end|start) of each (?:hour|day)|sells for)/.test(s)
    )
      continue;
    if (p.item.id === 'gatling-gun' && s.includes('cooldown is halved')) {
      p.halve = true;
      continue;
    }
    const tooth = s.match(
      /^at the start of each fight with dragon tooth, spend (\d+) gold and your items permanently gain (\d+) damage/,
    );
    if (tooth) {
      p.purchase = { cost: +tooth[1], damage: +tooth[2] };
      continue;
    }
    if (s === 'the first time you use this, destroy a small enemy item') {
      actions.unshift({ op: 'destroySmall' });
      continue;
    }
    if (s === 'the first time any player falls below half health, destroy a small item') {
      p.reactions.push({
        trigger: ['belowHalf opponentBelowHalf', () => true],
        op: { op: 'destroySmall' },
        deferred: true,
        ready: 0,
      });
      continue;
    }
    const parts = active ? null : s.match(/^(.*), (.+)$/);
    const trigger = parts ? watch(parts[1]) : null;
    if (
      active &&
      s === "heated: burn equal to this item's regen" &&
      p.edits.burn > 0 &&
      !p.item.levels[p.tier].burn
    ) {
      // The recorded panel includes the Stove bonus. Older links omit its slot.
      actions.push({ op: 'burn', from: 'regen', openingRegen: p.regen });
      p.handled.add('burn');
      p.omitted.push('按开场高温面板计算灼烧，未模拟换位后炉灶位置的变化');
      continue;
    }
    const op = action(parts ? parts[2] : s, kw);
    if (!op || (!active && !trigger)) {
      // A conditional panel stat must not reappear as an unconditional action below.
      if (active && /^(heated|chilled): burn /.test(s)) p.handled.add('burn');
      p.omitted.push(zh || english);
      continue;
    }
    if (op.from === 'crit') p.kinds.add('damage');
    if (op.from === 'sourceDamage') p.kinds.add('shield');
    if (attributes.includes(op.op)) p.handled.add(op.op);
    if (p.item.id === 'chaff' && op.op === 'haste') op.sel = (_, _all, source) => [source];
    // Each control type has its own 250 ms cooldown, including a simultaneous Haste and Slow.
    // Cryosleeve's shield shares a single queue for freezes from either player.
    if (!active && ['lightning-rod', 'rampage-module', 'cryosleeve', 'red-f1r3fly'].includes(p.item.id)) {
      const [events, match] = trigger;
      const passive = ['lightning-rod', 'cryosleeve'].includes(p.item.id);
      for (const event of p.item.id === 'cryosleeve' ? [events] : events.split(' ')) {
        const existing = p.reactions.find((r) => r.trigger[0] === event);
        if (existing && passive) {
          existing.op = { op: 'pair', actions: [existing.op, op] };
        } else {
          p.reactions.push({ trigger: [event, match], op, ready: 0, deferred: true, passive });
        }
      }
      continue;
    }
    if (!active && op.op === 'shield' && p.item.id === 'party-float') {
      if (p.poison > 0) p.handled.add('poison');
      p.reactions.push({
        trigger,
        op: p.poison > 0 ? { op: 'pair', actions: [op, { op: 'poison' }] } : op,
        ready: 0,
        afterUse: true,
      });
      continue;
    }
    // Core bonuses apply before resolving the same use.
    if (
      active &&
      ['armored-core', 'weaponized-core', 'primal-core', 'ignition-core'].includes(p.item.id) &&
      op.op === 'gain'
    )
      actions.unshift(op);
    else if (active) actions.push(op);
    else p.reactions.push({ trigger, op, ready: 0 });
  }
  for (const k of attributes) {
    if (p[k] > 0 && !p.handled.has(k) && (k in p.edits || p.item.id === 'custom') && p.cd > 0)
      actions.push({ op: k });
  }
  p.actions = actions;
}

// Skill panels are separate from item slots. Edits already include opening bonuses.
export function compileSkills(selected, all, maxHp) {
  const result = [];
  for (const [id, tier, shiny] of selected) {
    const item = skillIndex.get(id);
    if (!item || !Object.hasOwn(item.levels, tier) || result.some((s) => s.item === item)) continue;
    const s = {
      item,
      tier,
      i: -2 - result.length,
      uses: 0,
      events: 0,
      status: '未模拟',
      reactions: [],
      edits: {},
      dots: { burn: 0, poison: 0 },
      contribution: { damage: 0, burn: 0, poison: 0 },
      defense: { shieldGain: 0, effectiveHeal: 0, overheal: 0 },
      shiny,
    };
    result.push(s);
    const effects = item.levels[tier];
    const [english, , kw] = effects[0] ?? [];
    if (!english) continue;
    const t = english.toLowerCase().replace(/\.$/, '');
    const value = Number(t.match(/[\d.]+/)?.[0]);
    function opening(targets, key, amount) {
      const eligible = targets.filter((p) =>
        key === 'cd'
          ? p.cd > 0
          : key === 'crit'
            ? p.cd > 0 && p.actions.some((a) => attributes.includes(a.op))
            : p.kinds.has(key),
      );
      let changed = 0;
      for (const q of eligible) {
        if (key in q.edits) continue;
        if (key === 'cd') q.cd = Math.max(1, q.cd - (q.item.levels[q.tier].cd * amount) / 100);
        else q[key] += amount * (q.rule?.multiply?.[key] ?? 1);
        changed++;
      }
      s.status = !eligible.length ? '无适用目标' : changed ? `开局加成 · ${changed} 件` : '沿用已填面板';
    }
    function listen(event, op, limit = Infinity) {
      s.status = '战斗触发';
      s.reactions.push({ trigger: watch(`when you ${event}`), op, every: 1, limit, ready: 0 });
    }
    if (id === 'rush') {
      listen('use an item', { op: 'haste', sel: targets('a weapon'), count: 1, amount: value }, 1);
      continue;
    }
    if (id === 'heavy-machinery') {
      listen('use a core', { op: 'haste', sel: targets('an item'), count: 1, amount: 2 }, value);
      continue;
    }
    if (id === 'pack-infiltrator' || id === 'like-clockwork') {
      if (all.length) all[0].tags.add(id === 'like-clockwork' ? 'tech' : 'dinosaur');
      opening(all.slice(0, 1), 'cd', value);
      continue;
    }
    if (id === 'beautiful-friendship') {
      const count = all.filter((q) => has(q, 'friend')).length;
      if (count) opening(all, 'damage', count * value);
      else s.status = '没有伙伴';
      continue;
    }
    if (id === 'noisy-cricket') {
      if (all.length >= value) opening(all, 'damage', Number(t.match(/\+(\d+)/)[1]));
      else s.status = '不足 7 件物品';
      continue;
    }
    if (id === 'all-talk') {
      s.aboveHalf = value;
      opening(all, 'damage', value);
      continue;
    }
    if (id === 'panic') {
      const count = Number(t.match(/reload (\d+)/)[1]);
      s.status = '首次低于半血时装填和充能';
      s.reactions.push({
        trigger: ['belowHalf', () => true],
        op: { op: 'charge', sel: targets('ammo items'), count, amount: 1, reload: true },
        every: 1,
        limit: 1,
        ready: 0,
      });
      continue;
    }
    if (id === 'knife-tricks' || id === 'tempering') {
      const sel = (_, _all, source) => [source];
      listen(
        'use a weapon',
        id === 'knife-tricks'
          ? { op: 'reduceCd', sel, amount: value }
          : { op: 'gain', sel, amount: value, stat: 'damage' },
      );
      continue;
    }
    if (id === 'rust' || id === 'adagio') {
      const op = action(t.split(', ')[1], kw);
      if (op) listen('use an item', op, 1);
      continue;
    }
    if (id === 'firepower' || id === 'sharpened-steel') {
      listen(id === 'firepower' ? 'use a core' : 'use a weapon', {
        op: 'gain',
        stat: id === 'firepower' ? 'damage' : 'crit',
        amount: value,
        sel: (_, items, source) => items.filter((q) => Math.abs(q.i - source.i) === 1),
      });
      continue;
    }
    if (id === 'debut-album') {
      s.openingTempo = value;
      s.status = `开局节奏 +${value}`;
      continue;
    }
    if (id === 'overclocked' || id === 'friendzone') {
      opening(
        all.filter((q) => has(q, id === 'friendzone' ? 'friend' : 'core')),
        'cd',
        value,
      );
      continue;
    }
    if (id === 'full-arsenal') {
      const count = ['vehicle', 'weapon', 'tool'].filter((tag) => all.some((q) => has(q, tag))).length;
      if (count) opening(all, 'cd', count * value);
      else s.status = '无适用目标';
      continue;
    }
    if (id === 'makeshift-plate' || id === 'heat-shield') {
      const count = all.filter((q) => has(q, id === 'makeshift-plate' ? 'tool' : 'shield')).length;
      if (count) opening(all, kw, count * value);
      else s.status = '无适用目标';
      continue;
    }
    if (id === 'vital-renewal') {
      if (all.some((q) => has(q, 'regen'))) {
        listen('slow, freeze, poison or burn', {
          op: 'gain',
          stat: 'regen',
          amount: value,
          sel: targets('a regen item'),
          count: 1,
        });
        s.reactions[0].trigger[1] = (_, source) => source.i >= 0;
      } else s.status = '没有再生物品';
      continue;
    }
    if (id === 'hard-shell') {
      s.shield = Math.round((maxHp * value) / 100);
      s.status = '首次低于半血时触发';
      s.reactions.push({
        trigger: ['belowHalf', () => true],
        op: { op: 'shield' },
        every: 1,
        limit: 1,
        ready: 0,
      });
      continue;
    }
    if (id === 'cpu-throttling') {
      listen('use a core', { op: 'slow', count: 1, amount: 2 }, value);
      continue;
    }
    if (id === 'rigged' || id === 'toxin-injector') {
      const poison = id === 'toxin-injector';
      if (poison && !all.some((q) => has(q, 'poison'))) s.status = '没有剧毒物品';
      else
        listen(
          'use an item',
          {
            op: 'haste',
            sel: targets(poison ? 'poison items' : 'your items'),
            count: poison ? value : Infinity,
            amount: poison ? 2 : value,
          },
          1,
        );
      continue;
    }
    if (
      id === 'frozen-shot' &&
      !all.some(
        (q) => q.actions.some((a) => a.op === 'freeze') || q.reactions.some((r) => r.op.op === 'freeze'),
      )
    ) {
      s.status = '无主动冻结';
      continue;
    }
    if (id === 'stop-that' || id === 'breakdown-interlude') {
      s.status = '首次低于半血时触发';
      const op =
        id === 'stop-that'
          ? { op: 'slow', amount: value, allEnemies: true }
          : { op: 'charge', sel: targets('your instruments'), count: Infinity, amount: value };
      s.reactions.push({ trigger: ['belowHalf', () => true], op, every: 1, limit: 1, ready: 0 });
      continue;
    }
    if (id === 'defense-grid') {
      s.shield = Math.round((maxHp * value) / 100);
      listen('use an item', { op: 'shield' }, 1);
      continue;
    }
    if (id === 'warm-hugs') {
      s.burn = Number(t.match(/burn (\d+)/)[1]);
      listen('use a friend', { op: 'burn' }, value);
      continue;
    }
    if (id === 'neophiliac') {
      s.status = '每种效果首次触发时充能';
      const op = { op: 'charge', sel: targets('an item'), count: 1, amount: value };
      for (const event of ['freeze', 'burn', 'slow', 'poison', 'haste'])
        s.reactions.push({ trigger: [event, () => true], op, ready: 0, once: true });
      continue;
    }
    if (id === 'quick-freeze' || id === 'paralytic-poison') {
      listen(id === 'quick-freeze' ? 'haste' : 'poison', { op: 'freeze', count: 1, amount: value }, 1);
      continue;
    }
    if (id === 'liquid-cooled' || id === 'frostfire') {
      const core = id === 'liquid-cooled';
      listen(
        core ? 'use a core' : 'burn',
        { op: 'freeze', count: 1, amount: core ? 1 : value },
        core ? value : 1,
      );
      s.status = '记录冻结 · 不推演敌方行动';
      continue;
    }
    if (id === 'well-oiled-machine') {
      listen('use a core', { op: 'reduceCd', sel: () => all, count: 1, amount: value });
      continue;
    }
    if (id === 'artillery-spotter') {
      if (all.length <= 5) opening(all, 'crit', Number(t.match(/\+(\d+)%/)[1]));
      else s.status = '超过 5 件物品';
      continue;
    }
    if (id === 'streamline-weapon' || id === 'searing-flames' || id === 'get-back-in-there') {
      const repaired = id === 'get-back-in-there';
      const tag = id === 'streamline-weapon' ? 'weapon' : 'burn';
      s.status = repaired ? '按记录的修复或转化触发' : '战斗触发';
      s.reactions.push({
        trigger: repaired ? ['repair transform', () => true] : ['haste', (_, _source, q) => has(q, tag)],
        op: { op: repaired ? 'haste' : 'gain', sel: (_, _all, q) => [q], stat: kw, amount: value },
        onTarget: true,
        every: 1,
        ready: 0,
      });
      continue;
    }
    if (id === 'trained' || id === 'cosmic-wind' || id === 'snowstorm') {
      if (all.some((q) => has(q, 'weapon')))
        listen(id === 'trained' ? 'slow' : id === 'snowstorm' ? 'freeze' : 'haste', {
          op: 'gain',
          sel: targets('a weapon'),
          stat: 'damage',
          amount: value,
          count: 1,
        });
      else s.status = '没有武器';
      continue;
    }
    if (id === 'open-for-business') {
      s.status = '战斗外收入';
      continue;
    }
    if (id === 'just-looking') {
      s.status = '记录冷却延长 · 不推演敌方行动';
      s.reactions.push({
        trigger: watch('at the start of each fight'),
        op: { op: 'delay', amount: value },
        ready: 0,
        every: 1,
      });
      continue;
    }
    if (id === 'balanced-friendship' && !all.some((q) => has(q, 'friend'))) {
      s.status = '没有伙伴';
      continue;
    }
    if (id === 'guardians-fury' && !all.some((q) => has(q, 'weapon'))) {
      s.status = '没有武器';
      continue;
    }
    if (id === 'huge-healer') {
      opening(all, 'heal', Math.round((maxHp * value) / 100));
      continue;
    }
    if (id === 'inexorable' && all.every((q) => !q.cd || 'crit' in q.edits)) {
      s.status = '沿用开局累计暴击率';
      continue;
    }
    if (id === 'growth-spurt' || id === 'backroom-dealings' || id === 'property-mogul') {
      s.status = '沿用已填生命上限';
      continue;
    }
    if (id === 'machine-learning') {
      s.status = '购入效果 · 沿用核心品级';
      continue;
    }
    if (id === 'inspired-rage' || id === 'karnoks-rage') {
      s.status = '怒气与冷却';
      s.reduction = id === 'inspired-rage' ? 0.05 : 0.1;
      s.ragePerSize = value;
      continue;
    }
    if (id === 'hallucinations') {
      s.status = all.some((q) => q.i === shiny)
        ? tier === 'diamond'
          ? '仅模拟一次闪亮'
          : '暴怒时追加闪亮'
        : '随机附魔未指定';
      continue;
    }
    if (effects.length !== 1) continue;
    if (id === 'primal-energy') {
      all.find((q) => has(q, 'weapon'))?.tags.add('relic');
      opening(
        all.filter((q) => has(q, 'relic') || has(q, 'dinosaur')),
        'damage',
        value,
      );
      continue;
    }
    if (id === 'command-ship') {
      if (all.some((q) => has(q, 'vehicle')))
        opening(
          all.filter((q) => !has(q, 'vehicle')),
          'cd',
          value,
        );
      else s.status = '没有载具';
      continue;
    }
    if (id === 'tech-savvy') {
      opening(
        all.filter((q) => has(q, 'tech')),
        'cd',
        value,
      );
      continue;
    }
    const bonus = t.match(/^your (?:(leftmost|rightmost) )?(.+?) (?:has|have) \+(\d+)(% crit chance)?$/);
    if (bonus && (attributes.includes(kw) || kw === 'crit')) {
      const test = classify(bonus[2]);
      if (!test) continue;
      let list = all.filter(test);
      if (bonus[1]) list = bonus[1] === 'leftmost' ? list.slice(0, 1) : list.slice(-1);
      opening(list, kw, value);
      continue;
    }
    const reaction = t.match(/^(?:every (\d+) times|when) you (.+?), (.+)$/);
    if (!reaction) continue;
    const trigger = watch(`when you ${reaction[2]}`);
    if (!trigger) continue;
    const op = action(reaction[3], kw);
    if (!op || !['gain', 'charge', 'haste', 'pair', 'slow'].includes(op.op)) continue;
    if (['gain', 'pair'].includes(op.op) && !reaction[3].startsWith('your items gain')) continue;
    s.status = '战斗触发';
    s.reactions.push({ trigger, op, ready: 0, every: Number(reaction[1] || 1) });
  }
  return result;
}

function absorb(shield, kind, amount) {
  const blocked = kind === 'poison' ? 0 : Math.min(shield * (kind === 'burn' ? 2 : 1), amount);
  // Replay ticks round shield consumption down, e.g. 23 Burn costs 11 Shield.
  const spent = kind === 'burn' ? (blocked < amount ? shield : Math.floor(blocked / 2)) : blocked;
  return { blocked, spent };
}
const afterBurn = (n) => Math.max(0, n - Math.max(1, Math.floor(n * 0.03 + 1e-8)));

// Round the remaining stacks, not the removed stacks. A heal of 350 leaves
// 422 -> 404 but 509 -> 492, because half-integer ties go to even.
function afterCleanse(stacks, amount) {
  const remaining = Math.max(0, stacks - Math.max(1, amount / 20));
  if (Math.abs(stacks - Math.round(stacks)) > 1e-7) return remaining;
  if (Math.abs(remaining - Math.floor(remaining) - 0.5) < 1e-7) return Math.round(remaining / 2) * 2;
  return Math.round(remaining);
}

export function createDefense({ maxHp = 2500, startHp = null, startShield = 0 } = {}) {
  const state = {
    selfHp: clamp(startHp ?? maxHp, 1, maxHp),
    shieldLeft: startShield,
    shieldGain: 0,
    shieldSpent: 0,
    blocked: 0,
    incomingDamage: 0,
    rawHeal: 0,
    lifesteal: 0,
    regenHeal: 0,
    effectiveRegen: 0,
    effectiveHeal: 0,
    overheal: 0,
    defense: 0,
  };
  function addShield(amount) {
    state.shieldGain += amount;
    state.shieldLeft += amount;
    state.defense += amount;
  }
  function restore(amount, regen = false, base = amount) {
    const missing = maxHp - state.selfHp;
    // Cap normal and critical heals separately before taking their weighted average.
    const extra = amount > base ? (amount - base) * clamp((missing - base) / base, 0, 1) : 0;
    const actual = Math.min(base, missing) + extra;
    state.selfHp += actual;
    state.rawHeal += amount;
    if (regen) {
      state.regenHeal += amount;
      state.effectiveRegen += actual;
    }
    state.effectiveHeal += actual;
    state.overheal += amount - actual;
    state.defense += actual;
    return actual;
  }
  function takeDamage(kind, amount) {
    const { blocked, spent } = absorb(state.shieldLeft, kind, amount);
    state.shieldLeft -= spent;
    state.shieldSpent += spent;
    state.blocked += blocked;
    state.incomingDamage += amount;
    const loss = Math.min(state.selfHp, amount - blocked);
    state.selfHp -= loss;
    return loss;
  }
  return { state, addShield, restore, takeDamage };
}

export function openingBoard(pieces, settings = {}) {
  const slots = pieces.map((input, i) => {
    const base = panel(input);
    const rule = enchantRule(input.item, input.enchant, input.tier);
    return {
      ...input,
      ...base,
      rule,
      i,
      lifesteal: input.item.id === 'vampire-squid',
      tags: new Set([
        ...input.item.tags.map((t) => t.toLowerCase()),
        ...(settings.extraTags?.[i] ?? []).map((t) => t.toLowerCase()),
        ...(rule?.tags ?? []).map((t) => t.toLowerCase()),
        ['', 'small', 'medium', 'large'][input.item.size],
      ]),
      kinds: new Set(
        attributes.filter(
          (k) =>
            base[k] > 0 ||
            rule?.scale?.[0] === k ||
            base.effects.some((e) => e[3].split(',').includes(k) && !e[1].includes('gain')),
        ),
      ),
      handled: new Set(),
      reactions: [],
      omitted: [],
      flying: false,
      haste: 0,
      progress: 0,
      uses: 0,
      ready: 0,
      destroyed: false,
      contribution: { damage: 0, burn: 0, poison: 0 },
      defense: { shieldGain: 0, effectiveHeal: 0, overheal: 0 },
      regenRate: 0,
      dots: { burn: 0, poison: 0 },
    };
  });
  // Gaps break adjacency, but never count as items or receive effects.
  const all = slots.filter((p) => !p.item.gap);
  if (all.length) all[0].leftmost = true;
  if (all.length) all.at(-1).rightmost = true;
  for (const p of all) {
    compile(p, all);
    if (p.purchase && settings.startGold == null) p.omitted.push('未记录开战金币，未模拟巨龙牙的开场加成');
    if (
      settings.opponentSmallCount == null &&
      (p.actions.some((a) => a.op === 'destroySmall') || p.reactions.some((r) => r.op.op === 'destroySmall'))
    )
      p.omitted.push('未记录对手的小型物品数量，未模拟摧毁敌方物品');
    if (!settings.opponentUses && p.reactions.some((r) => r.trigger[0] === 'opponentUse'))
      p.omitted.push('缺少对手使用物品的时间，未触发对应效果');
  }
  const passiveSkills = compileSkills(settings.skills ?? [], all, settings.maxHp ?? 2500);
  // Scale from the final opening panel. Recorded enchant values already include
  // skill bonuses, so later changes are relative to this opening value.
  for (const p of all) {
    if (!p.rule?.scale) continue;
    const [to, from, ratio] = p.rule.scale;
    p.openingScale = Math.round(p[from] * ratio);
    if (!(to in p.edits)) p[to] += p.openingScale - Math.round(panel(p)[from] * ratio);
  }
  // A hand-entered damage value already includes the opening Crit Chance.
  for (const p of all) {
    if (p.actions.some((a) => a.from === 'crit')) p.openingCrit = 'damage' in p.edits ? p.crit : 0;
  }
  return { all, passiveSkills };
}

export function simulate(pieces, settings = {}) {
  const {
    seconds = 30,
    hp = 2500,
    mode = 'avg',
    incoming = 0,
    burnPerSec = 0,
    poisonPerSec = 0,
    startRegen = 0,
  } = settings;
  let shield = settings.shield ?? 0;
  const { state, addShield, restore, takeDamage } = createDefense(settings);
  const { all, passiveSkills } = openingBoard(pieces, settings);
  // Optional priority resolves simultaneous readiness only. Adjacency stays in board order.
  const order = settings.tieOrder;
  const turn = order ? all.toSorted((a, b) => order.indexOf(a.i) - order.indexOf(b.i)) : all;
  const flightCrit = all.reduce((sum, q) => sum + (q.flightCrit ?? 0), 0);
  const flightReduction = all.reduce((sum, q) => sum + (q.flightReduction ?? 0), 0);
  const replayTiming =
    settings.replayTiming ??
    (all.some((p) => p.redirectControl || p.freezeReduction || p.item.id === 'dooltron-mainframe') ||
      passiveSkills.some((s) => s.reduction || s.reactions.length));
  const listeners = [...all, ...passiveSkills];
  const rageSkill = passiveSkills.find((s) => s.reduction);
  const healthBonus = passiveSkills.find((s) => s.aboveHalf);
  let aboveHalf = true;
  function updateHealthBonus() {
    if (!healthBonus) return;
    const active = state.selfHp > (settings.maxHp ?? 2500) / 2;
    if (active === aboveHalf) return;
    aboveHalf = active;
    for (const p of all)
      if (has(p, 'damage'))
        p.damage += (active ? 1 : -1) * healthBonus.aboveHalf * (p.rule?.multiply?.damage ?? 1);
    record(healthBonus, active ? '恢复半血以上加成' : '失去半血以上加成', healthBonus.aboveHalf);
  }
  let rage = 0,
    enragedUntil = 0;
  const rageReady = [0, 0, 0, 0];
  const duration = Math.round(clamp(seconds, 1, 120) * ticks);
  const queue = Array.from({ length: duration + 1 }, () => []);
  const afterActions = Array.from({ length: duration + 1 }, () => []);
  const log = [],
    points = [];
  const sum = { damage: 0, burn: 0, poison: 0 };
  const enemyDots = { burn: 0, poison: settings.targetStartPoison ?? 0 };
  let enemySmall = settings.opponentSmallCount ?? 0;
  let now = 0,
    kill = null,
    tempo = passiveSkills.reduce((sum, s) => sum + (s.openingTempo ?? 0), 0),
    death = null,
    ownBurn = 0,
    targetSelfBurn = 0,
    targetSelfPoison = 0,
    ownPoison = settings.startPoison ?? 0,
    regenRate = startRegen,
    absorbed = 0,
    targetHp = hp,
    targetMaxHp = hp,
    targetHeal = 0,
    targetOverheal = 0,
    seed = settings.seed ?? 54321;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  let deathSave = settings.deathSave ?? 0,
    savedAt = null;
  const incomingByFrame = new Map();
  // A target can be both Frozen and Slowed. Only a replay knows the overlapping timers.
  const haze = passiveSkills.find((s) => s.item.id === 'fairy-haze');
  if (haze && settings.controlCounts) {
    const bonus = Number(haze.item.levels[haze.tier][0][0].match(/\d+/)[0]);
    haze.status = '按回放中的冻结和减速数量计算再生';
    haze.regenRate = 0;
    for (const [frame, count] of settings.controlCounts) {
      queue[frame]?.push(() => {
        regenRate += count * bonus - haze.regenRate;
        haze.regenRate = count * bonus;
      });
    }
  }
  for (const [frame, kind, amount, after] of settings.incomingEvents ?? []) {
    if (kind === 'burnStacks' || kind === 'poisonStacks') {
      queue[frame]?.push(() => {
        if (kind === 'burnStacks') ownBurn += amount;
        else ownPoison += amount;
      });
      continue;
    }
    // Some simultaneous hits resolve after the player's actions, including newly granted shield.
    if (after) {
      afterActions[frame]?.push(() => receive(kind, amount));
      continue;
    }
    if (!incomingByFrame.has(frame)) incomingByFrame.set(frame, []);
    incomingByFrame.get(frame).push([kind, amount]);
  }
  const stacks = (k) => listeners.reduce((a, p) => a + p.dots[k], enemyDots[k]);
  function record(p, what, amount = 0, loss = 0, detail = '', targets = 0) {
    log.push({
      t: now / ticks,
      i: p?.i ?? -1,
      name: p?.item.name || '状态结算',
      what,
      amount,
      loss,
      detail,
      targets,
    });
  }
  function hit(p, k, value) {
    const { blocked, spent } = absorb(shield, k, value);
    shield -= spent;
    absorbed += blocked;
    sum[k] += value;
    if (p) p.contribution[k] += value;
    record(p, labels[k], value, value - blocked);
    const before = targetHp;
    targetHp -= value - blocked;
    if (before >= targetMaxHp / 2 && targetHp < targetMaxHp / 2 && targetHp > 0)
      emit('opponentBelowHalf', null);
    // Lifesteal restores unblocked damage without a separate Heal trigger.
    if (p?.lifesteal && k === 'damage' && value > blocked) {
      const amount = value - blocked;
      state.lifesteal += amount;
      const actual = restore(amount);
      p.defense.effectiveHeal += actual;
      p.defense.overheal += amount - actual;
      record(p, '吸血', amount, actual, 'heal');
    }
  }
  function opponentRestore(kind, amount) {
    if (kind === 'maxHp') {
      targetMaxHp += amount;
      targetHp += amount;
      return;
    }
    if (kind === 'burnStacks' || kind === 'poisonStacks') {
      enemyDots[kind === 'burnStacks' ? 'burn' : 'poison'] += amount;
      return;
    }
    if (kind === 'shield') {
      shield += amount;
      return;
    }
    const actual = Math.min(amount, targetMaxHp - targetHp);
    targetHp += actual;
    targetHeal += actual;
    targetOverheal += amount - actual;
    if (kind !== 'heal') return;
    for (const k of ['burn', 'poison']) {
      const total = stacks(k);
      if (total > 0) {
        const factor = afterCleanse(total, amount) / total;
        for (const q of listeners) q.dots[k] *= factor;
        enemyDots[k] *= factor;
      }
    }
  }
  function tickStatus(k) {
    const total = stacks(k);
    // With shield up, a single stack cannot spend shield and stays until the next tick.
    if (total <= 1e-7 || (k === 'burn' && shield > 0 && Math.abs(total - 1) < 1e-7)) return;
    // Self-poison bypasses shield and never belongs to the attacking board.
    if (k === 'poison' && enemyDots.poison) {
      targetHp -= enemyDots.poison;
      targetSelfPoison += enemyDots.poison;
      record(null, '对手自毒', enemyDots.poison, enemyDots.poison);
      if (total > enemyDots.poison) hit(null, k, total - enemyDots.poison);
    } else {
      hit(null, k, total);
      if (k === 'burn') {
        targetSelfBurn += enemyDots.burn;
        sum.burn -= enemyDots.burn;
      }
    }
    const remain = k === 'burn' ? afterBurn(total) : total;
    enemyDots[k] *= remain / total;
    for (const p of listeners) {
      p.contribution[k] += p.dots[k];
      p.dots[k] *= remain / total;
    }
  }
  function heal(p, amount, base) {
    const actual = restore(amount, !p, base);
    if (p) {
      p.defense.effectiveHeal += actual;
      p.defense.overheal += amount - actual;
      // Heal triggers and cleansing still apply when the health bar is full.
      ownBurn = afterCleanse(ownBurn, amount);
      ownPoison = afterCleanse(ownPoison, amount);
    } else {
      for (const q of listeners) {
        if (!q.regenRate) continue;
        const share = q.regenRate / amount;
        q.defense.effectiveHeal += actual * share;
        q.defense.overheal += (amount - actual) * share;
      }
    }
    record(p, p ? '治疗' : '再生回血', amount, actual, 'heal');
  }
  function receive(kind, amount) {
    if (!amount || death !== null) return;
    const half = (settings.maxHp ?? 2500) / 2;
    const before = state.selfHp;
    const loss = takeDamage(kind, amount);
    if (before >= half && state.selfHp < half && state.selfHp > 0) emit('belowHalf', null);
    record(null, `受到${labels[kind]}`, amount, loss, 'incoming');
    if (state.selfHp <= 1e-7) {
      state.selfHp = 0;
      death = now / ticks;
      record(null, '我方倒下');
    }
  }
  function tickDefense() {
    for (const [kind, amount] of incomingByFrame.get(now) ?? []) receive(kind, amount);
    if (now % 10 === 0 && !(state.shieldLeft > 0 && ownBurn === 1)) {
      receive('burn', ownBurn);
      ownBurn = afterBurn(ownBurn);
    }
    if (now % ticks !== 0) return;
    receive('poison', ownPoison);
    receive('damage', incoming);
    if (death !== null) return;
    if (regenRate > 0) heal(null, regenRate);
    ownBurn += burnPerSec;
    ownPoison += poisonPerSec;
  }
  function enrage(on) {
    for (const p of all) {
      if (!p.cd) continue;
      if (on) {
        p.beforeRage = p.cd;
        p.cd = Math.max(1, p.cd - p.item.levels[p.tier].cd * rageSkill.reduction);
        p.slow = 0;
        queue[now + 1]?.push(() => {
          // The next cooldown step still resolves the frozen frame before the cleanse.
          if (p.freeze > 0) p.freeze = 1;
          if (p.enrageFreeze) for (const a of p.actions) if (a.op === 'freeze') a.count++;
        });
      } else p.cd = p.beforeRage;
    }
    record(rageSkill, on ? '进入暴怒' : '暴怒结束');
    if (!on) return;
    enragedUntil = now + 5 * ticks;
    const enchant = passiveSkills.find((s) => s.item.id === 'hallucinations');
    if (enchant && !enchant.uses && all.some((q) => q.i === enchant.shiny))
      queue[now + 1]?.push(() => {
        const q = all.find((item) => item.i === enchant.shiny);
        q.multi++;
        enchant.uses++;
        record(enchant, `${q.item.name} 获得闪亮`);
      });
  }
  function gainRage(size) {
    const when = Math.max(now + 1, rageReady[size]);
    rageReady[size] = when + 5;
    queue[when]?.push(() => {
      rageSkill.events++;
      if (now < enragedUntil) return;
      rage += size * rageSkill.ragePerSize;
      if (rage >= 100) {
        rage = 0;
        rageSkill.uses++;
        enrage(true);
      }
    });
  }
  function emit(event, source, target) {
    if (event === 'use' && rageSkill) gainRage(source.item.size);
    for (const p of listeners)
      if (!p.destroyed)
        for (const r of p.reactions) {
          const [events, match] = r.trigger;
          if (!events.split(' ').includes(event) || !match(p, source, target, event)) continue;
          // A destruction buff lands before the attack. A forced use lands two frames later.
          if (event === 'destroy' && r.op.op === 'gain') {
            apply(p, r.op, 1, source, true);
            continue;
          }
          if (event === 'destroy' && r.op.op === 'use') {
            queue[now + 2]?.push(() => activate(p, true));
            continue;
          }
          if (r.every && (++p.events % r.every !== 0 || p.events > r.limit)) continue;
          const deferred =
            r.deferred ||
            (r.every && event !== 'start') ||
            event === 'opponentUse' ||
            (replayTiming && event === 'use' && ['alpha-ray', 'gamma-ray'].includes(p.item.id)) ||
            (replayTiming && event === 'burn' && ['smoke-detector', 'chaff'].includes(p.item.id)) ||
            (replayTiming && ['dooltron-mainframe', 'monitor-lizard', 'yeti-crab'].includes(p.item.id)) ||
            (event === 'crit' && (replayTiming || r.op.op === 'slow' || r.op.op === 'freeze')) ||
            (replayTiming && event === 'damage') ||
            (replayTiming &&
              !r.once &&
              ['use', 'destroy', 'slow', 'shield', 'poison'].includes(event) &&
              (r.afterUse ||
                r.op.op === 'charge' ||
                r.op.actions?.some((a) => a.op === 'charge') ||
                r.op.op === 'reload'));
          const when = Math.max(now + (deferred ? 1 : 0), r.ready);
          if (when > duration) continue;
          r.ready = r.once ? Infinity : when + 5;
          const resolve = () => {
            if (p.destroyed && event !== 'destroy') return;
            if (r.afterUse) p.flightProcs = (p.flightProcs ?? 0) + 1;
            if (r.passive) p.passiveUses = (p.passiveUses ?? 0) + 1;
            const crit = r.passive && settings.passiveCrits?.[p.item.id]?.includes(p.passiveUses);
            apply(p, r.op, crit ? 2 : 1, r.onTarget ? target : source, true);
          };
          // Passive skill bonuses land after attacks already due on this frame.
          const afterUse =
            r.passive ||
            r.op.op === 'doubleDamage' ||
            (replayTiming && ['gamma-ray', 'yeti-crab'].includes(p.item.id)) ||
            r.afterUse ||
            (p.i < 0 && p.item.id !== 'trained' && ['gain', 'pair'].includes(r.op.op));
          queue[when].push(afterUse ? () => queue[now].push(resolve) : resolve);
        }
  }
  function reduceCooldown(q, percent) {
    if (!q.cd || !percent) return;
    const change = () => {
      const base = q.item.levels[q.tier].cd || q.cd;
      // Whole percentage bonuses stack on the base cooldown, in milliseconds.
      const ratio = Math.round((q.cd / base) * 100) - percent;
      q.cd = Math.max(1, Math.trunc(Math.fround(ratio / 100) * base * 1000) / 1000);
    };
    if (replayTiming) queue[now + 1]?.push(change);
    else change();
  }
  function apply(p, a, factor, source, reaction = false) {
    const k = a.op;
    if (a.tempo) {
      if (tempo < a.tempo) return;
      tempo -= a.tempo;
    }
    if (k === 'pair') {
      const before = p.uses;
      for (const op of a.actions) apply(p, op, factor, source, reaction);
      if (p.i < 0 && p.uses > before) p.uses = before + 1;
    } else if (k === 'destroySmall') {
      if (a.used || enemySmall <= 0) return;
      a.used = true;
      enemySmall--;
      record(p, '摧毁敌方小型物品');
      emit('destroy', null);
    } else if (k === 'repairSmall') {
      for (const q of all.filter((q) => q.destroyed && q.item.size === 1).slice(0, a.count)) {
        record(p, `修复 ${q.item.name}`);
        emit('repair', p, q);
        queue[now + 1]?.push(() => {
          q.destroyed = false;
          q.progress = 0;
        });
      }
    } else if (k === 'useCores') {
      for (const q of all) if (q.item.size === 2 && has(q, 'core')) activate(q);
    } else if (k === 'doubleDamage') {
      p.damage *= 2;
      record(p, '直伤翻倍', p.damage);
    } else if (k === 'flatCooldown') {
      // Flat reductions apply before the opening percentage modifier, with a one second floor.
      const base = p.item.levels[p.tier].cd;
      p.flatReduction = (p.flatReduction ?? 0) + a.amount;
      p.openingCd ??= p.cd;
      const next = Math.max(1, Math.floor((p.openingCd * 1000 * (base - p.flatReduction)) / base) / 1000);
      if (replayTiming)
        queue[now + 1]?.push(() => {
          p.cd = next;
        });
      else p.cd = next;
    } else if (attributes.includes(k)) {
      if (p.i < 0) p.uses++;
      let n = p[k];
      if (p.rule?.scale?.[0] === k) {
        const [, from, ratio] = p.rule.scale;
        n += Math.round(p[from] * ratio) - p.openingScale;
      } else if (k === 'poison' && ['armored-core', 'party-float'].includes(p.item.id) && n > 0) {
        // Preserve any flat bonus on the opening panel while Toxic tracks shield growth.
        n += Math.round(p.shield / 10) - Math.round(panel(p).shield / 10);
      }
      if (a.factor && p.rule?.scale?.[0] !== k) {
        const bonus = k in p.edits ? n - Math.round(panel(p).damage * a.factor) : 0;
        n = Math.round(p.damage * a.factor) + bonus;
      }
      if (!(k in p.edits)) {
        if (a.from === 'shield') n = state.shieldLeft;
        if (a.from === 'poison') n = stacks('poison') * a.multiplier;
        if (a.from === 'hp') n = targetMaxHp * a.multiplier;
      }
      if (a.from === 'crit') {
        // The opening panel can include flat bonuses, but its crit scaling keeps growing past 100%.
        n += (p.crit - p.openingCrit) * (p.rule?.multiply?.damage ?? 1);
      }
      if (a.from === 'regen') n += p.regen - a.openingRegen;
      // Tanky Anky reads the source panel when the queued reaction lands, before crit.
      if (a.from === 'sourceDamage') n += source.damage;
      const baseAmount = n;
      // Deadly doubles the bonus portion. A 100 hit crits for 300.
      n *= k === 'damage' && p.doubleCritDamage ? 1 + 2 * (factor - 1) : factor;
      if (n > 0) {
        if (k === 'damage') hit(p, k, n);
        else if (k === 'heal') heal(p, n, baseAmount);
        else {
          if (k === 'shield') {
            addShield(n);
            p.defense.shieldGain += n;
          }
          if (k === 'regen') {
            p.regenRate += n;
            regenRate += n;
          }
          if (k === 'burn' || k === 'poison') p.dots[k] += n;
          if (k === 'poison') p.appliedPoison = (p.appliedPoison ?? 0) + n;
          if (k === 'burn') p.appliedBurn = (p.appliedBurn ?? 0) + n;
          if (a.both && k === 'burn') ownBurn += n;
          if (a.both && k === 'poison') ownPoison += n;
          record(p, `施加${labels[k]}`, n);
        }
        emit(k, p);
        if (a.both && (k === 'burn' || k === 'poison')) emit(k, p);
      }
    } else if (k === 'delay') {
      if (p.i < 0) p.uses++;
      record(p, '延长敌方冷却（秒）', a.amount);
    } else if (k === 'slow' || k === 'freeze') {
      if (p.i < 0) p.uses++;
      const friendly = a.friendly
        ? all.filter((q) => !q.destroyed && !q.rule?.immune && Math.abs(q.i - p.i) <= 1)
        : null;
      const count = friendly?.length ?? (a.allEnemies ? (settings.opponentItemCount ?? 1) : a.count);
      const key = k === 'freeze' ? 'freezeCount' : 'slowCount';
      p[key] = (p[key] ?? 0) + count;
      if (friendly) {
        for (const q of friendly) {
          const frames = controlFrames(q, 'freeze', a.amount * ticks);
          record(p, `冻结 ${q.item.name}（秒）`, frames / ticks);
          queue[now + 1]?.push(() => {
            q.freeze = (q.freeze ?? 0) + frames;
          });
          emit('freeze', p, q);
        }
      } else {
        record(p, k === 'freeze' ? '冻结（秒）' : '减速（秒）', a.amount, 0, '', count > 1 ? count : 0);
        for (let i = 0; i < count; i++) emit(k, p);
      }
    } else if (k === 'use') activate(p);
    else if (k === 'reload') {
      const cap = panel(p).ammo;
      // A cooldown reduced to zero spends its ammo before the queued use.
      if (
        replayTiming &&
        cap > 0 &&
        p.ammo === cap &&
        p.progress >= p.cd &&
        p.cd > 0 &&
        p.reloadReserved !== now
      ) {
        p.reloadReserved = now;
        record(p, '装填弹药', 1);
        return;
      }
      if (cap !== null && p.ammo < cap) {
        const gain = Math.min(cap - p.ammo, a.amount ?? cap);
        p.ammo += gain;
        record(p, '装填弹药', gain);
      }
    } else if (a.sel) {
      let matches = a
        .sel(p, all, source)
        .filter((q) => !q.destroyed && (k === 'gain' || (k === 'fly' ? !q.flying : q.cd > 0)));
      if (p.i < 0) {
        if (k === 'gain' && a.stat !== 'crit') matches = matches.filter((q) => q.kinds.has(a.stat));
        if (!matches.length) return;
        if (a.count === 1 && matches.length > 1) {
          const slot = settings.skillTargets?.[p.item.id]?.[p.uses];
          matches = [matches.find((q) => q.i === slot) ?? matches[Math.floor(random() * matches.length)]];
        }
        p.uses++;
        if (k === 'gain') {
          const multiplier = matches.length === 1 ? (matches[0].rule?.multiply?.[a.stat] ?? 1) : 1;
          record(
            p,
            `${matches.map((q) => q.item.name).join('、')} · ${labels[a.stat]}增加`,
            a.amount * multiplier,
          );
        }
      } else if (p.item.id === 'alpha-ray' && k === 'gain') {
        record(p, '武器直伤增加（基础）', a.amount);
      }
      if (p.i >= 0 && (k === 'charge' || k === 'haste') && a.count === 1 && matches.length > 1) {
        const index = reaction && k === 'haste' ? (p.hasteCount ?? 0) : p.uses - 1;
        const slot = settings.itemTargets?.[p.item.id]?.[index];
        matches = [matches.find((q) => q.i === slot) ?? matches[Math.floor(random() * matches.length)]];
      }
      if (k === 'fly' && matches.length > 1) {
        const order = settings.flyingOrder;
        if (order) matches.sort((a, b) => order.indexOf(a.i) - order.indexOf(b.i));
        else
          for (let j = matches.length - 1; j > 0; j--) {
            const i = Math.floor(random() * (j + 1));
            [matches[i], matches[j]] = [matches[j], matches[i]];
          }
        matches = matches.slice(0, a.count);
      }
      if (a.single) {
        matches = matches.filter((q) =>
          a.stat === 'crit' ? q.actions.some((op) => attributes.includes(op.op)) : q.kinds.has(a.stat),
        );
        if (matches.length > 1 && (mode !== 'avg' || a.reload))
          matches = [matches[Math.floor(random() * matches.length)]];
      }
      if (matches.length > a.count) matches.sort((l, r) => l.i - r.i);
      for (const q of matches.slice(0, a.count)) {
        const seconds =
          k === 'haste'
            ? (settings.hasteSeconds?.[p.i] ?? a.amount)
            : a.half
              ? q.cd / 2
              : p.rageCharge && now < enragedUntil
                ? 2 * a.amount
                : a.amount;
        if (k === 'gain') {
          if (a.stat === 'crit' || q.kinds.has(a.stat))
            q[a.stat] += (a.amount * (q.rule?.multiply?.[a.stat] ?? 1)) / (a.single ? matches.length : 1);
          if (a.reload) q.ammo = panel(q).ammo;
        } else if (k === 'reduceCd') {
          reduceCooldown(q, a.amount);
          record(p, `缩短冷却 ${q.item.name}（%）`, a.amount);
        } else if (k === 'charge') {
          if (a.reload) {
            const ammo = panel(q).ammo;
            if (ammo > q.ammo) record(p, '装填弹药', ammo - q.ammo);
            q.ammo = ammo;
          }
          const amount = seconds;
          if (replayTiming) {
            q.charges ??= [];
            // Active charges resolve before queued passives on the same frame.
            if (reaction) q.charges.push(amount);
            else q.charges.unshift(amount);
          } else {
            q.progress += amount;
            if (!(reaction && p.i < 0) && q.progress + 1e-7 >= q.cd && now >= q.ready && q.ammo !== 0)
              activate(q);
          }
        } else if (k === 'haste') {
          p.hasteCount = (p.hasteCount ?? 0) + 1;
          const grant = () => {
            q.haste += Math.round(seconds * ticks) - (replayTiming && !q.haste ? 1 : 0);
          };
          // Opening Haste already ticks down on the first frame of a replay.
          if (replayTiming && !now) q.haste += Math.round(seconds * ticks) - 1;
          else if (replayTiming) queue[now + 1]?.push(grant);
          else grant();
          emit('haste', p, q);
        } else if (k === 'fly') {
          q.flying = true;
          q.crit += flightCrit;
          reduceCooldown(q, flightReduction);
          record(p, `${q.item.name} 开始飞行`);
          emit('fly', p, q);
        }
        if (k === 'charge' || k === 'haste')
          record(p, `${(k === 'charge' ? '充能 ' : '加速 ') + q.item.name}（秒）`, seconds);
      }
    }
    if ((k === 'destroy' || a.destroy) && !p.rule?.immune) {
      emit('destroy', p);
      p.destroyed = true;
    }
  }
  function use(p) {
    if (p.destroyed) return;
    p.uses++;
    const chance = clamp(p.crit, 0, 100) / 100;
    const recorded = settings.criticalUses?.[p.i];
    const crit = recorded
      ? recorded.includes(p.uses)
      : mode === 'seeded'
        ? random() < chance
        : mode === 'avg' && chance >= 1;
    const factor = !recorded && mode === 'avg' ? 1 + chance : crit ? 2 : 1;
    // Keep damage probability-weighted. Approximate discrete reactions by rounding
    // each item's cumulative expected critical count, including changes mid-fight.
    let expectedProc = false;
    if (!recorded && mode === 'avg' && chance > 0 && chance < 1) {
      p.critCarry = (p.critCarry ?? 0.5) + chance;
      if (p.critCarry >= 1 - 1e-9) {
        p.critCarry -= 1;
        expectedProc = true;
      }
    }
    record(p, crit ? '使用 · 暴击' : expectedProc ? '使用 · 预计触发暴击联动' : '使用');
    for (const a of p.actions) apply(p, a, factor, p);
    if (p.halve && p.uses === 1) p.cd = Math.max(1, p.cd / 2);
    emit('use', p);
    if (crit || expectedProc) emit('crit', p);
  }
  function activate(p, forced = false) {
    if (p.ammo === 0 || p.destroyed || p.cd <= 0 || (!forced && !replayTiming && p.ready > now)) return;
    // The opening multicast already includes the starting ammo. Sample before spending this round.
    const delta = p.multiAmmo == null ? 0 : p.ammo - p.multiAmmo;
    if (p.ammo !== null && p.reloadReserved !== now - 1) p.ammo--;
    p.reloadReserved = undefined;
    if (!forced) p.progress = 0;
    const count = clamp(Math.round(p.multi + delta), 1, 20);
    const first = Math.max(p.ready, now);
    p.ready = first + count * 5;
    for (let j = 0; j < count; j++) queue[first + 5 * j]?.push(() => use(p));
  }
  function controlFrames(q, status, length) {
    const reduction = (q.controlReduction ?? 0) + (status === 'freeze' ? (q.freezeReduction ?? 0) : 0);
    return Math.max(0, Math.round(length * (1 - reduction)));
  }
  const redirect = all.find((p) => p.redirectControl);
  for (const [status, events] of [
    ['slow', settings.slows],
    ['freeze', settings.freezes],
  ]) {
    for (const [frame, index, length] of events ?? []) {
      const q = redirect ?? all.find((item) => item.i === index);
      if (!q || q.rule?.immune) continue;
      if (status === 'freeze' && length > 0) queue[frame]?.push(() => emit('incomingFreeze', null, q));
      queue[frame + 1]?.push(() => {
        q[status] = (q[status] ?? 0) + (settings.recordedControl ? length : controlFrames(q, status, length));
      });
    }
  }
  for (const [frame, index, event] of settings.itemEvents ?? []) {
    const q = all.find((item) => item.i === index);
    if (q && (event === 'repair' || event === 'transform')) queue[frame]?.push(() => emit(event, null, q));
  }
  for (const frame of settings.opponentUses ?? []) queue[frame]?.push(() => emit('opponentUse', null));
  for (const [frame, kind, amount, after] of settings.opponentEvents ?? []) {
    const handle = () => opponentRestore(kind, amount);
    (after ? afterActions : queue)[frame]?.push(handle);
  }
  // Permanent bonuses from earlier fights are already in the opening panel.
  let gold = settings.startGold ?? 0;
  for (const p of all) {
    if (!p.purchase || gold < p.purchase.cost) continue;
    gold -= p.purchase.cost;
    apply(p, { op: 'gain', stat: 'damage', amount: p.purchase.damage, sel: () => all }, 1, p);
    record(p, '开场武器直伤增加（基础）', p.purchase.damage);
  }
  emit('start', null);
  if (enemyDots.poison) tickStatus('poison');
  if (ownPoison) {
    receive('poison', ownPoison);
    if (regenRate && death === null) heal(null, regenRate);
  }
  for (; now <= duration; now++) {
    // The replay grants base Tempo on frame 19 and every 21 frames thereafter.
    if (now % (ticks + 1) === ticks - 1) tempo++;
    if (now && death === null) {
      if (now % 10 === 0) tickStatus('burn');
      if (now % 20 === 0) tickStatus('poison');
      tickDefense();
    }
    if (now && death === null) {
      // A shield gained on frame N changes cooldown on N+1, with use possible from N+2.
      const shielded = (points.at(replayTiming ? -2 : -1)?.shieldLeft ?? settings.startShield ?? 0) > 0;
      for (const p of turn) {
        if (p.destroyed || !p.cd) continue;
        const cd = p.shieldReduction && shielded ? Math.max(1, p.cd - p.shieldReduction) : p.cd;
        if (p.slow > 0) p.slow--;
        const frozen = p.freeze > 0;
        const rate = frozen ? 0 : (p.haste > 0 ? 2 : 1) * (p.slow > 0 ? 0.5 : 1);
        if (p.freeze > 0) p.freeze--;
        p.progress += Math.min(rate, cd) / ticks;
        if (p.haste > 0) p.haste--;
        if (!frozen && p.progress + 1e-7 >= cd) activate(p);
        // A natural cooldown can finish before the charges arriving on the same tick.
        if (p.charges?.length) {
          for (const charge of p.charges) {
            if (frozen) p.progress = Math.min(cd, p.progress + charge);
            else {
              p.progress += charge;
              if (p.progress + 1e-7 >= cd) activate(p);
            }
          }
          p.charges.length = 0;
        }
      }
    }
    if (death === null) {
      updateHealthBonus();
      for (const fn of queue[now]) {
        if (death !== null) break;
        fn();
        updateHealthBonus();
      }
      for (const fn of afterActions[now]) fn();
    } else if (death === now / ticks) {
      for (const [frame, kind, amount] of settings.opponentEvents ?? [])
        if (frame === now && kind === 'regen') opponentRestore(kind, amount);
    }
    if (enragedUntil && now === enragedUntil) enrage(false);
    if (deathSave > 0 && targetHp <= 1e-7) {
      savedAt = now / ticks;
      targetHp = 0;
      opponentRestore('heal', deathSave);
      deathSave = 0;
    }
    if (kill === null && targetHp <= 1e-7) kill = now / ticks;
    points.push({
      t: now / ticks,
      ...sum,
      total: sum.damage + sum.burn + sum.poison,
      absorbed,
      targetHp,
      targetMaxHp,
      targetSelfBurn,
      targetSelfPoison,
      targetShield: shield,
      targetHeal,
      targetOverheal,
      ...state,
      regenRate,
      ownBurn,
      ownPoison,
    });
  }
  if (rageSkill) rageSkill.rage = rage;
  return { points, log, kill, death, savedAt, all, skills: passiveSkills, last: points.at(-1) };
}
