#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cloud entry point for the Xbox accounts bot.

Works in two modes:
  * webhook (default when the host gives a public URL)  -> Telegram pushes updates
  * polling (fallback, when no public URL is available)

Env vars:
  BOT_TOKEN / PORT / WEBHOOK_URL / WEBHOOK_SECRET / RENDER_EXTERNAL_URL
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

import bot as B

TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
PORT = int(os.environ.get("PORT") or "8080")
SECRET = (os.environ.get("WEBHOOK_SECRET") or "zbx-9317").strip()
BASE = (os.environ.get("WEBHOOK_URL")
        or os.environ.get("RENDER_EXTERNAL_URL")
        or os.environ.get("PUBLIC_URL")
        or "").strip().rstrip("/")
PATH = "/tg/" + SECRET
SERVE_ONLY = os.environ.get("SERVE_ONLY") == "1"

CFG = B.load_config(sys.argv[1:])
TOKEN = TOKEN or (CFG.get("bot_token") or "").strip()
CFG["bot_token"] = TOKEN
owner = (os.environ.get("OWNER_ID") or "").strip()
if owner.isdigit() and not CFG.get("allowed_users"):
    CFG["allowed_users"] = [int(owner)]

TG = B.TG(TOKEN) if TOKEN else None


def process_update(up):
    msg = up.get("message") or up.get("edited_message")
    if not msg:
        return
    try:
        B.handle(TG, msg, CFG)
    except Exception as e:  # never kill the worker
        print("handle error:", type(e).__name__, flush=True)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _ok(self, body=b"ok"):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        self._ok(b"bot alive")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if not self.path.startswith(PATH):
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            up = json.loads(raw.decode("utf-8", "ignore") or "{}")
        except Exception:
            self._ok()
            return
        self._ok()
        threading.Thread(target=process_update, args=(up,), daemon=True).start()


def self_ping():
    """Keep free hosts from idling out."""
    if not BASE.startswith("http"):
        return
    while True:
        time.sleep(240)
        try:
            requests.get(BASE + "/health", timeout=30)
        except Exception:
            pass


def set_webhook():
    url = BASE + PATH
    for _ in range(3):
        r = TG.call("setWebhook", url=url, allowed_updates='["message"]',
                    drop_pending_updates=False,
                    max_connections=40)
        if r is not None:
            print("webhook set ->", url, flush=True)
            return True
        time.sleep(3)
    print("could not set webhook", flush=True)
    return False


def poll_loop():
    offset = 0
    while True:
        try:
            for up in TG.get_updates(offset, 50):
                offset = up["update_id"] + 1
                threading.Thread(target=process_update, args=(up,), daemon=True).start()
        except Exception:
            time.sleep(3)


def main():
    if not TOKEN:
        print("no token", flush=True)
        sys.exit(1)

    me = None
    if not SERVE_ONLY:
        me = TG.call("getMe")
        if not me:
            print("token invalid", flush=True)
            sys.exit(1)
        print("bot: @%s" % me.get("username"), flush=True)

    scheme = "https" if (BASE.startswith("https") or os.environ.get("FORCE_HTTPS") == "1") else "http"
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("listening on", PORT, "base:", BASE or "(none)", flush=True)

    if SERVE_ONLY:
        while True:
            time.sleep(3600)

    if BASE.startswith("http") and set_webhook():
        threading.Thread(target=self_ping, daemon=True).start()
        while True:
            time.sleep(3600)
    else:
        try:
            TG.call("deleteWebhook", drop_pending_updates=False)
        except Exception:
            pass
        poll_loop()


if __name__ == "__main__":
    main()
