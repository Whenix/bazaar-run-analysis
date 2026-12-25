// Only compare consecutive, identifiable PvP openings. A card leaving play need not have been sold.
function boardChanges(previous, current) {
  function byInstance(items) {
    if (!Array.isArray(items) || items.some(c => !c.id)) return null;
    const index = new Map(items.map(c => [c.id, c]));
    return index.size === items.length ? index : null;
  }
  const old = byInstance(previous?.items), next = byInstance(current?.items);
  if (!old || !next) return null;
  const changes = [];
  const slot = c => Number.isInteger(c.slot) ? '第' + (c.slot + 1) + '格' : '';
  for (const [id, c] of next) {
    const before = old.get(id);
    if (!before) {
      const fromBag = previous.stash?.some(card => card.id === id);
      changes.push([fromBag ? '从背包上阵' : '新上阵', c.name, slot(c)]);
      continue;
    }
    if (before.tid && c.tid && before.tid !== c.tid) {
      changes.push(['变形', before.name, '→ ' + c.name]);
    } else {
      if (before.tier && c.tier && before.tier !== c.tier)
        changes.push(['品级', c.name, (tierNames[before.tier] || before.tier) + ' → ' + (tierNames[c.tier] || c.tier)]);
      if (Object.hasOwn(before, 'enchant') && Object.hasOwn(c, 'enchant') && before.enchant !== c.enchant)
        changes.push(['附魔', c.name, enchantLabel(before.enchant) + ' → ' + enchantLabel(c.enchant)]);
    }
    if (slot(before) && slot(c) && before.slot !== c.slot)
      changes.push(['换位', c.name, slot(before) + ' → ' + slot(c)]);
  }
  for (const [id, c] of old) {
    if (!next.has(id)) changes.push([current.stash?.some(card => card.id === id) ? '收入背包' : '离场', c.name, slot(c)]);
  }
  return changes;
}

function enchantLabel(value) {
  const names = {Fiery:'炽焰', Icy:'寒冰', Heavy:'沉重', Turbo:'疾速', Shielded:'护盾', Shiny:'闪亮',
    Toxic:'剧毒', Radiant:'辉耀', Obsidian:'黑曜石', Golden:'黄金', Restorative:'回复', Deadly:'致命', Mossy:'长青'};
  return value ? (Object.hasOwn(names,value) ? names[value] : value) : '无';
}

function duelOverview(days) {
  const rounds = days.map(d => [d.day, d.fights.findLast(f => f.kind === 'PVP')]).filter(([,f]) => f);
  if (!rounds.length) return '';
  let wins=0, losses=0, streak=0, longest=0, last=0;
  const links=rounds.map(([day, f]) => {
    const key=resultKey(f);
    if (key==='win') wins++;
    if (key==='loss') losses++;
    streak=key==='loss' ? (day===last+1 ? streak+1 : 1) : 0;
    longest=Math.max(longest,streak);
    last=day;
    return `<a href="#route-${day}" data-result="${key}"><b>第 ${day} 天 · ${outcomes[key].label}</b>
      <span>${esc(f.opponent || '对手未记录')}</span><small>${f.duration_s>0 ? f.duration_s+' 秒' : '时长未记录'}</small></a>`;
  }).join('');
  const unknown=rounds.length-wins-losses;
  return `<section id="duel-overview" class="panel"><div class="subhead"><h2>对战速览</h2>
    <span>${wins} 胜 ${losses} 负${unknown ? ' · 其他 '+unknown+' 场' : ''}${longest>1 ? ' · 最长 '+longest+' 连败' : ''}</span>
    ${losses ? '<label><input type="checkbox"> 只看败场</label>' : ''}</div>
    <div class="duel-days">${links}</div></section>`;
}

function duelNumbers(fight) {
  if (!fight?.duel || !['win','loss'].includes(resultKey(fight))) return '';
  const {me, foe, drops}=fight.duel;
  const fmt=n=>n.toLocaleString('zh-CN',{maximumFractionDigits:1});
  const row=(name, values)=>'<tr><th>'+name+'</th>'+values.map(n=>'<td>'+fmt(n)+'</td>').join('')+'</tr>';
  const gaps=me.map((n,i)=>n-foe[i]);
  const peaks=drops.map((p,i)=>{
    if (!p) return '';
    const at=p.start===p.end ? p.end+' 秒' : p.start+'–'+p.end+' 秒';
    return `<span>${i ? '对方' : '我方'} ${at} · ${fmt(p.before)} → ${fmt(p.after)} 生命 <b>−${fmt(p.loss)}</b></span>`;
  }).join('');
  return `<div class="duel-numbers"><table aria-label="双方实战攻防"><thead><tr><th>实战${fight.estimated?' *':''}</th>
    <th>DPS</th><th>防御/秒</th><th>整场防御</th></tr></thead><tbody>
    ${row('我方',me)}${row('对方',foe)}${row('我方差值',gaps)}</tbody></table>
    ${fight.estimated?'<small>* 火毒归属含估算</small>':''}
    ${peaks?'<div class="hp-drops"><strong>2 秒内最大净失血</strong>'+peaks+'<small>按生命值变化统计，含沙暴、自伤及生命上限变化，不计致命溢出。</small></div>':''}</div>`;
}

function duelDetails(fight, day) {
  if (!fight) return '';
  const previous=run.days.find(d=>d.day===day-1)?.fights.findLast(f=>f.kind==='PVP');
  const changes=boardChanges(previous, fight);
  const skills=(label, list)=>'<p><strong>'+label+'</strong> '+(list?.length ?
    list.map(s=>esc([s.name,tierNames[s.tier]||s.tier].filter(Boolean).join(' · '))).join('、') :
    list==null?'未记录':'无')+'</p>';
  const compare=changes===null?'':`<details class="duel-changes"><summary>较第 ${day-1} 天开场 · ${changes.length?changes.length+' 处变化':'上阵物品未变'}</summary>
    ${changes.map(([what,name,detail])=>'<p><strong>'+what+'</strong> '+esc(name)+' '+esc(detail)+'</p>').join('')}</details>`;
  const opponent=fight.opponent_items!=null || fight.opponent_skills!=null || fight.skills!=null ?
    '<details class="duel-lineups"><summary>对手阵容与双方技能'+(fight.opponent?' · '+esc(fight.opponent):'')+'</summary>'+
    inventoryRow('对手上阵',fight.opponent_items)+skills('对手技能',fight.opponent_skills)+skills('我方技能',fight.skills)+'</details>' : '';
  return duelNumbers(fight)+compare+opponent;
}
