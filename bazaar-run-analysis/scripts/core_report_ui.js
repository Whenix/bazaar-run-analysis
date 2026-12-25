(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("report-data").textContent);
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
  const int = value => Number(value || 0).toLocaleString("zh-CN");
  const pct = (n,d) => d ? (100*n/d).toFixed(1)+"%" : "—";
  const safeName = v => typeof v === "string" ? v : v?.name || v?.label || "";
  const clock = millis => millis != null && Number.isFinite(Number(millis)) ?
    new Date(Number(millis) + 8*3600000).toISOString().slice(0,16).replace("T"," ") : "";
  function timeOf(row) {return row.time ? String(row.time).slice(0,16).replace("T"," ") : clock(row.ts_ms);}
  const quote = text => '<span class="minor">'+esc(text)+'</span>';
  const option = (value,text) => '<option value="'+esc(value)+'">'+esc(text)+'</option>';
  const createOptions = (id,choices) => {el(id).innerHTML=choices.map(([v,t])=>option(v,t)).join("");};
  const counts = (map,key,init) => {if(!map.has(key))map.set(key,init());return map.get(key);};
  const runItems = Array.isArray(data.runs) ? data.runs.map(r=>[r.run_id,r]) : Object.entries(data.runs||{});
  const runMap = new Map(runItems.map(([id,r])=>[id,{...r,run_id:id}]));
  const runs = [...runMap.values()].sort((a,b)=>(b.started_at_ms||0)-(a.started_at_ms||0));
  const runNo = new Map([...runs].reverse().map((r,i)=>[r.run_id,i+1]));
  const pages = (data.pages||[]).filter(p=>runMap.has(p.run_id)).map(p=>({...p,run:runMap.get(p.run_id)}));
  pages.sort((a,b)=>(b.ts_ms||Date.parse(b.time)||0)-(a.ts_ms||Date.parse(a.time)||0));
  const unknown = "核心未确认";
  const getCore = r => safeName(r.core) || unknown;
  const coreKnown = r => !!safeName(r.core) && !/^(未知|未识别|未确认|核心未确认|未核实|unknown)$/i.test(safeName(r.core));
  const nameOf = o => safeName(o) || o?.template_id || "名称未记录";
  const typeOf = o => o?.type || "";
  const categories = {merchant:"商店",event:"事件",pvp:"玩家对战",monster:"野怪",pedestal:"升级台",step:"事件选项",item:"物品",skill:"技能",Item:"物品",Skill:"技能"};
  const scopeNames = {map:"地图路线",item:"物品选择",skill:"技能选择",nested:"事件内路线",inside:"事件内选项",upgrade:"升级奖励选择"};
  const outcome = r => {
    if(r.status!=="completed" || r.victories==null || r.victories==="")return "open";
    return Number(r.victories)===10?"ten":Number(r.victories)<=3?"low":"mid";
  };
  const labelOutcome = r => {
    if(outcome(r)==="open")return ({active:"进行中",abandoned:"记录中断",in_progress:"进行中"})[r.status] || "待结算";
    return r.victories+" 胜"+(r.losses!=null?" "+r.losses+" 负":"");
  };
  function passesOutcome(r,filter) {
    if(filter==="all")return true;
    const k=outcome(r);return filter==="non"?k==="low"||k==="mid":k===filter;
  }
  const resultOptions=[["all","全部结局"],["ten","十胜"],["non","未十胜（0–9 胜）"],["low","低胜（0–3 胜）"],["mid","4–9 胜"],["open","未结算"]];
  const outcomeBadge = r => '<span class="badge '+(outcome(r)==="ten"?"":outcome(r)==="open"?"und":"quiet")+'">'+esc(labelOutcome(r))+'</span>';
  const knownCores = [...new Set(runs.map(getCore))].sort((a,b)=>a.localeCompare(b,"zh-CN"));
  const coreOptions=[["all","全部核心"],...knownCores.map(c=>[c,c])];
  createOptions("core",coreOptions.filter(([key])=>key==="all" || runs.some(r=>coreKnown(r)&&getCore(r)===key)));createOptions("runCore",coreOptions);
  createOptions("outcome",resultOptions);createOptions("runOutcome",resultOptions);
  const groupDays=[["all","所有游戏日"],["1:3","第 1–3 天"],["4:6","第 4–6 天"],["7:9","第 7–9 天"],["10:999","第 10 天起"]];
  const observedDays=[...new Set(pages.map(p=>p.day).filter(v=>Number.isInteger(v)))].sort((a,b)=>a-b);
  createOptions("day",[...groupDays,...observedDays.map(d=>[d,"单看第 "+d+" 天"])]);
  const scopes=[...new Set(pages.map(p=>p.scope||"map"))];
  createOptions("scope",[["map","地图路线"],...scopes.filter(n=>n!=="map").map(s=>[s,scopeNames[s]||s]),["all","所有选择"]]);
  const confirmed = p => !!p.chosen && (!p.status || ["selected","confirmed","select"].includes(p.status));
  const entered = p => typeof p.after_core==="boolean"?p.after_core:(p.run.core_pick_ms!=null&&p.ts_ms!=null?Number(p.ts_ms)>Number(p.run.core_pick_ms):null);
  const dateKey = str => String(str || "").slice(0,10);
  const period = [data.start,data.end_exclusive].map(v=>String(v||"").slice(0,16).replace("T"," ")).join(" 至 ");
  el("period").textContent=period+"（北京时间）";
  function renderOverview(){
    const settled=runs.filter(r=>outcome(r)!=="open"),identified=settled.filter(coreKnown);
    const ds=new Map();
    if(data.start && data.end_exclusive){
      const start=Date.parse(dateKey(data.start)+"T00:00:00Z"),last=Date.parse(data.end_exclusive)-1+8*3600000;
      for(let cur=start;cur<=last && ds.size<35;cur+=86400000)ds.set(new Date(cur).toISOString().slice(0,10),new Set());
    }
    for(const p of pages){const key=dateKey(timeOf(p)); if(ds.has(key)&&confirmed(p))ds.get(key).add(p.run_id);}
    el("calendar").innerHTML=[...ds].map(([key,v])=>'<div class="cal"><small>'+esc(key.slice(5))+'</small><b>'+int(v.size)+' 局有选择</b></div>').join("");
    const metrics=[[runs.length,"覆盖对局",settled.length+" 局已结算"],[identified.length,"已结算且核心已确认",new Set(identified.map(getCore)).size+" 种核心"],
      [identified.filter(r=>outcome(r)==="ten").length,"已确认核心的十胜局","未十胜 "+identified.filter(r=>outcome(r)!=="ten").length+" 局"],
      [identified.filter(r=>outcome(r)==="low").length,"其中 0–3 胜","未十胜局中的低胜子集"]];
    el("metrics").innerHTML=metrics.map(([v,label,n])=>'<div class="metric"><span>'+esc(label)+'</span><b>'+int(v)+'</b><small>'+esc(n)+'</small></div>').join("");
    const rows=[...knownCores].map(core=>{
      const group=settled.filter(r=>getCore(r)===core);
      return {core,n:group.length,t:group.filter(r=>outcome(r)==="ten").length,l:group.filter(r=>outcome(r)==="low").length};
    }).sort((a,b)=>Number(a.core===unknown)-Number(b.core===unknown) || b.n-a.n || b.t-a.t || a.core.localeCompare(b.core,"zh"));
    el("overviewRows").innerHTML=rows.map(r=>'<tr><td><button class="rowlink" data-over-core="'+esc(r.core)+'">'+esc(r.core)+'</button></td><td class="num">'+r.n+'</td><td class="num">'+r.t+'</td><td class="num">'+(r.n-r.t)+'</td><td class="num">'+r.l+'</td><td class="num"><span class="track" aria-hidden="true"><i style="width:'+(r.n?100*r.t/r.n:0)+'%"></i></span>'+pct(r.t,r.n)+'</td></tr>').join("")||'<tr><td colspan="6" class="empty">此窗口无对局记录。</td></tr>';
    const allTen=settled.filter(r=>outcome(r)==="ten").length;
    el("overviewNote").textContent="全部 "+settled.length+" 局结算含十胜 "+allTen+" 局、未十胜 "+(settled.length-allTen)+" 局。核心已确认的 "+identified.length+" 局中，十胜 "+identified.filter(r=>outcome(r)==="ten").length+" 局、未十胜 "+identified.filter(r=>outcome(r)!=="ten").length+" 局。低胜指 0–3 胜。另有 "+(runs.length-settled.length)+" 局未结算。";
    const coreOffers=new Map();
    for(const r of identified){
      const offered=new Set((r.core_options||[]).map(safeName).filter(Boolean));
      if(!offered.has(getCore(r)))continue;
      for(const name of offered){
        const pair=counts(coreOffers,name,()=>[bucket(),bucket()]);
        const g=pair[outcome(r)==="ten"?0:1];g.n++;g.picked+=Number(getCore(r)===name);
      }
    }
    const coreRate=g=>g.n?g.picked+" / "+g.n+"（"+pct(g.picked,g.n)+"）":"0 / 0（未遇见）";
    el("coreOpportunities").innerHTML=[...coreOffers].sort((a,b)=>(b[1][0].picked+b[1][1].picked)-(a[1][0].picked+a[1][1].picked)||
      (b[1][0].n+b[1][1].n)-(a[1][0].n+a[1][1].n)||a[0].localeCompare(b[0],"zh")).map(([name,g])=>'<tr><td>'+esc(name)+'</td><td>'+coreRate(g[0])+'</td><td>'+coreRate(g[1])+'</td></tr>').join("")||'<tr><td colspan="3" class="empty">本窗口未记录完整的核心候选。</td></tr>';
    const stage=new Map(knownCores.filter(c=>identified.some(r=>getCore(r)===c)).map(c=>[c,[bucket(),bucket()]]));
    for(const p of pages){
      const groups=stage.get(getCore(p.run));
      if(!groups || outcome(p.run)==="open" || !confirmed(p) || (p.scope||"map")!=="map" || entered(p)!==true || p.single_option || p.offers.length<2 || p.day<3 || p.day>7 || !p.offers.some(o=>o.is_shop))continue;
      const a=groups[outcome(p.run)==="ten"?0:1];a.picked+=Number(!!p.chosen.is_shop);a.n++;a.runs.add(p.run_id);
    }
    el("stageShops").innerHTML=rows.filter(r=>stage.has(r.core)).map(r=>{
      const [a,b]=stage.get(r.core);
      const delta=a.n&&b.n?100*(a.picked/a.n-b.picked/b.n):null;
      return '<tr><td>'+esc(r.core)+'</td><td>'+compCell(a)+'</td><td>'+compCell(b)+'</td><td class="num">'+(delta===null?"—":(delta>0?"+":"")+delta.toFixed(1)+" 点")+'</td></tr>';
    }).join("")||'<tr><td colspan="4" class="empty">无符合条件的对局。</td></tr>';
    const notes=data.findings||data.sample?.findings||[];
    const cards=notes.map((v,i)=>'<article class="finding"><h4>'+esc(v.headline)+'</h4><p>'+esc(v.text)+'</p>'+((v.core||v.day||v.scope||v.query)?'<button type="button" class="rowlink" data-finding="'+i+'">查看对应选择</button>':'')+'</article>');
    const more=cards.length>3?'<details class="more-findings"><summary>再看其他核心与对局（'+(cards.length-3)+'）</summary>'+cards.slice(3).join("")+'</details>':"";
    el("findings").innerHTML=cards.length?cards.slice(0,3).join("")+more:'<div class="empty">可从左侧核心进入对应的选择对照，核对两组各有多少局提供了机会。</div>';
    el("sources").textContent="时间为北京时间。顶部各日期按当天有确认选择的局号计数，跨日对局可在多个日期出现。三级核心依据本机记录的实际选取归类。";
  }
  const f=id=>el(id).value;
  const selection={choice:0,page:0,run:0,stock:0,itemChoice:0,drill:null,runId:null,runAll:false};
  const PAGE_SIZE=12;
  let visibleChoices=[],visiblePages=[],visibleRuns=[],stockRows=[];
  const resetPages = ()=>{selection.choice=0;selection.page=0;selection.drill=null;selection.runId=null;selection.runAll=false;};
  function pager(id,total,index,which){
    const pages=Math.ceil(total/PAGE_SIZE),last=Math.max(0,pages-1);
    el(id).innerHTML='<span>'+int(total)+' 条'+(pages?"，"+(index+1)+" / "+pages+" 页":"")+'</span><button type="button" class="action" data-nav="'+which+':-1" '+(index<=0?"disabled":"")+'>上一页</button><button type="button" class="action" data-nav="'+which+':1" '+(index>=last?"disabled":"")+'>下一页</button>';
  }
  function dayFit(day,filter){
    if(filter==="all")return true;
    if(filter.includes(":")){const [a,b]=filter.split(":").map(Number);return day>=a&&day<=b;}
    return Number(filter)===day;
  }
  function passes(p){
    if(!confirmed(p) || !coreKnown(p.run))return false;
    const r=p.run,scope=p.scope||"map";
    if(f("core")!=="all"&&getCore(r)!==f("core"))return false;
    if(!passesOutcome(r,f("outcome"))||!dayFit(p.day,f("day")))return false;
    if(f("timing")!=="all"&&entered(p)!==(f("timing")==="post"))return false;
    if(el("multiOnly").checked && (p.single_option || p.offers.length<2))return false;
    return f("scope")==="all" || scope===f("scope");
  }
  const pairLabel = () => f("mode")==="pvp"?["当日胜场","当日败场"]:["十胜组",({"non":"未十胜组","low":"0–3 胜组","mid":"4–9 胜组"})[f("baseline")]];
  function groupOf(p){
    if(f("mode")==="pvp")return p.pvp_result==="win"?0:p.pvp_result==="loss"?1:-1;
    const o=outcome(p.run);
    if(o==="ten")return 0;
    return o!=="open"&&passesOutcome(p.run,f("baseline"))?1:-1;
  }
  const choiceKey=(p,o)=>JSON.stringify([getCore(p.run),p.day,p.scope||"map",typeOf(o),nameOf(o)]);
  const bucket=()=>({n:0,picked:0,runs:new Set()});
  const groupKey=(p,o)=>JSON.stringify([p.scope||"map",typeOf(o),nameOf(o)]);
  function selected(p,o){return o.id && p.chosen?.id ? o.id===p.chosen.id : groupKey(p,o)===groupKey(p,p.chosen);}
  function summarize(){
    const matches=pages.filter(passes).filter(p=>groupOf(p)>=0), countsMap=new Map();
    const needle=f("search").trim().toLocaleLowerCase();
    for(const p of matches){
      const unique=new Map();
      for(const opt of p.offers){
        const k=choiceKey(p,opt);const first=unique.get(k);
        if(!first || selected(p,opt))unique.set(k,opt);
      }
      for(const [k,opt] of unique){
        const row=counts(countsMap,k,()=>({key:k,core:getCore(p.run),day:p.day,scope:p.scope||"map",type:typeOf(opt),name:nameOf(opt),g:[bucket(),bucket()]}));
        const a=row.g[groupOf(p)];a.n++;a.runs.add(p.run_id);if(selected(p,opt))a.picked++;
      }
    }
    function hit(o){return !needle || (nameOf(o)+" "+(categories[typeOf(o)]||typeOf(o))).toLocaleLowerCase().includes(needle);}
    visibleChoices=[...countsMap.values()].filter(v=>(!el("both").checked || v.g.every(g=>g.n)) && hit({name:v.name,type:v.type}));
    visibleChoices.sort((a,b)=>Math.min(...b.g.map(g=>g.runs.size))-Math.min(...a.g.map(g=>g.runs.size)) ||
      b.g.reduce((s,g)=>s+g.n,0)-a.g.reduce((s,g)=>s+g.n,0) || a.day-b.day || a.name.localeCompare(b.name,"zh"));
    const compared=new Set(visibleChoices.map(v=>v.key));
    visiblePages=matches.filter(p=>p.offers.some(o=>compared.has(choiceKey(p,o)))).filter(p=>!selection.drill||p.offers.some(o=>choiceKey(p,o)===selection.drill));
    if(selection.runId) {
      visiblePages=(selection.runAll?pages.filter(confirmed):visiblePages).filter(p=>p.run_id===selection.runId);
    }
  }
  const windowRows=(rows,k)=>rows.slice(selection[k]*PAGE_SIZE,(selection[k]+1)*PAGE_SIZE);
  function compCell(g){return g.n?'<b>'+g.picked+' / '+g.n+'（'+pct(g.picked,g.n)+'）</b>'+quote(g.runs.size+" 局出现"):"—"+quote("0 局出现");}
  function renderCompare(){
    const groups=pairLabel();
    el("baselineLabel").hidden=f("mode")==="pvp";
    el("gA").textContent=groups[0]+" 选 / 遇";el("gB").textContent=groups[1]+" 选 / 遇";
    const items=windowRows(visibleChoices,"choice");
    el("choiceRows").innerHTML=items.map((v,index)=>{
      const [a,b]=v.g;const difference=a.n&&b.n?100*(a.picked/a.n-b.picked/b.n):null;
      return '<tr><td>'+esc(v.core)+'</td><td>第 '+esc(v.day)+' 天</td><td><button type="button" class="rowlink" data-choice="'+(index+selection.choice*PAGE_SIZE)+'">'+esc(v.name)+'</button>'+quote((scopeNames[v.scope]||v.scope)+" / "+(categories[v.type]||v.type||"未分类"))+'</td><td class="compCell">'+compCell(a)+'</td><td class="compCell">'+compCell(b)+'</td><td class="num '+(difference>0?"gain":difference<0?"loss":"")+'">'+(difference===null?"—":(difference>0?"+":"")+difference.toFixed(1)+" 点")+'</td></tr>';
    }).join("")||'<tr><td colspan="6" class="empty">此条件下没有可对照的已确认选择。可放宽核心、游戏日或时点。</td></tr>';
    pager("choicePager",visibleChoices.length,selection.choice,"choice");
    renderEvidence();
  }
  function renderEvidence(){
    const approach=selection.drill?JSON.parse(selection.drill):null;
    el("drill").textContent=approach?approach[0]+"，第 "+approach[1]+" 天遇到“"+approach[4]+"”的记录":
      selection.runId?"局 "+runNo.get(selection.runId)+" 的全部已确认选择":"";
    el("clearDrill").hidden=!(selection.drill||selection.runId);
    const rows=windowRows(visiblePages,"page");
    el("pageRows").innerHTML=rows.map(p=>{
      const alt=(p.offers||[]).map(o=>esc(nameOf(o))).join("、");
      const result=p.pvp_result==="win"?"当日胜":p.pvp_result==="loss"?"当日负":"当日结果未确认";
      const after=entered(p);const phase=after===null?"时点未确认":after?"拿核心后":"拿核心前";
      const context=({Encounter:"遭遇中选择",Loot:"战利品",LevelUp:"升级奖励"})[p.context]||p.context||"";
      return '<tr><td>局 '+runNo.get(p.run_id)+quote(timeOf(p))+'</td><td>第 '+esc(p.day)+' 天'+quote(p.hour==null?"":"第 "+p.hour+" 时段")+'</td><td>'+esc(getCore(p.run))+quote(phase)+'</td><td>'+outcomeBadge(p.run)+quote(result)+'</td><td>'+esc(nameOf(p.chosen))+quote(scopeNames[p.scope||"map"]||p.scope)+'</td><td class="multi">'+alt+'</td><td>'+esc(p.source||"")+quote(context)+'</td></tr>';
    }).join("")||'<tr><td colspan="7" class="empty">此条件下没有选择记录。</td></tr>';
    pager("pagePager",visiblePages.length,selection.page,"page");
  }
  function evidenceText(r){
    if(typeof r.core_evidence==="string")return r.core_evidence;
    const v=r.core_evidence||{};
    if(typeof v.text==="string")return v.text;
    const phase=r.core_day!=null?"第 "+r.core_day+" 天"+(r.core_hour!=null?"第 "+r.core_hour+" 时段":""):"";
    const opts=v.offers||r.core_offers;
    const offered=Array.isArray(opts)?opts.map(safeName).filter(Boolean).join("、"):"";
    return [phase,r.core_source,offered?"候选："+offered:""].filter(Boolean).join("，")||"未发现确认选择记录";
  }
  function renderRuns(){
    visibleRuns=runs.filter(r=>(f("runCore")==="all"||getCore(r)===f("runCore"))&&passesOutcome(r,f("runOutcome")));
    el("runRows").innerHTML=windowRows(visibleRuns,"run").map(r=>{
      const evidence=evidenceText(r);
      const i=runNo.get(r.run_id);const stamp=clock(r.started_at_ms)||r.start_time||"时间未记录";
      const opts=(r.core_options||[]).map(safeName).filter(Boolean);
      const proof=coreKnown(r)?'<details><summary>'+esc([r.core_day!=null?"第 "+r.core_day+" 天":"",r.core_hour!=null?"第 "+r.core_hour+" 时段":"",r.core_source||""].filter(Boolean).join(" / ")||"选芯记录")+'</summary>'+quote(evidence)+quote(clock(r.core_pick_ms))+(opts.length?quote("当时可选："+opts.join("、")):"")+'</details>':esc(evidence);
      return '<tr><td>'+esc(stamp)+quote("局 "+i)+'</td><td>'+esc(getCore(r))+'</td><td>'+outcomeBadge(r)+'</td><td>'+(r.final_day!=null?"第 "+esc(r.final_day)+" 天":"—")+'</td><td class="multi">'+proof+'</td><td><button type="button" class="rowlink" data-run="'+esc(r.run_id)+'">看该局路线</button></td></tr>';
    }).join("")||'<tr><td colspan="6" class="empty">没有符合筛选条件的对局。</td></tr>';
    pager("runPager",visibleRuns.length,selection.run,"run");
  }
  function update(){summarize();renderCompare();}
  const stocks=data.stock_pages||[];
  createOptions("stockCore",coreOptions.filter(([v])=>v==="all" || runs.some(r=>coreKnown(r)&&getCore(r)===v)));
  const stockDays=[...new Set(stocks.map(p=>p.day).filter(Number.isInteger))].sort((a,b)=>a-b);
  createOptions("stockDay",[["3:7","第 3–7 天合计"],["all","所有游戏日"],...stockDays.map(d=>[d,"单看第 "+d+" 天"])]);
  const stockExamples=[["引燃核心","鹰之护符"],["武装核心","脉冲步枪"],["暴击核心","节拍器"]];
  el("stockExamples").innerHTML=stockExamples.filter(([c,n])=>stocks.some(p=>getCore(runMap.get(p.run_id)||{})===c&&p.offers?.some(o=>nameOf(o)===n))).map(([c,n])=>'<button class="action" type="button" data-stock-core="'+esc(c)+'" data-stock-name="'+esc(n)+'">'+esc(c.replace(/核心$/,"")+" / "+n)+'</button>').join("");
  function calcStock(){
    const lookup=new Map(),needle=f("stockSearch").trim().toLocaleLowerCase();
    for(const p of stocks){
      const r=runMap.get(p.run_id);if(!r||!coreKnown(r)||outcome(r)==="open"||p.after_core!==true||!dayFit(p.day,f("stockDay")))continue;
      const core=getCore(r);if(f("stockCore")!=="all"&&f("stockCore")!==core)continue;
      const selectedIds=new Set(p.selected_ids||[]), options=new Map();
      for(const o of p.offers||[]){
        const name=nameOf(o);if(needle&&!name.toLocaleLowerCase().includes(needle))continue;
        const previous=options.get(name);
        if(!previous)options.set(name,{name,type:typeOf(o),taken:selectedIds.has(o.id)});
        else if(selectedIds.has(o.id))previous.taken=true;
      }
      for(const o of options.values()){
        const entry=counts(lookup,JSON.stringify([core,o.name]),()=>({core,name:o.name,type:o.type,g:[bucket(),bucket()]}));
        const a=entry.g[outcome(r)==="ten"?0:1];a.n++;a.picked+=Number(o.taken);a.runs.add(r.run_id);
      }
    }
    stockRows=[...lookup.values()].sort((a,b)=>Math.min(...b.g.map(g=>g.runs.size))-Math.min(...a.g.map(g=>g.runs.size)) ||
      (b.g[0].n+b.g[1].n)-(a.g[0].n+a.g[1].n) || a.name.localeCompare(b.name,"zh"));
  }
  function renderStock(){
    const cell=g=>g.n?compCell(g):'<b>0 / 0（未遇见）</b>'+quote("0 局出现");
    el("stockRows").innerHTML=windowRows(stockRows,"stock").map(r=>{
      const [a,b]=r.g;
      const delta=a.n&&b.n?100*(a.picked/a.n-b.picked/b.n):null;
      return '<tr><td>'+esc(r.core)+'</td><td>'+esc(r.name)+quote(categories[r.type]||r.type)+'</td><td class="compCell">'+cell(a)+'</td><td class="compCell">'+cell(b)+'</td><td class="num">'+(delta===null?"—":(delta>0?"+":"")+delta.toFixed(1)+" 点")+'</td></tr>';
    }).join("")||'<tr><td colspan="5" class="empty">没有符合条件的完整展示页。</td></tr>';
    pager("stockPager",stockRows.length,selection.stock,"stock");
  }
  function stockUpdate(){selection.stock=0;calcStock();renderStock();}
  const itemCores=data.item_choices?.cores;
  const phaseNames={all:"整局",d1_3:"第 1–3 天",d4_7:"第 4–7 天",d8_12:"第 8–12 天",d13_plus:"第 13 天起"};
  let itemRows=[];
  function renderItemChoices(){
    function outcomeCell(pair, direction=0){
      const [ten,total]=pair;
      const rate=pct(ten,total);
      const mark=direction>0?'<span class="higher">↑ '+rate+'</span>':
                 direction<0?'<span class="lower">↓ '+rate+'</span>':rate;
      return '<td>'+mark+quote(ten+' / '+total)+'</td>';
    }
    el("itemChoiceRows").innerHTML=windowRows(itemRows,"itemChoice").map(({row,delta})=>{
      const gap=delta===null?"—":(delta>0?"+":"")+(100*delta).toFixed(1);
      const title=esc(row.n)+(row.unknown?quote("另有 "+row.unknown+" 次展示未计"):"");
      return '<tr><td>'+title+'</td>'+outcomeCell(row.chosen,delta)+outcomeCell(row.skipped)+
        '<td class="num">'+gap+'</td><td class="num">'+int(row.picks)+' / '+int(row.offers)+'</td></tr>';
    }).join("")||'<tr><td class="empty" colspan="5">此条件下没有道具记录。</td></tr>';
    pager("itemChoicePager",itemRows.length,selection.itemChoice,"itemChoice");
  }
  function filterItemChoices(){
    const group=itemCores[f("itemChoiceCore")], phase=group?.phases?.[f("itemChoicePhase")];
    const needle=f("itemChoiceSearch").trim().toLocaleLowerCase(), sort=f("itemChoiceSort");
    itemRows=(phase?.rows||[]).filter(row=>row.n.toLocaleLowerCase().includes(needle)).map(row=>{
      const [a,b]=row.chosen,[c,d]=row.skipped;
      return {row,picked:b?a/b:null,delta:b&&d?(a*d-c*b)/(b*d):null};
    }).sort((a,b)=>{
      const x=a[sort],y=b[sort];
      if(x===null && y!==null)return 1;
      if(y===null && x!==null)return -1;
      return y-x || b.row.offers-a.row.offers || a.row.n.localeCompare(b.row.n,"zh-CN");
    });
    selection.itemChoice=0;renderItemChoices();
  }
  function setItemPhases(){
    const previous=f("itemChoicePhase");
    const phases=Object.keys(itemCores[f("itemChoiceCore")]?.phases||{});
    createOptions("itemChoicePhase",phases.map(key=>[key,phaseNames[key]||key]));
    if(phases.includes(previous))el("itemChoicePhase").value=previous;
    else if(phases.includes("all"))el("itemChoicePhase").value="all";
    filterItemChoices();
  }
  if(itemCores){
    el("itemChoices").hidden=false;el("itemChoicesLink").hidden=false;
    const cores=Object.entries(itemCores).sort((a,b)=>b[1].runs-a[1].runs || a[0].localeCompare(b[0],"zh-CN"));
    createOptions("itemChoiceCore",cores.map(([name])=>[name,name]));
    el("itemChoiceCore").addEventListener("change",setItemPhases);
    el("itemChoicePhase").addEventListener("change",filterItemChoices);
    el("itemChoiceSort").addEventListener("change",filterItemChoices);
    el("itemChoiceSearch").addEventListener("input",filterItemChoices);
    setItemPhases();
  }
  for(const id of ["stockCore","stockDay","stockSearch"])el(id).addEventListener(id==="stockSearch"?"input":"change",stockUpdate);
  el("stockReset").addEventListener("click",()=>{el("stockCore").value="all";el("stockDay").value="3:7";el("stockSearch").value="";stockUpdate();});
  function defaults(){
    for(const [id,val] of Object.entries({core:"all",mode:"run",baseline:"non",outcome:"all",timing:"post",scope:"map",day:"all",search:""}))el(id).value=val;
    el("both").checked=false;el("multiOnly").checked=true;resetPages();
  }
  for(const id of ["core","mode","baseline","outcome","timing","scope","day","search","both","multiOnly"]){
    el(id).addEventListener(id==="search"?"input":"change",()=>{resetPages();update();});
  }
  for(const id of ["runCore","runOutcome"])el(id).addEventListener("change",()=>{selection.run=0;renderRuns();});
  el("reset").addEventListener("click",()=>{defaults();update();});
  el("clearDrill").addEventListener("click",()=>{selection.drill=null;selection.runId=null;selection.runAll=false;selection.page=0;update();});
  document.addEventListener("click",event=>{
    const button=event.target.closest("button");if(!button)return;
    if(button.hasAttribute("data-stock-core")){
      el("stockCore").value=button.dataset.stockCore;el("stockSearch").value=button.dataset.stockName;el("stockDay").value="3:7";stockUpdate();return;
    }
    if(button.hasAttribute("data-over-core")||button.hasAttribute("data-finding")){
      defaults();
      const finding=button.hasAttribute("data-finding")?(data.findings||data.sample?.findings||[])[Number(button.dataset.finding)]:null;
      const core=button.dataset.overCore||finding?.core;
      if(finding?.scope==="stock"){
        if(knownCores.includes(core))el("stockCore").value=core;
        else el("stockCore").value="all";
        el("stockDay").value=stockDays.includes(Number(finding.day))?String(finding.day):"3:7";
        el("stockSearch").value=finding.query||finding.option||"";
        stockUpdate();update();el("stock").scrollIntoView();return;
      }
      if(core===unknown){
        el("runCore").value=core;el("runOutcome").value="all";selection.run=0;renderRuns();update();el("runs").scrollIntoView();return;
      }
      if(core&&knownCores.includes(core))el("core").value=core;
      if(finding?.day&&observedDays.includes(Number(finding.day)))el("day").value=String(finding.day);
      if(finding?.scope&&[...el("scope").options].some(o=>o.value===finding.scope))el("scope").value=finding.scope;
      if(finding?.mode==="pvp")el("mode").value="pvp";
      if(finding?.timing==="pre")el("timing").value="pre";
      if(finding?.query||finding?.option)el("search").value=finding.query||finding.option;
      update();el("compare").scrollIntoView();return;
    }
    if(button.hasAttribute("data-choice")){
      const v=visibleChoices[Number(button.dataset.choice)];if(!v)return;
      selection.drill=v.key;selection.runId=null;selection.runAll=false;selection.page=0;update();el("evidence").scrollIntoView();return;
    }
    if(button.hasAttribute("data-run")){
      selection.runId=button.dataset.run;selection.runAll=true;selection.drill=null;selection.page=0;update();el("evidence").scrollIntoView();return;
    }
    if(button.hasAttribute("data-nav")){
      const [which,delta]=button.dataset.nav.split(":");
      const all={choice:visibleChoices,page:visiblePages,run:visibleRuns,stock:stockRows,itemChoice:itemRows}[which];if(!all)return;
      selection[which]=Math.min(Math.max(0,Math.ceil(all.length/PAGE_SIZE)-1),Math.max(0,selection[which]+Number(delta)));
      if(which==="run")renderRuns();else if(which==="page")renderEvidence();else if(which==="stock")renderStock();else if(which==="itemChoice")renderItemChoices();else renderCompare();
    }
  });
  renderOverview();defaults();update();renderRuns();stockUpdate();
})();
