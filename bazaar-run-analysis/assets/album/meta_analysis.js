// Items keep physical multiplicity. Skill usage and frequency count a template once per run.
function matchesLineup(run, terms, pins) {
  const ids = [...run.items.map(row => row[0]), ...run.skills];
  if (!pins.every(id => ids.includes(id))) return false;
  if (!terms) return true;
  const labels = ids.map(id => cards[id].name.toLocaleLowerCase());
  if (run.hero) labels.push(run.hero.toLocaleLowerCase(), heroLabel(run.hero));
  for (const row of run.items) if (row[2]) labels.push(enchants[row[2]]?.[0] || row[2]);
  return terms.split(/\s+/).every(term => {
    const exclude = term.startsWith('-') && term.length > 1;
    const text = exclude ? term.slice(1) : term;
    const found = labels.some(label => label.includes(text)) || text === 'd' + run.day;
    return exclude ? !found : found;
  });
}

function heroLabel(hero) {
  return ({Dooley:'杜利',Vanessa:'凡妮莎',Pygmalien:'皮格马利翁',Mak:'马克',Stelle:'斯黛尔',Jules:'朱尔斯',Karnok:'卡尔诺克'})[hero] || hero || '';
}

function pairItems(left, right) {
  const remaining = right.slice(), same = [], changed = [], onlyA = [], pending = [];
  // Pair equal variants before matching the remaining copies by template.
  for (const row of left) {
    const i = remaining.findIndex(other => row[0] === other[0] && row[1] === other[1] && row[2] === other[2]);
    if (i < 0) pending.push(row);
    else same.push(remaining.splice(i, 1)[0]);
  }
  for (const row of pending) {
    const i = remaining.findIndex(other => row[0] === other[0]);
    if (i < 0) onlyA.push(row);
    else changed.push([row, remaining.splice(i, 1)[0]]);
  }
  return {same, changed, onlyA, onlyB:remaining};
}

function nearestLineups(run, pool) {
  const pieces = r => r.items.filter(([id]) => !r.cores.includes(id));
  const base = pieces(run);
  const matches = [];
  for (const other of pool) {
    if (run.id === other.id) continue;
    const candidate = pieces(other);
    const pair = pairItems(base, candidate);
    const shared = pair.same.length + pair.changed.length;
    if (!shared) continue;
    const union = base.length + candidate.length - shared;
    const skills = new Set(run.skills.filter(id => other.skills.includes(id))).size;
    matches.push({other, shared, union, skills, score:shared/union});
  }
  return matches.sort((a,b) => b.score-a.score || b.skills-a.skills || b.other.end.localeCompare(a.other.end)).slice(0,3);
}

function usageStats(runs, skills) {
  const sample = skills ? runs.filter(r => r.skillsKnown !== false) : runs;
  const counts = new Map();
  for (const r of sample) {
    const ids = skills ? r.skills : r.items.map(i => i[0]).filter(id => !r.cores.includes(id));
    for (const id of new Set(ids)) {
      if (!counts.has(id)) counts.set(id, {id, count:0, total:sample.length, days:[]});
      const row = counts.get(id);
      row.count++;
      if (Number.isInteger(r.first?.[id])) row.days.push(r.first[id]);
    }
  }
  for (const row of counts.values()) {
    row.days.sort((a,b) => a-b);
    const n = row.days.length;
    if (n) row.median = (row.days[(n-1)>>1] + row.days[n>>1])/2;
  }
  return [...counts.values()].sort((a,b) => b.count-a.count || cards[a.id].name.localeCompare(cards[b.id].name,'zh-CN'));
}

function matchingRuns() {
  return visibleGroups.flatMap(group => group.runs);
}

let compareId = null;
function renderInsights() {
  const runs = matchingRuns(), ref = runsById.get(compareId);
  $('compare-tray').hidden = !ref;
  $('compare-tray').innerHTML = ref ? '已选 A · '+esc(stamp(ref))+' · '+dayLabel(ref)+
    '，再选一局对比 <button class="button" id="cancel-compare">取消</button>' : '';
  $('patterns').hidden = !runs.length;
  $('pattern-count').textContent = runs.length + ' 局';
  function ranks(skills) {
    const rows = usageStats(runs, skills).filter(x => !state.pins.includes(x.id)).slice(0, 6);
    return '<section><h3>'+(skills?'常带技能':'常带物品 · 不含核心')+'</h3>'+ (rows.map(r =>
      `<button class="partner" data-pin="${r.id}" title="加入筛选">${art(r.id)}<span>${esc(cards[r.id].name)}</span>
      <small>${r.median==null?'初见未录':'初见 D'+r.median}</small><b>${r.count}/${r.total} · ${Math.round(100*r.count/r.total)}%</b></button>`
    ).join('') || '<p>暂无其他搭配记录</p>')+'</section>';
  }
  $('pattern-list').innerHTML = runs.length ? ranks(false)+ranks(true) : '';
  $('reset-query').hidden = !state.query && !state.pins.length && state.core==='all';
}

function runActions(run) {
  const rid=esc(run.id);
  return `<div class="analyze-actions"><button data-position="${rid}">站位与成型</button>
    <button data-nearest="${rid}">找相似</button><button data-compare="${rid}" aria-pressed="${compareId===run.id}">${compareId===run.id?'已选 A':compareId?'与 A 对比':'加入对比'}</button></div>`;
}

function runCaption(r) {
  const when=esc([heroLabel(r.hero), stamp(r), dayLabel(r), r.seconds>0?r.seconds+' 秒':''].filter(Boolean).join(' · '));
  return $('bazaar-hub-nav') ? '<a href="?view=route&amp;run='+encodeURIComponent(r.id)+'#route-'+r.day+'">'+when+' ↗</a>' : when;
}

function positions(r) {
  if (!r.layout?.length) return '<p class="no-position">未记录完整格位，无法还原站位。</p>';
  return '<div class="real-board" aria-label="十胜终战开场站位">'+r.layout.map(row=>{
    const [id,,,slot,size]=row;
    const label='第 '+(slot+1)+' 格 · '+itemLabel(row);
    return `<span style="grid-column:${slot+1}/span ${size}" title="${esc(label)}" aria-label="${esc(label)}" role="img">${art(id)}<small>${slot+1}</small></span>`;
  }).join('')+'</div>';
}

function showPosition(r) {
  const seen=new Map();
  for (const id of new Set([...r.items.map(i=>i[0]), ...r.skills])) {
    const day=r.first[id];
    if (!seen.has(day)) seen.set(day, []);
    seen.get(day).push(id);
  }
  const steps=[...seen].sort(([a],[b])=>a-b).map(([day,ids])=>
    '<div class="first-row"><b>D'+day+'</b><span>'+ids.map(id=>esc(cards[id].name)+(cards[id].skill?'（技能）':'')).join('、')+'</span></div>').join('');
  const order=(r.layout||[]).map(row=>'第 '+(row[3]+1)+' 格 · '+esc(itemLabel(row))).join('<br>');
  setDialog('站位与成型',`<div class="analysis"><h3>${runCaption(r)}</h3>${positions(r)}<p>${order}</p>
    <h3>终盘牌首次出现在开场快照的日期</h3>${steps}<p>同名按模板合并。只看有记录的玩家战开场，初见日可能晚于实际获得日。</p></div>`);
}

function showComparison(a,b) {
  const {same, changed, onlyA, onlyB}=pairItems(a.items,b.items);
  const labels=items=>items.map(i=>esc(itemLabel(i))).join('、')||'无';
  const variants=changed.map(([x,y])=>esc(cards[x[0]].name)+' · '+esc(itemVariant(x))+' → '+esc(itemVariant(y))).join('<br>')||'无';
  const skills=(left,right,shared)=>[...new Set(left.skills)].filter(id=>right.skills.includes(id)===shared)
    .map(id=>esc(cards[id].name)).join('、')||'无';
  const hasSkills=a.skillsKnown!==false && b.skillsKnown!==false;
  const column=(run,other,key,only)=>`<section><h3>${key} · ${runCaption(run)}</h3>${positions(run)}
    <p><b>独有物品</b> ${labels(only)}</p>${hasSkills?'<p><b>独有技能</b> '+skills(run,other,false)+'</p>':''}</section>`;
  setDialog('十胜阵容对比',`<div class="analysis"><div class="pair-columns">${column(a,b,'A',onlyA)}${column(b,a,'B',onlyB)}</div>
    <h3>共同物品 · ${same.length+changed.length} 件</h3><p>同品级同附魔 · ${labels(same)}</p>
    <p>品级或附魔不同（A → B）<br>${variants}</p>
    <h3>共同技能</h3><p>${hasSkills?skills(a,b,true):'有一方缺少技能快照，不做差异判断。'}</p></div>`);
}

function showNearest(r) {
  const picks=nearestLineups(r, matchingRuns());
  const rows=picks.map(({other, shared, union, score, skills})=>
    `<button class="similar" data-pair-a="${esc(r.id)}" data-pair-b="${esc(other.id)}">
    <b>${Math.round(100*score)}%</b><span>${esc(stamp(other))} · ${dayLabel(other)}<small>同牌 ${shared}/${union}${r.skillsKnown&&other.skillsKnown?' · 共同技能 '+skills+' 个':''}</small></span>对比 ›</button>`
  ).join('');
  setDialog('相似阵容',`<div class="analysis"><h3>${runCaption(r)}</h3>${positions(r)}
    ${rows||'<p>当前筛选中没有其他共用物品的阵容，试试放宽筛选条件。</p>'}
    <p>取当前筛选中最相似的三局。相似度为共同物品数除以两套物品并集数，同名多件逐件配对。忽略核心、品级和附魔，分数相同时优先展示共同技能多的阵容。</p></div>`);
}
