"""Read BazaarPlusPlus's own encounter review using its normal sign-in session."""

import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import quote, unquote, urlsplit

import requests

SITE = "https://bazaarplusplus.com"
CATALOG = "https://cdn.bazaarplusplus.com/card-art/"
RUN_ID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
SITE_TAGS = {"brilliant": "神之一手", "lucky_hit": "天选一手", "giant_slay": "屠龙一手",
             "masterstroke": "妙手", "bold_bet": "险招", "missed_chance": "漏算一手"}
KINDS = {"s": "开局", "e": "遭遇", "m": "野怪", "p": "玩家对战"}


def valid_key(key):
    return isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_:-]+", key) is not None


def target(value):
    if value == "latest" or re.fullmatch(RUN_ID, value):
        return "record", value
    url = urlsplit(value)
    if url.scheme == "https" and url.netloc == "bazaarplusplus.com":
        for kind, pattern in (("record", r"/records/([^/]+)"), ("share", r"/r/([A-Za-z0-9]{8,16})")):
            match = re.fullmatch(pattern, url.path.rstrip("/"))
            if match and valid_key(unquote(match[1])):
                return kind, unquote(match[1])
    raise ValueError("请给出 BazaarPlusPlus 的战绩链接、分享链接、完整局号或 latest")


def public_json(url):
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    return response.json()


def http_error(status, shared=False):
    if status == 401:
        return "站方要求登录。请用 --login 打开站方窗口，完成登录后会继续读取。"
    if status == 403:
        return "站方未授权当前账号查看该局。"
    if status == 404:
        return "站方未提供这份分享复盘，链接可能已过期。" if shared else "站方未返回该局复盘，局号可能不属于当前账号或评价尚未生成。"
    return f"站方请求返回 HTTP {status}。"


PROFILE = Path(os.environ["LOCALAPPDATA"]) / "BazaarRunCoach/Browser"


class SignInRequired(ValueError):
    pass


def sign_in(url):
    chrome = shutil.which("chrome.exe")
    if not chrome:
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            candidate = Path(os.environ.get(env, "")) / "Google/Chrome/Application/chrome.exe"
            if candidate.is_file():
                chrome = str(candidate)
                break
    if not chrome:
        raise ValueError("找不到 Chrome，请在日常浏览器打开该局，使用官网分享链接。")
    browser = subprocess.Popen([chrome, f"--user-data-dir={PROFILE}", "--new-window", url])
    print("请在普通 Chrome 中完成官网验证并登录。看到战绩后，关闭刚打开的专用窗口即可继续读取。", flush=True, file=sys.stderr)
    browser.wait()


@contextmanager
def signed_in_reader():
    from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout, sync_playwright

    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(PROFILE, channel="chrome", headless=True, locale="zh-CN")
        except BrowserError as exc:
            raise ValueError("无法打开复盘专用 Chrome。若登录窗口仍开着，请先在该窗口完成登录。") from exc
        try:
            def read(path):
                url = SITE + "/api/" + path
                response = ctx.request.get(url, timeout=25000, max_redirects=0)
                if response.status == 401:
                    raise SignInRequired(http_error(401))
                if not response.ok:
                    raise ValueError(http_error(response.status))
                return response.json()
            yield read
        except BrowserTimeout as exc:
            raise ValueError("站方请求或登录等待超时，请确认页面状态后重试。") from exc
        except BrowserError as exc:
            raise ValueError("浏览器连接中断，未能读取站方评价。") from exc
        finally:
            ctx.close()


def get_review(kind, key, login=False, *, active_tab=False):
    if kind == "share":
        try:
            return public_json(SITE + "/api/reviews/shared/" + key), SITE + "/r/" + key
        except requests.HTTPError as exc:
            raise ValueError(http_error(exc.response.status_code, shared=True)) from exc
    try:
        return read_personal(key, active_tab=active_tab)
    except SignInRequired:
        if not login:
            raise
    sign_in(SITE + ("/records" if key == "latest" else "/records/" + quote(key, safe="")))
    return read_personal(key, active_tab=False)


def read_chrome_tab(path):
    shell = shutil.which("pwsh")
    if not shell or os.name != "nt":
        return None
    helper = Path(__file__).with_name("read_chrome.ps1")
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(helper), path],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode == 3:
        return None
    if result.returncode:
        raise ValueError(result.stderr.strip() or "日常 Chrome 读取失败")
    return json.loads(result.stdout)


def read_personal(key, *, active_tab=False):
    with ExitStack() as stack:
        private_reader = None

        def read(path):
            nonlocal private_reader
            if private_reader is None:
                result = read_chrome_tab(path) if active_tab else None
                if result is not None:
                    return result
                private_reader = stack.enter_context(signed_in_reader())
            return private_reader(path)

        if key == "latest":
            runs = read("runs").get("runs")
            if not isinstance(runs, list):
                raise ValueError("无法识别站方战绩列表")
            ended = [r for r in runs if isinstance(r.get("ended_at_ms"), int)]
            if not ended:
                raise ValueError("站方账号没有已结算的战绩")
            key = max(ended, key=lambda r: (r["ended_at_ms"], r["run_id"]))["run_id"]
            if not valid_key(key):
                raise ValueError("站方最近一局的局号格式有变，请在战绩页核对")
        key = quote(key, safe="")
        return read(f"runs/{key}/review"), SITE + "/records/" + key


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def declines(review):
    choices = review.get("c") if isinstance(review, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ValueError("站方未返回可读的逐项评价，无法核对跌幅")
    rows = []
    missing = 0
    for c in choices:
        if not isinstance(c, dict) or type(c.get("d")) is not int or type(c.get("h")) is not int:
            raise ValueError("站方逐项评价格式有变，无法确认完整结果")
        delta = c.get("dw")
        if delta is None:
            missing += 1
            continue
        if not integer(delta, -100, 100):
            raise ValueError("站方十胜概率变化字段格式有变")
        if delta >= 0:
            continue
        offers = c.get("o") or []
        if not isinstance(offers, list) or any(not isinstance(o, list) or not o or not isinstance(o[0], str) for o in offers):
            raise ValueError("站方选项格式有变，无法核对实选与推荐")
        picked = c.get("p")
        rec = c.get("r")
        p = offers[picked][0] if integer(picked, 0, len(offers)-1) else None
        first = offers[rec][0] if c.get("ok") == 1 and integer(rec, 0, len(offers)-1) else None
        wr = c.get("wr")
        before = wr if integer(wr, 0, 100) else None
        after = max(0, before + delta) if before is not None else None
        rows.append(dict(day=c["d"], hour=c["h"]+1, kind=c.get("k"), tag=c.get("tag"),
                         picked=p, first=first, before=before, after=after, drop=-delta,
                         reason=next((c[k] for k in ("reason", "why") if isinstance(c.get(k), str)), None)))
    return sorted(rows, key=lambda r: (-r["drop"], r["day"], r["hour"])), missing


def site_names():
    index = public_json(CATALOG + "index.json")
    name = index.get("text", {}).get("zh", "")
    if not re.fullmatch(r"text-zh-[0-9a-f]{20}\.json", name):
        raise ValueError("站方中文图鉴索引无法识别")
    cache = Path(os.environ["LOCALAPPDATA"]) / "BazaarRunCoach" / name
    try:
        return json.loads(cache.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        pass
    names = public_json(CATALOG + name)["names"]
    if not isinstance(names, dict):
        raise ValueError("站方名称表格式有变")
    temp = cache.with_suffix(f".{os.getpid()}.tmp")
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
        temp.replace(cache)
    except OSError:
        pass
    finally:
        temp.unlink(missing_ok=True)
    return names


def describe(row, names):
    fields = [f'第 {row["day"]} 天第 {row["hour"]} 小时', KINDS.get(row["kind"], "步骤")]
    if row["picked"]:
        fields.append("实选「" + names.get(row["picked"], row["picked"]) + "」")
    if row["first"]:
        fields.append("AI 一选「" + names.get(row["first"], row["first"]) + "」")
    if row["before"] is not None:
        fields.append(f'{row["before"]}% → {row["after"]}%')
    else:
        fields.append("站方未列选前概率")
    fields.append(f'站方跌幅 {row["drop"]} 个百分点')
    if row["tag"]:
        fields.append("站方标记「" + SITE_TAGS.get(row["tag"], row["tag"]) + "」")
    return " · ".join(fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", default="latest")
    parser.add_argument("--login", action="store_true", help="用专用 Chrome 打开站方登录页")
    parser.add_argument("--active-tab", action="store_true", help="使用已打开的日常 Chrome 标签页")
    parser.add_argument("--file", type=Path, help="读取用户在官网打开并另存的本局评价 JSON")
    parser.add_argument("--all", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        kind, key = target(args.run)
        if args.file:
            if args.login or key == "latest":
                parser.error("--file 配合对应的局号或站方链接使用")
            source = SITE + ("/r/" if kind == "share" else "/records/") + quote(key, safe="")
            review = json.loads(args.file.read_text(encoding="utf-8-sig"))
            if isinstance(review, dict) and review.get("error"):
                raise ValueError("保存的是站方错误响应，文件中没有本局评价")
        else:
            review, source = get_review(kind, key, args.login, active_tab=args.active_tab)
        rows, missing = declines(review)
        print(source)
        if missing:
            print(f"站方有 {missing} 步未给出概率变化。")
        if not rows:
            if missing == len(review["c"]):
                print("无法核对本局跌幅。")
            else:
                print("站方已给出概率变化的步骤中，没有十胜概率下跌。")
            return
        try:
            names = site_names()
        except (OSError, ValueError, KeyError):
            names = {}
            print("站方中文图鉴暂不可用，未翻译的选项保留站方 ID。", file=sys.stderr)
        print(f"共 {len(rows)} 次十胜概率下跌，按站方跌幅从大到小排列。")
        for row in rows:
            print(describe(row, names))
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
