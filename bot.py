"""Telegram text and local voice reply bot. Requires Python 3.10+."""
import getpass
import threading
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
/ai on বা /ai off — AI নিয়ন্ত্রণ
/prompt নির্দেশনা — AI নির্দেশনা পরিবর্তন
/reset — নিজের AI মেমোরি পরিষ্কার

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
            db.execute("CREATE TABLE IF NOT EXISTS ai_settings (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS ai_memory (id INTEGER PRIMARY KEY, chat INTEGER, user INTEGER, role TEXT, content TEXT)")
        row = db.execute("SELECT user_id FROM owner").fetchone()
        self.owner = row[0] if row else None
        self.code = None if row else secrets.token_hex(12)

    def setting(self, k, default):
        row = self.db.execute("SELECT v FROM ai_settings WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    def set_setting(self, k, v):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO ai_settings VALUES (?,?)", (k,v))

    def ai_reply(self, msg, text):
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        rows = self.db.execute("SELECT role, content FROM ai_memory WHERE chat=? AND user=? ORDER BY id DESC LIMIT 12", (chat,user)).fetchall()
        messages = [{"role": "system", "content": self.setting("prompt", "You are DARK AI, a friendly Telegram assistant. Understand Bengali, Banglish and English. Reply in the user's language. Be concise, context-aware and honest. Never invent facts.")}]
        messages += [{"role": role, "content": content} for role,content in reversed(rows)]
        messages.append({"role":"user","content":text[:4000]})
        req = Request("http://127.0.0.1:11434/api/chat", json.dumps({"model":os.getenv("OLLAMA_MODEL","dark-ai"),"messages":messages,"stream":False,"options":{"num_ctx":4096,"num_predict":512}}).encode(), {"Content-Type":"application/json"})
        try:
            with urlopen(req, timeout=180) as response:
                answer = json.load(response)["message"]["content"].strip()
            if not answer:
                raise ValueError("Empty response")
        except (OSError, ValueError, KeyError):
            return "AI এখন উত্তর দিতে পারছে না। একটু পরে চেষ্টা করুন।"
        with self.db:
            self.db.executemany("INSERT INTO ai_memory(chat,user,role,content) VALUES (?,?,?,?)", [(chat,user,"user",text[:4000]),(chat,user,"assistant",answer)])
            self.db.execute("DELETE FROM ai_memory WHERE chat=? AND user=? AND id NOT IN (SELECT id FROM ai_memory WHERE chat=? AND user=? ORDER BY id DESC LIMIT 12)", (chat,user,chat,user))
        return answer[:4000]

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
            if cmd == "/reset":
                with self.db:
                    self.db.execute("DELETE FROM ai_memory WHERE chat=? AND user=?", (msg["chat"]["id"],user["id"]))
                return "কথোপকথনের মেমোরি পরিষ্কার হয়েছে।"
            if user["id"] != self.owner:
                if cmd in ("/start", "/help"):
                    return "হ্যালো! DARK AI এর সাথে কথা বলতে মেসেজ পাঠান। /reset দিয়ে মেমোরি পরিষ্কার করুন।"
                return None
            self.pending = None
            if cmd == "/ai":
                if arg.lower() in ("on","off"):
                    self.set_setting("enabled",arg.lower())
                return "AI: " + self.setting("enabled","on")
            if cmd == "/prompt":
                if arg:
                    self.set_setting("prompt",arg[:4000])
                    return "AI instruction updated."
                return self.setting("prompt","Default DARK AI instruction")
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
        if row:
            return row[0]
        if self.setting("enabled","on") != "on":
            return None
        if not private:
            reply = msg.get("reply_to_message", {}).get("from", {})
            if reply.get("username","").lower() != self.username and ("@" + self.username) not in text.lower():
                return None
        return self.ai_reply(msg,text)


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
    stop = threading.Event()
    def typing():
        while not stop.is_set():
            try:
                call("sendChatAction", chat_id=msg["chat"]["id"], action="typing")
            except Exception:
                pass
            stop.wait(4)
    text = msg.get("text", "").strip()
    worker = None
    if text and not text.startswith("/") and not msg.get("from", {}).get("is_bot") and (msg["chat"]["type"] == "private" or ("@" + bot.username) in text.lower() or msg.get("reply_to_message", {}).get("from", {}).get("username", "").lower() == bot.username):
        worker = threading.Thread(target=typing, daemon=True)
        worker.start()
    try:
        answer = bot.handle(msg)
    finally:
        stop.set()
    if answer is None:
        return
    payload = dict(chat_id=msg["chat"]["id"], text=answer)
    # Never quote management commands (particularly the one-time claim code).
    if not msg["text"].lstrip().startswith("/"):
        payload["reply_parameters"] = {"message_id": msg["message_id"], "allow_sending_without_reply": True}
    if msg.get("message_thread_id") and msg.get("is_topic_message"):
        payload["message_thread_id"] = msg["message_thread_id"]
    call("sendMessage", **payload)



def voice_dispatch(bot, msg, call, token):
    import tempfile
    import subprocess
    import wave
    import uuid
    global _stt, _tts
    user = msg.get("from", {})
    if user.get("is_bot") or not user.get("id"):
        return
    if msg["chat"]["type"] != "private" and msg.get("reply_to_message", {}).get("from", {}).get("username", "").lower() != bot.username:
        return
    if bot.setting("enabled", "on") != "on":
        return
    chat = msg["chat"]["id"]
    voice = msg["voice"]
    if voice.get("duration", 0) > 60 or voice.get("file_size", 0) > 5000000:
        call("sendMessage", chat_id=chat, text="সর্বোচ্চ ৬০ সেকেন্ডের ভয়েস পাঠান।")
        return
    try:
        from faster_whisper import WhisperModel
        import torch
        from transformers import VitsModel, AutoTokenizer
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "input.ogg"
            out = Path(tmp) / "reply.ogg"
            wav = Path(tmp) / "reply.wav"
            info = call("getFile", file_id=voice["file_id"])
            with urlopen(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=45) as response:
                src.write_bytes(response.read(5000001))
            if src.stat().st_size > 5000000:
                raise ValueError("Voice too large")
            call("sendChatAction", chat_id=chat, action="typing")
            if _stt is None:
                _stt = WhisperModel("base", device="cpu", compute_type="int8")
            pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(src), "-f", "f32le", "-ac", "1", "-ar", "16000", "pipe:1"], capture_output=True, check=True, timeout=60).stdout
            samples = np.frombuffer(pcm, dtype="<f4").copy()
            segments, info = _stt.transcribe(samples, language=os.getenv("VOICE_LANGUAGE", "bn"), beam_size=3, vad_filter=False, condition_on_previous_text=False)
            transcript = " ".join(x.text.strip() for x in segments).strip()
            if not transcript:
                call("sendMessage", chat_id=chat, text="ভয়েসটি বুঝতে পারিনি।")
                return
            print("Voice transcription language:", info.language, flush=True)
            answer = bot.handle(dict(msg, text=transcript))
            if not answer:
                return
            lang = "ben" if re.search(r"[\u0980-\u09ff]", answer) else "eng"
            try:
                if _tts is None or _tts[0] != lang:
                    _tts = None
                    name = "facebook/mms-tts-" + lang
                    _tts = (lang, AutoTokenizer.from_pretrained(name), VitsModel.from_pretrained(name).eval())
                _, tokenizer, model = _tts
                with torch.inference_mode():
                    audio = model(**tokenizer(answer[:1000], return_tensors="pt")).waveform.squeeze().cpu().numpy()
                with wave.open(str(wav), "wb") as f:
                    f.setnchannels(1)
                    f.setsampwidth(2)
                    f.setframerate(model.config.sampling_rate)
                    f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
                subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(wav), "-c:a", "libopus", str(out)], check=True, timeout=60)
                boundary = uuid.uuid4().hex
                fields = {"chat_id": str(chat), "reply_parameters": json.dumps({"message_id": msg["message_id"], "allow_sending_without_reply": True})}
                if msg.get("is_topic_message") and msg.get("message_thread_id"):
                    fields["message_thread_id"] = str(msg["message_thread_id"])
                body = b""
                for k, v in fields.items():
                    body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                body += f'--{boundary}\r\nContent-Disposition: form-data; name="voice"; filename="reply.ogg"\r\nContent-Type: audio/ogg\r\n\r\n'.encode() + out.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
                req = Request(f"https://api.telegram.org/bot{token}/sendVoice", body, {"Content-Type": "multipart/form-data; boundary=" + boundary})
                with urlopen(req, timeout=60) as response:
                    if not json.load(response).get("ok"):
                        raise ValueError("Voice upload failed")
            except Exception as exc:
                print("Voice synthesis failed:", type(exc).__name__, flush=True)
                import traceback
                print("TTS error location:", traceback.extract_tb(exc.__traceback__)[-1], flush=True)
                call("sendMessage", chat_id=chat, text=answer)
    except Exception as exc:
        print("Voice processing failed:", type(exc).__name__, flush=True)
        import traceback
        print("Voice error location:", traceback.extract_tb(exc.__traceback__)[-1], flush=True)
        call("sendMessage", chat_id=chat, text="ভয়েস প্রসেস করা যায়নি। আবার চেষ্টা করুন।")

_stt = None
_tts = None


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
                    if update["message"].get("voice"):
                        voice_dispatch(bot, update["message"], call, token)
                    else:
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
