"""A stand-in for Telegram's API, to try the bot's servers without Telegram (python tests/fake_telegram.py [port]).

It keeps the messages the bot sends, holds updates until somebody takes them (getUpdates or the webhook, as Telegram
does: never both), and has a small control door for the tests:

    POST /say     {"text": "...", "chat": 1}      somebody writes to the bot
    POST /tap     {"data": "...", "chat": 1}      somebody presses a button
    GET  /sent?after=N                             what the bot sent, with the time of each
    GET  /state                                    where the webhook points, how many updates wait
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

LOCK = threading.Condition()
S = {"hook": "", "secret": "", "updates": [], "next": 1000, "sent": [], "err": 0, "polls": 0}
ME = {"id": 123456, "is_bot": True, "first_name": "Test", "username": "TestBot", "can_join_groups": True,
      "can_read_all_group_messages": False, "supports_inline_queries": True}


def add(update: dict) -> int:
    with LOCK:
        S["next"] += 1
        update["update_id"] = S["next"]
        S["updates"].append(update)
        LOCK.notify_all()
        return S["next"]


def deliver() -> None:
    """Telegram's side of a webhook: one message at a time, again after a pause when it isn't taken."""
    while True:
        with LOCK:
            while not (S["hook"] and S["updates"]):
                LOCK.wait(1)
            url, secret, u = S["hook"], S["secret"], S["updates"][0]
        req = urllib.request.Request(url, json.dumps(u).encode(), {
            "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": secret})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                ok = r.status == 200
        except Exception:
            ok = False
        with LOCK:
            if ok:
                S["updates"] = [x for x in S["updates"] if x["update_id"] != u["update_id"]]
            else:
                S["err"] = int(time.time())
        if not ok:
            time.sleep(2)


class Door(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a) -> None:
        pass

    def reply(self, data, code: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.handle_it({})

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        kind = self.headers.get("Content-Type", "")
        if "json" in kind:
            data = json.loads(raw or b"{}")
        elif "multipart" in kind:
            data = {"multipart": len(raw)}
            for part in raw.split(b"--" + kind.split("boundary=")[1].encode()):
                head, _, value = part.partition(b"\r\n\r\n")
                if b'name="' in head and b"filename" not in head:
                    data[head.split(b'name="')[1].split(b'"')[0].decode()] = value[:-2].decode("utf-8", "replace")
        else:
            data = dict(parse_qsl(raw.decode()))
        self.handle_it(data)

    def handle_it(self, data: dict) -> None:
        url = urlsplit(self.path)
        q = dict(parse_qsl(url.query))
        name = url.path.rsplit("/", 1)[-1]
        if url.path.startswith("/bot"):
            return self.api(name, {**q, **data})
        if name in ("say", "tap"):
            chat = int(data.get("chat", 1))
            who = {"id": chat, "is_bot": False, "first_name": "T"}
            room = {"id": chat, "type": "private", "first_name": "T"}
            msg = {"message_id": int(time.time() * 1000) % 10 ** 9, "date": int(time.time()), "chat": room, "from": who,
                   "text": data.get("text", "x")}
            if msg["text"].startswith("/"):
                msg["entities"] = [{"type": "bot_command", "offset": 0, "length": len(msg["text"].split()[0])}]
            n = add({"message": msg} if name == "say" else {"callback_query": {
                "id": str(time.time_ns()), "from": who, "chat_instance": "1", "data": data["data"],
                "message": {**msg, "from": ME}}})
            return self.reply({"update_id": n, "at": time.time()})
        if name == "sent":
            return self.reply(S["sent"][int(q.get("after", 0)):])
        if name == "state":
            return self.reply({"hook": S["hook"], "waiting": len(S["updates"]), "sent": len(S["sent"]), "polls": S["polls"]})
        self.reply({"error": "?"}, 404)

    def api(self, method: str, d: dict) -> None:
        ok = lambda r: self.reply({"ok": True, "result": r})
        if method == "getMe":
            return ok(ME)
        if method == "getWebhookInfo":
            info = {"url": S["hook"], "has_custom_certificate": False, "pending_update_count": len(S["updates"])}
            if S["err"]:
                info["last_error_date"] = S["err"]
            return ok(info)
        if method == "setWebhook":
            with LOCK:
                S["hook"], S["secret"], S["err"] = d.get("url", ""), d.get("secret_token", ""), 0
                LOCK.notify_all()
            return ok(True)
        if method == "deleteWebhook":
            with LOCK:
                S["hook"] = ""
            return ok(True)
        if method == "getUpdates":
            if S["hook"]:
                return self.reply({"ok": False, "error_code": 409, "description": "Conflict: can't use getUpdates "
                                   "method while webhook is active; use deleteWebhook to delete the webhook first"}, 409)
            S["polls"] += 1
            end = time.time() + float(d.get("timeout") or 0)
            offset = int(d.get("offset") or 0)
            with LOCK:
                S["updates"] = [u for u in S["updates"] if u["update_id"] >= offset]
                while not S["updates"] and time.time() < end:
                    LOCK.wait(max(0.01, end - time.time()))
                return ok(S["updates"][:100])
        if method.startswith(("send", "edit")):
            row = {"at": time.time(), "method": method, "chat": d.get("chat_id"), "text": d.get("text") or d.get("caption"),
                   "silent": d.get("disable_notification"), "bytes": d.get("multipart")}
            with LOCK:
                S["sent"].append(row)
            return ok({"message_id": len(S["sent"]), "date": int(time.time()), "text": row["text"] or "",
                       "chat": {"id": int(d.get("chat_id") or 1), "type": "private"}})
        ok(True)


def main(port: int = 8099) -> ThreadingHTTPServer:
    threading.Thread(target=deliver, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", port), Door)
    server.daemon_threads = True
    return server


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8099).serve_forever()
