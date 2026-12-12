#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Telegram bot: send a file -> get accounts + their Xbox games.

Run:  python bot.py              (uses config.json)
      python bot.py --token 123:ABC
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time

import requests

import core

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.telegram.org/bot%s/%s"

HELP = (
    "أرسل لي ملف الحسابات وأطلع لك الحسابات الشغالة مع ألعابها 🎮\n\n"
    "المدعوم:\n"
    "• txt فيه كوكيز (Netscape أو JSON)\n"
    "• ملف كابتشر فيه Email / Gamertag / Games\n"
    "• كومبو email:password (سطر لكل حساب)\n"
    "• zip أو rar فيه أي شي من فوق\n\n"
    "الأوامر:\n"
    "/start — هذي الرسالة\n"
    "/status — الإعدادات الحالية\n"
    "/fast — فحص سريع بدون جلب الألعاب\n\n"
    "بعد ما يخلص أرسل لك zip فيه: الحسابات الشغالة + ألعابها + CSV."
)


def load_config(argv):
    cfg = {"bot_token": "", "workers": 8, "market": "US", "language": "en-US",
           "fetch_games": True, "max_accounts": 5000, "allowed_users": []}
    p = os.path.join(HERE, "config.json")
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    if "--token" in argv:
        i = argv.index("--token")
        if i + 1 < len(argv):
            cfg["bot_token"] = argv[i + 1]
    cfg["bot_token"] = (cfg.get("bot_token") or os.environ.get("BOT_TOKEN") or "").strip()
    return cfg


class TG:
    def __init__(self, token):
        self.token = token
        self.s = requests.Session()

    def call(self, method, **params):
        for attempt in range(3):
            try:
                r = self.s.post(API % (self.token, method), data=params, timeout=70)
                j = r.json()
                if j.get("ok"):
                    return j.get("result")
                if j.get("error_code") == 429:
                    time.sleep(int((j.get("parameters") or {}).get("retry_after", 5)) + 1)
                    continue
                return None
            except Exception:
                time.sleep(2 + attempt * 2)
        return None

    def send(self, chat_id, text, **kw):
        return self.call("sendMessage", chat_id=chat_id, text=text[:4000],
                         disable_web_page_preview=True, **kw)

    def edit(self, chat_id, msg_id, text):
        return self.call("editMessageText", chat_id=chat_id, message_id=msg_id,
                         text=text[:4000], disable_web_page_preview=True)

    def send_file(self, chat_id, path, caption=""):
        url = API % (self.token, "sendDocument")
        for _ in range(3):
            try:
                with open(path, "rb") as f:
                    r = requests.post(url,
                                      data={"chat_id": chat_id,
                                            "caption": caption[:1000]},
                                      files={"document": (os.path.basename(path), f)},
                                      timeout=600)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(3)
        return False

    def get_updates(self, offset, timeout=50):
        try:
            r = self.s.get(API % (self.token, "getUpdates"),
                           params={"offset": offset, "timeout": timeout,
                                   "allowed_updates": '["message"]'},
                           timeout=timeout + 20)
            return (r.json() or {}).get("result") or []
        except Exception:
            time.sleep(3)
            return []


def download_file(tg, file_id, dst):
    info = tg.call("getFile", file_id=file_id)
    path = (info or {}).get("file_path")
    if not path:
        return None
    url = "https://api.telegram.org/file/bot%s/%s" % (tg.token, path)
    try:
        with requests.get(url, stream=True, timeout=1800) as r:
            r.raise_for_status()
            with open(dst, "wb") as f:
                for chunk in r.iter_content(1 << 15):
                    if chunk:
                        f.write(chunk)
        return dst if os.path.getsize(dst) > 0 else None
    except Exception:
        return None


def handle(tg, msg, cfg):
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    uid = (msg.get("from") or {}).get("id")
    allowed = cfg.get("allowed_users") or []
    if allowed and uid not in allowed:
        tg.send(chat_id, "هذا البوت خاص، ما عندك صلاحية.")
        return

    if text in ("/start", "/help", "start"):
        tg.send(chat_id, HELP)
        return
    if text == "/status":
        tg.send(chat_id, "شغال ✅\nالعمال: %s\nجلب الألعاب: %s\nالسوق: %s\n"
                % (cfg.get("workers"),
                   "مفعّل" if cfg.get("fetch_games", True) else "مقفل",
                   cfg.get("market", "US")))
        return

    fetch_games = cfg.get("fetch_games", True)
    if text == "/fast":
        fetch_games = False
        tg.send(chat_id, "تمام — أرسل الملف، فحص سريع بدون جلب الألعاب.")
        return

    doc = msg.get("document")
    tmpdir = tempfile.mkdtemp(prefix="xbx_job_")
    job = None
    if doc:
        name = (doc.get("file_name") or "file.txt").replace("/", "_")
        if not name.lower().endswith((".txt", ".csv", ".json", ".log",
                                      ".zip", ".rar", ".7z")):
            tg.send(chat_id, "هذي الصيغة ما أقدر أقراها — أرسل txt / csv / zip / rar.")
            shutil.rmtree(tmpdir, ignore_errors=True)
            return
        job = os.path.join(tmpdir, name)
        if not download_file(tg, doc["file_id"], job):
            tg.send(chat_id, "ما قدرت أنزّل الملف، أرسله مرة ثانية 🙏")
            shutil.rmtree(tmpdir, ignore_errors=True)
            return
    elif text and "@" in text and (":" in text or "|" in text):
        job = os.path.join(tmpdir, "pasted.txt")
        with open(job, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        tg.send(chat_id, HELP)
        shutil.rmtree(tmpdir, ignore_errors=True)
        return

    mid = tg.send(chat_id, "جاري قراءة الملف… 📥")
    mid_id = (mid or {}).get("message_id")
    t0 = time.time()
    state = {"last": 0.0}

    def progress(done, total, r):
        now = time.time()
        if now - state["last"] < 8 and done != total:
            return
        state["last"] = now
        if not mid_id:
            return
        pct = int(done * 100 / max(1, total))
        txt = ("⏳ %d%%  (%d/%d)\n"
               "✅ شغالة: %d   ⚠️ تحقق: %d   ❌ ميتة: %d\n"
               "آخر حساب: %s"
               % (pct, done, total,
                  state.get("w", 0), state.get("c", 0), state.get("d", 0),
                  (r.get("email") or "")[:32]))

    try:
        accounts = core.collect_accounts(job, cfg.get("max_accounts", 5000))
        if not accounts:
            tg.send(chat_id, "ما لقيت حسابات بالملف — لازم كوكيز أو سطور email:password.")
            shutil.rmtree(tmpdir, ignore_errors=True)
            return

        counters = {"w": 0, "c": 0, "d": 0}

        def prog(done, total, r):
            st = r.get("status")
            if st == "WORKING":
                counters["w"] += 1
            elif st == "CHECK":
                counters["c"] += 1
            elif st == "DEAD":
                counters["d"] += 1
            state.update(counters)
            progress(done, total, r)

        results = core.run_all(accounts, workers=int(cfg.get("workers", 8) or 8),
                               want_games=fetch_games,
                               market=cfg.get("market", "US"),
                               lang=cfg.get("language", "en-US"),
                               progress=prog)
        outdir = tempfile.mkdtemp(prefix="xbx_out_")
        paths = core.build_reports(results, outdir)
        zp = core.zip_reports(paths, outdir)
    except Exception as e:
        tg.send(chat_id, "صار خطأ أثناء الفحص: %s" % type(e).__name__)
        shutil.rmtree(tmpdir, ignore_errors=True)
        return

    c = paths["counts"]
    dt = int(time.time() - t0)
    summary = ("خلصت ✅  (%d ثانية)\n\n"
               "📦 الحسابات: %d\n"
               "✅ شغالة: %d\n"
               "🎮 مجموع الألعاب: %d\n"
               "⚠️ تحتاج تحقق يدوي: %d\n"
               "❌ ميتة: %d\n"
               % (dt, c["total"], c["working"], c["games"], c["check"], c["dead"]))
    if c["ms_only"]:
        summary += "🔑 مايكروسوفت شغالة بس بلا بروفايل إكس بوكس: %d\n" % c["ms_only"]
    if c["working"]:
        with open(paths["working_txt"], "r", encoding="utf-8") as f:
            summary += "\n" + f.read(2600)
    elif c["ms_only"]:
        summary += ("\nالحسابات تفتح مايكروسوفت ✅ بس ما وصلت لسيرفرات إكس بوكس من هذي الشبكة.\n"
                    "شغّل البوت على شبكة جهازك/سيرفرك العادي وبيجيب الألعاب.")
    else:
        summary += "\nما طلع حساب شغال بهذا الملف 🤷"

    if mid_id:
        tg.edit(chat_id, mid_id, summary)
    else:
        tg.send(chat_id, summary)

    size = os.path.getsize(zp)
    if size < 45 * 1024 * 1024:
        if not tg.send_file(chat_id, zp, "الحسابات + ألعابها + CSV"):
            tg.send(chat_id, "الملف كبير على تيليجرام — موجود في مجلد results عندك.")
    else:
        tg.send(chat_id, "الملف النهائي كبير (%d MB) — موجود في مجلد results."
                % (size // (1 << 20)))

    keep = os.path.join(HERE, "results", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(keep, exist_ok=True)
    try:
        shutil.copy(zp, keep)
    except Exception:
        pass
    shutil.rmtree(outdir, ignore_errors=True)
    shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    cfg = load_config(sys.argv[1:])
    token = cfg.get("bot_token")
    if not token or "ضع" in token:
        print("ضع توكن البوت في config.json  →  bot_token")
        sys.exit(1)
    tg = TG(token)
    me = tg.call("getMe")
    if not me:
        print("التوكن ما اشتغل، تأكد منه.")
        sys.exit(1)
    print("البوت شغال: @%s  (Ctrl+C للإيقاف)" % me.get("username"))
    offset = 0
    while True:
        for up in tg.get_updates(offset, 50):
            offset = up["update_id"] + 1
            msg = up.get("message")
            if not msg:
                continue
            threading.Thread(target=handle, args=(tg, msg, cfg), daemon=True).start()


if __name__ == "__main__":
    main()
