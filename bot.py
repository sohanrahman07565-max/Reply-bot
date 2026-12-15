"""A text-only Telegram reply bot. Requires Python 3.10+."""
import getpass
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HELP = """কোন কথার কী উত্তর দেব, এখানে সেট করুন।

/add — ধাপে ধাপে নতুন উত্তর যোগ বা পরিবর্তন
/list — সংরক্ষিত উত্তর দেখুন
/delete হ্যালো — ‘হ্যালো’ মুছে ফেলুন
/cancel — চলতি কাজ বাতিল করুন

একবারে সেট করতেও পারেন
/set হ্যালো | হাই! কেমন আছেন?"""

def key(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


class Replies:
    def __init__(self, db, username):
        self.db = db
        self.username = username.lower()
        self.pending = None
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY CHECK(id=1), user_id INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS replies (k TEXT PRIMARY KEY, phrase TEXT, answer TEXT)")
        row = db.execute("SELECT user_id FROM owner").fetchone()
        self.owner = row[0] if row else None
        self.code = None if row else secrets.token_hex(12)

    def save(self, phrase, answer):
        phrase, answer = phrase.strip(), answer.strip()
        if not phrase or phrase.startswith("/") or not answer:
            return "এভাবে লিখুন /set হ্যালো | হাই! প্রথম কথাটি / দিয়ে শুরু করা যাবে না।"
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO replies VALUES (?, ?, ?)",
                            (key(phrase), phrase, answer))
        return "✅ উত্তর সেভ হয়েছে। এখন কথাটি লিখে পরীক্ষা করে দেখুন।"

    def listing(self, arg):
        if arg and not re.fullmatch(r"[1-9][0-9]{0,7}", arg):
            return "যেমন /list 2"
        page = int(arg or 1)
        rows = self.db.execute("SELECT phrase, answer FROM replies ORDER BY k LIMIT 11 OFFSET ?",
                               ((page - 1) * 10,)).fetchall()
        if not rows:
            return "কিছু পাওয়া যায়নি। নতুন উত্তর দিতে /add লিখুন।"
        def preview(s):
            return s if len(s) <= 85 else s[:84] + "…"
        lines = [f"{preview(p)} → {preview(a)}" for p, a in rows[:10]]
        if len(rows) > 10:
            lines.append(f"পরের পাতা /list {page + 1}")
        return "\n\n".join(lines)

    def handle(self, msg):
        user = msg.get("from", {})
        text = msg.get("text", "").strip()
        kind = msg["chat"]["type"]
        if not text or user.get("is_bot") or not user.get("id") or kind not in ("private", "group", "supergroup"):
            return None
        private = kind == "private"
        if text.startswith("/"):
            if not private or msg.get("forward_origin"):
                return None
            first, *rest = text.split(maxsplit=1)
            cmd, _, target = first.lower().partition("@")
            if target and target != self.username:
                return None
            arg = rest[0] if rest else ""
            if cmd == "/claim" and self.code and secrets.compare_digest(arg.encode(), self.code.encode()):
                with self.db:
                    self.db.execute("INSERT INTO owner VALUES (1, ?)", (user["id"],))
                self.owner, self.code = user["id"], None
                return "✅ আপনিই এখন মালিক।\n\n" + HELP
            if user["id"] != self.owner:
                if cmd in ("/start", "/help"):
                    return "হ্যালো! মেসেজ পাঠান। উত্তর সেট করা থাকলে আমি রিপ্লাই দেব।"
                return None
            self.pending = None
            if cmd == "/add":
                self.pending = ""
                return "কেউ কী লিখলে আমি উত্তর দেব? সেই কথাটি পাঠান। বাতিল করতে /cancel"
            if cmd == "/set":
                phrase, _, answer = arg.partition("|")
                return self.save(phrase, answer)
            if cmd == "/delete":
                if not arg:
                    return "যেমন /delete হ্যালো"
                with self.db:
                    result = self.db.execute("DELETE FROM replies WHERE k=?", (key(arg),))
                return "মুছে ফেলা হয়েছে।" if result.rowcount else "কথাটি পাওয়া যায়নি।"
            if cmd == "/list":
                return self.listing(arg)
            if cmd == "/cancel":
                return "বাতিল করা হয়েছে।"
            return HELP

        if private and user["id"] == self.owner and self.pending is not None:
            if self.pending == "":
                self.pending = text
                return "এবার যে উত্তরটি দিতে চান সেটি পাঠান। বাতিল করতে /cancel"
            phrase, self.pending = self.pending, None
            return self.save(phrase, text)
        row = self.db.execute("SELECT answer FROM replies WHERE k=?", (key(text),)).fetchone()
        return row[0] if row else None


class TelegramError(Exception):
    def __init__(self, code, retry=0):
        self.code = code
        self.retry = retry


def api(token, method, **data):
    req = Request(f"https://api.telegram.org/bot{token}/{method}",
                  json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=45) as response:
            body = json.load(response)
    except HTTPError as exc:
        try:
            body = json.load(exc)
        except ValueError:
            raise TelegramError(exc.code) from None
    if not body["ok"]:
        raise TelegramError(body["error_code"], body.get("parameters", {}).get("retry_after", 0))
    return body["result"]


def dispatch(bot, msg, call):
    answer = bot.handle(msg)
    if answer is None:
        return
    payload = dict(chat_id=msg["chat"]["id"], text=answer)
    # Never quote management commands (particularly the one-time claim code).
    if not msg["text"].lstrip().startswith("/"):
        payload["reply_parameters"] = {"message_id": msg["message_id"], "allow_sending_without_reply": True}
    if msg.get("message_thread_id") and msg.get("is_topic_message"):
        payload["message_thread_id"] = msg["message_thread_id"]
    call("sendMessage", **payload)


def main():
    token = (os.getenv("BOT_TOKEN") or getpass.getpass("BotFather token (hidden): ")).strip()
    if not re.fullmatch(r"[0-9]+:[\w-]+", token, re.ASCII):
        raise SystemExit("Invalid token format. Check @BotFather.")

    def call(method, **data):
        return api(token, method, **data)

    me = call("getMe")
    db = sqlite3.connect(Path(__file__).with_name(f"replies-{me['id']}.sqlite3"))
    bot = Replies(db, me["username"])
    print(f"Running @{me['username']} — Ctrl+C to stop.", flush=True)
    if bot.code:
        print("Send this only in your bot's private chat (keep secret):", flush=True)
        print("/claim", bot.code, flush=True)
    offset = 0
    while True:
        try:
            updates = call("getUpdates", offset=offset, timeout=30, allowed_updates=["message"])
            for update in updates:
                offset = update["update_id"] + 1
                if "message" not in update:
                    continue
                try:
                    dispatch(bot, update["message"], call)
                except TelegramError as exc:
                    if exc.code not in (400, 403):
                        raise
                    print(f"Could not reply (Telegram {exc.code}).")
        except TelegramError as exc:
            if exc.code in (401, 404, 409):
                raise
            print(f"Telegram {exc.code}. Resuming after delay.")
            time.sleep(max(5, exc.retry))
        except (OSError, ValueError):
            print("Connection problem. Retrying in 5 seconds.")
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
    except TelegramError as exc:
        if exc.code == 409:
            raise SystemExit("Conflict. Check for another running copy or an active webhook.")
        raise SystemExit(f"Telegram error {exc.code}. Check the bot token.")
    except (OSError, ValueError):
        raise SystemExit("Could not connect. Check your internet and try again.")
