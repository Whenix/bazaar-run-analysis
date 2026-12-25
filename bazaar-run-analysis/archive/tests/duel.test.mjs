import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const context = { tierNames:{Silver:'白银',Gold:'黄金'}, esc:String,
  resultKey:f=>f.result, outcomes:{win:{label:'胜利'},loss:{label:'失败'},conflict:{label:'待核'}} };
runInNewContext(readFileSync(new URL('../assets/duel.js', import.meta.url), 'utf8'), context);

test('duplicate cards are tracked by instance across moves, upgrades, enchantments and stash transfers', () => {
  const a={id:'a',tid:'tool',name:'工具',slot:0,tier:'Silver',enchant:''};
  const b={...a,id:'b',slot:2}, c={...a,id:'c',slot:4};
  const before={items:[a,b],stash:[c]}, after={items:[{...b,slot:0,tier:'Gold',enchant:'Icy'},c],stash:[a]};
  const delta=context.boardChanges(before,after);
  assert.deepEqual(Array.from(delta, r=>r[0]),['品级','附魔','换位','从背包上阵','收入背包']);
  assert.equal(delta[2][2],'第3格 → 第1格');
  assert.equal(context.boardChanges({items:null},after),null);
  assert.equal(context.boardChanges({items:[a,a]},after),null);
  assert.equal(context.boardChanges(before,before).length,0);
});

test('missing days break streaks and uncertain fights have no numeric verdict', () => {
  const days=[1,2,4].map(day=>({day,fights:[{kind:'PVP',result:'loss'}]}));
  const html=context.duelOverview(days);
  assert.match(html,/最长 2 连败/);
  assert.match(html,/href="#route-4"/);
  assert.equal(context.duelOverview([]),'');
  const fight={result:'conflict',duel:{me:[5,1,3],foe:[3,2,6],drops:[null,null]}};
  assert.equal(context.duelNumbers(fight),'');
  assert.match(context.duelNumbers({...fight,result:'win'}),/我方差值.*<td>2<\/td><td>-1<\/td><td>-3<\/td>/);
});
