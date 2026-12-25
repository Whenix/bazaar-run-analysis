import bpp from '../assets/bpp.json' with { type: 'json' };

const enchantNames = {
  Toxic: '剧毒',
  Fiery: '炽焰',
  Obsidian: '黑曜石',
  Deadly: '致命',
  Shiny: '闪亮',
  Shielded: '护盾',
  Restorative: '回复',
  Mossy: '长青',
  Heavy: '沉重',
  Icy: '寒冰',
  Turbo: '疾速',
  Radiant: '辉耀',
  Golden: '黄金',
};
export const enchantName = (key) => enchantNames[key] ?? key;
export function enchantRule(item, key, tier) {
  if (!key || typeof key !== 'string' || !Object.hasOwn(item.enchants ?? {}, key)) return null;
  const index = item.enchants[key];
  const rule = bpp.rules[index];
  const tips = item.levels[tier]?.enchantTips?.[index];
  return tips ? { ...rule, tips } : (rule ?? null);
}

export function applyEnchant({ item, tier, edits, enchant }) {
  const base = item.levels[tier];
  const rule = enchantRule(item, enchant);
  if (!rule) return { ...base, ...edits };
  const values = { ...base };
  values.effects = base.variants?.[item.enchants[enchant]] ?? base.effects;
  for (const [k, n] of Object.entries(rule.add ?? {})) values[k] += n;
  for (const [k, n] of Object.entries(rule.multiply ?? {})) values[k] *= n;
  if (rule.scale) {
    const [to, from, ratio] = rule.scale;
    values[to] += Math.round((edits[from] ?? values[from]) * ratio);
  }
  values.crit = Math.min(values.crit, 100);
  // OCR and manual edits are final opening values, including any enchantment.
  return { ...values, ...edits };
}

// Reuse the event parser for enchantments. The BPP aura already provides the
// opening amount. During battle the engine applies changes to the source stat.
export function enchantEffects(p) {
  const r = p.rule;
  if (!r) return [];
  return r.tips.flatMap(([active, en, zh, kw]) => {
    const desc = `附魔 · ${enchantName(p.enchant)}　${zh || en}`;
    if (r.scale && /equal to/i.test(en)) {
      const [to] = r.scale;
      if (p.item.id === 'party-float' && to === 'poison') return [];
      const prefix = active ? '' : en.slice(0, en.lastIndexOf(', ') + 2);
      if (active || prefix.length > 1) {
        const action = to === 'damage' ? 'Deal 0 Damage' : `${to} 0`;
        return [[active, prefix + action, desc, to]];
      }
    }
    if (
      !active &&
      r.tips.length === 1 &&
      (r.immune ||
        r.multiply ||
        r.add?.multi ||
        r.add?.crit ||
        (r.modifiers && p.effects !== p.item.levels[p.tier].effects) ||
        en === 'This has double value')
    )
      return [];
    return [[active, en, desc, kw]];
  });
}
