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
DEFAULT_ARCHIVE = "-1005973142233"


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
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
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

    def new_ticket(self, uid):
        with self.db() as db:
            return db.execute("INSERT INTO tickets(user_id) VALUES (?)",(uid,)).lastrowid

    def ticket(self, ticket):
        with self.db() as db:
            return db.execute("SELECT * FROM tickets WHERE id=?",(ticket,)).fetchone()

    def finish_ticket(self, ticket, status):
        with self.db() as db:
            db.execute("UPDATE tickets SET status=? WHERE id=?",(status,ticket))

    def open_tickets(self):
        with self.db() as db:
            return db.execute("SELECT count(*) FROM tickets WHERE status='open'").fetchone()[0]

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


def keyboard(rows):
    return {"keyboard":[[{"text":t} for t in row] for row in rows],"resize_keyboard":True}


def menu(admin=False):
    rows=[["1. 🔎 Kino kodi orqali izlash"],["2. 📸 Instagram"],["3. 💬 Yordam"]]
    if admin:
        rows.append(["⚙️ Admin ofis"])
    return keyboard(rows)


def admin_menu():
    return keyboard([["➕ Kino qo‘shish","🔗 Havola qo‘shish"],
                     ["📸 Post yuklash","📁 Kino arxivi"],
                     ["📊 Statistika","⚙️ Majburiy kanal"],
                     ["📢 Ommaviy xabar","🗑 Kino o‘chirish"],
                     ["✍️ Murojaatga javob"],
                     ["🏠 Bosh menyu"]])


def post_text(row):
    return f"🎬 {row['title']}\n\n🔑 Kino kodi: {row['code']}\nTelegram: @{BOT_USERNAME}\n" \
           f"https://t.me/{BOT_USERNAME}?start={row['code']}\n\n#kinozoneqr #kino #kinolar"


class Bot:
    def __init__(self, api, catalog, admins):
        self.api, self.catalog, self.admins = api, catalog, set(admins)
        self.pending = {}
        self.office_users=set()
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
            return self.say(chat,"✅ Kanal o‘chirildi.",reply_markup=admin_menu())
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}|-100[0-9]+",channel):
            return self.say(chat,"Namuna: @kanal yoki -1001234567890 | https://t.me/+...")
        if not archive:
            link = link or ("https://t.me/"+channel[1:] if channel.startswith("@") else "")
            parsed = urlparse(link)
            if parsed.scheme != "https" or parsed.hostname != "t.me":
                return self.say(chat,"Yopiq kanal uchun: -100... | https://t.me/+...")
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
        return self.say(chat,"✅ Kanal sozlandi.",reply_markup=admin_menu())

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

    def home(self, chat, uid, text=None):
        self.office_users.discard(uid)
        return self.say(chat,text or "🎬 KinoZoneQR\n\nInstagramdagi kino kodini yuboring.",
                        reply_markup=menu(uid in self.admins))

    def office(self, chat, uid, text=None):
        if uid not in self.admins:
            return self.home(chat,uid)
        self.office_users.add(uid)
        return self.say(chat,text or "⚙️ Admin ofis",reply_markup=admin_menu())

    def prompt(self, uid, chat, mode, text, value=""):
        self.pending[uid]=(mode,value)
        return self.say(chat,text,reply_markup=keyboard([["❌ Bekor qilish"]]))

    def support(self, uid, chat, text):
        if not text or len(text)>3000:
            return self.prompt(uid,chat,"support","Adminga yozadigan xabaringizni 3000 belgigacha yuboring.")
        archive=self.catalog.setting("archive_channel")
        if not archive:
            return self.home(chat,uid,"Yordam xizmati vaqtincha sozlanmagan.")
        try:
            target=self.api.call("getChat",chat_id=archive)
            if target.get("type")!="channel" or target.get("username") or target.get("active_usernames"):
                return self.home(chat,uid,"Yordam kanali yopiq emas. Adminga murojaat qilish vaqtincha o‘chirilgan.")
        except APIError:
            return self.home(chat,uid,"Yordam kanali hozir mavjud emas.")
        ticket=self.catalog.new_ticket(uid)
        try:
            self.say(archive,f"🆘 YORDAM • #{ticket}\n\n{text}",
                     reply_markup={"inline_keyboard":[[{"text":"✍️ Javob yozish",
                        "url":f"https://t.me/{BOT_USERNAME}?start=reply_{ticket}"}]]})
        except APIError:
            self.catalog.finish_ticket(ticket,"failed")
            return self.home(chat,uid,"Xabar yuborilmadi. Keyinroq urinib ko‘ring.")
        return self.home(chat,uid,f"✅ Murojaatingiz adminga yuborildi. Murojaat #{ticket}")

    def handle(self, update):
        msg=update.get("message")
        if not msg or msg.get("chat",{}).get("type")!="private" or not msg.get("from"):
            return
        uid,chat=msg["from"]["id"],msg["chat"]["id"]
        self.catalog.touch(uid)
        txt=(msg.get("text") or "").strip()
        admin=uid in self.admins
        command,_,arg=txt.partition(" ")
        if command.split("@")[0]=="/start":
            self.pending.pop(uid,None)
            arg=arg.strip()
            if admin and re.fullmatch(r"reply_[0-9]+",arg):
                ticket=int(arg[6:])
                row=self.catalog.ticket(ticket)
                if row and row["status"]=="open":
                    self.office_users.add(uid)
                    return self.prompt(uid,chat,"reply",f"✍️ Murojaat #{ticket} uchun javob yozing.",ticket)
                return self.office(chat,uid,"Murojaat topilmadi yoki javob berilgan.")
            if CODE.fullmatch(arg):
                if not self.check_channel(uid,chat):
                    return
                return self.show(chat,arg)
            return self.home(chat,uid)
        if txt.startswith("/"):
            return self.home(chat,uid,"Faqat /start buyrug‘i mavjud.")
        if txt=="⚙️ Admin ofis" and admin:
            self.pending.pop(uid,None)
            return self.office(chat,uid)
        if txt=="🏠 Bosh menyu":
            self.pending.pop(uid,None)
            return self.home(chat,uid)
        if txt=="❌ Bekor qilish":
            self.pending.pop(uid,None)
            return self.office(chat,uid,"Bekor qilindi.") if admin and uid in self.office_users else self.home(chat,uid,"Bekor qilindi.")
        mode,value=self.pending.get(uid,("",""))
        if admin and uid in self.office_users:
            if txt=="📊 Statistika":
                u,m,v=self.catalog.stats()
                return self.office(chat,uid,f"📊 Foydalanuvchilar: {u}\nKinolar: {m}\nYuborishlar: {v}\nOchiq murojaatlar: {self.catalog.open_tickets()}")
            if txt=="📁 Kino arxivi":
                arc=self.catalog.setting("archive_channel") or "Sozlanmagan"
                return self.say(chat,f"📁 Arxiv: {arc}\nOxirgi kinolar:\n"+"\n".join(f"{r['code']} — {r['title']}" for r in self.catalog.latest()),reply_markup=admin_menu())
            if txt=="⚙️ Majburiy kanal":
                sub=self.catalog.setting("subscribe_channel") or "Sozlanmagan"
                return self.prompt(uid,chat,"channel",f"📢 Hozirgi kanal: {sub}\nYangi kanal: @kanal yoki https://t.me/kanal\nYopiq kanal: -100... | https://t.me/+...\nObunani o‘chirish uchun off yozing.")
            prompts={
                "➕ Kino qo‘shish":("video","Video yoki video fayl yuboring. Izohga kino nomini yozing."),
                "🔗 Havola qo‘shish":("link","Kino nomi | https://... shaklida yuboring."),
                "🗑 Kino o‘chirish":("delete","Kino kodini yuboring."),
                "📢 Ommaviy xabar":("broadcast","Xabar matnini yuboring. Tasdiqlamaguncha yuborilmaydi."),
                "📸 Post yuklash":("post_code","Instagram uchun post tayyorlash: kino kodini yuboring."),
                "✍️ Murojaatga javob":("ticket","Arxivdagi murojaat raqamini yuboring."),
            }
            if txt in prompts:
                a,b=prompts[txt]
                return self.prompt(uid,chat,a,b)
            if txt=="✅ Tasdiqlash":
                self.pending.pop(uid,None)
                if mode=="broadcast_confirm":
                    self.office(chat,uid,"📢 Xabar tasdiqlandi.")
                    return self.broadcast(chat,value)
                if mode=="delete_confirm":
                    return self.office(chat,uid,"✅ Kino o‘chirildi." if self.catalog.delete(value) else "Kino topilmadi.")
                return self.office(chat,uid,"Tasdiqlanadigan amal yo‘q.")
            if mode=="channel":
                if txt.startswith("https://t.me/") and not txt.startswith("https://t.me/+"):
                    txt="@"+txt.rstrip("/").split("/")[-1]
                result=self.admin_channel(chat,txt)
                self.pending.pop(uid,None)
                return self.office(chat,uid,"⚙️ Kanal sozlamalari")
            if mode=="ticket":
                if not txt.isdigit():
                    return self.say(chat,"Murojaat raqamini yuboring.")
                row=self.catalog.ticket(int(txt))
                if not row or row["status"]!="open":
                    return self.say(chat,"Ochiq murojaat topilmadi.")
                return self.prompt(uid,chat,"reply",f"✍️ Murojaat #{txt} uchun javob yozing.",int(txt))
            if mode=="reply":
                if not txt or len(txt)>3000:
                    return self.say(chat,"Javobni 3000 belgigacha yozing.")
                row=self.catalog.ticket(value)
                if not row or row["status"]!="open":
                    self.pending.pop(uid,None)
                    return self.office(chat,uid,"Murojaat yopilgan yoki topilmadi.")
                try:
                    self.say(row["user_id"],f"💬 KinoZoneQR admin javobi • #{value}\n\n{txt}")
                except APIError:
                    return self.say(chat,"Javob yetkazilmadi. Qayta urinib ko‘ring.")
                self.catalog.finish_ticket(value,"answered")
                self.pending.pop(uid,None)
                try:
                    self.say(self.catalog.setting("archive_channel"),f"✅ JAVOB • #{value}\n\n{txt}")
                except APIError:
                    LOG.warning("Support reply archive unavailable")
                return self.office(chat,uid,"✅ Javob yuborildi.")
            if mode=="broadcast":
                if not txt or len(txt)>3500:
                    return self.say(chat,"Xabarni 3500 belgigacha yozing.")
                self.pending[uid]=("broadcast_confirm",txt)
                return self.say(chat,"📢 Ommaviy xabar:\n"+txt,reply_markup=keyboard([["✅ Tasdiqlash","❌ Bekor qilish"]]))
            if mode=="delete":
                if not CODE.fullmatch(txt) or not self.catalog.get(txt):
                    return self.say(chat,"Kino kodi topilmadi.")
                self.pending[uid]=("delete_confirm",txt)
                return self.say(chat,f"Kino #{txt} bazadan o‘chirilsinmi?",reply_markup=keyboard([["✅ Tasdiqlash","❌ Bekor qilish"]]))
            if mode=="link":
                title,sep,url=txt.partition("|")
                if not sep:
                    return self.say(chat,"Kino nomi | https://... shaklida yuboring.")
                try:
                    code=self.catalog.add(title,"link",url.strip())
                except ValueError as exc:
                    return self.say(chat,str(exc))
                self.pending.pop(uid,None)
                return self.office(chat,uid,"✅ Kino saqlandi.\n\n"+post_text(self.catalog.get(code)))
            if mode=="post_code":
                item=self.catalog.get(txt)
                if not item:
                    return self.say(chat,"Kino kodi topilmadi.")
                return self.prompt(uid,chat,"post_media","Rasm yoki qisqa video yuboring. Instagramga avtomatik joylanmaydi; arxivga post loyihasi tushadi.",txt)
            if mode=="post_media":
                if not (msg.get("photo") or msg.get("video")):
                    return self.say(chat,"Rasm yoki video yuboring.")
                item=self.catalog.get(value)
                if not item:
                    self.pending.pop(uid,None)
                    return self.office(chat,uid,"Kino topilmadi.")
                archive=self.catalog.setting("archive_channel")
                try:
                    self.api.call("copyMessage",chat_id=archive,from_chat_id=chat,message_id=msg["message_id"],
                                  caption="📸 INSTAGRAM POST LOYIHASI\n\n"+post_text(item))
                except (APIError,KeyError):
                    return self.say(chat,"Post loyihasini arxivga yuborib bo‘lmadi.")
                self.pending.pop(uid,None)
                return self.office(chat,uid,"✅ Post loyihasi arxivga yuklandi.\n\n"+post_text(item))
            if mode in {"broadcast_confirm","delete_confirm"}:
                return self.say(chat,"Tasdiqlash yoki bekor qilish tugmasini bosing.")
            if mode=="video" or msg.get("video") or msg.get("document"):
                if not (msg.get("video") or msg.get("document")):
                    return self.say(chat,"Video fayl yuboring.")
                title=(msg.get("caption") or "").strip()
                kind="video" if msg.get("video") else "document"
                media=msg[kind]
                if kind=="document" and not media.get("mime_type","").startswith("video/"):
                    return self.say(chat,"Faqat video fayl yuboring.")
                try:
                    code=self.catalog.add(title,kind,media["file_id"])
                except ValueError as exc:
                    return self.say(chat,str(exc)+" Video izohiga kino nomini yozing.")
                archive=self.catalog.setting("archive_channel")
                notice=""
                if archive:
                    try:
                        self.api.call("copyMessage",chat_id=archive,from_chat_id=chat,message_id=msg["message_id"],
                                      caption=f"🎬 KINO ARXIVI\n{title}\n🔑 Kod: {code}")
                        notice="\n📁 Arxivga saqlandi."
                    except (APIError,KeyError):
                        notice="\n⚠️ Arxivga nusxa yuborilmadi, kino bazada saqlandi."
                self.pending.pop(uid,None)
                return self.office(chat,uid,"✅ Kino saqlandi."+notice+"\n\n"+post_text(self.catalog.get(code)))
        if txt in {"2. 📸 Instagram","📸 Instagram"}:
            return self.say(chat,"📸 KinoZoneQR",reply_markup={"inline_keyboard":[[{"text":"Instagram","url":INSTAGRAM}]]})
        if txt in {"3. 💬 Yordam","💬 Yordam"}:
            return self.prompt(uid,chat,"support","Adminga xabar yozing. Xabar yopiq arxivga yuboriladi. Parol va maxfiy kodlarni yubormang.")
        if mode=="support":
            self.pending.pop(uid,None)
            return self.support(uid,chat,txt)
        if not self.check_channel(uid,chat):
            return
        if txt in {"1. 🔎 Kino kodi orqali izlash","🔎 Kino kodi"}:
            return self.say(chat,"🔑 Instagramdagi kino kodini yuboring.")
        if CODE.fullmatch(txt):
            return self.show(chat,txt)
        return self.home(chat,uid,"🔑 Kino kodini yuboring.")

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
    if not bot.catalog.setting("archive_channel"):
        bot.catalog.set_setting("archive_channel",DEFAULT_ARCHIVE)
    api.call("deleteWebhook", drop_pending_updates=False)
    me = api.call("getMe")
    try:
        api.call("setMyCommands",commands=[{"command":"start","description":"Bosh menyu"}])
        api.call("setMyDescription",description="🎬 KinoZoneQR — kino olami. Kino kodini yuboring. Instagram: @kinozoneqr")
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
