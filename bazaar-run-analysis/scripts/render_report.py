"""Render a portable, self-contained HTML report from review_shops.py output."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
import json
import math
from pathlib import Path
import re


def number(n):
    return f"{n:,}"


def pct(n, d):
    return f"{100 * n / d:.1f}%" if d else "—"


def stamp(value):
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")


def day_chart(days):
    days = [d for d in days if d["day"] is not None and d["shop_pages"]]
    if not days:
        return '<p class="empty">窗口内没有可计算进店率的地图选择。</p>'
    peak = max(d["entered"] / d["shop_pages"] for d in days)
    ceiling = max(20, min(100, math.ceil(peak * 10) * 10))
    bars = []
    for d in days:
        rate = d["entered"] / d["shop_pages"]
        label = f"第 {d['day']} 天，{d['entered']} / {d['shop_pages']}，进店率 {pct(d['entered'], d['shop_pages'])}"
        bars.append(
            f'<button class="plot-day {"peak" if rate == peak else ""}" type="button" '
            f'data-chart-day="{d["day"]}" aria-pressed="false" aria-label="{label}" title="{label}" '
            f'style="--pct:{rate * 10000 / ceiling:.2f}%"><i aria-hidden="true"></i><span>{d["day"]}</span></button>'
        )
    return (f'<div class="chart-scroll"><div class="chart"><div class="axis" aria-hidden="true">'
            f'<span>{ceiling}%</span><span>{ceiling / 2:g}%</span><span>0%</span></div>'
            f'<div class="tracks" style="--count:{len(days)}">{"".join(bars)}</div></div>'
            '<p class="chart-foot">游戏内天数</p></div>')


def feature_cards(shops):
    totals = defaultdict(lambda: [0, 0])
    for r in shops:
        totals[r["name"]][0] += r["visits"]
        totals[r["name"]][1] += r["offers"]
    if not totals:
        return '<p class="empty">当前窗口没有商店记录。</p>'
    most = max(totals, key=lambda n: (totals[n][0], totals[n][1], n))
    rankable = [n for n in totals if totals[n][1] >= 10]
    features = [(most, "进店次数最多")]
    if rankable:
        best_rate = max(totals[n][0] / totals[n][1] for n in rankable)
        best = sorted(n for n in rankable if totals[n][0] / totals[n][1] == best_rate)
        features.extend((n, "进店率最高 · 至少遇见 10 次") for n in best[:2])
    missed = [n for n in totals if not totals[n][0]]
    if missed:
        features.append((max(missed, key=lambda n: totals[n][1]), "遇见最多的零进店商家"))
    parts = []
    for name, caption in features:
        entered, offers = totals[name]
        parts.append(f'<button type="button" class="feature-shop" data-feature-shop="{escape(name, quote=True)}">'
                     f'<span><b>{escape(name)}</b>{caption}</span><strong>{entered} / {offers}</strong></button>')
    return ''.join(parts)


def alternative_routes(map_pages):
    rows = []
    for label, first, last in (("第 1–3 天", 1, 3), ("第 4–6 天", 4, 6),
                               ("第 7–9 天", 7, 9), ("第 10 天起", 10, float("inf"))):
        picked, seen = Counter(), Counter()
        for p in map_pages:
            if not p["chosen"] or not first <= p["day"] <= last or len(p["offers"]) < 2:
                continue
            names = {o["name"] for o in p["offers"] if o["type"] in {"event", "pedestal"}}
            seen.update(names)
            if p["chosen"]["type"] in {"event", "pedestal"}:
                picked[p["chosen"]["name"]] += 1
        if picked:
            items = "、".join(f"{escape(n)}（{v}/{seen[n]}）" for n, v in picked.most_common(3))
            rows.append(f"<tr><td>{label}</td><td>{items}</td></tr>")
    if not rows:
        return ""
    return ('<details class="route-patterns"><summary>除了进店，你最常选哪些路线？</summary>'
            '<div class="table-scroll"><table><thead><tr><th>游戏日</th><th>常选事件或升级台（选择 / 遇见）</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def render(data, output):
    here = Path(__file__).resolve().parent
    template = (here / "shop_report.html").read_text(encoding="utf-8")
    script = (here / "report_ui.js").read_text(encoding="utf-8")
    days = data["days"]
    pages = data["pages"]
    main = [p for p in pages if p["scope"] == "map"]
    nested = [p for p in pages if p["scope"] == "nested"]
    entered, offers = (sum(d[k] for d in days) for k in ("entered", "shop_pages"))
    selected = sum(bool(p["chosen"]) for p in main)
    second_visits = sum(bool(p["chosen"] and p["chosen"]["is_shop"]) for p in nested)
    runs = set(data.get("runs", {})) | {p["run_id"] for p in pages}
    covered = {p["run_id"] for p in main if p["chosen"]}
    stages = [d for d in days if d["shop_pages"]]
    if stages:
        early = [d for d in stages if d["day"] <= 3]
        later = [d for d in stages if 4 <= d["day"] <= 9]
        phrases = []
        for label, segment in [("前 3 天", early), ("第 4–9 天", later)]:
            if segment:
                visits, n = (sum(d[k] for d in segment) for k in ("entered", "shop_pages"))
                phrases.append(f"{label}的进店率为 {pct(visits, n)}（{visits}/{n}）")
        hero = "，".join(phrases) + "。" if phrases else f"共有 {number(selected)} 次已确认地图选择。"
    else:
        hero = "当前时间窗口内没有可供比较的商店选择。"
    metrics = [(number(len(runs)), "窗口内对局"), (number(entered), "地图直接进店"),
               (pct(entered, offers), f"直接进店率（{number(entered)} / {number(offers)}）"),
               (number(second_visits), "在事件内另行进店")]
    confirmed = Counter(p["parent"] for p in nested if p["chosen"] and p["chosen"]["is_shop"] and p["parent"])
    nested_note = "，".join(f"{name} {n} 次" for name, n in confirmed.most_common())
    rerolls = sum(p["status"] == "rerolled" for p in nested)
    nested_note = f"事件内实际进店 {second_visits} 次" + (f"（{nested_note}）" if nested_note else "") + f"。另记录了 {rerolls} 次重掷。"
    n_unknown = sum(not p["chosen"] for p in main)
    real_days = sorted({p["time"][:10] for p in main if p["chosen"]})
    calendar = []
    for real_day in real_days:
        choices = [p for p in main if p["chosen"] and p["time"].startswith(real_day)]
        available = sum(any(o["is_shop"] for o in p["offers"]) for p in choices)
        visits = sum(p["chosen"]["is_shop"] for p in choices)
        calendar.append(f"{real_day} 为 {visits}/{available}")
    notes = [
        f"按上海自然日、选择发生的时刻截取。窗口内 {len(runs)} 个局号，其中 {len(covered)} 局有已确认的地图选择。跨午夜的对局只取窗口内部分，进行中与中断对局保留已记录的操作。",
        f"共 {number(selected)} 次已确认地图选择，另有 {n_unknown} 个未形成确认选择的页面。游戏日的局数按当天有确认记录的局号去重。来源为{'、'.join('BazaarPlusPlus' if k=='bpp' else 'BazaarDB Companion' for k in data['databases'])}，其中 {number(data['crosscheck'].get('matched', 0))} 次地图选择在两个库中均有记录。",
        "商店按商人标签或卡面明确的售卖功能识别。同一页出现同名商店只计一次。每店进店率用该店出现次数作分母。商店排行可切换地图直接进店、事件内进店及两者合计。咖啡店、贩售机、免费技能导师等可在全部地图选择中按名称查找。"
    ]
    if calendar:
        notes.append("按现实日期看，直接进店次数 / 有店可选页数分别为 " + "，".join(calendar) + "。")
    # JSON inside a script tag needs HTML-safe brackets even when users supply local data.
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    end_label = stamp(data["end_exclusive"])
    if data["start"][:4] == data["end_exclusive"][:4]:
        end_label = end_label[5:]
    values = {"DATE": f"{stamp(data['start'])} — {end_label}（上海时间）",
              "HERO": escape(hero), "METRICS": ''.join(f'<div class="metric"><span>{escape(label)}</span><strong>{escape(v)}</strong></div>' for v,label in metrics),
              "CHART": day_chart(days), "INSIGHTS": feature_cards(data["shops"]), "NESTED": escape(nested_note),
              "OTHER": alternative_routes(main),
              "NOTES": ''.join(f'<p>{escape(n)}</p>' for n in notes), "DATA": encoded, "SCRIPT": script}
    output = Path(output)
    page = re.sub(r"@@([A-Z]+)@@", lambda m: values[m.group(1)], template)
    from dashboard import public_topic
    if public_topic(output, page):
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_report", type=Path)
    parser.add_argument("html_report", type=Path)
    args = parser.parse_args()
    render(json.loads(args.json_report.read_text(encoding="utf-8")), args.html_report)
