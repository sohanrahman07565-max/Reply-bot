"""Run python3 welcome.py alongside the original bot.py."""
import re
import bot

original = bot.dispatch


def welcome(row, user, chat, call):
    kind, media, template = row
    name = user.get("first_name") or "Friend"
    values = {"name": name, "id": str(user["id"]),
              "username": "@" + user["username"] if user.get("username") else name}
    text = re.sub(r"\{(name|username|id)\}", lambda m: values[m[1]], template)
    if kind == "profile":
        kind = "photo"
        try:
            photos = call("getUserProfilePhotos", user_id=user["id"], limit=1)["photos"]
            if photos and photos[0]:
                media = photos[0][-1]["file_id"]
        except bot.TelegramError as error:
            if error.code not in (400, 403):
                raise
    if media:
        data = {"chat_id": chat, kind: media}
        if len(text) <= 1024:
            data["caption"] = text
        try:
            call("sendVideo" if kind == "video" else "sendPhoto", **data)
            if "caption" in data:
                return
        except bot.TelegramError as error:
            if error.code != 400:
                raise
    for i in range(0, len(text), 4000):
        call("sendMessage", chat_id=chat, text=text[i:i+4000])


def dispatch(app, msg, call):
    if msg["chat"]["type"] != "private":
        return original(app, msg, call)
    user = msg.get("from", {})
    if not user.get("id") or user.get("is_bot"):
        return
    chat = msg["chat"]["id"]
    text = msg.get("text", "").strip()
    if text.startswith("/") and msg.get("forward_origin"):
        return
    cmd = text.split()[0].lower() if text else ""
    cmd = cmd.removesuffix("@" + app.username)
    db = app.db
    if not hasattr(app, "welcome_step"):
        db.execute("""CREATE TABLE IF NOT EXISTS welcome (
            id INTEGER PRIMARY KEY, kind TEXT, media TEXT, message TEXT)""")
        app.welcome_step = None

    def send(value):
        call("sendMessage", chat_id=chat, text=value)

    if user["id"] == app.owner:
        if cmd == "/setwelcome" or text.lower() == "/set welcome":
            app.pending = None
            app.welcome_step = "media"
            return send("ছবি বা ভিডিও পাঠান। ব্যবহারকারীর প্রোফাইল ছবি নিতে /skip দিন। বাতিল করতে /cancel দিন।")
        if cmd.startswith("/") and cmd != "/skip":
            app.welcome_step = None
        if app.welcome_step == "media":
            if msg.get("photo"):
                app.welcome_media = ("photo", msg["photo"][-1]["file_id"])
            elif msg.get("video"):
                app.welcome_media = ("video", msg["video"]["file_id"])
            elif cmd == "/skip":
                app.welcome_media = ("profile", "")
            else:
                return send("ছবি, ভিডিও অথবা /skip পাঠান।")
            app.welcome_step = "text"
            return send("এবার স্বাগত বার্তা লিখুন। ব্যবহার করতে পারেন {name}, {username}, {id}।\nযেমন — Hey {name} 👋")
        if app.welcome_step == "text":
            if not text or cmd == "/skip":
                return send("স্বাগত বার্তা লিখুন অথবা /cancel দিন।")
            with db:
                db.execute("INSERT OR REPLACE INTO welcome VALUES (1, ?, ?, ?)",
                           (*app.welcome_media, text))
            app.welcome_step = None
            return send("✅ স্বাগত বার্তা সেভ হয়েছে। দেখতে /start দিন।")
    if cmd == "/start":
        row = db.execute("SELECT kind, media, message FROM welcome WHERE id=1").fetchone()
        if row:
            return welcome(row, user, chat, call)
    return original(app, msg, call)


if __name__ == "__main__":
    bot.dispatch = dispatch
    bot.HELP += "\n/setwelcome — স্বাগত বার্তা সেট করুন"
    try:
        bot.main()
    except KeyboardInterrupt:
        print("Stopped.")
    except bot.TelegramError as error:
        raise SystemExit(f"Telegram error {error.code}. Check token and running copies.")
