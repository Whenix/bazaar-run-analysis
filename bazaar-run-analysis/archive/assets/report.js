// Reuse each embedded illustration across the route.
const art = new Map(Object.entries(run.art || {}).map(([id, uri]) => {
  const prefix = 'data:image/webp;base64,';
  if (!uri.startsWith(prefix)) return [id, uri];
  const bytes = Uint8Array.from(atob(uri.slice(prefix.length)), c => c.charCodeAt(0));
  return [id, URL.createObjectURL(new Blob([bytes], {type:'image/webp'}))];
}));
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sum = rows => rows.reduce((n, row) => n + row.amount, 0);
const icon = key => '<svg class="icon" aria-hidden="true"><use href="#i-' + key + '"/></svg>';
const when = hour => hour === 0 ? '日初' : 'H' + hour;
const missing = text => '<span class="empty">' + esc(text) + '</span>';
const group = (rows, keyFn) => {
  const result = new Map();
  for (const row of rows) {
    const key = keyFn(row);
    if (!result.has(key)) result.set(key, []);
    result.get(key).push(row);
  }
  return result;
};
function img(row, cls = 'thumb') {
  const uri = art.get(row.tid);
  return uri ? '<img class="' + cls + '" src="' + esc(uri) + '" alt="" loading="lazy" decoding="async">' : '';
}
function chips(rows, collapse = false) {
  const bundles = collapse ? [...group(rows, r => JSON.stringify([r.tid || r.name, r.kind])).values()] : rows.map(r => [r]);
  return '<div class="chips">' + bundles.map(list => {
    const r = list[0], skill = r.kind === '技能';
    const info = list.map(x => [x.hour != null ? when(x.hour) : '', x.source, x.method].filter(Boolean).join(' · '));
    const sale = Object.hasOwn(r,'gold') ? (list.every(x => x.gold != null) ?
      '<span class="sale-value">' + list.reduce((n,x) => n + x.gold,0) + ' 金</span>' : '<span class="muted">实收未录</span>') : '';
    return '<span class="chip' + (skill ? ' skill' : '') + '" title="' + esc([...new Set(info)].join(' / ')) + '">' +
      img(r) + '<b>' + esc(r.name) + (list.length > 1 ? ' ×' + list.length : '') + '</b>' + sale + (skill ? '<em>技能</em>' : '') + '</span>';
  }).join('') + '</div>';
}
const kindNames = {merchant:'商店', shop:'商店', monster:'野怪', pve:'野怪', combat:'野怪', event:'事件', pedestal:'事件', step:'事件'};
function choiceCard(c, steps) {
  const category = kindNames[c.kind] || '事件';
  const glyph = category === '商店' ? 'shop' : category === '野怪' ? 'fight' : 'event';
  const choices = [];
  for (const s of steps || []) {
    const previous = choices.at(-1);
    if (previous && s.tid === previous.tid && s.price === previous.price) previous.count++;
    else choices.push({...s, count:1});
  }
  const trail = choices.length ? '<div class="event-steps"><small>子选择</small>' + choices.map(s =>
    '<span>' + esc(s.name) + (s.count > 1 ? ' ×' + s.count : '') +
    (s.price > 0 ? '（' + (s.count > 1 ? '每次 ' : '') + s.price + ' 金）' : '') + '</span>').join(' › ') + '</div>' : '';
  return '<div class="node' + (c.selected ? ' on' : '') + '" data-option>' +
    (img(c, 'portrait') || '<span class="fallback">' + icon(glyph) + '</span>') +
    '<div><div class="category">' + category + (c.selected ? ' · 已选' : '') + '</div><b>' + esc(c.name) + '</b>' + trail + '</div></div>';
}
const outcomes = {
  win: {label:'胜利', short:'胜'}, loss: {label:'失败', short:'负'}, draw: {label:'平局', short:'平'},
  conflict: {label:'胜负待核', short:'?'}, unknown: {label:'胜负未记录', short:''}
};
function resultKey(fight) {
  return Object.hasOwn(outcomes, fight?.result) ? fight.result : 'unknown';
}
function dayLink(day) {
  const key = resultKey(day.fights.findLast(f => f.kind === 'PVP'));
  const text = '第 ' + day.day + ' 天', label = text + ' · ' + outcomes[key].label;
  return '<a href="#route-' + day.day + '" data-result="' + key + '" aria-label="' + label + '" title="' + label + '">' +
    text + (outcomes[key].short ? '<small aria-hidden="true">' + outcomes[key].short + '</small>' : '') + '</a>';
}
function calculatorLink(day) {
  const code = run.history?.boards?.[day];
  if (!code) return '<span class="muted no-loadout">未记录开战阵容</span>';
  return '<a class="try-board" target="_blank" rel="noopener" href="BazaarCalc/大巴扎伤害计算器.html#board=' +
    esc(code) + '" title="导入第 ' + day + ' 天玩家对战的上阵物品、背包和技能">用计算器试摆 ↗</a>';
}
function pvp(fight, selected, day) {
  const key = resultKey(fight);
  const timed = Number.isFinite(fight?.duration_s);
  const measured = timed && fight.duration_s > 0 && Number.isFinite(fight.damage) && key !== 'conflict';
  const duration = measured ? fight.duration_s + ' 秒' : timed ? '用时约 ' + Math.round(fight.duration_s) + ' 秒' : '时长未记录';
  const damage = measured ? '<span title="含打盾及致命一击溢出，按逐日攻防口径统计">' +
    (fight.estimated ? '回放估算伤害 ' : '实战伤害 ') + fight.damage.toLocaleString('zh-CN') + '</span>' : '';
  const summary = selected ? '<span class="combat-summary"><span class="combat-result" data-result="' + key + '">' +
    outcomes[key].label + '</span><span class="combat-time">' + duration + '</span>' + damage + '</span>' : '';
  return '<div class="node pvp' + (selected ? ' on' : '') + '" data-option><h4>' + icon('fight') + '玩家对战' + summary + '</h4>' +
    '<div class="card-board">' + inventoryRow('上阵', fight?.items) + inventoryRow('仓库', fight?.stash) +
    duelDetails(fight, day) + '</div></div>';
}
function gainGroups(rows, chosen) {
  return [...group(rows, r => JSON.stringify([r.source, r.method])).values()].map(list => {
    const {source, method} = list[0];
    const parts = (source || '').split(' · ');
    if (parts[0] === chosen) parts.shift();
    let action = method || '';
    const price = /^购买（(\d+) 金）$/.exec(action);
    if (price && list.length > 1) action = '每件 ' + price[1] + ' 金';
    const label = [...parts, action].filter(Boolean).join(' · ');
    return '<div class="gain-set">' + (label ? '<small>' + esc(label) + '</small>' : '') + chips(list, true) + '</div>';
  }).join('');
}
function laneRows(d) {
  const hours = routeHours.get(d.day);
  return [...hours].sort((a,b) => a-b).flatMap(hour => {
    const pages = d.hours.filter(x => x.hour === hour);
    if (!pages.length) pages.push({hour,choices:[]});
    return pages.map((page, i) => {
      const last = i === pages.length - 1;
      const fight = d.fights.find(f => f.hour === hour && f.kind === 'PVP');
      const isPvp = page.choices.some(c => c.kind === 'pvp') || (fight && !page.choices.length);
      const gains = last ? (d.gains || []).filter(r => r.hour === hour) : [];
      const sales = last ? (d.sales || []).filter(r => r.hour === hour) : [];
      const credits = last ? (d.credits || []).filter(r => r.hour === hour) : [];
      const effects = last ? (d.effects || []).filter(r => r.hour === hour) : [];
      let nodes;
      if (isPvp) nodes = pvp(fight, Boolean(fight) || page.choices.some(c => c.selected), d.day);
      else if (page.choices.length) nodes = page.choices.map(c => choiceCard(c, c.selected ? page.steps : null)).join('') +
        (page.label ? '<small class="muted">' + esc(page.label) + '</small>' : '');
      else nodes = '<div class="node missing">' + esc(page.label || '路线未记录') + '</div>';
      if (hour === 0 && i === 0) {
        const gold = d.opening_gold ?? (d.day === 1 ? run.income.opening_gold : null);
        const balance = gold == null ? '收入前余额未记录' : '收入前余额 <b>' + esc(gold) + ' 金</b>';
        nodes = '<div class="node start">日初结算<span class="opening-balance">' + balance + '</span></div>' +
          (page.choices.length || isPvp ? nodes : '');
      }
      const soldIds = new Set(sales.filter(s => s.gold != null).map(s => s.id));
      const otherCredits = credits.filter(r => r.kind !== 'sale' || !soldIds.has(r.id));
      const money = [...group(otherCredits, r => r.source)].map(([source, rs]) =>
        '<div class="cash">' + esc(source) + ' <b>+' + sum(rs) + ' 金</b></div>').join('');
      return '<div class="lane' + (isPvp ? ' pvp-lane' : '') + '" id="h-' + d.day + '-' + hour + (i ? '-' + i : '') + '">' +
        '<div class="hour">' + when(hour) + '</div><div class="choices">' + nodes + '</div><div class="receipts">' +
        gainGroups(gains, page.choices.find(c => c.selected)?.name) + effects.map(e =>
          '<div class="effect">' + esc(e.source) + ' · <b>' + esc(e.name) + '</b></div>').join('') + money +
        (sales.length ? '<div class="gain-set"><small>卖出</small>' + chips(sales, true) + '</div>' : '') +
        (!gains.length && !credits.length && !effects.length && !sales.length && last ? missing(run.itemsAvailable ? '未见新获记录' : '新获记录不全') : '') + '</div></div>';
    });
  }).join('');
}
function mapDay(d) {
  const partial = run.income.notes?.[d.day] || (!run.income.complete && !d.credits?.length);
  const daily = partial && !d.credits?.length ? '收入未记录' :
    '当天' + (partial ? '已确认' : '') + '收入 <b>' + sum(d.credits || []) + ' 金</b>';
  return '<section class="day" data-day="' + d.day + '" id="route-' + d.day + '"><div class="section-head"><h2>第 ' + d.day +
    ' 天</h2>' + calculatorLink(d.day) + '<span class="day-cash">' + daily + '</span></div><div class="map"><div class="maphead">' +
    '<span>时段</span><span>可选事件</span><span>本小时收获与出售</span></div><div class="lanes"><svg class="wires" aria-hidden="true"></svg>' +
    laneRows(d) + '</div></div>' + fightTable(d) + (run.income.notes?.[d.day] ? '<p class="note">' + esc(run.income.notes[d.day]) + '</p>' : '') + '</section>';
}
function drawWires() {
  for (const map of $$('.lanes')) {
    const box = map.getBoundingClientRect();
    const paths = [];
    let previous = null;
    for (const lane of $$('.lane', map)) {
      const nodes = $$('[data-option]', lane), old = previous;
      if (old) {
        const a = old.getBoundingClientRect();
        const x = a.left + a.width / 2 - box.left, y = a.bottom - box.top;
        for (const n of nodes) {
          const b = n.getBoundingClientRect();
          const u = b.left + b.width / 2 - box.left, v = b.top - box.top, m = (y + v) / 2;
          const active = n.classList.contains('on');
          const path = '<path d="M' + x + ' ' + y + ' C' + x + ' ' + m + ' ' + u + ' ' + m + ' ' + u + ' ' + v +
            '" fill="none" stroke="' + (active ? '#267159' : '#b7c1ae') + '" stroke-width="' + (active ? 2.5 : 1.1) + '"/>';
          if (active) paths.push(path); else paths.unshift(path);
        }
      }
      previous = nodes.find(n => n.classList.contains('on'));
    }
    $('.wires', map).innerHTML = paths.join('');
  }
}
const tierNames = {Bronze:'青铜', Silver:'白银', Gold:'黄金', Diamond:'钻石', Legendary:'传说'};
function inventoryRow(label, items) {
  const positioned = items?.length && items.every(c => Number.isInteger(c.slot) && c.slot >= 0 &&
    Number.isInteger(c.span) && c.span > 0 && c.slot + c.span <= 10);
  const cards = (items || []).map(c => {
    const span = [1, 2, 3].includes(c.span) ? c.span : 1;
    const column = positioned ? (c.slot + 1) + ' / span ' + span : 'span ' + span;
    const detail = [c.name, tierNames[c.tier] || c.tier, c.enchant && enchantLabel(c.enchant)].filter(Boolean).join(' · ');
    return '<div class="loadout-card" role="img" aria-label="' + esc(detail) + '" title="' + esc(detail) +
      '" data-tier="' + esc(c.tier) + '" style="grid-column:' + column + '">' + img(c, 'card-face') +
      '<span>' + esc(c.name) + '</span></div>';
  }).join('');
  return '<div class="inventory-row"><strong>' + label + '</strong><div class="inventory-cards' +
    (cards ? '' : ' empty-row') + '">' + (cards || missing(items == null ? '未记录' : '空')) + '</div></div>';
}
function fightTable(d) {
  const rows = new Map(), notes = [];
  for (const f of d.fights) {
    const label = when(f.hour) + ' ' + (f.kind === 'PVP' ? '玩家对战' : f.label);
    if (!f.items?.length) notes.push(label + (f.items == null ? ' · 上阵未记录' : ' · 空场'));
    for (const r of f.items || []) {
      const key = r.id || r;
      if (!rows.has(key)) rows.set(key, {item:r, lastHour:f.hour});
      rows.get(key).lastHour = Math.max(f.hour,rows.get(key).lastHour);
    }
  }
  const body = [...rows.values()].map(({item:r,lastHour}) => {
    const o = run.origins[r.id];
    const sourceLine = s => '<a class="source-link" href="#h-' + s.day + '-' + s.hour + '" aria-label="查看第 ' + s.day + ' 天 ' + when(s.hour) +
      ' 的路线">第 ' + s.day + ' 天 · ' + when(s.hour) + '</a> ' + esc(s.source);
    let source = o ? sourceLine(o) + '<span class="method">' + esc(o.method) + '</span>' : '来源未记录';
    for (const gain of merges.get(r.id) || []) {
      if (gain.day > d.day || (gain.day === d.day && gain.hour > lastHour)) continue;
      const simultaneous = gain.day === d.day && gain.hour === lastHour ? '（与战斗先后未录）' : '';
      source += '<span class="method">合成材料 · ' + sourceLine(gain) + ' · ' + esc(gain.method.split('，')[0]) + simultaneous + '</span>';
    }
    return '<tr><td><span class="item">' + img(r) + esc(r.name) + '</span></td><td>' + source + '</td></tr>';
  }).join('');
  const table = body ? '<table class="fight-table"><thead><tr><th scope="col">道具</th><th scope="col">获得来源</th></tr></thead><tbody>' + body + '</tbody></table>' : '';
  if (!d.fights.length) notes.push('当天未见战斗记录');
  return '<details class="panel item-sources"><summary>实战道具来源</summary>' + table +
    (notes.length ? '<p class="fight-note">' + esc(notes.join(' / ')) + '</p>' : '') + '</details>';
}
const moneyLabel = (amount, partial) => '<span class="money">' + (partial ? '<small>已确认 </small>' : '') + amount + ' <small>金</small></span>';
const stamp = r => '第 ' + r.day + ' 天 ' + when(r.hour);
function routeStamp(r) {
  if (!Number.isInteger(r?.day) || !Number.isInteger(r.hour)) return '';
  const hours = routeHours.get(r.day);
  if (!hours) return esc(stamp(r));
  const target = hours.has(r.hour) ? '#h-' + r.day + '-' + r.hour : '#route-' + r.day;
  return '<a class="source-link" href="' + target + '">' + esc(stamp(r)) + '</a>';
}
function collectItemSources() {
  const records = new Map();
  function entry(item) {
    const key = item.id || item;
    if (!records.has(key)) records.set(key, {index:records.size + 1});
    const r = records.get(key);
    r.name ||= item.name;
    r.tid ||= item.tid;
    r.origin ||= run.origins?.[item.id];
    return r;
  }
  for (const [id, o] of Object.entries(run.origins || {})) {
    if (o.kind === '道具' && o.name) entry({...o, id});
  }
  for (const day of run.days) {
    for (const g of day.gains || []) {
      if (g.kind === '技能') continue;
      const r = entry(g);
      r.origin = g;
      r.mergedInto = g.merged_into;
    }
    for (const f of day.fights) for (const [cards, place] of [[f.items, '上阵'], [f.stash, '背包']]) {
      for (const item of cards || []) {
        entry(item).seen = {day:day.day, hour:f.hour, place, final:f.kind === 'PVP' && day === run.days.at(-1) && f.hour === 6};
      }
    }
    for (const sale of day.sales || []) entry(sale).sale = sale;
    for (const credit of day.credits || []) {
      if (credit.kind !== 'sale') continue;
      const r = entry(credit);
      r.name ||= credit.source.replace(/^卖出 · /, '');
      r.sale = {...r.sale, day:credit.day, hour:credit.hour, gold:credit.amount};
      r.credited = true;
    }
  }
  return records;
}
function originDescription(o) {
  if (!o) return '来源未记录';
  return [o.source, o.method?.split('，并入')[0]].filter(Boolean).join(' · ') || '来源未记录';
}
function allItemSources() {
  const records = [...itemSources.values()].sort((a,b) => {
    const x = a.origin || a.seen || a.sale, y = b.origin || b.seen || b.sale;
    return (x?.day ?? Infinity) - (y?.day ?? Infinity) || (x?.hour ?? Infinity) - (y?.hour ?? Infinity) || a.index - b.index;
  });
  const rows = records.map(r => {
    const o = r.origin, s = r.sale;
    let disposition = '后续未记录';
    if (s) disposition = routeStamp(s) + ' 卖出 · ' + (s.gold == null ? '实收未记录' : s.gold + ' 金');
    else if (r.mergedInto) {
      const target = itemSources.get(r.mergedInto);
      disposition = target ? '并入 <a class="source-link" href="#origin-' + target.index + '">' + esc(target.name) + '</a>' : '并入同名道具';
    } else if (r.seen) disposition = r.seen.final ? '末场' + r.seen.place : '最近见于 ' + routeStamp(r.seen) + ' · ' + r.seen.place;
    const source = o?.method === '首次见于持有记录' ? '来源未记录 · 首次见于持有记录' : esc(originDescription(o));
    return '<tr id="origin-' + r.index + '"><td><span class="item">' + img(r) + esc(r.name || '道具名未记录') +
      '</span></td><td>' + (o ? '<span class="acquired">' + routeStamp(o) + '</span> <span class="method">' + source + '</span>' : source) +
      '</td><td>' + disposition + '</td></tr>';
  }).join('');
  return '<section class="grand panel" id="item-origins"><div class="subhead"><h2>道具来源</h2></div>' +
    (rows ? '<table class="fight-table"><thead><tr><th scope="col">道具</th><th scope="col">来源与取得记录</th>' +
      '<th scope="col">去向</th></tr></thead><tbody>' + rows + '</tbody></table>' : '<p class="note">本局缺少道具记录。</p>') + '</section>';
}
function incomeLine(title, detail, value) {
  return '<div class="income-line"><div><b>' + esc(title) + '</b><small>' + esc(detail) +
    '</small></div><strong>' + esc(value) + '</strong></div>';
}
function saleBreakdown(rows) {
  function originLink(r) {
    const o = r.origin;
    const label = o?.method === '首次见于持有记录' ? '未记录（' + stamp(o) + ' 首次见到）' :
      o ? stamp(o) + ' ' + originDescription(o) : '未记录';
    return '<a class="source-link" href="#origin-' + r.index + '">来源 · ' +
      esc(label) + '</a>';
  }
  const sold = [...itemSources.values()].filter(r => r.sale);
  const credited = rows.map(receipt => itemSources.get(receipt.id || receipt));
  const lines = [...group(credited, r => r.tid || r.name).values()].map(sales => {
    const title = esc(sales[0].name) + (sales.length > 1 ? ' ×' + sales.length : '');
    const receipts = sales.map(r => '<small>' + stamp(r.sale) + ' 卖出 · ' + r.sale.gold + ' 金　' + originLink(r) + '</small>');
    return '<div class="income-line"><div><b>' + title + '</b>' + receipts.join('') + '</div><strong>+' +
      sales.reduce((n,r) => n + r.sale.gold, 0) + ' 金</strong></div>';
  }).join('');
  const notes = [...group(sold.filter(r => !r.credited), r => r.sale.gold == null ? '实收未记录' : r.sale.gold + ' 金售出')].map(([label, sales]) => {
    const items = sales.map(r => '<small>' + esc(r.name) + ' · ' + stamp(r.sale) + '　' + originLink(r) + '</small>');
    return '<div class="sale-notes"><b>' + label + '（' + sales.length + ' 件）</b>' + items.join('') + '</div>';
  });
  return '<div class="income-lines">' + lines + '</div>' + notes.join('');
}
function rewardBreakdown(kind, rows) {
  if (kind === 'daily') {
    return [...group(rows, r => r.amount).values()].map(rs => {
      const days = rs.map(r => r.day);
      const dates = days.length > 1 && days.every((n,i) => n === days[0] + i)
        ? '第 ' + days[0] + ' 至 ' + days.at(-1) + ' 天' : '第 ' + days.join('、') + ' 天';
      return incomeLine('日初每次 ' + rs[0].amount + ' 金', dates, '+' + sum(rs) + ' 金');
    }).join('');
  }
  return [...group(rows, r => JSON.stringify([r.day,r.hour,r.source])).values()].map(rs => {
    const r = rs[0];
    let detail = stamp(r);
    if (kind === 'event') {
      const day = run.days.find(d => d.day === r.day);
      const awards = (day?.gains || []).filter(g => g.hour === r.hour && g.source === r.source &&
        /^(免费领取|领取|升级奖励|战利品|事件发放)(，|$)/.test(g.method));
      const names = [...group(awards, g => g.tid || g.name).values()].map(list =>
        list[0].name + (list.length > 1 ? ' ×' + list.length : ''));
      if (names.length) detail += ' · 同时获得' + names.join('、');
    }
    if (rs.length > 1) detail += ' · ' + rs.map(x => x.amount + ' 金').join(' + ');
    return incomeLine(r.source.replace(/^打野 · /, ''), detail, '+' + sum(rs) + ' 金');
  }).join('');
}
function grandTotal() {
  const rows = run.days.flatMap(d => d.credits || []);
  const labels = {event:'事件与升级奖励',sale:'出售道具',daily:'每日自动收入',monster:'打野收入',other:'其他入账'};
  const groups = Object.entries(labels).map(([kind,label]) => {
    const rs = rows.filter(r => r.kind === kind);
    if (!rs.length && !(kind === 'sale' && run.days.some(d => d.sales?.length))) return '';
    const lines = kind === 'sale' ? saleBreakdown(rs) : '<div class="income-lines">' + rewardBreakdown(kind, rs) + '</div>';
    return '<section class="income-group" data-kind="' + kind + '"><h3>' + label + '<strong>+' + sum(rs) + ' 金</strong></h3>' + lines + '</section>';
  }).join('');
  const opening = run.income.opening_gold;
  const total = !run.income.complete && !rows.length ? '<span>收入未记录</span>' : moneyLabel(sum(rows), !run.income.complete);
  return '<section class="grand panel" id="grand"><div class="subhead"><h2>整局收入</h2>' + total +
    '</div>' + groups + (opening != null ? '<p class="note">开局持有 ' + opening + ' 金，另计。</p>' : '') + '</section>';
}
$('#title').textContent = run.title;
document.title = run.title + ' · 大巴扎';
const [date, ...result] = run.meta.split(' · ');
$('#meta').innerHTML = '<span>' + esc(date) + '</span><strong>' + esc(result.join(' · ')) + '</strong>';
if (run.source_url === 'https://bazaarplusplus.com/records/' + encodeURIComponent(run.id)) {
  const link = document.createElement('a');
  link.href = run.source_url;
  link.textContent = 'BazaarPlusPlus 原始战绩';
  $('#meta').append(link);
}
const merges = group(run.days.flatMap(d => d.gains || []).filter(g => g.merged_into), g => g.merged_into);
const routeHours = new Map(run.days.map(d => {
  const records = [...d.hours, ...(d.gains || []), ...(d.sales || []), ...(d.credits || []), ...(d.effects || []), ...d.fights];
  return [d.day, new Set([0, ...records.map(r => r.hour)])];
}));
const itemSources = collectItemSources();
const comparison = $('#comparison');
const advice = run.advice?.[run.id];
if (advice) {
  comparison.insertAdjacentHTML('beforebegin', '<section id="review-advice" class="panel">' +
    '<div class="subhead"><h2>复盘建议</h2><a href="?view=reviews&amp;run=' + encodeURIComponent(run.id) +
    '">查看摆盘与逐日建议 ↗</a></div><p>' + esc(advice) + '</p></section>');
}
comparison.hidden = !run.history;
if (run.history) comparison.innerHTML = renderComparison(run.history);
const note = run.record_note ? '<p class="record-note">' + esc(run.record_note) + '</p>' : '';
const settlement = run.settlement_image ? '<img src="' + esc(run.settlement_image) + '" loading="lazy" alt="本局结算截图">' : '';
const settlementPanel = settlement ? (run.days.length ?
  '<details class="settlement panel" id="settlement"><summary>结算截图</summary>' + settlement + '</details>' :
  '<section class="settlement panel" id="settlement"><h2>结算截图</h2>' + settlement + '</section>') : '';
const overview = duelOverview(run.days);
$('#route').innerHTML = note + overview + settlementPanel +
  (run.days.length ? run.days.map(mapDay).join('') + grandTotal() + allItemSources() : '');
const dayNav = $('.days');
dayNav.innerHTML = (advice ? '<a href="#review-advice">复盘建议</a>' : '') +
  (run.history ? '<a href="#comparison">历史对照</a>' : '') +
  (overview ? '<a href="#duel-overview">对战速览</a>' : '') +
  (settlement ? '<a href="#settlement">结算截图</a>' : '') +
  run.days.map(dayLink).join('') +
  (run.days.length ? '<a href="#grand">整局收入</a><a href="#item-origins">道具来源</a>' : '');
const links = $$('a', dayNav);
const tryDays = $('#try-days');
if (tryDays && Object.keys(run.history?.boards || {}).length) {
  tryDays.hidden = false;
  tryDays.onclick = () => {
    const enabled = tryDays.getAttribute('aria-pressed') !== 'true';
    tryDays.setAttribute('aria-pressed', String(enabled));
    tryDays.textContent = enabled ? '点天数试摆 ✓' : '点天数试摆';
  };
  dayNav.addEventListener('click', event => {
    const link = event.target.closest('a[data-result]');
    if (!link || tryDays.getAttribute('aria-pressed') !== 'true') return;
    const button = $(link.hash + ' .try-board');
    if (button) {
      event.preventDefault();
      button.click();
    }
  });
}
let frame = 0;
function trackSection() {
  frame = 0;
  if (!links.length) return;
  const limit = $('.controls').getBoundingClientRect().bottom + 28;
  let active = links[0];
  for (const link of links) {
    if ($(link.hash).getBoundingClientRect().top <= limit) active = link;
  }
  if (active.hasAttribute('aria-current')) return;
  for (const link of links) link.removeAttribute('aria-current');
  active.setAttribute('aria-current', 'location');
  const b = active.getBoundingClientRect(), n = dayNav.getBoundingClientRect();
  if (b.left < n.left) dayNav.scrollLeft += b.left - n.left;
  if (b.right > n.right) dayNav.scrollLeft += b.right - n.right;
}
window.addEventListener('scroll', () => {
  if (!frame) frame = requestAnimationFrame(trackSection);
}, {passive:true});
function layout() {
  document.documentElement.style.setProperty('--sticky', $('.controls').offsetHeight + 'px');
  drawWires();
  trackSection();
}
new ResizeObserver(layout).observe(document.body);
layout();
function revealSettlement() {
  if (location.hash === '#settlement' && $('#settlement')?.tagName === 'DETAILS') $('#settlement').open = true;
}
window.addEventListener('hashchange', revealSettlement);
revealSettlement();
if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
