function archivePicker(entries, activeId) {
  const select = document.querySelector('#archive-run');
  const clock = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit',
    day:'2-digit', hour:'2-digit', minute:'2-digit'});
  const search = document.querySelector('#archive-search');
  const records = entries.map(r => {
    const time = r.started_ms ? clock.format(r.started_ms) : r.ended_ms ? '结算 ' + clock.format(r.ended_ms) : '时间未记录';
    const hero = r.hero_label || r.hero;
    const core = r.core_id === 'no-core' ? '无核' : r.core || (r.hero === 'Dooley' || hero === '杜利' ? '核心未确认' : '');
    const coverage = r.coverage === 'settlement' ? '仅结算' : '';
    const label = [time, hero, core, r.wins == null ? '胜场未记录' : r.wins + ' 胜',
      r.source_counts?.bpp_web ? '网页收录' : '', coverage].filter(Boolean).join(' · ');
    return {r, label, text: [label, r.hero, r.id].join(' ').toLowerCase().replace(/\s+/g, '')};
  });
  function filter() {
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    const matches = records.filter(({r, text}) => terms.every(t =>
      /^\d+胜$/.test(t) ? r.wins === Number(t.slice(0, -1)) : text.includes(t)));
    select.replaceChildren();
    for (const current of [true, false]) {
      const rows = matches.filter(({r}) => Boolean(r.current_version) === current);
      if (!rows.length) continue;
      const group = document.createElement('optgroup');
      group.label = (current ? '当前版本' : '较早存档') + '（' + rows.length + ' 局）';
      for (const {r, label} of rows) group.append(new Option(label, r.id));
      select.append(group);
    }
    select.disabled = !matches.length;
    document.querySelector('#archive-count').textContent = matches.length + ' / ' + entries.length;
    if (matches.some(({r}) => r.id === activeId)) select.value = activeId;
    else {
      const prompt = new Option(matches.length ? '选择匹配的对局' : '没有匹配的对局', '', true, true);
      prompt.disabled = true;
      select.prepend(prompt);
      select.value = '';
    }
  }
  filter();
  select.closest('.archive-picker').hidden = false;
  search.oninput = filter;
  search.onkeydown = event => {
    if (event.key !== 'Enter' || event.isComposing || select.disabled) return;
    const options = select.querySelectorAll('optgroup option');
    if (options.length === 1 && options[0].value !== activeId) {
      select.value = options[0].value;
      select.dispatchEvent(new Event('change'));
    } else select.focus();
  };
  select.addEventListener('change', () => {
    const target = new URL(location.href);
    target.searchParams.set('run', select.value);
    target.hash = '';
    location.assign(target);
  });
  window.addEventListener('pageshow', filter);
}

// Classic scripts load from file:// when the browser disallows fetch for local files.
function loadArchiveScript(src) {
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.charset = 'utf-8';
    script.onload = resolve;
    script.onerror = reject;
    script.src = src;
    document.head.append(script);
  });
}

async function openRun() {
  const embedded = JSON.parse(document.getElementById('run').textContent);
  const requested = new URLSearchParams(location.search).get('run');
  const entries = window.bazaarRunArchive?.runs;
  if (entries?.length) archivePicker(entries, requested || embedded.id);
  if (!requested || (!entries?.length && requested === embedded.id)) {
    renderRun(embedded);
    return;
  }

  const row = entries?.find(r => r.id === requested);
  const status = document.querySelector('.archive-status');
  status.hidden = false;
  if (!row) {
    status.textContent = '找不到这局的收录记录。';
    const current = document.createElement('a');
    current.href = location.pathname;
    current.textContent = '打开文件内的对局';
    status.append(' ', current);
    return;
  }
  status.textContent = '正在读取所选对局…';
  try {
    await Promise.all([row.route, row.history, '对局收录/art.js'].map(loadArchiveScript));
    const data = window.bazaarArchiveRun;
    if (data?.id !== requested || !window.bazaarArchiveHistory || !window.bazaarArchiveArt) throw new Error();
    data.history = window.bazaarArchiveHistory;
    data.art = window.bazaarArchiveArt;
    data.advice = embedded.advice;
    renderRun(data);
    status.hidden = true;
  } catch {
    if (requested === embedded.id) {
      renderRun(embedded);
      status.hidden = true;
    } else {
      status.textContent = '无法读取所选对局。请确认报告旁的「对局收录」文件夹完整，或切换到其他对局。';
    }
  }
}
openRun();
