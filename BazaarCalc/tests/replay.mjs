import assert from 'node:assert/strict';
import { simulate } from '../src/engine.mjs';
import { replayLineup as lineup } from '../src/run-import.mjs';

export { lineup };
export function play(fight, changes = {}) {
  return simulate(lineup(fight), { ...fight.cfg, ...changes });
}

// Expected activation frames and state changes are never passed to simulate().
export function checkReplay(fight, result) {
  for (const [i, frames] of fight.uses.entries()) {
    const uses = result.log.filter((e) => e.i === i && e.what.startsWith('使用'));
    assert.deepEqual(
      uses.map((e) => Math.round(e.t * 20)),
      frames,
      fight.pieces[i][0],
    );
  }
  const states = new Map(fight.states.map(([f, ...rest]) => [f, rest]));
  let expected = [fight.cfg.maxHp, 0, fight.cfg.hp, 0];
  assert.equal(result.points.length, fight.cfg.seconds * 20 + 1);
  for (const [frame, p] of result.points.entries()) {
    expected = states.get(frame) ?? expected;
    const [hp, shield, targetHp, targetShield = 0] = expected;
    const observed = [p.selfHp, p.shieldLeft, p.targetHp, p.targetShield];
    for (const [j, value] of [Math.max(0, hp), shield, targetHp, targetShield].entries())
      assert.ok(
        Math.abs(value - observed[j]) < 1e-6,
        `frame ${frame}, field ${j}: ${observed[j]} vs ${value}`,
      );
  }
}
