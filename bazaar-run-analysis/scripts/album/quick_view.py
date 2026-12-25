"""Export the full album, terminal core filters and the independent skill sheet."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from build import HTML, ROOT

FOLDER = ROOT / "最近50个十胜-核心关系图"
ALL = ROOT / "最近50个十胜-Meta阵容总图.png"
SKILLS = ROOT / "最近50个十胜-通用技能.png"
CHROME = None  # Use the Chromium installed for Playwright.


def save_current(page, destination: Path):
    page.locator("#files summary").click()
    with page.expect_download(timeout=20000) as download:
        page.locator("#png").click()
    temporary = destination.with_suffix(".tmp")
    download.value.save_as(temporary)
    temporary.replace(destination)


def main(report=HTML, output_dir=ROOT):
    output_dir = Path(output_dir).resolve()
    folder = output_dir / FOLDER.name
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, offline=True)
        page.goto(Path(report).resolve().as_uri() + "?view=meta")
        save_current(page, output_dir / ALL.name)
        cores = page.evaluate("book.cores.map(c=>[c.key,c.name])")
        for key, name in cores:
            page.locator(f'.core-tab[data-core="{key}"]').click()
            current = folder / (name + ".png")
            save_current(page, current)
            # Keep the previous public link to the three coreless final boards usable.
            if key == "none":
                legacy = folder / "无初始核心.png"
                if legacy.is_file():
                    staged = legacy.with_suffix(".tmp")
                    staged.write_bytes(current.read_bytes())
                    staged.replace(legacy)
        page.locator("#view-skills").click()
        save_current(page, output_dir / SKILLS.name)
        browser.close()
    print(output_dir / ALL.name, output_dir / SKILLS.name, f"{len(cores)} 类终盘核心", sep="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, default=HTML, help="待导出的离线图册")
    parser.add_argument("--output-dir", type=Path, default=ROOT, help="PNG 的输出目录")
    args = parser.parse_args()
    main(args.html, args.output_dir)
