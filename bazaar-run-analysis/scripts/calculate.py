"""Drive the same offline calculator as the user, in an isolated browser."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


APP = Path.home() / "巴扎精通录/BazaarCalc/大巴扎伤害计算器.html"
KEY = "bazaar-203-calculator-v1"


def main():
    parser = argparse.ArgumentParser()
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--image", type=Path)
    src.add_argument(
        "--board", type=Path, help="JSON list of [item ID, tier, overrides]"
    )
    parser.add_argument(
        "--area", default="auto", choices=("auto", "end", "player", "opponent", "crop")
    )
    parser.add_argument("--slots", type=int, default=10, choices=range(1, 11))
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument(
        "--skills", type=Path, help="技能列表 JSON，会替换截图识别到的技能"
    )
    parser.add_argument("--hp", type=int, default=2500)
    parser.add_argument("--shield", type=int, default=0)
    parser.add_argument("--max-hp", type=int, default=2500)
    parser.add_argument("--start-hp", type=int)
    parser.add_argument("--start-shield", type=int, default=0)
    parser.add_argument("--start-regen", type=int, default=0)
    parser.add_argument("--incoming", type=int, default=0, help="每秒受到的直伤")
    parser.add_argument(
        "--burn-per-sec", type=int, default=0, help="每秒被叠加的灼烧层数"
    )
    parser.add_argument(
        "--poison-per-sec", type=int, default=0, help="每秒被叠加的剧毒层数"
    )
    parser.add_argument("--png", type=Path)
    parser.add_argument("--defense-png", type=Path)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 120:
        parser.error("模拟时长为 1 至 120 秒的整数")
    if not 1 <= args.hp <= 100000000 or not 0 <= args.shield <= 100000000:
        parser.error("目标生命或护盾超出范围")
    if not 1 <= args.max_hp <= 100000000 or (
        args.start_hp is not None and not 1 <= args.start_hp <= args.max_hp
    ):
        parser.error("我方开局生命必须在 1 和生命上限之间")
    if any(not 0 <= v <= 100000000 for v in (args.start_shield, args.incoming)) or any(
        not 0 <= v <= 10000000
        for v in (args.start_regen, args.burn_per_sec, args.poison_per_sec)
    ):
        parser.error("我方护盾、再生或承伤参数超出范围")
    if not APP.is_file():
        parser.error(f"未找到 {APP}，请从迁移包恢复 BazaarCalc 文件夹。")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(accept_downloads=True)
        page.context.set_offline(True)
        page.set_default_timeout(10000)
        page.goto(APP.as_uri())
        cfg = dict(
            seconds=args.seconds,
            hp=args.hp,
            shield=args.shield,
            mode="avg",
            maxHp=args.max_hp,
            startHp=args.start_hp,
            startShield=args.start_shield,
            startRegen=args.start_regen,
            incoming=args.incoming,
            burnPerSec=args.burn_per_sec,
            poisonPerSec=args.poison_per_sec,
        )
        report = {"settings": cfg}
        selected = []
        if args.image:
            if page.is_disabled("#upload"):
                parser.error("缺少识图数据。请在 Bazaar++ 重新生成游戏资产，再运行计算器目录中的「更新卡图.cmd」。")
            page.set_input_files("#file", args.image.resolve(strict=True))
            page.wait_for_selector("#review")
            page.select_option("#area", args.area)
            if args.area == "crop":
                page.select_option("#cell-count", str(args.slots))
            report["review"] = page.locator(".review[data-row]").evaluate_all(
                """rows=>rows.map(r=>({
                 selected:r.querySelector('input').checked,
                 candidates:[...r.querySelector('select').options].map(o=>[o.value,o.text])
                }))"""
            )
            if page.is_disabled("#use-scan"):
                print(json.dumps(report, ensure_ascii=False))
                parser.error("没有可靠匹配，先核对截图或指定正确的区域")
            page.click("#use-scan")
            imported = json.loads(page.evaluate("k=>localStorage.getItem(k)", KEY))
            pieces = imported["pieces"]
            selected = imported["cfg"]["skills"]
            report["recognized_skills"] = selected
        else:
            pieces = json.loads(args.board.read_text(encoding="utf-8-sig"))
            if isinstance(pieces, dict):
                selected = pieces.get("skills", [])
                pieces = pieces.get("pieces")
        if not isinstance(pieces, list) or not 1 <= len(pieces) <= 10:
            parser.error("摆盘 JSON 应为 1 到 10 件物品的列表")
        if args.skills:
            selected = json.loads(args.skills.read_text(encoding="utf-8-sig"))
        if not isinstance(selected, list) or any(
            not isinstance(row, list)
            or len(row) not in (2, 3)
            or not all(isinstance(x, str) for x in row[:2])
            or (
                len(row) == 3
                and (
                    row[0] != "hallucinations"
                    or type(row[2]) is not int
                    or not 0 <= row[2] < len(pieces)
                )
            )
            for row in selected
        ):
            parser.error("技能列表格式错误，请核对编号、品级与闪亮目标")
        cfg["skills"] = selected
        state = dict(pieces=pieces, cfg=cfg, demo=False)
        page.evaluate(
            "([k,v])=>localStorage.setItem(k,JSON.stringify(v))", [KEY, state]
        )
        page.reload()
        if page.inner_text("#sample-label") or page.locator(".card").count() != len(
            pieces
        ):
            parser.error("物品编号、品级或总占格有误，未计算")
        report["pieces"] = pieces
        report["skills"] = page.locator(".skill-row").evaluate_all(
            """rows=>rows.map(r=>({id:r.dataset.skill,
            name:r.querySelector('label').textContent.trim(),
            tier:r.querySelector('.tier').value, status:r.querySelector('strong').textContent,
            needs_review:r.querySelector('strong').classList.contains('missing')}))"""
        )
        if len(report["skills"]) != len(selected):
            parser.error("存在重复技能或未知的技能编号、品级")
        report["skill_events"] = json.loads(
            page.locator("#skill-list").get_attribute("data-events")
        )
        report["metrics"] = page.locator(".metric").all_inner_texts()
        report["ranking"] = page.locator(".rank").all_inner_texts()
        report["omitted"] = page.locator("#warnings p").all_text_contents()

        def save(key, path):
            if path:
                with page.expect_download() as pending:
                    page.click("#csv" if key == "csv" else "#png")
                pending.value.save_as(path)
                report[key] = str(path.resolve())

        save("png", args.png)
        save("csv", args.csv)
        page.click('[data-chart="defense"]')
        report["defense"] = page.locator(".metric").all_inner_texts()
        report["defense_summary"] = page.inner_text("#defense-summary")
        report["defense_ranking"] = page.locator(".rank").all_inner_texts()
        save("defense_png", args.defense_png)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        browser.close()


if __name__ == "__main__":
    main()
