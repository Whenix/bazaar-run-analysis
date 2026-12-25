"""Read-only checks for the local installation. No logins, downloads or reports."""

from importlib.util import find_spec
import json
from pathlib import Path
import sys


def check():
    root = Path.home() / "巴扎精通录"
    calc = root / "BazaarCalc"
    print(f"大巴扎分析 · 本机自检\n安装目录  {root.resolve()}")
    missing = [name for name in ("lz4", "msgpack", "PIL", "playwright", "requests", "UnityPy")
               if find_spec(name) is None]
    print("Python 依赖  " + ("缺少 " + "、".join(missing) + "，请重新运行安装.cmd" if missing else "齐全"))
    try:
        from bazaar_paths import GAME
        from review_shops import default_bpp
        found = (GAME / "TheBazaar.exe").is_file() and (GAME / "TheBazaar_Data").is_dir()
        print(f"游戏目录  {GAME}" if found else f"找不到游戏  请检查 {root / '游戏目录.txt'}")
        db = default_bpp()
        print(f"战绩库  {db}" if db.is_file() else f"未找到战绩库  请用 Bazaar++ 完成一局结算，预期位置 {db}")
    except (ImportError, ValueError, KeyError, OSError, TypeError) as error:
        print(f"无法定位游戏或战绩库  {error}")
    data = Path.home() / "AppData/LocalLow/Tempo Storm/The Bazaar/prod/cache/GameData.db"
    print("游戏缓存  已找到" if data.is_file() else "缺少游戏缓存  请先启动游戏并完成资源更新")
    sys.path.insert(0, str(calc))
    try:
        from build_art import CATALOG, PAGE, card_sizes, split_page
        art = json.loads(split_page((calc / PAGE).read_bytes())[1])
        sizes = card_sizes(calc)
        count = sum(bool(art.get(uid, {}).get("webp")) for uid in sizes)
        refs = sum(bool(art.get(uid, {}).get("ref")) for uid, size in sizes.items() if size is not None)
        expected = sum(v is not None for v in sizes.values())
        print(f"本机计算器  图片 {count}/{len(sizes)}，可识别物品和技能 {refs}/{expected}")
        if not (CATALOG / "index.json").is_file():
            print("缺少游戏资产  请在 Bazaar++ 重新生成，再运行「更新卡图.cmd」")
        elif count < len(sizes) or refs < expected:
            print("图鉴不完整  请运行「更新卡图.cmd」")
    except ModuleNotFoundError:
        print("缺少卡图生成程序  请检查安装目录，重新安装计算器")
    except ImportError:
        print("计算器版本较旧  请用同一版安装包更新技能和计算器")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        print(f"计算器文件不完整  请重新安装。{error}")
    print("战绩页  已生成" if (root / "大巴扎分析.html").is_file() else "尚未生成战绩页  在 Codex 中说「更新战绩」")


if __name__ == "__main__":
    check()
