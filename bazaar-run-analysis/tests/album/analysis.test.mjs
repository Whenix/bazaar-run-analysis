import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const cards = ['武装核心','冲锋枪','冰锥','敏捷护盾','激光枪','快手'].map(name=>({name}));
const api = {cards, enchants:{Icy:['寒冰']}};
runInNewContext(readFileSync(new URL('../../assets/album/meta_analysis.js', import.meta.url), 'utf8'), api);
const gun = [1,'Gold',''], iceGun = [1,'Gold','Icy'], core = [0,'Gold',''];
const a = {id:'a',day:12,end:'2026-12-24',items:[core,gun,iceGun,[2,'Silver','']],skills:[3,3],cores:[0],first:{1:4,2:9,3:5}};
const b = {id:'b',day:13,end:'2026-12-25',items:[iceGun,[1,'Silver',''],[4,'Silver','']],skills:[3,5],cores:[],first:{1:5,4:8,3:3}};
const c = {id:'c',items:[core,[4,'Gold','']],skills:[],skillsKnown:false,cores:[0],first:{4:2}};

test('combine equipment, enchantment, skill, day and negative terms',()=>{
  assert.equal(api.matchesLineup({...a,hero:'Dooley'},'杜利 冲锋枪',[]),true);
  assert.equal(api.matchesLineup(a,'冲锋枪 护盾 寒冰 d12 -激光枪',[1,3]),true);
  assert.equal(api.matchesLineup(a,'冲锋枪 -冰锥',[]),false);
  assert.equal(api.matchesLineup(a,'d1',[]),false);
  assert.equal(api.matchesLineup(b,'',[1,2]),false);
});
test('pair the exact enchanted copy before comparing the second copy',()=>{
  const result=api.pairItems(a.items,b.items);
  assert.equal(result.same[0],iceGun);
  assert.equal(result.changed[0][0],gun);
  assert.equal(result.changed[0][1][1],'Silver');
  assert.equal(result.onlyA.length,2);
  assert.equal(result.onlyB.length,1);
});
test('similarity excludes the same run and core-only matches, and respects multiplicity',()=>{
  const ranks=api.nearestLineups(a,[a,b,c]);
  assert.equal(ranks.length,1);
  assert.equal(ranks[0].score,0.5);
  assert.equal(ranks[0].skills,1);
  assert.equal(api.nearestLineups(a,[a,c]).length,0);
});
test('usage and first observed day count a template once per run, without missing skill snapshots',()=>{
  const stats=api.usageStats([a,b,c], false);
  assert.equal(stats.some(row=>row.id===0),false);
  const guns=stats.find(row=>row.id===1);
  assert.equal(guns.count,2);
  assert.equal(guns.total,3);
  assert.equal(guns.median,4.5);
  const shield=api.usageStats([a,b,c],true)[0];
  assert.equal(shield.count,2);
  assert.equal(shield.total,2);
  assert.equal(shield.median,4);
  assert.equal(api.usageStats([],true).length,0);
});

test('pair view labels missing skill data and preserves empty slots and duplicate item positions',()=>{
  const copy={...a,layout:[[1,'Gold','',2,1],[1,'Gold','Icy',7,1]]};
  let body;
  Object.assign(api, {esc:String, art:()=>'<img>', stamp:r=>r.end, dayLabel:r=>'D'+r.day,
    $:()=>null, itemLabel:i=>cards[i[0]].name, itemVariant:i=>i[1], setDialog:(_,html)=>{body=html;}});
  api.showComparison(copy,{...c,day:14,end:'2026-12-20'});
  assert.match(body,/grid-column:3\/span 1/);
  assert.match(body,/grid-column:8\/span 1/);
  assert.match(body,/缺少技能快照/);
  assert.match(body,/未记录完整格位/);
  api.showPosition(copy);
  assert.match(body,/第 8 格/);
  assert.match(body,/D4/);
});
