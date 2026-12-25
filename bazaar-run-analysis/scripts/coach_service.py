"""Serve the report's local-only, user-initiated BazaarPlusPlus review requests."""

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import quote

from coach import review

from bazaar_paths import ROOT

STATE = ROOT / "数据"
RESULT = STATE / "官网复盘.json"
KEY = STATE / "官网抓取.key"
PORT = 47631
BUSY = Lock()


def local_key():
    try:
        return KEY.read_text("ascii").strip()
    except FileNotFoundError:
        with NamedTemporaryFile("w", dir=STATE, delete=False, encoding="ascii") as handle:
            temp = Path(handle.name)
            handle.write(secrets.token_urlsafe(32))
        try:
            temp.rename(KEY)
        except FileExistsError:
            pass
        finally:
            temp.unlink(missing_ok=True)
        return KEY.read_text("ascii").strip()


def save_result(result):
    with NamedTemporaryFile(dir=STATE, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), "utf-8")
        temp.replace(RESULT)
    finally:
        temp.unlink(missing_ok=True)


def analyze(target, payload=None, *, login=False, active_tab=False):
    kind, key = review.target(target)
    imported = payload is not None
    if payload is None:
        payload, source = review.get_review(kind, key, login, active_tab=active_tab)
    else:
        if key == "latest":
            raise ValueError("导入时请填写这份评价对应的局号或链接。")
        source = review.SITE + ("/r/" if kind == "share" else "/records/") + quote(key, safe="")
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("官网返回的数据没有逐项评价。")
    body = payload.get("review", payload)
    if not isinstance(body, dict):
        raise ValueError("官网返回的数据没有逐项评价。")
    record_id = payload.get("run_id") or payload.get("runId") or body.get("run_id") or body.get("runId")
    if kind == "record" and record_id and key != "latest" and key != record_id:
        raise ValueError("评价里的局号与指定局号不同。")
    rows, missing = review.declines(body)
    names = {}
    if rows:
        # Prefer the local game catalog, including offline imports.
        from encounter_catalog import load_catalog
        names = {tid: card["name"] for tid, card in load_catalog().items() if card.get("name")}
        unknown = {r[k] for r in rows for k in ("picked", "first") if r[k] and r[k] not in names}
        if unknown and not imported:
            try:
                names.update(review.site_names())
            except (KeyError, ValueError, OSError):
                pass
    for row in rows:
        for field in ("picked", "first"):
            row[field] = names.get(row[field], row[field])
        row["kind"] = review.KINDS.get(row["kind"], "步骤")
        row["tag"] = review.SITE_TAGS.get(row["tag"], row["tag"])
    return dict(source=source, total=len(body["c"]), missing=missing, rows=rows)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed_origin(self):
        return (self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                and self.headers.get("Origin") == "null" and self.path == "/review")

    def reply(self, code, data):
        raw = json.dumps(data, ensure_ascii=False).encode("utf8")
        self.send_response(code)
        if self.allowed_origin():
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bazaar-Key")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self.reply(200 if self.allowed_origin() else 403, {})

    def do_POST(self):
        if not self.allowed_origin() or not hmac.compare_digest(self.headers.get("X-Bazaar-Key", ""), local_key()):
            self.reply(403, {"error": "请从本机的大巴扎分析页面发起抓取。"})
            return
        if not BUSY.acquire(blocking=False):
            self.reply(409, {"error": "上一份评价仍在读取，请稍后重试。"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8 * 1024 * 1024:
                raise ValueError("评价文件为空或超过 8 MB。")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict) or not isinstance(request.get("target"), str):
                raise ValueError("请填写战绩局号或官网链接。")
            result = analyze(request["target"], request.get("review"), login=request.get("login") is True)
            save_result(result)
            from dashboard import update
            update()
            self.reply(200, result)
        except review.SignInRequired:
            self.reply(401, {"error": "专用浏览器尚未登录官网。可使用官网分享链接，或从已登录的官网导入该局评价 JSON。"})
        except subprocess.CalledProcessError:
            self.reply(500, {"error": "官网评价已存入数据，统一页面将在下次归档时重新发布。"})
        except (ValueError, KeyError, OSError) as exc:
            self.reply(400, {"error": str(exc)})
        finally:
            BUSY.release()


def ensure_service():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.4):
            return
    except OSError:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        subprocess.Popen([str(pythonw), "-X", "utf8", "-B", str(Path(__file__).resolve()), "--serve"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", required=True)
    parser.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    local_key()
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.serve_forever()
