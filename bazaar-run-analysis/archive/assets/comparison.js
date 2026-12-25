function renderComparison(history) {
  if (!history) return '';
  const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2});
  const cutoff = history.since && '北京时间 ' + history.since + ' 起开局';
  const groups = history.cohort_counts;
  const noCore = history.has_core_system === false || history.core_id === 'no-core' || history.core === '三级未选核心';
  const knownCore = !noCore && Boolean(history.core || history.core_id);
  const label = noCore ? '无核心' : history.core || (knownCore ? '核心名称未记录' : '核心未确认');
  const illustration = knownCore && history.core_id ? img({tid:history.core_id}, 'core-art') : '';
  const card = '<div class="core-portrait" aria-hidden="true">' +
    (illustration ? illustration + '<span class="core-caption">' + esc(label) + '</span>' :
      knownCore ? '<span class="core-fallback-name">' + esc(label) + '</span>' :
      noCore ? '' : '<span class="core-unknown">?</span>') + '</div>';
  const context = [label, history.outcome && '本局' + history.outcome,
    history.core && groups && '历史十胜 ' + groups.ten + ' 局、未十胜 ' + groups.under + ' 局',
    cutoff
  ].filter(Boolean).map(esc).join(' · ');
  const events = history.events || [], monsters = history.monsters || [];
  const noChoices = !events.length && !monsters.length && (history.reason || history.has_core_system === false);
  const header = '<header class="compare-head">' + card + '<div><h2>同核心历史对照</h2>' +
    '<p class="compare-context">' + context + '</p>' +
    (history.reason ? '<p class="compare-empty">' + esc(history.reason) + '</p>' : '') +
    (noChoices ? '' : '<p class="compare-note">卡片右下角为本局选中次数 / 遇见次数。有其他去向才算一次机会。均值按遇见该选项的各局选择率计算。</p>') +
    '</div></header>';
  if (noChoices) return '<section class="run-compare">' + header + '</section>';

  const firstChoice = new Map();
  const entityKey = item => (kindNames[item.kind] || '事件') + '/' + item.name;
  for (const day of run.days) {
    const occurrences = new Map();
    for (const hour of day.hours) {
      const index = occurrences.get(hour.hour) || 0;
      occurrences.set(hour.hour, index + 1);
      if (!hour.choices.some(c => c.selected) || new Set(hour.choices.map(entityKey)).size < 2) continue;
      for (const choice of hour.choices) {
        const key = entityKey(choice), earlier = firstChoice.get(key);
        if (!earlier || (!earlier.selected && choice.selected)) {
          firstChoice.set(key, {selected:choice.selected, day:day.day, hour:hour.hour, index});
        }
      }
    }
  }

  function mean(value, n, color) {
    const known = n > 0 && Number.isFinite(value);
    const bar = known ? '<span class="compare-meter" aria-hidden="true"><i style="width:' +
      Math.max(0, Math.min(value, 100)) + '%"></i></span>' : '';
    return '<td class="' + color + '">' + (known ? number.format(value) + '%' : '—') +
      bar + '<small>' + (n > 0 ? n + ' 局' : '无样本') + '</small></td>';
  }
  function row(item) {
    const monster = item.kind === 'monster';
    const kind = monster ? '野怪' : item.kind === 'shop' ? '商店' : '事件';
    const selected = item.picks > 0 || item.fights > 0;
    const status = monster && item.fights > 0 ? '交战 ' + item.fights + ' 次' : selected ? '已选' : '跳过';
    const image = img(item, 'compare-portrait') ||
      '<span class="compare-no-art">' + icon(monster ? 'fight' : item.kind === 'shop' ? 'shop' : 'event') + '</span>';
    const ownCount = item.offers > 0 ? item.picks + ' / ' + item.offers : '—';
    const ownLabel = item.offers > 0 ? '本局选中 ' + item.picks + ' 次，遇见 ' + item.offers + ' 次' : '本局无可比选项';
    const badge = image + '<span><small>' + kind + ' · ' + status + '</small><b>' + esc(item.name) + '</b></span>' +
      '<abbr class="compare-ratio" title="' + esc(ownLabel) + '">' + esc(ownCount) + '</abbr>';
    const first = firstChoice.get(entityKey(item));
    const link = first && (!selected || first.selected);
    const card = link ? '<a href="#h-' + first.day + '-' + first.hour + (first.index ? '-' + first.index : '') + '" title="查看第 ' + first.day + ' 天 H' +
      first.hour + ' 的路线">' + badge + '</a>' : '<span>' + badge + '</span>';
    const delta = item.delta;
    const hasPicks = item.ten_n > 0 && Number.isInteger(item.ten_picks);
    const picksLabel = hasPicks ? '十胜局共选中 ' + item.ten_picks + ' 次' +
      (Number.isInteger(item.ten_offers) ? '，遇见 ' + item.ten_offers + ' 次' : '') : '十胜局无可比选项';
    const magnitude = Math.abs(delta);
    const diff = Number.isFinite(delta) && item.n > 0 && item.offers > 0
      ? (delta > 0 ? '+' : delta < 0 ? '−' : '') + (magnitude > 0 && magnitude < .005 ? '&lt;0.01' : number.format(magnitude)) : '—';
    return '<tr><th scope="row" class="compare-entity' + (selected ? ' chosen' : '') + '">' + card + '</th>' +
      '<td class="compare-picks" title="' + esc(picksLabel) + '">' + (hasPicks ? item.ten_picks + ' 次' : '—') + '</td>' +
      mean(item.ten_mean, item.ten_n, 'compare-ten') +
      mean(item.under_mean, item.under_n, 'compare-under') +
      '<td class="compare-delta">' + diff + '</td></tr>';
  }
  function table(rows) {
    return '<table class="compare-table"><thead><tr><th scope="col">名称</th>' +
      '<th scope="col">十胜选取次数</th><th scope="col">十胜均值</th><th scope="col">未十胜均值</th>' +
      '<th scope="col">本局 − ' + esc(history.reference_label || '历史') + '<small>百分点</small></th>' +
      '</tr></thead><tbody>' + rows.map(row).join('') + '</tbody></table>';
  }
  function panel(title, rows) {
    const magnitude = item => Number.isFinite(item.delta) ? Math.abs(item.delta) : -1;
    const byDifference = (a, b) => magnitude(b) - magnitude(a) || b.n - a.n ||
      a.name.localeCompare(b.name, 'zh-CN');
    const chosen = rows.filter(item => item.picks > 0 || item.fights > 0).sort((a, b) => {
      const x = firstChoice.get(entityKey(a)), y = firstChoice.get(entityKey(b));
      if (x?.selected && y?.selected) return x.day - y.day || x.hour - y.hour || byDifference(a, b);
      return Number(Boolean(y?.selected)) - Number(Boolean(x?.selected)) || byDifference(a, b);
    });
    const skipped = rows.filter(item => !(item.picks > 0 || item.fights > 0)).sort(byDifference);
    let body = chosen.length ? table(chosen) : '';
    if (skipped.length) {
      body += chosen.length ? '<details class="compare-skipped"><summary>本局跳过的' + title + '（' + skipped.length +
        '）</summary>' + table(skipped) + '</details>' : table(skipped);
    }
    return '<section class="compare-block"><h3>' + title + '对比</h3>' +
      (body || '<p class="compare-empty">本局缺少' + title + '记录。</p>') + '</section>';
  }
  return '<section class="run-compare">' + header +
    '<div class="compare-grid">' + panel('事件', events) + panel('野怪', monsters) + '</div></section>';
}
