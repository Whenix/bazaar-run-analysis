'use strict';
const book = JSON.parse(document.getElementById('evidence').textContent);
const cards = book.cards;
const runsById = new Map(book.runs.map(run => [run.id, run]));
const seedById = new Map(book.metas.map(group => [group.id, group]));
const coreById = new Map(book.cores.map(core => [core.card, core]));
const coreByKey = new Map(book.cores.map(core => [core.key, core]));
const $ = id => document.getElementById(id);
const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = key => '<svg aria-hidden="true"><use href="#i-'+key+'"/></svg>';
const art = (id, cls='') => '<img draggable="false" alt="" data-art="'+id+'" class="'+cls+'" src="'+cards[id].art+'">';
const tiers = {Bronze:['青铜','#aa7c58'],Silver:['白银','#a9b4b4'],Gold:['黄金','#c8a154'],Diamond:['钻石','#7eb7c3'],Legendary:['传说','#c48658']};
const enchants = {Fiery:['炽焰','#f98240'],Icy:['寒冰','#8fe9ff'],Heavy:['沉重','#b9a99b'],Turbo:['疾速','#edbd65'],Shielded:['护盾','#74a5ff'],Shiny:['闪亮','#f8e38e'],Toxic:['剧毒','#98e16a'],Radiant:['辉耀','#e7ddad'],Obsidian:['黑曜石','#b491d8'],Golden:['黄金','#ffcf4d'],Restorative:['回复','#f49caa'],Deadly:['致命','#f67477'],Mossy:['长青','#89bd7d']};
const state = {view:'items',core:'all',pins:[],query:'',skillQuery:'',editing:false,current:null};
let groups, visibleGroups = [], groupObserver, noticeTimer;
const shortCore = core => core.key === 'none' ? '无核' : core.name.replace(/核心$/,'');
const stamp = run => run.end.slice(5).replace('T',' ').replace('-','.');
const dayLabel = run => 'D'+run.day;
function announce(message) {
  $('notice').textContent=message;
  $('notice').hidden=false;
  clearTimeout(noticeTimer);
  noticeTimer=setTimeout(() => { $('notice').hidden=true; }, 3800);
}
function readRoute() {
  const hash=new URLSearchParams(location.hash.slice(1));
  if(hash.get('view')==='skills') { state.view='skills'; return; }
  state.view='items';
  state.core=coreByKey.has(hash.get('core')) ? hash.get('core') : 'all';
}
function writeRoute() {
  const hash=state.view==='skills'?'view=skills':('core='+state.core+'&stage=end');
  if(location.hash.slice(1)!==hash) history.pushState(null,'','#'+hash);
}
function matchesCore(run) {
  if(state.core==='all') return true;
  const core=coreByKey.get(state.core);
  return core.card===null ? !run.cores.length : run.cores.includes(core.card);
}
function matchesRun(run) {
  return matchesCore(run) && matchesLineup(run,state.query,state.pins);
}
function groupStats(group) {
  const counts=new Map();
  for(const rid of group.runs) {
    const run=runsById.get(rid);
    const ids=new Set(run.items.map(item=>item[0]).filter(id=>!run.cores.includes(id)));
    for(const id of ids) counts.set(id,(counts.get(id)||0)+1);
  }
  const seeds=seedById.get(group.id)?.anchors||[];
  const ranked=[...counts.keys()].sort((a,b)=>counts.get(b)-counts.get(a) ||
    Number(seeds.includes(b))-Number(seeds.includes(a)) ||
    (seeds.includes(a)&&seeds.includes(b)?seeds.indexOf(a)-seeds.indexOf(b):0) ||
    cards[a].name.localeCompare(cards[b].name,'zh-CN'));
  return {cover:ranked[0],order:new Map(ranked.map((id,i)=>[id,i]))};
}
function orderedItems(run, stats) {
  return run.items.filter(x=>!run.cores.includes(x[0])).sort((a,b)=>stats.order.get(a[0])-stats.order.get(b[0]));
}
function itemVariant([,tier,enchant]) {
  return [tiers[tier]?.[0]||tier,enchants[enchant]?.[0]||enchant].filter(Boolean).join(' · ');
}
function itemLabel(item) {
  return [cards[item[0]].name,itemVariant(item)].filter(Boolean).join(' · ');
}
function piece(item) {
  const [id,tier,enchant]=item;
  const color=tiers[tier]?.[1]||'#8b958a', gem=enchants[enchant]?.[1]||'#ebdcc1';
  const label=esc(itemLabel(item));
  const variant=esc(itemVariant(item));
  return '<button type="button" class="piece'+(state.pins.includes(id)?' selected':'')+'" data-item="'+id+'" data-enchanted="'+Boolean(enchant)+'" data-variant="'+variant+'" aria-label="'+label+'，筛选同牌阵容" aria-pressed="'+state.pins.includes(id)+'" style="--tier:'+color+';--gem:'+gem+'">'+art(id)+'</button>';
}
function corePills(run) {
  if(!run.cores.length) return '<span class="core-pill"><span class="null">∅</span><small>无核</small></span>';
  return run.items.filter(x=>run.cores.includes(x[0])).map(item=>'<span class="core-pill" role="img" tabindex="0" data-core-item="'+item[0]+'" data-variant="'+esc(itemVariant(item))+'" aria-label="'+esc(itemLabel(item))+'">'+art(item[0])+'<small>'+shortCore(coreById.get(item[0]))+'</small></span>').join('');
}
function renderRun(run, stats) {
  const day=run.opening ? '<a class="day" target="_blank" rel="noopener" title="按实战摆位导入第 '+run.day+' 天的物品和技能" href="BazaarCalc/大巴扎伤害计算器.html#board='+esc(run.opening)+'">'+dayLabel(run)+' 试摆 ↗</a>' : '<span class="day">'+dayLabel(run)+'</span>';
  const move=state.editing?'<button class="icon-btn" data-move="'+run.id+'" title="移动阵容" aria-label="移动阵容">'+icon('move')+'</button>':'';
  const skills=run.skills.map(id=>'<button class="run-skill" data-skill="'+id+'" aria-label="'+esc(cards[id].name)+'">'+art(id)+'</button>').join('');
  return '<article class="run" data-run="'+run.id+'" draggable="'+state.editing+'" aria-label="'+stamp(run)+' 十胜阵容"><div class="run-head">'+corePills(run)+
    '<span class="date">'+stamp(run)+'</span>'+day+'<div class="run-tools">'+move+'</div></div>'+
    '<div class="pieces">'+orderedItems(run,stats).map(piece).join('')+'</div>'+
    '<div class="run-skills" role="group" aria-label="本局终盘技能"><button class="run-skill-label" data-run-skills="'+run.id+'" title="放大查看本局技能">'+
    icon('skills')+'本局技能 <span>'+(run.skillsKnown===false?'未记录':run.skills.length)+'</span></button><div class="run-skill-list">'+skills+'</div></div>'+
    (state.editing?'':runActions(run))+'</article>';
}
function renderCoreTabs() {
  const options=[{key:'all',name:'全部',card:null},...book.cores];
  $('cores').innerHTML=options.map(core=>{
    const count=core.key==='all'?book.runs.length:book.runs.filter(r=>core.card===null?!r.cores.length:r.cores.includes(core.card)).length;
    const face=core.card===null?'<span class="core-symbol">'+(core.key==='none'?'∅':icon('grid'))+'</span>':art(core.card);
    return '<button class="core-tab" data-core="'+core.key+'" aria-label="'+core.name+'，'+count+'局" aria-pressed="'+(state.core===core.key)+'">'+face+shortCore(core)+'<small>'+count+'</small></button>';
  }).join('');
}
function selectIndex(id) {
  state.current=id;
  document.querySelectorAll('[data-jump]').forEach(link=>link.classList.toggle('current',link.dataset.jump===id));
  if(id) $('jump').value=id;
}
function jumpTo(id) {
  const section=$('meta-'+id);
  if(section) {section.scrollIntoView({block:'start'}); selectIndex(id);}
}
function renderGroups() {
  hideLoupe();
  groupObserver?.disconnect();
  visibleGroups=groups.map(g=>({group:g,stats:groupStats(g),runs:g.runs.map(id=>runsById.get(id)).filter(matchesRun)}))
    .filter(bucket=>bucket.runs.length||state.editing);
  const count=visibleGroups.reduce((sum,b)=>sum+b.runs.length,0);
  renderInsights();
  $('scope-title').textContent=state.core==='all'?'全部阵容':coreByKey.get(state.core).name;
  $('scope-count').textContent=count+' 局 · '+visibleGroups.filter(b=>b.runs.length).length+' 个 Meta';
  $('pins').hidden=!state.pins.length;
  $('pins').innerHTML=state.pins.map(id=>'<button class="chip" data-unpin="'+id+'" title="取消筛选">'+art(id)+esc(cards[id].name)+icon('x')+'</button>').join('');
  $('groups').innerHTML=visibleGroups.map(({group:g,stats,runs})=>{
    const edit=state.editing?'<button class="icon-btn" data-edit-group="'+g.id+'" title="编辑 Meta" aria-label="编辑 '+esc(g.name)+'">'+icon('edit')+'</button>':'';
    return '<section class="meta" id="meta-'+g.id+'" data-drop="'+g.id+'"><div class="meta-head"><span class="meta-mark"></span><div class="group-title"><h3>'+esc(g.name)+'</h3></div><span class="meta-count">'+runs.length+' 局</span>'+
      '<span class="meta-tools">'+edit+'</span></div><div class="run-grid">'+runs.map(r=>renderRun(r,stats)).join('')+'</div>'+
      (runs.length?'':'<div class="empty">'+(g.runs.length?'当前筛选下没有阵容':'拖入阵容')+'</div>')+'</section>';
  }).join('') || '<div class="empty">没有符合筛选条件的阵容</div>';
  $('index-list').innerHTML=visibleGroups.map(({group:g,stats,runs})=>'<button class="index-link" data-jump="'+g.id+'" data-side-drop="'+g.id+'" title="'+esc(g.name)+'">'+
    (stats.cover===undefined?'<span class="index-blank">'+icon('grid')+'</span>':art(stats.cover))+'<span class="index-name">'+esc(g.name)+'</span><small class="index-count">'+runs.length+'</small></button>').join('');
  $('jump').innerHTML=visibleGroups.map(({group:g,runs})=>'<option value="'+g.id+'">'+esc(g.name)+'　'+runs.length+'</option>').join('');
  if(visibleGroups.length) {
    selectIndex(visibleGroups.some(b=>b.group.id===state.current)?state.current:visibleGroups[0].group.id);
    groupObserver=new IntersectionObserver(entries=>{
      const hit=entries.filter(e=>e.isIntersecting).sort((a,b)=>a.boundingClientRect.top-b.boundingClientRect.top)[0];
      if(hit) selectIndex(hit.target.dataset.drop);
    },{rootMargin:'0px 0px -77% 0px'});
    document.querySelectorAll('.meta').forEach(el=>groupObserver.observe(el));
  }
}
function skillThumb(id,count) {
  const usage=count===undefined?'':count+' / '+knownSkillRuns+' 局十胜终盘';
  const label=[cards[id].name,usage].filter(Boolean).join(' · ');
  return '<button class="skill-thumb" data-skill="'+id+'" data-variant="'+usage+'" aria-label="'+esc(label)+'">'+art(id)+
    (count===undefined?'':'<b>'+count+' / '+knownSkillRuns+'</b>')+'</button>';
}
const knownSkillRuns=book.runs.filter(r=>r.skillsKnown!==false).length;
function visibleSkills() {return book.skills.filter(([id])=>cards[id].name.toLocaleLowerCase().includes(state.skillQuery));}
function renderSkills() {
  hideLoupe();
  const skills=visibleSkills();
  $('skill-count').textContent=skills.length+' 种 · '+knownSkillRuns+' 局有技能快照';
  $('skill-grid').innerHTML=skills.map(([id,n])=>skillThumb(id,n)).join('')||'<div class="empty">没有找到这个技能</div>';
}
function setDialog(title, body) {
  hideLoupe();
  $('dialog-title').textContent=title;
  $('dialog-body').innerHTML=body;
  if(!$('dialog').open) $('dialog').showModal();
}
function showSkill(id) {
  const hits=book.runs.filter(r=>r.skills.includes(id));
  setDialog(cards[id].name,'<div class="skill-detail">'+art(id)+'<p>'+hits.length+' / '+knownSkillRuns+' 局十胜终盘</p></div><div class="skill-dates">'+hits.map(r=>'<span>'+stamp(r)+'</span>').join('')+'</div>'+
    '<button class="button" data-pin="'+id+'">'+(state.pins.includes(id)?'取消此技能筛选':'筛选带此技能的阵容')+'</button>');
}
function showRunSkills(id) {
  const r=runsById.get(id);
  setDialog(stamp(r)+' · 本局技能',r.skills.length?'<div class="skill-grid">'+r.skills.map(id=>skillThumb(id)).join('')+'</div>':
    (r.skillsKnown===false?'缺少本局技能快照。':'本局终战开场没有技能。'));
}
function render() {
  const library=state.view==='skills';
  $('album').hidden=library; $('library').hidden=!library; $('edit').hidden=library;
  $('view-items').setAttribute('aria-pressed',String(!library));
  $('view-skills').setAttribute('aria-pressed',String(library));
  $('edit').innerHTML=icon(state.editing?'check':'edit')+'<span>'+(state.editing?'完成整理':'整理阵容')+'</span>';
  $('edit').setAttribute('aria-pressed',String(state.editing));
  document.body.classList.toggle('editing',state.editing&&!library);
  if(library) { groupObserver?.disconnect(); renderSkills(); }
  else { renderCoreTabs(); renderGroups(); }
}
