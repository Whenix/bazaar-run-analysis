"""Paths for the Windows export. Keep generated files outside the skill."""

import os
from pathlib import Path
import re
import winreg

ROOT = Path.home() / "巴扎精通录"


def game_directory():
    override = ROOT / "游戏目录.txt"
    if override.is_file():
        value = override.read_text("utf-8-sig").strip().strip('"')
        if value:
            path = Path(value)
            if not path.is_absolute():
                raise ValueError(f"请在 {override} 中填写游戏文件夹的完整路径。")
            return path

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        steam = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam"
    libraries = [steam]
    try:
        data = (steam / "steamapps/libraryfolders.vdf").read_text("utf-8-sig")
        libraries.extend(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', data))
    except (OSError, UnicodeError):
        pass
    folder = "steamapps/common/The Bazaar"
    return next((p / folder for p in libraries if (p / folder / "TheBazaar_Data").is_dir()), steam / folder)


GAME = game_directory()
