import assert from 'node:assert/strict';
import { test } from 'node:test';
import { manual, piece, simulate, skillIndex } from '../src/engine.mjs';
import { scanner } from '../src/scanner.mjs';
import battle from './fixtures/skill-fight.json' with { type: 'json' };
import { lineup as replayLineup } from './replay.mjs';

const lineup = replayLineup(battle);
function replay(...off) {
  return simulate(lineup, { ...battle.cfg, skills: battle.cfg.skills.filter(([id]) => !off.includes(id)) });
}
const skill = (r, id) => r.skills.find((s) => s.item.id === id);
const times = (r, id) => r.log.filter((e) => e.i === skill(r, id).i).map((e) => e.t);

test('observed crit ordinals, slow windows and random choices reproduce all 64 uses without supplying their timings', () => {
  const r = replay();
  for (const [i, expected] of battle.uses.entries()) {
    assert.deepEqual(
      r.log.filter((e) => e.i === i && e.what.startsWith('使用')).map((e) => Math.round(e.t * 20)),
      expected,
    );
  }
  assert.equal(r.last.damage, 651);
  assert.equal(r.last.shieldGain, 30898);
  assert.equal(r.last.regenRate, 244);
  assert.equal(r.last.poison, 10626);
  assert.equal(r.last.targetHp, -904);
  assert.equal(r.last.targetShield, 2388);
  assert.equal(r.last.targetHeal, 2661);
  assert.equal(r.last.targetOverheal, 1212);
  assert.equal(r.kill, 13);
  assert.equal(r.points[259].targetHp, 1923);
});
test('count per target, separate pending charges at the final frame and respect the replay targets', () => {
  const r = replay();
  const armor = skill(r, 'electrified-hull'),
    finesse = skill(r, 'finesse-shield');
  assert.deepEqual([armor.events, armor.uses, finesse.events, finesse.uses], [26, 5, 32, 7]);
  assert.deepEqual(times(r, 'electrified-hull'), [5.15, 7.1, 9.45, 10.95, 12.45]);
  assert.deepEqual(times(r, 'finesse-shield'), [4.8, 6.95, 7.95, 9.8, 10.65, 11.55, 12.3]);
  assert.equal(r.log.filter((e) => e.i === armor.i && e.what.includes('装甲核心')).length, 1);
  assert.equal(r.log.filter((e) => e.i === finesse.i && e.what.includes('装甲核心')).length, 7);
  assert.equal(skill(r, 'defensive-stance').uses, 6);
  assert.equal(skill(r, 'inspired-rage').events, 57);
  assert.deepEqual(times(r, 'hallucinations'), [6.9]);
  assert.equal(r.all[3].multi, 2);
});
test('removing a trigger changes the outcome while the hostile timeline is fixed', () => {
  const noHaste = replay('finesse-shield');
  assert.equal(noHaste.all[4].uses, 22);
  assert.equal(noHaste.last.targetHp, 1136);
  assert.equal(noHaste.kill, null);
  const noEnchant = replay('hallucinations');
  assert.equal(noEnchant.all[3].uses, 8);
  assert.equal(noEnchant.last.targetHp, 794);
  assert.equal(replay('inspired-rage').last.targetHp, 1190);
  assert.equal(replay('electrified-hull').last.targetHp, -358);
  assert.equal(replay('defensive-stance').last.shieldGain, 30493);
});
test('opening stats apply to base values only and fixed cooldown precision survives', () => {
  const cfg = { seconds: 1, skills: battle.cfg.skills };
  const r = simulate(lineup, cfg);
  assert.equal(r.all[0].crit, 12);
  assert.equal(r.all[0].damage, 93);
  assert.equal(r.all[3].cd, 3.68);
  assert.equal(r.all[4].cd, 4.399);
  const raw = simulate([piece(lineup[0].item, 'gold')], cfg);
  assert.equal(raw.all[0].crit, 12);
  assert.equal(raw.all[0].damage, lineup[0].item.levels.gold.damage + 25);
  assert.equal(skill(r, 'command-ship').status, '没有载具');
  assert.equal(skill(r, 'final-flame').status, '无适用目标');
});
test('no invented enchant target or unsupported note triggers', () => {
  const r = simulate(lineup, {
    ...battle.cfg,
    skills: [
      ['inspired-rage', 'diamond'],
      ['hallucinations', 'gold'],
      ['f-minor', 'diamond'],
    ],
  });
  assert.equal(skill(r, 'hallucinations').status, '随机附魔未指定');
  assert.equal(skill(r, 'f-minor').status, '未模拟');
  assert.equal(r.all[3].multi, 1);
});
test('healing at full and applying regen trigger Medic’s Wrath, regeneration ticks do not', () => {
  const r = simulate([piece(manual, 'bronze', { cd: 1, damage: 10, heal: 20, regen: 5, ammo: 1 })], {
    seconds: 4,
    startRegen: 2,
    skills: battle.enemySkills,
  });
  assert.equal(skill(r, 'medics-wrath').events, 2);
  assert.equal(skill(r, 'medics-wrath').uses, 2);
  assert.equal(r.all[0].damage, 30);
  assert.equal(r.last.effectiveHeal, 0);
  assert.ok(r.last.overheal > 0);
});
test('a skill can be identified independently of the item row and empty slots are ignored', () => {
  const ref = Uint8Array.from({ length: 192 }, (_, i) => (37 * i + 13 * (i >> 3)) % 256);
  const s = { ...skillIndex.get('finesse-shield'), ref: btoa(String.fromCharCode(...ref)) };
  const width = 1200,
    height = 650,
    u = 100;
  const data = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4;
      if (Math.abs(y - 320) < 10 && Math.abs(x - 600) < 292) data[i + 1] = 190;
      const dx = x - 315,
        dy = y - 366;
      const col = Math.floor((dx / (u * 0.267)) * 8 + 4),
        row = Math.floor((dy / (u * 0.267)) * 8 + 4);
      if (col >= 0 && col < 8 && row >= 0 && row < 8)
        data.set(ref.subarray((row * 8 + col) * 3, (row * 8 + col + 1) * 3), i);
      if (Math.hypot(dx, dy) >= 19 && Math.hypot(dx, dy) < 24) data.set([90, 210, 240], i);
    }
  const r = scanner([], [skillIndex.get('finesse-shield'), s])({ width, height, data }, 'player');
  assert.deepEqual(
    r.skills.map((x) => [x.item.id, x.tier]),
    [['finesse-shield', 'diamond']],
  );
});
