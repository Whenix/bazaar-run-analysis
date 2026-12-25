"""Install the exported skill for the current Windows user."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

HERE = Path(__file__).resolve().parent
NAME = "bazaar-run-analysis"
CODEX = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
SKILL = CODEX / "skills" / NAME
ROOT = Path.home() / "巴扎精通录"
ENV = ROOT / ".venv"
PYTHON = ENV / "Scripts/python.exe"


def same_file(source, target):
    if not target.is_file():
        return False
    original, installed = source.read_bytes(), target.read_bytes()
    if original == installed:
        return True
    if source.name == "大巴扎伤害计算器.html":
        sys.path.insert(0, str(HERE))
        from BazaarCalc.build_art import split_page
        try:
            before, payload, after = split_page(installed)
        except ValueError:
            return False
        return b"<" not in payload and before + b"{}" + after == original
    return False


def verify():
    sys.path.insert(0, str(SKILL / "scripts"))
    import calculate
    import coach_service
    import dashboard
    import lz4
    import msgpack
    import UnityPy
    from bazaar_paths import GAME
    sys.path.insert(0, str(dashboard.ARCHIVE))
    import sync_history

    if not calculate.APP.is_file() or sync_history.LATEST != dashboard.PUBLIC:
        sys.exit("计算器或归档程序路径不一致，请检查解压内容。")
    print(f"游戏目录  {GAME}")
    if not (GAME / "TheBazaar_Data").is_dir():
        print("尚未找到游戏，可按安装说明设置游戏目录。离线计算器可以直接使用。")


def install():
    if sys.platform != "win32" or sys.version_info < (3, 11) or sys.maxsize < 2**32:
        sys.exit("请在 Windows 上使用 64 位 Python 3.11 或更新版本。")
    targets = [(HERE / NAME, SKILL), (HERE / "BazaarCalc", ROOT / "BazaarCalc")]
    for path in (HERE / NAME / "SKILL.md", HERE / NAME / "archive/scripts/sync_history.py",
                 HERE / "BazaarCalc/大巴扎伤害计算器.html", HERE / "BazaarCalc/build_art.py",
                 HERE / "requirements.txt"):
        if not path.is_file():
            sys.exit(f"缺少 {path.name}。请先完整解压迁移包。")
    for source, destination in targets:
        if destination.exists() and any(
            not same_file(file, destination / file.relative_to(source))
            for file in source.rglob("*") if file.is_file()
        ):
            sys.exit(f"已有不同版本，已停止安装。请先备份并移走这个目录，再重试。\n{destination}")
    print(f"正在为当前用户准备 Python 环境。\n{ENV}", flush=True)
    if not PYTHON.is_file():
        venv.create(ENV, with_pip=True)
    subprocess.run([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                    "-r", str(HERE / "requirements.txt")], check=True)
    subprocess.run([str(PYTHON), "-m", "playwright", "install", "--only-shell", "chromium"],
                   check=True, env={**os.environ, "PLAYWRIGHT_SKIP_BROWSER_GC": "1"})
    (ROOT / "数据/工作文件").mkdir(parents=True, exist_ok=True)
    for source, destination in targets:
        if not destination.exists():
            shutil.copytree(source, destination)
    subprocess.run([str(PYTHON), "-X", "utf8", "-B", str(ROOT / "BazaarCalc/build_art.py")], check=True)
    subprocess.run([str(PYTHON), "-X", "utf8", "-B", str(HERE / "install.py"), "--check"], check=True)
    print(f"安装完成。请重启 Codex。\n技能目录  {SKILL}\n计算器  {ROOT / 'BazaarCalc/大巴扎伤害计算器.html'}")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--check"]:
            verify()
        else:
            install()
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"安装中断。请解决上面的问题后重新运行。\n{exc}")
