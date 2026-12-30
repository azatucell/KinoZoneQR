"""KinoZoneQR — lightweight Telegram Bot API polling, Python 3.11+."""
import os
import json
import logging
import re
import secrets
import sqlite3
import time
import threading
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
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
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

    def setting(self, key, default=""):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def set_setting(self, key, value):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key,value))

    def user_ids(self):
        with self.db() as db:
            return [row[0] for row in db.execute("SELECT id FROM users ORDER BY id")]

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


def admin_menu():
    return {"keyboard": [[{"text":"➕ Kino qo‘shish"},{"text":"🔗 Havola qo‘shish"}],
                         [{"text":"📊 Statistika"},{"text":"📸 Post tayyorlash"}],
                         [{"text":"📢 Ommaviy xabar"},{"text":"🗑 Kino o‘chirish"}],
                         [{"text":"⚙️ Kanal sozlamalari"},{"text":"🏠 Bosh menyu"}]],
            "resize_keyboard": True}


def post_text(row):
    return f"🎬 {row['title']}\n\n🔑 Kino kodi: {row['code']}\nTelegram: @{BOT_USERNAME}\n" \
           f"https://t.me/{BOT_USERNAME}?start={row['code']}\n\n#kinozoneqr #kino #kinolar"


class Bot:
    def __init__(self, api, catalog, admins):
        self.api, self.catalog, self.admins = api, catalog, set(admins)
        self.pending = {}
        self.broadcasting = threading.Lock()

    def check_channel(self, uid, chat):
        channel = self.catalog.setting("subscribe_channel")
        if uid in self.admins or not channel:
            return True
        try:
            member = self.api.call("getChatMember", chat_id=channel, user_id=uid)
            if member.get("status") in {"creator","administrator","member"} or member.get("is_member"):
                return True
        except APIError:
            LOG.warning("Subscription check unavailable")
        url = self.catalog.setting("subscribe_url")
        self.say(chat,"🔐 Botdan foydalanish uchun kanalga obuna bo‘ling, keyin kino kodini qayta yuboring.",
                 reply_markup={"inline_keyboard":[[{"text":"📢 Kanalga obuna bo‘lish","url":url}]]})
        return False

    def admin_channel(self, chat, arg, archive=False):
        channel, _, link = arg.partition("|")
        channel, link = channel.strip(), link.strip()
        key = "archive_channel" if archive else "subscribe_channel"
        if channel.lower() == "off":
            self.catalog.set_setting(key,"")
            return self.say(chat,"✅ Kanal o‘chirildi.")
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}|-100[0-9]+",channel):
            return self.say(chat,"Namuna: /archive -1001234567890 yoki /channel @kanal")
        if not archive:
            link = link or ("https://t.me/"+channel[1:] if channel.startswith("@") else "")
            parsed = urlparse(link)
            if parsed.scheme != "https" or parsed.hostname != "t.me":
                return self.say(chat,"Yopiq kanal uchun: /channel -100... | https://t.me/+...")
        try:
            me = self.api.call("getMe")
            target = self.api.call("getChat",chat_id=channel)
            member = self.api.call("getChatMember",chat_id=channel,user_id=me["id"])
            if target.get("type") != "channel" or member.get("status") not in {"administrator","creator"}:
                return self.say(chat,"Botni kanalga administrator qilib qo‘shing.")
            if archive and member.get("status") != "creator" and not member.get("can_post_messages"):
                return self.say(chat,"Arxiv kanalida botga post yuborish huquqini bering.")
        except APIError:
            return self.say(chat,"Kanal topilmadi yoki botga ruxsat berilmagan.")
        if not archive:
            self.catalog.set_setting("subscribe_url",link)
        self.catalog.set_setting(key,str(target["id"]))
        return self.say(chat,"✅ Kanal sozlandi.")

    def broadcast(self, chat, message):
        if not self.broadcasting.acquire(blocking=False):
            return self.say(chat,"Boshqa ommaviy xabar yuborilmoqda.")
        def work():
            sent = failed = 0
            try:
                for uid in self.catalog.user_ids():
                    try:
                        self.say(uid,message)
                        sent += 1
                    except APIError:
                        failed += 1
                    time.sleep(0.06)
                self.say(chat,f"✅ Yuborildi: {sent} | Yetkazilmadi: {failed}")
            except Exception:
                LOG.error("Broadcast stopped")
            finally:
                self.broadcasting.release()
        threading.Thread(target=work,daemon=True).start()
        return self.say(chat,"📢 Xabar yuborish boshlandi.")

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
        if uid in self.admins:
            buttons = {"📊 Statistika":"/stats","⚙️ Kanal sozlamalari":"/channels",
                       "🏠 Bosh menyu":"/start"}
            if txt in buttons:
                command = buttons[txt]
                self.pending.pop(uid,None)
            elif txt in {"➕ Kino qo‘shish","🔗 Havola qo‘shish","📸 Post tayyorlash","🗑 Kino o‘chirish","📢 Ommaviy xabar"}:
                self.pending.pop(uid,None)
                mode = {"➕ Kino qo‘shish":"video","🔗 Havola qo‘shish":"link","📸 Post tayyorlash":"post",
                        "🗑 Kino o‘chirish":"delete","📢 Ommaviy xabar":"broadcast"}[txt]
                if mode != "video":
                    self.pending[uid]=(mode,"")
                prompts = {"video":"Video fayl yuboring, izohiga kino nomini yozing.",
                           "link":"Kino nomi | https://... shaklida yuboring.",
                           "post":"Post uchun kino kodini yuboring.",
                           "delete":"O‘chirish uchun kino kodini yuboring.",
                           "broadcast":"Yubormoqchi bo‘lgan matnni yozing. Tasdiqlamaguningizcha yuborilmaydi."}
                return self.say(chat,prompts[mode])
            elif txt and not txt.startswith("/") and uid in self.pending:
                mode, value = self.pending.pop(uid)
                if mode == "broadcast":
                    if len(txt)>3500:
                        return self.say(chat,"Xabar 3500 belgidan qisqa bo‘lsin.")
                    self.pending[uid]=("confirm",txt)
                    return self.say(chat,"📢 Xabar ko‘rinishi:\n"+txt+"\n\nYuborish: /confirm | Bekor qilish: /cancel")
                if mode == "confirm":
                    self.pending[uid]=(mode,value)
                    return self.say(chat,"/confirm yoki /cancel yuboring.")
                command={"link":"/addlink","post":"/post","delete":"/delete"}.get(mode,command)
                arg=txt
        if command in {"/admin","/addlink","/delete","/stats","/post","/channel","/archive","/channels","/broadcast","/confirm","/cancel"}:
            if uid not in self.admins:
                return self.say(chat, "⛔ Ruxsat yo‘q.")
            try:
                if command == "/admin":
                    self.pending.pop(uid,None)
                    return self.say(chat,"⚙️ KinoZoneQR boshqaruv paneli",reply_markup=admin_menu())
                if command == "/channels":
                    sub=self.catalog.setting("subscribe_channel") or "Sozlanmagan"
                    arc=self.catalog.setting("archive_channel") or "Sozlanmagan"
                    return self.say(chat,f"📢 Obuna kanali: {sub}\n📁 Arxiv: {arc}\n\n/channel @kanal\n/channel -100... | https://t.me/+...\n/archive -100...\n/channel off | /archive off")
                if command == "/channel":
                    return self.admin_channel(chat,arg)
                if command == "/archive":
                    return self.admin_channel(chat,arg,archive=True)
                if command == "/broadcast":
                    if not arg:
                        self.pending[uid]=("broadcast","")
                        return self.say(chat,"Ommaviy xabar matnini yuboring.")
                    if len(arg)>3500:
                        return self.say(chat,"Xabar 3500 belgidan qisqa bo‘lsin.")
                    self.pending[uid]=("confirm",arg)
                    return self.say(chat,"📢 Xabar ko‘rinishi:\n"+arg+"\n\n/confirm — yuborish | /cancel — bekor qilish")
                if command == "/confirm":
                    pending=self.pending.pop(uid,None)
                    return self.broadcast(chat,pending[1]) if pending and pending[0]=="confirm" else self.say(chat,"Tasdiqlanadigan xabar yo‘q.")
                if command == "/cancel":
                    self.pending.pop(uid,None)
                    return self.say(chat,"Bekor qilindi.")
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
                archive = self.catalog.setting("archive_channel")
                notice = ""
                if archive:
                    try:
                        self.api.call("copyMessage",chat_id=archive,from_chat_id=chat,message_id=msg["message_id"],
                                      caption=f"🎬 {title}\n🔑 Kod: {code}")
                        notice = "\n📁 Arxivga saqlandi."
                    except (APIError,KeyError):
                        notice = "\n⚠️ Arxivga nusxa yuborilmadi, kino bazada saqlandi."
                return self.say(chat, "✅ Kino saqlandi."+notice+"\n\n" + post_text(self.catalog.get(code)))
            except ValueError as exc:
                return self.say(chat, str(exc) + " Video izohiga kino nomini yozing.")
        if not self.check_channel(uid,chat):
            return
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
    try:
        api.call("setMyCommands",commands=[{"command":"start","description":"Bosh menyu"},
            {"command":"latest","description":"Yangi kinolar"},{"command":"help","description":"Yordam"}])
        api.call("setMyDescription",description="🎬 KinoZoneQR — kino olami. Kinolarni kod yoki nom orqali qidiring. Instagram: @kinozoneqr")
        api.call("setMyShortDescription",short_description="🎬 KinoZoneQR | Kino kodlari va tavsiyalar | @kinozoneqr")
    except APIError:
        LOG.warning("Bot profile metadata unavailable")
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
