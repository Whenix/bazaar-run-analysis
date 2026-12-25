(() => {
  "use strict";

  function initialize() {
    const byId = (id) => document.getElementById(id);
    const data = JSON.parse(byId("report-data").textContent);
    const days = data.days.slice().sort((a, b) => a.day - b.day);
    const newestFirst = (a, b) => b.time.localeCompare(a.time) || a.run_id.localeCompare(b.run_id);
    const mapPages = data.pages.filter(p => p.scope === "map").sort(newestFirst);
    const nestedPages = data.pages.filter(p => p.scope === "nested").sort(newestFirst);
    const selected = (p) => p.status === "selected" && p.chosen;
    const direct = mapPages.filter(selected);
    const nested = nestedPages.filter(p => selected(p) || p.status === "rerolled" || p.status === "leave");
    const decisions = { map: direct, nested, all: [...direct, ...nested].sort(newestFirst) };
    const scopeNames = { map: "直接地图", nested: "事件内", all: "全部进店途径" };
    const dayFilter = byId("day-filter");
    const chinese = new Intl.Collator("zh-CN", { numeric: true });
    const byName = (a, b) => chinese.compare(a.name, b.name);
    const stateLabels = {
      selected: "已选择", pending: "等待记录", superseded: "已被新候选替换",
      unmatched: "未找到对应选择", rerolled: "已重掷", leave: "已离开",
    };
    const types = { item: "物品店", skill: "技能店", mixed: "综合店", special: "特殊店" };
    const rate = (a, b) => b ? (a * 100 / b).toFixed(1).replace(/\.0$/, "") + "%" : "—";
    const currentDay = () => Number(dayFilter.value) || 0;
    const inDay = (p, day) => !day || p.day === day;
    const scopeLabel = (day) => day ? "第 " + day + " 天" : "全部游戏日";
    const timeText = (p) => p.time.replace("T", " ").slice(5, 19);
    const gameTime = (p) => p.day != null
      ? "D" + p.day + (p.hour != null ? " · H" + p.hour : "") : "—";
    const runCode = (p) => p.run_id.slice(0, 8);
    const statusText = (p) => stateLabels[p.status] || p.status || "未确认";
    let routeLimit = 100;

    function element(tag, text, className) {
      const node = document.createElement(tag);
      if (text !== undefined) node.textContent = String(text);
      if (className) node.className = className;
      return node;
    }

    function row(...contents) {
      const tr = element("tr");
      for (const content of contents) {
        const td = element("td");
        td.append(content ?? "—");
        tr.append(td);
      }
      return tr;
    }

    function fillTable(id, rows, span, emptyText) {
      if (!rows.length) {
        const empty = row(emptyText);
        empty.firstElementChild.colSpan = span;
        empty.classList.add("empty-row");
        rows.push(empty);
      }
      byId(id).replaceChildren(...rows);
    }

    function shopLink(name, day, text = name, scope = "map") {
      const button = element("button", text, "shop-link");
      button.type = "button";
      button.setAttribute("aria-haspopup", "dialog");
      button.addEventListener("click", () => showDetail(name, day, scope));
      return button;
    }

    // One appearance per shop name and decision page, even when two templates share a name.
    function shopStats(day, scope) {
      const result = new Map();
      for (const page of decisions[scope]) {
        if (!inDay(page, day)) continue;
        const names = new Set();
        for (const offer of page.offers) {
          if (!offer.is_shop || names.has(offer.name)) continue;
          names.add(offer.name);
          if (!result.has(offer.name)) {
            result.set(offer.name, { name: offer.name, subtype: offer.subtype,
              description: offer.description || "", offers: 0, visits: 0 });
          }
          const stat = result.get(offer.name);
          stat.offers++;
          if (page.chosen?.is_shop && page.chosen.name === offer.name) stat.visits++;
        }
      }
      return [...result.values()];
    }

    const cachedStats = new Map();
    function statsFor(day, scope = "map") {
      const key = scope + "/" + day;
      if (!cachedStats.has(key)) cachedStats.set(key, shopStats(day, scope));
      return cachedStats.get(key);
    }

    function shopList(shops, day, metric) {
      if (!shops.length) return "—";
      const list = element("span", undefined, "shop-list");
      const appendLink = (container, shop, i) => {
        if (i) container.append("、");
        const label = metric === "visits" ? shop.visits + " 次" : "遇见 " + shop.offers + " 次";
        container.append(shopLink(shop.name, day, shop.name + "（" + label + "）"));
      };
      shops.slice(0, 3).forEach((s, i) => appendLink(list, s, i));
      if (shops.length > 3) {
        const more = element("details", undefined, "more-shops");
        more.append(element("summary", "另外 " + (shops.length - 3) + " 家"));
        const rest = element("span");
        shops.slice(3).forEach((s, i) => appendLink(rest, s, i));
        more.append(rest);
        list.append(more);
      }
      return list;
    }

    function renderDaily() {
      const rows = days.filter(d => inDay(d, currentDay())).map(d => {
        const shops = statsFor(d.day);
        const highest = Math.max(0, ...shops.map(s => s.visits));
        const top = shops.filter(s => highest > 0 && s.visits === highest).sort(byName);
        const skipped = shops.filter(s => !s.visits).sort((a, b) => b.offers - a.offers || byName(a, b));
        return row("D" + d.day, d.runs, d.shop_pages, d.entered, rate(d.entered, d.shop_pages),
          shopList(top, d.day, "visits"), shopList(skipped, d.day, "offers"));
      });
      fillTable("daily-rows", rows, 7, "这个时间范围内没有已确认的地图选择。");
    }

    function renderShops() {
      const day = currentDay();
      const scope = byId("shop-scope").value;
      const query = byId("shop-search").value.trim().toLocaleLowerCase();
      const sort = byId("shops-sort").value;
      const score = (s) => {
        if (sort === "rate") return s.visits / s.offers;
        if (sort === "skips") return s.offers - s.visits;
        if (sort === "offers") return s.offers;
        return s.visits;
      };
      const rows = statsFor(day, scope).filter(s =>
        [s.name, s.description, types[s.subtype]].join(" ").toLocaleLowerCase().includes(query)
      ).sort((a, b) => score(b) - score(a) || b.offers - a.offers || byName(a, b))
        .map(s => {
          let description = s.description;
          if (/\{aura\.[^}]+\}/i.test(description)) {
            const completeSentence = description.match(/^[^。！？!?]*[。！？!?]/)?.[0];
            description = completeSentence && !completeSentence.includes("{") ? completeSentence : "";
          }
          return row(shopLink(s.name, day, s.name, scope), s.visits, s.offers, rate(s.visits, s.offers),
            description || types[s.subtype] || "—");
        });
      fillTable("shop-rows", rows, 5, "没有符合筛选条件的商店。");
    }

    function chosenLabel(p) {
      return p.chosen ? p.chosen.name : statusText(p);
    }

    function alternatives(p) {
      return p.offers.map(o => o.id === p.chosen?.id ? o.name + "（已选）" : o.name).join("、") || "—";
    }

    function renderRoutes() {
      const category = byId("route-category").value;
      const query = byId("route-search").value.trim().toLocaleLowerCase();
      const matches = mapPages.filter(p => inDay(p, currentDay()) &&
        (!category || category === "all" || p.chosen?.type === category) &&
        (!query || [p.run_id, p.chosen?.name, ...p.offers.map(o => o.name)]
          .join(" ").toLocaleLowerCase().includes(query)));
      const visible = matches.slice(0, routeLimit);
      const rows = visible.map(p => {
        const short = element("span", runCode(p), "run-code");
        short.title = p.run_id;
        const chosen = p.chosen?.is_shop ? shopLink(p.chosen.name, currentDay()) : p.chosen?.name || "—";
        return row(timeText(p), short, gameTime(p), chosen, alternatives(p), statusText(p));
      });
      fillTable("route-rows", rows, 6, "没有符合筛选条件的地图选择。");
      byId("route-count").textContent = "共 " + matches.length + " 条，已显示 " + visible.length + " 条";
      byId("more-routes").hidden = visible.length >= matches.length;
    }

    function renderNested() {
      const host = byId("nested-host").value;
      const rows = nestedPages.filter(p => inDay(p, currentDay()) && (!host || p.parent === host))
        .map(p => row(timeText(p), gameTime(p), p.parent || "—", chosenLabel(p), alternatives(p)));
      fillTable("nested-rows", rows, 5, "没有符合筛选条件的事件内商店记录。");
    }

    function showDetail(name, day, scope = "map") {
      const pages = decisions[scope].filter(p => inDay(p, day) && p.offers.some(o => o.is_shop && o.name === name));
      const skipped = pages.filter(p => !(p.chosen?.is_shop && p.chosen.name === name));
      const entered = pages.length - skipped.length;
      byId("detail-title").textContent = name;
      byId("detail-summary").textContent = scopeLabel(day) + " · " + scopeNames[scope] + "遇见 " + pages.length +
        " 次，进店 " + entered + " 次，跳过 " + skipped.length + " 次，进店率 " + rate(entered, pages.length) + "。";
      const counts = new Map();
      for (const p of skipped) {
        const destination = chosenLabel(p);
        counts.set(destination, (counts.get(destination) || 0) + 1);
      }
      const alternativesBox = byId("detail-alternatives");
      const list = ["OL", "UL"].includes(alternativesBox.tagName) ? alternativesBox : element("ul");
      const items = [...counts].sort((a, b) => b[1] - a[1] || chinese.compare(a[0], b[0]))
        .map(([destination, count]) => element("li", destination + " · " + count + " 次"));
      list.replaceChildren(...items);
      if (list !== alternativesBox) alternativesBox.replaceChildren(list);
      fillTable("detail-rows", skipped.map(p => {
        const short = element("span", runCode(p));
        short.title = p.run_id;
        const destination = (p.scope === "nested" && p.parent ? p.parent + " · " : "") + chosenLabel(p);
        return row(timeText(p), short, gameTime(p), destination);
      }), 4, pages.length ? "这个范围内每次遇见都进了店。" : "这个范围内没有遇见这家店。");
      const dialog = byId("shop-dialog");
      if (!dialog.open) dialog.showModal();
    }

    const tabs = [...document.querySelectorAll("[data-tab]")];
    function switchTab(value) {
      for (const tab of tabs) {
        const active = tab.dataset.tab === value;
        tab.setAttribute("aria-selected", String(active));
        tab.tabIndex = active ? 0 : -1;
      }
      for (const panel of document.querySelectorAll("[data-panel]")) panel.hidden = panel.dataset.panel !== value;
    }

    function refreshDay() {
      routeLimit = 100;
      const count = direct.filter(p => inDay(p, currentDay())).length;
      byId("summary-filter").textContent = "已确认 " + count + " 次地图选择";
      for (const bar of document.querySelectorAll("[data-chart-day]")) {
        bar.setAttribute("aria-pressed", String(Number(bar.dataset.chartDay) === currentDay()));
      }
      renderDaily();
      renderShops();
      renderRoutes();
      renderNested();
    }

    function setOptions(select, choices) {
      select.replaceChildren(...choices.map(([value, text]) => {
        const option = element("option", text);
        option.value = String(value);
        return option;
      }));
    }
    const observedDays = [...new Set(data.pages.map(p => p.day).filter(Number.isInteger))].sort((a, b) => a - b);
    setOptions(dayFilter, [[0, "全部游戏日"], ...observedDays.map(d => [d, scopeLabel(d)])]);
    const hosts = [...new Set(nestedPages.map(p => p.parent).filter(Boolean))].sort(chinese.compare);
    setOptions(byId("nested-host"), [["", "全部事件"], ...hosts.map(h => [h, h])]);
    for (const [i, tab] of tabs.entries()) {
      tab.addEventListener("click", () => switchTab(tab.dataset.tab));
      tab.addEventListener("keydown", e => {
        const target = { ArrowLeft: (i + tabs.length - 1) % tabs.length,
          ArrowRight: (i + 1) % tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
        if (target === undefined) return;
        e.preventDefault();
        switchTab(tabs[target].dataset.tab);
        tabs[target].focus();
      });
    }
    byId("shop-search").addEventListener("input", renderShops);
    byId("shops-sort").addEventListener("change", renderShops);
    byId("shop-scope").addEventListener("change", renderShops);
    for (const [id, event] of [["route-search", "input"], ["route-category", "change"]]) {
      byId(id).addEventListener(event, () => { routeLimit = 100; renderRoutes(); });
    }
    byId("more-routes").addEventListener("click", () => { routeLimit += 100; renderRoutes(); });
    byId("nested-host").addEventListener("change", renderNested);
    dayFilter.addEventListener("change", refreshDay);
    byId("close-detail").addEventListener("click", () => byId("shop-dialog").close());
    const dialog = byId("shop-dialog");
    dialog.addEventListener("click", e => {
      if (e.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close();
    });
    for (const bar of document.querySelectorAll("[data-chart-day]")) {
      bar.addEventListener("click", () => {
        dayFilter.value = bar.dataset.chartDay;
        refreshDay();
        switchTab("daily");
        byId("explore").scrollIntoView({ block: "start" });
      });
    }
    for (const link of document.querySelectorAll("[data-feature-shop]")) {
      link.addEventListener("click", () => {
        dayFilter.value = "0";
        refreshDay();
        showDetail(link.dataset.featureShop, 0);
      });
    }
    switchTab("daily");
    refreshDay();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize, { once: true });
  else initialize();
})();
