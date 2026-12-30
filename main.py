"""KinoZoneQR — lightweight Telegram Bot API polling, Python 3.11+."""
import os
import json
import logging
import re
import secrets
import sqlite3
import time
import urllib.request
import urllib.error
from urllib.parse import urlparse
from contextlib import contextmanager

LOG = logging.getLogger("kinozoneqr")
CODE = re.compile(r"^[0-9]{5,8}$")
INSTAGRAM = "https://instagram.com/kinozoneqr"
BOT_USERNAME = "kinozoneqrbot"


class Catalog:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS movies (
                code TEXT PRIMARY KEY, title TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('video','document','link')),
                payload TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, seen TEXT DEFAULT CURRENT_TIMESTAMP);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def touch(self, uid):
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO users(id) VALUES (?)", (uid,))

    def add(self, title, kind, payload, code=None):
        title = title.strip()
        if not title or len(title) > 200 or not payload or kind not in {"video","document","link"}:
            raise ValueError("Ma'lumot noto‘g‘ri.")
        if kind == "link":
            parsed = urlparse(payload)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Faqat haqiqiy HTTPS havola kiriting.")
        if code is not None and not CODE.fullmatch(code):
            raise ValueError("Kod 5–8 raqam bo‘lishi kerak.")
        with self.db() as db:
            if code:
                try:
                    db.execute("INSERT INTO movies(code,title,kind,payload) VALUES(?,?,?,?)",
                               (code,title,kind,payload))
                    return code
                except sqlite3.IntegrityError as exc:
                    raise ValueError("Bu kod band.") from exc
            for _ in range(100):
                candidate = str(10000 + secrets.randbelow(90000))
                cursor = db.execute("INSERT OR IGNORE INTO movies(code,title,kind,payload) VALUES(?,?,?,?)",
                                    (candidate,title,kind,payload))
                if cursor.rowcount:
                    return candidate
        raise RuntimeError("Kod yaratib bo‘lmadi.")

    def get(self, code):
        with self.db() as db:
            return db.execute("SELECT * FROM movies WHERE code=?", (code,)).fetchone()

    def viewed(self, code):
        with self.db() as db:
            db.execute("UPDATE movies SET views=views+1 WHERE code=?", (code,))

    def search(self, query):
        with self.db() as db:
            return db.execute("SELECT code,title FROM movies WHERE instr(lower(title),lower(?))>0 "
                              "ORDER BY created_at DESC, code LIMIT 15", (query,)).fetchall()

    def latest(self):
        with self.db() as db:
            return db.execute("SELECT code,title FROM movies ORDER BY created_at DESC, code LIMIT 15").fetchall()

    def delete(self, code):
        with self.db() as db:
            return bool(db.execute("DELETE FROM movies WHERE code=?", (code,)).rowcount)

    def stats(self):
        with self.db() as db:
            movies, views = db.execute("SELECT count(*),coalesce(sum(views),0) FROM movies").fetchone()
            users = db.execute("SELECT count(*) FROM users").fetchone()[0]
            return users, movies, views


class APIError(Exception):
    pass


class Telegram:
    def __init__(self, token):
        self.url = "https://api.telegram.org/bot" + token + "/"

    def call(self, method, **params):
        req = urllib.request.Request(self.url + method, json.dumps(params).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                data = json.load(exc)
            except (ValueError, OSError):
                raise APIError(f"HTTP {exc.code}") from None
        except (OSError, ValueError):
            raise APIError("Telegram bilan aloqa uzildi") from None
        if not data.get("ok"):
            raise APIError(f"Telegram API: {data.get('error_code', 'unknown')}")
        return data["result"]


def menu():
    return {"keyboard": [[{"text":"🔎 Kino qidirish"},{"text":"🆕 Yangi kinolar"}],
                         [{"text":"📸 Instagram"},{"text":"ℹ️ Yordam"}]],
            "resize_keyboard": True}


def post_text(row):
    return f"🎬 {row['title']}\n\n🔑 Kino kodi: {row['code']}\nTelegram: @{BOT_USERNAME}\n" \
           f"https://t.me/{BOT_USERNAME}?start={row['code']}\n\n#kinozoneqr #kino #kinolar"


class Bot:
    def __init__(self, api, catalog, admins):
        self.api, self.catalog, self.admins = api, catalog, set(admins)

    def say(self, chat, text, **params):
        return self.api.call("sendMessage", chat_id=chat, text=text, **params)

    def show(self, chat, code):
        item = self.catalog.get(code)
        if not item:
            return self.say(chat, "❌ Kino topilmadi. Kodni tekshirib qayta yuboring.")
        title = f"🎬 {item['title']}\n🔑 Kod: {code}"
        if item["kind"] == "link":
            self.say(chat, title, reply_markup={"inline_keyboard":[[
                {"text":"▶️ Tomosha qilish", "url":item["payload"]}]]})
        else:
            method = "sendVideo" if item["kind"] == "video" else "sendDocument"
            self.api.call(method, chat_id=chat, **{item["kind"]:item["payload"]}, caption=title)
        self.catalog.viewed(code)

    def listing(self, chat, rows):
        if not rows:
            return self.say(chat, "Kino topilmadi.")
        self.say(chat, "🎬 Kinolar:\n" + "\n".join(f"{r['code']} — {r['title']}" for r in rows))

    def handle(self, update):
        msg = update.get("message")
        if not msg or msg.get("chat", {}).get("type") != "private" or not msg.get("from"):
            return
        uid, chat = msg["from"]["id"], msg["chat"]["id"]
        self.catalog.touch(uid)
        txt = (msg.get("text") or "").strip()
        command, _, arg = txt.partition(" ")
        command = command.split("@")[0]
        arg = arg.strip()
        if command in {"/admin","/addlink","/delete","/stats","/post"}:
            if uid not in self.admins:
                return self.say(chat, "⛔ Ruxsat yo‘q.")
            try:
                if command == "/admin":
                    return self.say(chat, "⚙️ Admin panel\n\nVideo/fayl yuboring; izohiga kino nomini yozing. "
                                    "Faqat tarqatish huquqingiz bor materialni qo‘shing.\n"
                                    "/addlink Kino nomi | https://...\n/delete KOD\n/stats\n/post KOD")
                if command == "/addlink":
                    title, sep, url = arg.partition("|")
                    if not sep:
                        raise ValueError("Namuna: /addlink Kino nomi | https://...")
                    code = self.catalog.add(title, "link", url.strip())
                    return self.say(chat, "✅ Saqlandi.\n\n" + post_text(self.catalog.get(code)))
                if command == "/delete":
                    return self.say(chat, "✅ O‘chirildi." if self.catalog.delete(arg) else "Kino topilmadi.")
                if command == "/stats":
                    u, m, v = self.catalog.stats()
                    return self.say(chat, f"📊 Foydalanuvchilar: {u}\nKinolar: {m}\nMuvaffaqiyatli yuborishlar: {v}")
                item = self.catalog.get(arg)
                return self.say(chat, post_text(item) if item else "Kino topilmadi.")
            except ValueError as exc:
                return self.say(chat, str(exc))
        if msg.get("video") or msg.get("document"):
            if uid not in self.admins:
                return self.say(chat, "Kino kodini yoki nomini yuboring.")
            title = (msg.get("caption") or "").strip()
            kind = "video" if msg.get("video") else "document"
            media = msg[kind]
            if kind == "document" and not media.get("mime_type","").startswith("video/"):
                return self.say(chat, "Faqat video fayl yuboring.")
            try:
                code = self.catalog.add(title, kind, media["file_id"])
                return self.say(chat, "✅ Kino saqlandi.\n\n" + post_text(self.catalog.get(code)))
            except ValueError as exc:
                return self.say(chat, str(exc) + " Video izohiga kino nomini yozing.")
        if command == "/start":
            if CODE.fullmatch(arg):
                return self.show(chat, arg)
            return self.say(chat, "🎬 KinoZoneQR xush kelibsiz!\nKino kodini yoki nomini yuboring.",
                            reply_markup=menu())
        if CODE.fullmatch(txt):
            return self.show(chat, txt)
        if txt == "🆕 Yangi kinolar" or command == "/latest":
            return self.listing(chat, self.catalog.latest())
        if txt == "📸 Instagram":
            return self.say(chat, "📸 KinoZoneQR Instagram", reply_markup={"inline_keyboard":[[
                {"text":"Instagram sahifasi","url":INSTAGRAM}]]})
        if txt in {"🔎 Kino qidirish","ℹ️ Yordam"} or command == "/help":
            return self.say(chat, "Kino nomini yoki Instagramdagi 5–8 raqamli kodni yuboring.")
        if txt and not txt.startswith("/"):
            return self.listing(chat, self.catalog.search(txt[:200]))
        self.say(chat, "Kino kodi yoki nomini yuboring.")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("BOT_TOKEN", "").strip()
    ids = os.environ.get("ADMIN_IDS", "").strip()
    if not token or not ids:
        raise SystemExit("BOT_TOKEN va ADMIN_IDS muhit o‘zgaruvchilarini kiriting.")
    try:
        admins = {int(x.strip()) for x in ids.split(",") if x.strip()}
        if not admins or min(admins) <= 0:
            raise ValueError()
    except ValueError:
        raise SystemExit("ADMIN_IDS raqamli Telegram IDlar, vergul bilan ajratiladi.") from None
    api = Telegram(token)
    bot = Bot(api, Catalog(os.environ.get("DB_PATH", "data/kinozoneqr.sqlite3")), admins)
    api.call("deleteWebhook", drop_pending_updates=False)
    me = api.call("getMe")
    LOG.info("Bot started: @%s", me.get("username"))
    offset = 0
    while True:
        try:
            updates = api.call("getUpdates", timeout=25, offset=offset, allowed_updates=["message"])
        except APIError as exc:
            LOG.warning("%s; 5 seconds retry", exc)
            time.sleep(5)
            continue
        for update in updates:
            try:
                bot.handle(update)
            except Exception as exc:
                LOG.error("Update %s failed: %s", update.get("update_id"), type(exc).__name__)
                chat_id = update.get("message",{}).get("chat",{}).get("id")
                if chat_id:
                    try:
                        bot.say(chat_id,"Xatolik yuz berdi. Keyinroq qayta urinib ko‘ring.")
                    except APIError:
                        pass
            finally:
                offset = update["update_id"] + 1


if __name__ == "__main__":
    main()
