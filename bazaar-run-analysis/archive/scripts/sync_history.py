"""Update the local history and publish the latest completed run for this user."""

import hashlib
import msvcrt
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from archive import sync_archive
from paths import ANALYSIS_SCRIPTS, OUTPUT_ROOT


ROOT = Path(__file__).resolve().parents[1]
LATEST = OUTPUT_ROOT / "大巴扎分析.html"


def render(run_id, path):
    from dashboard import render as render_dashboard

    render_dashboard(run_id, path)


def publish(path, run_id, revision, template_version, renderer=render):
    if not run_id:
        return False
    key = hashlib.sha256(f"{run_id}:{revision}:{template_version}".encode()).hexdigest()
    marker = f"\n<!-- bazaar-run-map {key} -->\n".encode("ascii")
    try:
        with path.open("rb") as old:
            if old.seek(0, os.SEEK_END) >= len(marker):
                old.seek(-len(marker), os.SEEK_END)
                if old.read() == marker:
                    return False
    except FileNotFoundError:
        pass

    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as new:
        temporary = Path(new.name)
    try:
        renderer(run_id, temporary)
        if not temporary.stat().st_size:
            raise ValueError("最新对局报告为空")
        with temporary.open("ab") as new:
            new.write(marker)
        os.replace(temporary, path)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def main(progress=None, wait=False):
    from history import DATABASE, sync_history

    state = DATABASE.parent
    state.mkdir(parents=True, exist_ok=True)
    error_log = state / "latest-error.txt"
    # The scheduler and a manual refresh may run together. Windows releases this
    # lock when the process exits, including a crash during report generation.
    with (state / "latest.lock").open("a+b") as lock:
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                if not wait:
                    if progress:
                        progress("另一项归档正在运行。")
                    return
                time.sleep(0.5)
        try:
            summary = sync_history()
            sync_archive(LATEST.parent, DATABASE, summary, progress=progress)
            sources = [*(ROOT / "scripts").glob("*.py"), *(p for p in (ROOT / "assets").iterdir() if p.is_file())]
            sources.extend(ANALYSIS_SCRIPTS.rglob("*.py"))
            sources.extend(p for p in (ANALYSIS_SCRIPTS.parent / "assets").rglob("*") if p.is_file())
            sources.extend(p for name in ("官网复盘.json", "专题复盘.zip", "最近50个十胜-组合证据.json")
                           if (p := state / name).is_file())
            version = max(source.stat().st_mtime_ns for source in sources)
            publish(LATEST, summary["latest_id"], summary["revision"], version)
        except Exception:
            error_log.write_text(traceback.format_exc(), encoding="utf-8")
            raise
        error_log.unlink(missing_ok=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--progress", action="store_true", help="显示路线收录进度")
    parser.add_argument("--wait", action="store_true", help="手动更新时等待正在运行的归档结束")
    args = parser.parse_args()
    sys.path.append(str(ANALYSIS_SCRIPTS))
    main((lambda line: print(line, flush=True)) if args.progress else None, wait=args.wait)
    if LATEST.is_file():
        from coach_service import ensure_service
        ensure_service()
