"""KinoZoneQR — lightweight Telegram Bot API polling, Python 3.11+."""

# Qaravul is the long-lived parent. Imports and original bot workflow stay in the child.
if __name__ == "__main__":
    import os as _q_os
    if _q_os.environ.get("QARAVUL_CHILD") != "1":
        from qaravul import supervise
        raise SystemExit(supervise(__file__, "KinoZoneQR"))

from qaravul import fail as q_fail, recovered as q_recovered, pulse as q_pulse
import os
import base64
import json
import logging
import re
import secrets
import sqlite3
import time
import threading
import asyncio
from subscription_files import Pair
import tempfile
import subprocess
from pathlib import Path
import urllib.request
import urllib.error
from urllib.parse import urlparse, quote
from contextlib import contextmanager
from movie_metadata import GENRES

LOG = logging.getLogger("kinozoneqr")
CODE = re.compile(r"^[0-9]{5,8}$")
INSTAGRAM = "https://instagram.com/kinozoneqr"
BOT_USERNAME = "kinozoneqrbot"
DEFAULT_ARCHIVE = "-1005973142233"
WELCOME_TEXT = ("🎬 KinoZoneQR — kino olamiga xush kelibsiz!\n\n"
                "🍿 Eng sara kino tavsiyalari va tomosha havolalari.\n"
                "🔎 Instagramdagi kino kodini yuboring — kerakli kinoni tez toping!\n\n"
                "📲 Instagram: @kinozoneqr")
WELCOME_CAPTION = WELCOME_TEXT+"\n\n✨ Har bir kino — yangi hikoya. Maroqli tomosha!"
WELCOME_ASSET = Path(__file__).resolve().with_name("welcome_animation.b64")
TRAILER_LIMIT = 20 * 1024 * 1024
LANGUAGES = {"🇺🇿 O‘zbekcha":"uz","🇷🇺 Русский":"ru","🇰🇿 Қазақша":"kk"}
LANGUAGE_LABELS = {v:k for k,v in LANGUAGES.items()}
RELEASE_TYPES = {"🎬 Kino":"movie","📺 Serial":"series"}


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
            CREATE TABLE IF NOT EXISTS episodes (
                code TEXT NOT NULL, number INTEGER NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('video','document')),
                payload TEXT NOT NULL, media_unique_id TEXT DEFAULT '',
                archive_chat TEXT DEFAULT '', archive_message INTEGER DEFAULT 0,
                PRIMARY KEY(code,number));
            CREATE TABLE IF NOT EXISTS ui_messages (
                chat INTEGER NOT NULL, message INTEGER NOT NULL, scope TEXT NOT NULL,
                created INTEGER NOT NULL, PRIMARY KEY(chat,message));
            CREATE TABLE IF NOT EXISTS bot_errors (
                id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT NOT NULL, code TEXT NOT NULL,
                kind TEXT NOT NULL, solution TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 1,
                updated INTEGER NOT NULL, UNIQUE(service,code,kind));
            CREATE TABLE IF NOT EXISTS retired_codes (code TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, seen TEXT DEFAULT CURRENT_TIMESTAMP);
            """)
            columns={r[1] for r in db.execute("PRAGMA table_info(movies)")}
            for name,definition in (("year","INTEGER DEFAULT 0"),("genre","TEXT DEFAULT ''"),("metadata_state","TEXT DEFAULT 'manual'"),("metadata_source","TEXT DEFAULT ''"),("media_unique_id","TEXT DEFAULT ''"),("language","TEXT DEFAULT ''"),("release_type","TEXT NOT NULL DEFAULT 'movie'"),("episode_total","INTEGER NOT NULL DEFAULT 1"),("archive_chat","TEXT DEFAULT ''"),("archive_message","INTEGER DEFAULT 0")):
                if name not in columns: db.execute(f"ALTER TABLE movies ADD COLUMN {name} {definition}")

            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                db.execute("INSERT OR IGNORE INTO retired_codes SELECT DISTINCT j.code FROM trailer_jobs j LEFT JOIN movies m ON m.code=j.code WHERE m.code IS NULL")
            ticket_columns={r[1] for r in db.execute("PRAGMA table_info(tickets)")}
            if "body" not in ticket_columns:db.execute("ALTER TABLE tickets ADD COLUMN body TEXT DEFAULT ''")
            if "archive_message" not in ticket_columns:db.execute("ALTER TABLE tickets ADD COLUMN archive_message INTEGER DEFAULT 0")

    def duplicate(self,media):
        with self.db() as db:
            uid=media.get("file_unique_id","")
            return db.execute("""SELECT code,title FROM movies WHERE payload=? OR (media_unique_id!='' AND media_unique_id=?)
                UNION ALL SELECT m.code,m.title FROM episodes e JOIN movies m ON m.code=e.code
                WHERE e.payload=? OR (e.media_unique_id!='' AND e.media_unique_id=?) LIMIT 1""",
                (media["file_id"],uid,media["file_id"],uid)).fetchone()

    def set_unique(self,code,media):
        if media.get("file_unique_id"):
            with self.db() as db:db.execute("UPDATE movies SET media_unique_id=? WHERE code=?",(media["file_unique_id"],code))

    def update_metadata(self,code,title,year,genre,state="verified",source=""):
        with self.db() as db:
            db.execute("UPDATE movies SET title=?,year=?,genre=?,metadata_state=?,metadata_source=? WHERE code=?",(title[:200],year,genre,state,source,code))

    def genre_list(self,genre):
        with self.db() as db:
            return db.execute("SELECT code,title,year FROM movies WHERE instr(genre,?)>0 AND metadata_state!='pending' ORDER BY created_at DESC LIMIT 20",(genre,)).fetchall()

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

    def new_ticket(self, uid, body=""):
        with self.db() as db:
            return db.execute("INSERT INTO tickets(user_id,body) VALUES (?,?)",(uid,body)).lastrowid

    def ticket_archive(self,ticket,message):
        with self.db() as db:
            db.execute("UPDATE tickets SET archive_message=? WHERE id=?",(message,ticket))

    def pending_tickets(self):
        with self.db() as db:
            return db.execute("SELECT * FROM tickets WHERE status='open' ORDER BY id").fetchall()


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

    def add(self, title, kind, payload, code=None,language="",release_type="movie",episode_total=1):
        if language not in ("",*LANGUAGE_LABELS) or release_type not in ("movie","series") or not 1<=episode_total<=999:
            raise ValueError("Kino ma’lumoti noto‘g‘ri.")
        if release_type=="movie":episode_total=1
        if release_type=="series" and (episode_total<2 or kind=="link"):raise ValueError("Serial ma’lumoti noto‘g‘ri.")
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
                if db.execute("SELECT 1 FROM retired_codes WHERE code=?",(code,)).fetchone():raise ValueError("Bu kod band.")
                try:
                    db.execute("INSERT INTO movies(code,title,kind,payload,language,release_type,episode_total) VALUES(?,?,?,?,?,?,?)",
                               (code,title,kind,payload,language,release_type,episode_total))
                    return code
                except sqlite3.IntegrityError as exc:
                    raise ValueError("Bu kod band.") from exc
            for _ in range(100):
                candidate = str(10000 + secrets.randbelow(90000))
                if db.execute("SELECT 1 FROM retired_codes WHERE code=?",(candidate,)).fetchone():continue
                cursor = db.execute("INSERT OR IGNORE INTO movies(code,title,kind,payload,language,release_type,episode_total) VALUES(?,?,?,?,?,?,?)",
                                    (candidate,title,kind,payload,language,release_type,episode_total))
                if cursor.rowcount:
                    return candidate
        raise RuntimeError("Kod yaratib bo‘lmadi.")

    def get(self, code):
        with self.db() as db:
            return db.execute("SELECT * FROM movies WHERE code=?", (code,)).fetchone()

    def episode_rows(self,code):
        with self.db() as db:
            return db.execute("""SELECT 1 AS number,kind,payload FROM movies WHERE code=? AND release_type='series'
                UNION ALL SELECT number,kind,payload FROM episodes WHERE code=? ORDER BY number""",(code,code)).fetchall()

    def series_page(self,page,size=8):
        with self.db() as db:
            total=db.execute("SELECT count(*) FROM movies WHERE release_type='series'").fetchone()[0]
            pages=max(1,(total+size-1)//size);page=max(0,min(page,pages-1))
            rows=db.execute("""SELECT m.code,m.title,m.episode_total,1+(SELECT count(*) FROM episodes e WHERE e.code=m.code) AS uploaded
                FROM movies m WHERE m.release_type='series' ORDER BY m.created_at DESC,m.code DESC LIMIT ? OFFSET ?""",(size,page*size)).fetchall()
        return rows,page,pages

    def add_episode(self,code,number,kind,media,archive,message):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            item=db.execute("SELECT * FROM movies WHERE code=? AND release_type='series'",(code,)).fetchone()
            next_num=db.execute("SELECT coalesce(max(number),1)+1 FROM episodes WHERE code=?",(code,)).fetchone()[0]
            if not item or number!=next_num or number>item["episode_total"]:return False
            uid=media.get("file_unique_id","")
            if db.execute("""SELECT 1 FROM movies WHERE payload=? OR (media_unique_id!='' AND media_unique_id=?)
                UNION ALL SELECT 1 FROM episodes WHERE payload=? OR (media_unique_id!='' AND media_unique_id=?) LIMIT 1""",
                (media["file_id"],uid,media["file_id"],uid)).fetchone():return False
            db.execute("INSERT INTO episodes(code,number,kind,payload,media_unique_id,archive_chat,archive_message) VALUES(?,?,?,?,?,?,?)",
                       (code,number,kind,media["file_id"],uid,str(archive),int(message)))
            return True

    def editable(self,code):
        with self.db() as db:
            if not db.execute("SELECT 1 FROM movies WHERE code=?",(code,)).fetchone():return False
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                if db.execute("SELECT 1 FROM trailer_jobs WHERE code=? AND state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','posting')",(code,)).fetchone():return False
            return True

    def archive_refs(self,code):
        # Tuple: channel, message, episode number (0 identifies trailer).
        with self.db() as db:
            refs=set()
            for r in db.execute("SELECT archive_chat,archive_message FROM movies WHERE code=? AND archive_message>0",(code,)):
                if r[0]:refs.add((r[0],r[1],1))
            for r in db.execute("SELECT archive_chat,archive_message,number FROM episodes WHERE code=? AND archive_message>0",(code,)):
                if r[0]:refs.add(tuple(r))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                for r in db.execute("SELECT archive_chat,archive_message,trailer_archive_message FROM trailer_jobs WHERE code=?",(code,)):
                    if r[0]:
                        if r[1]:refs.add((r[0],r[1],1))
                        if r[2]:refs.add((r[0],r[2],0))
            return sorted(refs)

    def edit_field(self,code,field,value):
        if field not in ("title","language","genre"):return False
        with self.db() as db:
            return bool(db.execute(f"UPDATE movies SET {field}=? WHERE code=?",(value,code)).rowcount)

    def replace_media(self,code,number,kind,media,archive,mid):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if number==1:
                result=db.execute("UPDATE movies SET kind=?,payload=?,media_unique_id=?,archive_chat=?,archive_message=? WHERE code=?",
                    (kind,media["file_id"],media.get("file_unique_id",""),str(archive),mid,code))
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                    db.execute("UPDATE trailer_jobs SET file_id=?,archive_chat=?,archive_message=?,movie_file_size=? WHERE code=? AND state IN ('cancelled','failed','duplicate','superseded') AND post_started=0",
                        (media["file_id"],str(archive),mid,int(media.get("file_size") or 0),code))
            else:
                result=db.execute("UPDATE episodes SET kind=?,payload=?,media_unique_id=?,archive_chat=?,archive_message=? WHERE code=? AND number=?",
                    (kind,media["file_id"],media.get("file_unique_id",""),str(archive),mid,code,number))
            return bool(result.rowcount)

    def remember_ui(self,chat,mid,scope):
        if not isinstance(chat,int) or chat<=0 or not isinstance(mid,int) or mid<=0:return
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO ui_messages(chat,message,scope,created) VALUES(?,?,?,?)",(chat,mid,scope,int(time.time())))

    def ui_ids(self,chat,scope):
        with self.db() as db:return [r[0] for r in db.execute("SELECT message FROM ui_messages WHERE chat=? AND scope=?",(chat,scope))]

    def forget_ui(self,chat,mid):
        with self.db() as db:db.execute("DELETE FROM ui_messages WHERE chat=? AND message=?",(chat,mid))

    def record_error(self,service,code,kind,solution):
        now=int(time.time())
        with self.db() as db:
            row=db.execute("SELECT updated FROM bot_errors WHERE service=? AND code=? AND kind=?",(service,code,kind)).fetchone()
            db.execute("""INSERT INTO bot_errors(service,code,kind,solution,updated) VALUES(?,?,?,?,?)
                          ON CONFLICT(service,code,kind) DO UPDATE SET count=count+1,solution=excluded.solution,updated=excluded.updated""",
                       (service,code,kind,solution,now))
            return not row or now-row[0]>3600

    def errors(self):
        with self.db() as db:return db.execute("SELECT * FROM bot_errors ORDER BY updated DESC LIMIT 10").fetchall()

    def prepare_archive_delete(self,code):
        # Commit cancellation before touching archive so the worker cannot submit after this step.
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM movies WHERE code=?",(code,)).fetchone():return None
            refs={(r[0],r[1]) for r in db.execute("SELECT archive_chat,archive_message FROM episodes WHERE code=? AND archive_message>0",(code,)) if r[0]}
            refs.update((r[0],r[1]) for r in db.execute("SELECT archive_chat,archive_message FROM movies WHERE code=? AND archive_message>0",(code,)) if r[0])
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                if db.execute("SELECT 1 FROM trailer_jobs WHERE code=? AND state='posting'",(code,)).fetchone():return None
                db.execute("UPDATE trailer_jobs SET state='cancelled',updated=? WHERE code=? AND state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','failed')",(int(time.time()),code))
                for r in db.execute("SELECT archive_chat,archive_message,trailer_archive_message FROM trailer_jobs WHERE code=?",(code,)):
                    if r[0]:
                        for mid in r[1:]:
                            if mid:refs.add((r[0],mid))
            return sorted(refs)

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

    def movie_page(self,page,size=8):
        with self.db() as db:
            total=db.execute("SELECT count(*) FROM movies").fetchone()[0]
            pages=max(1,(total+size-1)//size)
            page=max(0,min(page,pages-1))
            rows=db.execute("SELECT code,title FROM movies ORDER BY created_at DESC,code DESC LIMIT ? OFFSET ?",(size,page*size)).fetchall()
        return rows,page,pages

    def delete(self, code):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                if db.execute("SELECT 1 FROM trailer_jobs WHERE code=? AND state='posting'",(code,)).fetchone():
                    return False
                db.execute("UPDATE trailer_jobs SET state='cancelled',updated=? WHERE code=? AND state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','failed')",(int(time.time()),code))
            db.execute("DELETE FROM episodes WHERE code=?",(code,))
            removed=bool(db.execute("DELETE FROM movies WHERE code=?", (code,)).rowcount)
            if removed:db.execute("INSERT OR IGNORE INTO retired_codes(code) VALUES (?)",(code,))
            return removed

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

    def download_clip(self,file_id,path,progress=None):
        meta=self.call("getFile",file_id=file_id)
        if meta.get("file_size",0)>TRAILER_LIMIT or not meta.get("file_path"):
            raise ValueError("Treyler uchun 20 MB gacha video yuboring.")
        url=self.url.replace("/bot","/file/bot",1)+quote(meta["file_path"],safe="/")
        with urllib.request.urlopen(url,timeout=45) as response, open(path,"wb") as dest:
            size=0
            while True:
                chunk=response.read(256*1024)
                if not chunk: break
                size+=len(chunk)
                if size>TRAILER_LIMIT:
                    raise ValueError("Treyler manbasi 20 MB dan katta.")
                dest.write(chunk)
                if progress:progress(size,meta.get("file_size",0))
        if not size: raise ValueError("Video bo‘sh.")

    def upload_video(self,chat,path,caption):
        boundary="kinozoneqr"+secrets.token_hex(16)
        parts=[]
        for name,value in {"chat_id":str(chat),"caption":caption,"supports_streaming":"true"}.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"video\"; filename=\"trailer.mp4\"\r\nContent-Type: video/mp4\r\n\r\n".encode())
        data=b"".join(parts)+Path(path).read_bytes()+f"\r\n--{boundary}--\r\n".encode()
        req=urllib.request.Request(self.url+"sendVideo",data,{"Content-Type":"multipart/form-data; boundary="+boundary})
        try:
            with urllib.request.urlopen(req,timeout=90) as response: result=json.load(response)
        except (ValueError,OSError):
            raise APIError("Treyler yuborilmadi") from None
        if not result.get("ok"): raise APIError("Treyler yuborilmadi")
        return result["result"]

    def upload_animation(self,chat,caption,markup):
        payload=base64.b64decode(WELCOME_ASSET.read_text(encoding="ascii").strip(),validate=True)
        boundary="kinozoneqr"+secrets.token_hex(16)
        parts=[]
        for name,value in {"chat_id":str(chat),"caption":caption,"reply_markup":json.dumps(markup,ensure_ascii=False)}.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"animation\"; filename=\"kinozoneqr.mp4\"\r\nContent-Type: video/mp4\r\n\r\n".encode())
        data=b"".join(parts)+payload+f"\r\n--{boundary}--\r\n".encode()
        req=urllib.request.Request(self.url+"sendAnimation",data,{"Content-Type":"multipart/form-data; boundary="+boundary})
        try:
            with urllib.request.urlopen(req,timeout=45) as res:result=json.load(res)
        except (ValueError,OSError):raise APIError("Animatsiya yuborilmadi") from None
        if not result.get("ok"):raise APIError("Animatsiya yuborilmadi")
        return result["result"]

    def upload_photo(self,chat,path,caption,markup):
        boundary="kinozoneqr"+secrets.token_hex(16)
        parts=[]
        for name,value in {"chat_id":str(chat),"caption":caption,"reply_markup":json.dumps(markup,ensure_ascii=False)}.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"cover.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n".encode())
        data=b"".join(parts)+Path(path).read_bytes()+f"\r\n--{boundary}--\r\n".encode()
        req=urllib.request.Request(self.url+"sendPhoto",data,{"Content-Type":"multipart/form-data; boundary="+boundary})
        try:
            with urllib.request.urlopen(req,timeout=45) as res:result=json.load(res)
        except (OSError,ValueError):raise APIError("Muqova yuborilmadi") from None
        if not result.get("ok"):raise APIError("Muqova yuborilmadi")
        return result["result"]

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
    rows=[["🔎 Kino kodi","📸 Instagram","💬 Yordam"]]
    if admin:
        rows.append(["⚙️ Admin ofis"])
    return keyboard(rows)



# Qaravul admin view: read-only, never treats historical errors as a completed repair.
_Q_MENU = "🛡 QARAVUL 24/7"
_Q_DETAIL = "🛠 Tuzatish holati"
_Q_BACK = "⬅️ Admin ofis"
_Q_BOTS = {"SkachatQr": "317c4d06-5202-4df6-ba54-0b8c6db35d2a",
           "KinoZoneQR": "52f652c9-0d81-40ba-889f-28ee0add3f0f"}

def _q_text(value):
    return re.sub(r"[^A-Za-z0-9 _./:\-ʻ‘’]", "?", str(value))[:100]

def _q_view(local, records, details=False, data_path="."):
    import shutil
    from urllib.request import Request, urlopen
    now = time.time()
    rows = []
    for record in records:
        try:
            record = dict(record)
            if 0 <= now-float(record.get("updated", record.get("time", 0))) <= 86400:
                rows.append(record)
        except (TypeError, ValueError):
            continue
    rows.sort(key=lambda r:float(r.get("updated",r.get("time",0))), reverse=True)
    lines = [_Q_MENU]
    state_path=Path(os.getenv("QARAVUL_STATUS_PATH","data/qaravul-status.json"))
    snapshot={}
    try:
        if state_path.stat().st_size <= 131072:
            parsed=json.loads(state_path.read_text())
            if isinstance(parsed,dict) and 0<=now-float(parsed.get("checked_at",0))<=(4500 if parsed.get("mode")=="scheduled_hourly" else 120):
                snapshot=parsed
    except (OSError,ValueError,TypeError):
        pass
    local_snapshot={}
    try:
        live_path=Path(os.getenv("QARAVUL_LIVE_PATH") or str(Path(data_path)/"qaravul-live.json"))
        if live_path.stat().st_size <= 524288:
            live=json.loads(live_path.read_text())
            if isinstance(live,dict) and live.get("bot")==local and 0<=now-float(live.get("checked_at",0))<=10:
                local_snapshot=live
    except (OSError,ValueError,TypeError):pass
    bots=snapshot.get("bots",{})
    if not isinstance(bots,dict):bots={}
    key = os.getenv("QARAVUL_READ_KEY", "").strip()
    for name, ident in _Q_BOTS.items():
        state = "Online (joriy bot)" if name == local else "Tekshirilmagan"
        entry=bots.get(name,{})
        if isinstance(entry,dict) and name!=local:
            state={"running":"Online (oxirgi tekshiruv)","offline":"Offline","starting":"Ishga tushmoqda","installing":"O‘rnatilmoqda","stopping":"To‘xtamoqda"}.get(entry.get("state"),state)
        if key:
            try:
                req = Request("https://bot-hosting.net/api/v1/deployments/"+ident,
                              headers={"Authorization":"Bearer "+key})
                with urlopen(req,timeout=3) as response:
                    obj=json.load(response)
                obj=obj.get("deployment",obj)
                raw=obj.get("state","unknown")
                state={"running":"Online","offline":"Offline","starting":"Ishga tushmoqda",
                       "installing":"O‘rnatilmoqda","stopping":"To‘xtamoqda"}.get(raw,"Tekshirilmagan")
            except Exception:
                state += " (hosting API javob bermadi)"
        if name==local and local_snapshot:
            state={"running":"Online · jonli nazorat","starting":"Ishga tushmoqda","restarting":"Qayta ishga tushmoqda","stopped":"To‘xtagan"}.get(local_snapshot.get("state"),state)
        lines.append(name+": "+state)
    try:
        usage=shutil.disk_usage(data_path)
        lines.append("Disk: %.0f%% band"%(100*usage.used/usage.total))
    except (OSError,ZeroDivisionError):
        lines.append("Disk: tekshirilmagan")
    try:
        cur=Path("/sys/fs/cgroup/memory.current").read_text().strip()
        cap=Path("/sys/fs/cgroup/memory.max").read_text().strip()
        lines.append("RAM: %d / %s MB"%(int(cur)//1048576,str(int(cap)//1048576) if cap.isdigit() else "?"))
    except (OSError,ValueError):
        lines.append("RAM: tekshirilmagan")
    incidents=snapshot.get("incidents",[])
    incidents=[x for x in incidents if isinstance(x,dict) and x.get("state") in
               {"detected","testing","repairing","deploying","blocked"}] if isinstance(incidents,list) else []
    hourly=snapshot.get("mode")=="scheduled_hourly"
    if local_snapshot:
        own=local_snapshot.get("incidents",[])
        own=[x for x in own if isinstance(x,dict) and x.get("state") in {"detected","repairing","blocked"}] if isinstance(own,list) else []
        incidents=[x for x in incidents if x.get("bot")!=local]+own
        lines.append("Qaravul agenti: 24/7 · har 1 soniya")
        lines.append("Oxirgi jonli tekshiruv: %d soniya oldin"%int(now-float(local_snapshot["checked_at"])))
        lines.append("Avtomatik restart: "+str(local_snapshot.get("restart_count",0)))
        lines.append("Arxivga yuborilishi kutilayotgan xabar: "+str(local_snapshot.get("pending_alerts",0)))
        try:
            repair_path=Path(os.getenv("QARAVUL_LIVE_PATH") or str(Path(data_path)/"qaravul-live.json")).parent/"qaravul-repair.json"
            if repair_path.stat().st_size<=262144:
                repair=json.loads(repair_path.read_text())
                waiting=sum(x.get("state") in ("queued","transient_review","testing","repairing") for x in repair.get("items",[]) if isinstance(x,dict))
                lines.append("AI Auto Repair navbati: "+str(waiting))
                provider=repair.get("provider_status","not_checked")
                if provider=="connected":lines.append("AI tahlil: ulangan")
                elif provider=="models_available":lines.append("AI modellari: mavjud · tahlil hali sinovdan o‘tmagan")
                elif provider=="not_checked":lines.append("AI: tekshiruv kutilmoqda")
                elif provider in ("HTTP_403","HTTP_401","no_local_ai_key","unavailable"):lines.append("Mahalliy AI: mavjud emas · ChatGPT tekshiruvi")
        except (OSError,ValueError,TypeError):pass
        try:
            health_path=live_path.parent/"qaravul-health.json"
            health=json.loads(health_path.read_text()) if health_path.stat().st_size<32768 else {}
            checks=health.get("checks",{})
            age=int(now-float(health.get("checked_at",0)))
            if 0<=age<=1100 and checks:
                passed=sum(v=="ok" for v in checks.values())
                failed=sum(v not in ("ok","deferred_busy") for v in checks.values())
                pending=sum(v=="deferred_busy" for v in checks.values())
                lines.append("Amaliy nazorat: %d/%d OK · %d xato · %d kutilmoqda"%(passed,len(checks),failed,pending))
                if details:
                    for k,v in checks.items():lines.append("  "+_q_text(k)+": "+_q_text(v))
            else:lines.append("Amaliy nazorat: navbatda yoki eskirgan")
        except (OSError,ValueError,TypeError):lines.append("Amaliy nazorat: navbatda")
        release=local_snapshot.get("release",{})
        lines.append("Versiya: "+({"healthy":"barqaror","waiting_for_poll":"sinovda","startup_check_failed":"tiklash tekshiruvi kerak"}.get(release.get("state"),"tekshirilmagan")))
        if details:
            for k,v in list(local_snapshot.get("service_results",{}).items())[-8:]:
                if isinstance(v,dict):lines.append("So‘rov: "+_q_text(k)+" · OK "+str(v.get("ok",0))+" · xato "+str(v.get("error",0)))
        if hourly:lines.append("Ikkinchi bot va AI kod tekshiruvi: soatlik.")
    else:
        lines.append("Qaravul agenti: "+("Soatlik AI nazorati" if hourly else "heartbeat faol" if snapshot else "jonli tekshiruv mavjud emas"))
        if snapshot:lines.append("Oxirgi tekshiruv: %d daqiqa oldin"%int((now-float(snapshot["checked_at"]))/60))
        if hourly:lines.append("Jonli nazorat tasdiqlanmagan; soatlik tekshiruv mavjud.")
    lines.append("Faol xatoliklar: "+(str(len(incidents)) if snapshot or local_snapshot else "tekshirilmagan"))
    lines.append("Oxirgi 24 soat ("+local+"): "+str(len(rows))+" xatolik guruhi")
    if details:
        for item in incidents[:5]:
            lines.append("\n"+_q_text(item.get("bot",""))+" · "+_q_text(item.get("service",""))+
                         "\nHolat: "+_q_text(item.get("state",""))+" · "+_q_text(item.get("code","")))
            loc=item.get("location",{})
            if loc:lines.append("Kod: "+_q_text(loc.get("file",""))+":"+_q_text(loc.get("line",""))+" "+_q_text(loc.get("function","")))
        for item in rows[:5]:
            lines.append("\nQayd etilgan: "+_q_text(item.get("service",""))+
                         " · "+_q_text(item.get("reason",item.get("kind",item.get("code",""))))+
                         "\nTakror: "+_q_text(item.get("count",1)))
        for item in (local_snapshot.get("recent",[]) or [])[-3:]:
            if isinstance(item,dict):
                lines.append("\n✅ Tiklanish: "+_q_text(item.get("service",""))+" · "+_q_text(item.get("code","")))
        if not incidents and not rows and not local_snapshot.get("recent"):
            lines.append("Yaqinda qayd etilgan xatolik yo‘q.")
    return "\n".join(lines), bool(incidents or rows)


def admin_menu():
    return keyboard([["🎬 Kino qo‘shish","🛒 Savat","📁 Kino arxivi"],
                     ["📊 Statistika","⚙️ Majburiy kanal","📢 Ommaviy xabar"],
                     ["💬 Murojaatlar","🛡 Xatolar"],[_Q_MENU],["🏠 Bosh menyu"]])


def movie_menu():
    return keyboard([["➕ Kino qo‘shish","➕ Qism qo‘shish","✏️ Tahrirlash"],["🗑 Kino o‘chirish"],["⬅️ Admin ofis"]])


def movie_title(row):
    year=row["year"] if "year" in row.keys() else 0
    genre=row["genre"] if "genre" in row.keys() else ""
    lang=LANGUAGE_LABELS.get(row["language"],"Ko‘rsatilmagan") if "language" in row.keys() else "Ko‘rsatilmagan"
    return f"🎬 {row['title']}"+(f" ({year})" if year else "")+f"\nTili: {lang}"+(f"\n🎭 Janr: {genre}" if genre else "")


def post_text(row):
    return movie_title(row)+f"\n\n🔑 Kino kodi: {row['code']}\nTelegram: @{BOT_USERNAME}\n" \
           f"https://t.me/{BOT_USERNAME}?start={row['code']}\n\n#kinozoneqr #kino #kinolar"


class Bot:
    def __init__(self, api, catalog, admins):
        self.api, self.catalog, self.admins = api, catalog, set(admins)
        self.pending = {}
        self.office_users=set()
        self.broadcasting = threading.Lock()
        self.trailer_lock = threading.Lock()
        self.auto_trailer = None

    def setup_pair(self):
        async def request(method,params):
            return await asyncio.to_thread(self.api.call,method,**params)
        self.pair=Pair(str(self.catalog.path)+".pair",0,self.admins.__contains__,request)
        threading.Thread(target=asyncio.run,args=(self.pair.work(),),daemon=True).start()

    def deliver(self,method,**params):
        result=self.api.call(method,**params)
        if hasattr(self,"pair"):
            self.pair.delivered(method,params,result)
        return result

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
        self.say(chat,"Kanalga obuna bo‘ling.",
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
                return self.say(chat,"Botni kanalga administrator sifatida qo‘shing.")
            if archive and member.get("status") != "creator" and not member.get("can_post_messages"):
                return self.say(chat,"Arxiv kanalida botga post yuborish huquqini bering.")
        except APIError:
            return self.say(chat,"Kanal topilmadi yoki botga ruxsat berilmagan.")
        if not archive:
            self.catalog.set_setting("subscribe_url",link)
        self.catalog.set_setting(key,str(target["id"]))
        return self.say(chat,"✅ Saqlandi.",reply_markup=admin_menu())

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

    def trailer(self,chat,code,media,start=0):
        if media.get("file_size",0)>TRAILER_LIMIT:
            return self.office(chat,chat,"20 MB gacha bo‘lgan ruxsatli video parchasini yuboring.")
        if not self.trailer_lock.acquire(blocking=False):
            return self.office(chat,chat,"Boshqa treyler tayyorlanmoqda, biroz kuting.")
        item=self.catalog.get(code)
        if not item:
            self.trailer_lock.release()
            return self.office(chat,chat,"Kino topilmadi.")
        caption=post_text(item)
        def work():
            try:
                with tempfile.TemporaryDirectory(prefix="kino_trailer_") as tmp:
                    source=str(Path(tmp)/"source.mp4")
                    output=str(Path(tmp)/"trailer.mp4")
                    self.api.download_clip(media["file_id"],source)
                    from auto_trailer import smart_brand, archive_version
                    smart_brand(Path(source),Path(output),code,Path(tmp),item,self.catalog.path)
                    output=archive_version(Path(output),Path(tmp))
                    sent=self.api.upload_video(chat,output,"🎞 Treyler tayyor!\n\n"+caption)
                    try:
                        self.api.call("copyMessage",chat_id=self.catalog.setting("archive_channel"),from_chat_id=chat,
                                      message_id=sent["message_id"],caption="🎞 TREYLER / INSTAGRAM LOYIHASI\n\n"+caption)
                    except (APIError,KeyError):
                        self.say(chat,"Treyler tayyor, ammo arxivga nusxa yuborilmadi.")
            except Exception as exc:
                LOG.warning("Trailer failed: %s",type(exc).__name__)
                self.say(chat,"Treyler tayyorlanmadi. 5 daqiqagacha qisqa MP4 treyler yuboring.")
            finally:
                self.trailer_lock.release()
        threading.Thread(target=work,daemon=True).start()
        return self.office(chat,chat,"🎞 Treyler tayyorlanmoqda. Instagramga avtomatik post qilinmaydi.")

    def remember_ui(self,chat,result,scope):
        if isinstance(result,dict):self.catalog.remember_ui(chat,result.get("message_id"),scope)
        return result

    def remove_ui_message(self,chat,mid):
        if not mid or not isinstance(chat,int) or chat<=0:return
        try:self.api.call("deleteMessage",chat_id=chat,message_id=mid)
        except APIError:
            # An old Telegram message may be outside its deletion window.
            try:self.api.call("editMessageReplyMarkup",chat_id=chat,message_id=mid,reply_markup={"inline_keyboard":[]})
            except APIError:pass
        finally:self.catalog.forget_ui(chat,mid)

    def clear_ui(self,chat,scope="menu",extra=()):
        if scope=="menu" and self.auto_trailer:
            with self.auto_trailer.queue_lock:self.auto_trailer.queue_views.pop(chat,None)
        ids=set(self.catalog.ui_ids(chat,scope))
        ids.update(x for x in extra if x)
        for mid in ids:self.remove_ui_message(chat,mid)

    def menu_message(self,chat,text,**params):
        self.clear_ui(chat)
        return self.remember_ui(chat,self.say(chat,text,**params),"menu")

    def auto_movie_pending(self,code):
        with self.catalog.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():return False
            cols={r[1] for r in db.execute("PRAGMA table_info(trailer_jobs)")}
            if "auto_publish" not in cols:return False
            job=db.execute("SELECT auto_publish,archive_message FROM trailer_jobs WHERE code=? ORDER BY updated DESC,rowid DESC LIMIT 1",(code,)).fetchone()
            return bool(job and job["auto_publish"] and not job["archive_message"])

    def show(self, chat, code):
        self.clear_ui(chat)
        item = self.catalog.get(code)
        if not item:
            return self.say(chat, "❌ Kino topilmadi.")
        if item["metadata_state"]=="pending" or self.auto_movie_pending(code):
            return self.say(chat,"🎞 Kino tayyorlanmoqda.")
        if item["release_type"]=="series":return self.show_episode(chat,code,1)
        title = movie_title(item)+f"\n🔑 Kod: {code}"
        if item["kind"] == "link":
            url=item["payload"]
            parsed=urlparse(url)
            parts=parsed.path.strip("/").split("/")
            target=None
            if parsed.hostname in {"t.me","telegram.me"} and len(parts)==3 and parts[0]=="c" and parts[1].isdigit() and parts[2].isdigit():
                target=("-100"+parts[1],int(parts[2]))
            elif parsed.hostname in {"t.me","telegram.me"} and len(parts)==2 and re.fullmatch(r"[A-Za-z0-9_]{5,32}",parts[0]) and parts[1].isdigit():
                target=("@"+parts[0],int(parts[1]))
            try:
                if target:
                    self.deliver("copyMessage",chat_id=chat,from_chat_id=target[0],message_id=target[1],caption=title)
                elif parsed.path.lower().endswith(".mp4"):
                    self.deliver("sendVideo",chat_id=chat,video=url,caption=title)
                else:
                    self.say(chat,title,reply_markup={"inline_keyboard":[[{"text":"▶️ Tomosha qilish","url":url}]]})
            except APIError:
                return self.say(chat,"Havolani oching.",
                    reply_markup={"inline_keyboard":[[{"text":"Havolani ochish","url":url}]]})
        else:
            method = "sendVideo" if item["kind"] == "video" else "sendDocument"
            self.deliver(method, chat_id=chat, **{item["kind"]:item["payload"]}, caption=title)
        self.catalog.viewed(code)

    def show_episode(self,chat,code,number):
        self.clear_ui(chat)
        item=self.catalog.get(code)
        if not item or item["release_type"]!="series" or item["metadata_state"]=="pending":
            return self.say(chat,"Serial topilmadi.")
        if number==1 and self.auto_movie_pending(code):return self.say(chat,"🎞 Kino tayyorlanmoqda.")
        rows=self.catalog.episode_rows(code)
        numbers=[r["number"] for r in rows]
        if number not in numbers:return self.say(chat,"Qism hali yuklanmagan.")
        i=numbers.index(number);row=rows[i]
        text=movie_title(item)+f"\n🎞 Qism: {number}/{item['episode_total']}\n🔑 Kino kodi: {code}"
        nav=[]
        if i>0:nav.append({"text":f"◀️ {numbers[i-1]}-qism","callback_data":f"ep:{code}:{numbers[i-1]}"})
        if i+1<len(numbers):nav.append({"text":f"{numbers[i+1]}-qism ▶️","callback_data":f"ep:{code}:{numbers[i+1]}"})
        buttons=([nav] if nav else [])+[[{"text":"📋 Barcha qismlar","callback_data":f"eps:{code}:0"}]]
        method="sendVideo" if row["kind"]=="video" else "sendDocument"
        self.deliver(method,chat_id=chat,**{row["kind"]:row["payload"]},caption=text,reply_markup={"inline_keyboard":buttons})
        self.catalog.viewed(code)

    def episode_panel(self,chat,code,page=0,mid=None):
        item=self.catalog.get(code)
        if not item or item["release_type"]!="series" or item["metadata_state"]=="pending":return self.menu_message(chat,"Serial topilmadi.")
        rows=self.catalog.episode_rows(code)
        pages=max(1,(len(rows)+11)//12);page=max(0,min(page,pages-1))
        buttons=[{"text":f"{r['number']}-qism","callback_data":f"ep:{code}:{r['number']}"} for r in rows[page*12:page*12+12]]
        grid=[buttons[i:i+3] for i in range(0,len(buttons),3)]
        nav=[]
        if page>0:nav.append({"text":"◀️","callback_data":f"eps_page:{code}:{page-1}"})
        if page+1<pages:nav.append({"text":"▶️","callback_data":f"eps_page:{code}:{page+1}"})
        if nav:grid.append(nav)
        text=f"{movie_title(item)}\nQismlar: {len(rows)}/{item['episode_total']}\n\n{page+1}/{pages}"
        markup={"inline_keyboard":grid}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def series_panel(self,chat,uid,page=0,mid=None):
        if uid not in self.admins or chat!=uid:return
        self.office_users.add(uid);self.pending[uid]=("series_list","")
        rows,page,pages=self.catalog.series_page(page)
        text="Serialni tanlang." if rows else "Seriallar yo‘q."
        buttons=[[{"text":f"{r['title'][:45]} · {r['uploaded']}/{r['episode_total']}","callback_data":f"series_add:{r['code']}"}] for r in rows]
        nav=[]
        if page>0:nav.append({"text":"◀️","callback_data":f"series_list:{page-1}"})
        if page+1<pages:nav.append({"text":"▶️","callback_data":f"series_list:{page+1}"})
        if rows:text+=f"\n\n{page+1}/{pages}"
        if nav:buttons.append(nav)
        markup={"inline_keyboard":buttons}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def episode_prompt(self,chat,uid,code,notice=""):
        if uid not in self.admins:return
        item=self.catalog.get(code)
        if not item or item["release_type"]!="series":return self.movie_office(chat,uid,"Serial topilmadi.")
        rows=self.catalog.episode_rows(code)
        number=rows[-1]["number"]+1
        if number>item["episode_total"]:return self.movie_office(chat,uid,(notice+"\n" if notice else "")+"Barcha qismlar yuklangan.")
        self.office_users.add(uid)
        return self.prompt(uid,chat,"series_upload",(notice+"\n" if notice else "")+f"{item['title']} — {number}-qismni yuboring.",(code,number))

    def upload_episode(self,chat,uid,value,msg):
        code,number=value
        item=self.catalog.get(code)
        if not item or item["release_type"]!="series":return self.movie_office(chat,uid,"Serial topilmadi.")
        rows=self.catalog.episode_rows(code)
        if number!=rows[-1]["number"]+1 or number>item["episode_total"]:return self.episode_prompt(chat,uid,code)
        kind,media=self.video_media(msg)
        if not media:return self.say(chat,"Video faylini yuboring.")
        if self.catalog.duplicate(media):return self.say(chat,"Bu video avval yuklangan.")
        archive=self.catalog.setting("archive_channel")
        if not archive:return self.say(chat,"Arxiv sozlanmagan.")
        try:
            sent=self.api.call("sendVideo" if kind=="video" else "sendDocument",chat_id=archive,
                **{kind:media["file_id"]},caption=f"🎬 KINO ARXIVI\n{movie_title(item)}\n🎞 Qism: {number}/{item['episode_total']}\n🔑 Kino kodi: {code}")
            mid=sent.get("message_id")
            if not mid:raise APIError("Arxiv xabari tasdiqlanmadi")
        except APIError:return self.say(chat,"Arxivga saqlanmadi. Qayta yuboring.")
        if not self.catalog.add_episode(code,number,kind,media,archive,mid):
            try:self.api.call("deleteMessage",chat_id=archive,message_id=mid)
            except APIError:pass
            return self.episode_prompt(chat,uid,code,"Qism saqlanmadi.")
        return self.episode_prompt(chat,uid,code,f"✅ {number}-qism saqlandi.")

    def delete_with_archive(self,code):
        if not self.trailer_lock.acquire(blocking=False):
            return "Treyler tayyorlanmoqda. Keyinroq urinib ko‘ring."
        try:
            refs=self.catalog.prepare_archive_delete(code)
            if refs is None:return "Kino topilmadi yoki Instagramga yuklanmoqda."
            failed=[]
            for archive,mid in refs:
                try:
                    if self.api.call("deleteMessage",chat_id=archive,message_id=mid) is not True:failed.append((archive,mid))
                except APIError:failed.append((archive,mid))
            if failed:
                from auto_trailer import delete_archived_messages
                if not delete_archived_messages(failed):
                    self.report_error("Arxiv",APIError(),code)
                    return "Arxivdagi barcha fayllar o‘chirilmadi. Bot huquqlarini tekshirib, qayta urining."
            if not self.catalog.delete(code):return "Kino o‘chirilmadi."
            return "✅ Kino bot va arxivdan o‘chirildi." if refs else "✅ Kino o‘chirildi. Arxivda bog‘langan fayl yo‘q."
        finally:self.trailer_lock.release()

    def listing(self, chat, rows):
        if not rows:
            return self.say(chat, "Kino topilmadi.")
        self.say(chat, "🎬 Kinolar:\n" + "\n".join(f"{r['code']} — {r['title']}" for r in rows))

    def home(self, chat, uid, text=None):
        self.clear_ui(chat)
        self.office_users.discard(uid)
        return self.say(chat,text or WELCOME_TEXT,reply_markup=menu(uid in self.admins))

    def welcome(self,chat,uid):
        self.clear_ui(chat)
        self.office_users.discard(uid)
        markup=menu(uid in self.admins)
        cached=self.catalog.setting("welcome_animation_file_id")
        if cached:
            try:return self.api.call("sendAnimation",chat_id=chat,animation=cached,
                                     caption=WELCOME_CAPTION,reply_markup=markup)
            except APIError:pass
        try:
            result=self.api.upload_animation(chat,WELCOME_CAPTION,markup)
            fid=(result.get("animation") or {}).get("file_id")
            if fid:self.catalog.set_setting("welcome_animation_file_id",fid)
            return result
        except (APIError,OSError,ValueError):
            LOG.warning("Welcome animation unavailable")
            return self.home(chat,uid,WELCOME_CAPTION)

    def office(self, chat, uid, text=None):
        if uid not in self.admins:
            return self.home(chat,uid)
        self.office_users.add(uid)
        return self.menu_message(chat,text or "⚙️ Admin ofis",reply_markup=admin_menu())

    def qaravul_panel(self,chat,uid,details=False):
        if uid not in self.admins or uid!=chat:return
        self.pending.pop(uid,None)
        text,errors=_q_view("KinoZoneQR",self.catalog.errors(),details,Path(self.catalog.path).resolve().parent)
        rows=[[_Q_MENU]]
        if errors:rows.append([_Q_DETAIL])
        rows.append([_Q_BACK])
        return self.menu_message(chat,text,reply_markup=keyboard(rows))

    def movie_office(self,chat,uid,text="🎬 Kino qo‘shish"):
        self.pending.pop(uid,None)
        return self.menu_message(chat,text,reply_markup=movie_menu())

    def report_error(self,service,exc,code=""):
        # Do not expose exception strings: they can include tokens or private URLs.
        try:
            kind=type(exc).__name__
            if isinstance(exc,urllib.error.HTTPError):kind=f"HTTP {exc.code}"
            q_fail(service,kind,str(code),exc=exc)
            remedies={
                "Instagram":"Instagram holatini va Upload-Post ulanishini tekshiring. Postni takrorlamang.",
                "Instagram izohlari":"Upload-Post izohlar ruxsatini tekshiring. Tasdiqlanmagan javobni takrorlamang.",
                "Treyler":"Savatdan jarayonni tekshiring. Zarur bo‘lsa, qayta ishlang.",
                "Muqova":"Treyler tayyorligini tekshiring va muqovani qayta tanlang.",
                "Arxiv":"Kanal va botning administrator huquqlarini tekshiring.",
                "Xabar":"Qayta urinib ko‘ring.",
                "Bot":"Hosting jurnalini tekshiring.",
            }
            solution=remedies.get(service,"Savat va hosting holatini tekshiring.")
            if self.catalog.record_error(service,code,kind,solution):
                for admin in self.admins:
                    try:self.say(admin,f"⚠️ {service} xatosi"+(f" • {code}" if code else "")+f"\n{kind}\nYechim: {solution}")
                    except Exception:pass
        except Exception:LOG.warning("Error monitor unavailable")

    def error_panel(self,chat,uid):
        if uid not in self.admins:return
        rows=self.catalog.errors()
        text="🛡 Xatolar"
        for r in rows:
            text+=f"\n\n{r['service']}"+(f" • {r['code']}" if r["code"] else "")+f"\n{r['kind']} · {r['count']} marta\nYechim: {r['solution']}"
        if not rows:text+="\nXatolar qayd etilmagan."
        return self.office(chat,uid,text[:3900])

    def edit_panel(self,chat,uid,page=0,mid=None):
        if uid not in self.admins or uid!=chat:return
        self.office_users.add(uid);self.pending[uid]=("edit_list","")
        rows,page,pages=self.catalog.movie_page(page)
        buttons=[[{"text":f"{r['title'][:50]} · {r['code']}","callback_data":f"edit_movie:{r['code']}"}] for r in rows]
        nav=[]
        if page>0:nav.append({"text":"◀️","callback_data":f"edit_list:{page-1}"})
        if page+1<pages:nav.append({"text":"▶️","callback_data":f"edit_list:{page+1}"})
        if nav:buttons.append(nav)
        text=f"Tahrirlanadigan kinoni tanlang.\n\n{page+1}/{pages}" if rows else "Kinolar yo‘q."
        markup={"inline_keyboard":buttons}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def edit_detail(self,chat,uid,code,mid=None,notice=""):
        item=self.catalog.get(code)
        if not item:return self.edit_panel(chat,uid,mid=mid)
        self.office_users.add(uid);self.pending[uid]=("edit_list","")
        text=(notice+"\n\n" if notice else "")+movie_title(item)+f"\n🔑 Kino kodi: {code}"
        buttons=[[{"text":"✏️ Nomi","callback_data":f"edit_field:{code}:title"},{"text":"🌐 Tili","callback_data":f"edit_field:{code}:language"},{"text":"🎭 Janri","callback_data":f"edit_field:{code}:genre"}],
                 [{"text":"🎞 Faylni almashtirish","callback_data":f"edit_files:{code}:0"}],[{"text":"⬅️ Ro‘yxat","callback_data":"edit_list:0"}]]
        markup={"inline_keyboard":buttons}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def edit_files(self,chat,uid,code,page=0,mid=None):
        item=self.catalog.get(code)
        if not item:return self.edit_panel(chat,uid,mid=mid)
        if not self.catalog.editable(code):return self.menu_message(chat,"Kino Savatda. Jarayonni yakunlang yoki bekor qiling.")
        if item["release_type"]!="series":
            return self.prompt(uid,chat,"edit_file","Yangi kino faylini yuboring.",(code,1))
        rows=self.catalog.episode_rows(code);pages=max(1,(len(rows)+11)//12);page=max(0,min(page,pages-1))
        choices=[{"text":f"{r['number']}-qism","callback_data":f"edit_part:{code}:{r['number']}"} for r in rows[page*12:page*12+12]]
        buttons=[choices[i:i+3] for i in range(0,len(choices),3)]
        nav=[]
        if page>0:nav.append({"text":"◀️","callback_data":f"edit_files:{code}:{page-1}"})
        if page+1<pages:nav.append({"text":"▶️","callback_data":f"edit_files:{code}:{page+1}"})
        if nav:buttons.append(nav)
        buttons.append([{"text":"⬅️ Orqaga","callback_data":f"edit_movie:{code}"}])
        markup={"inline_keyboard":buttons}
        text=f"Qismni tanlang.\n\n{page+1}/{pages}"
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def archive_caption(self,item,number):
        text=("🎞 TREYLER ARXIVI" if number==0 else "🎬 KINO ARXIVI")+"\n"+movie_title(item)+f"\n🔑 Kino kodi: {item['code']}"
        if number>0 and item["release_type"]=="series":text+=f"\n🎞 Qism: {number}/{item['episode_total']}"
        return text[:1024]

    def update_archive_captions(self,code):
        item=self.catalog.get(code);ok=True
        for archive,mid,number in self.catalog.archive_refs(code):
            try:self.api.call("editMessageCaption",chat_id=archive,message_id=mid,caption=self.archive_caption(item,number))
            except APIError:ok=False
        return ok

    def edit_value(self,chat,uid,mode,code,txt):
        if not self.catalog.editable(code):return self.movie_office(chat,uid,"Kino Savatda. Jarayonni yakunlang yoki bekor qiling.")
        if mode=="edit_title":
            if not txt or len(txt)>160:return self.say(chat,"Kino nomini yozing.")
            field,value="title",txt
        elif mode=="edit_language":
            if txt not in LANGUAGES:return self.say(chat,"Tilni tanlang.")
            field,value="language",LANGUAGES[txt]
        else:
            if txt not in GENRES:return self.say(chat,"Janrni tanlang.")
            field,value="genre",txt
        self.catalog.edit_field(code,field,value)
        ok=self.update_archive_captions(code)
        notice="✅ Saqlandi." if ok else "✅ Saqlandi. Ayrim arxiv yozuvlari yangilanmadi."
        self.movie_office(chat,uid,notice)
        return self.edit_detail(chat,uid,code,notice=notice)

    def edit_media(self,chat,uid,value,msg):
        code,number=value
        if not self.catalog.editable(code):return self.movie_office(chat,uid,"Kino Savatda. Jarayonni yakunlang yoki bekor qiling.")
        kind,media=self.video_media(msg)
        if not media:return self.say(chat,"Video faylini yuboring.")
        if self.catalog.duplicate(media):return self.say(chat,"Bu video avval yuklangan.")
        item=self.catalog.get(code)
        if not item:return self.movie_office(chat,uid,"Kino topilmadi.")
        if number>1 and number not in [r["number"] for r in self.catalog.episode_rows(code)]:return self.movie_office(chat,uid,"Qism topilmadi.")
        refs=[(a,m) for a,m,n in self.catalog.archive_refs(code) if n==number]
        archive,mid=refs[0] if refs else (self.catalog.setting("archive_channel"),0)
        if not archive:return self.say(chat,"Arxiv sozlanmagan.")
        caption=self.archive_caption(item,number)
        try:
            if mid:
                self.api.call("editMessageMedia",chat_id=archive,message_id=mid,media={"type":kind,"media":media["file_id"],"caption":caption})
            else:
                sent=self.api.call("sendVideo" if kind=="video" else "sendDocument",chat_id=archive,**{kind:media["file_id"]},caption=caption)
                mid=sent.get("message_id",0)
                if not mid:raise APIError("Arxiv tasdiqlanmadi")
        except APIError as exc:
            self.report_error("Arxiv",exc,code)
            return self.say(chat,"Arxivdagi fayl almashtirilmadi. Qayta yuboring.")
        self.catalog.replace_media(code,number,kind,media,archive,mid)
        self.movie_office(chat,uid,"✅ Fayl almashtirildi. Kod o‘zgarmadi.")
        return self.edit_detail(chat,uid,code,notice="✅ Fayl almashtirildi. Kod o‘zgarmadi.")

    def delete_panel(self,chat,uid,page=0,mid=None,notice=""):
        if uid not in self.admins or uid!=chat:return
        self.office_users.add(uid)
        self.pending[uid]=("delete_list","")
        rows,page,pages=self.catalog.movie_page(page)
        text=(notice+"\n\n" if notice else "")+("O‘chiriladigan kinoni tanlang." if rows else "Kinolar yo‘q.")
        buttons=[[{"text":f"🎬 {' '.join(r['title'].split())[:55]} · {r['code']}","callback_data":f"movie_del:{r['code']}:{page}"}] for r in rows]
        if rows:
            text+=f"\n\n{page+1}/{pages}"
            nav=[]
            if page>0:nav.append({"text":"◀️","callback_data":f"movies_del:{page-1}"})
            if page+1<pages:nav.append({"text":"▶️","callback_data":f"movies_del:{page+1}"})
            if nav:buttons.append(nav)
        buttons.append([{"text":"❌ Bekor qilish","callback_data":"movie_exit"}])
        markup={"inline_keyboard":buttons}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def delete_select(self,chat,uid,code,page,mid):
        item=self.catalog.get(code)
        if not item:return self.delete_panel(chat,uid,page,mid,"Kino topilmadi.")
        nonce=secrets.token_hex(6)
        self.pending[uid]=("delete_confirm",(code,nonce,page))
        text=f"🗑 {item['title']}\n\nKino va arxivdagi fayllari o‘chirilsinmi?"
        markup={"inline_keyboard":[[{"text":"✅ O‘chirish","callback_data":f"movie_ok:{code}:{nonce}"},
                                    {"text":"❌ Bekor qilish","callback_data":f"movies_del:{page}"}]]}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)

    def ticket_panel(self,chat,uid,page=0,ticket=None,mid=None):
        if uid not in self.admins or chat!=uid:return
        self.office_users.add(uid)
        self.pending.pop(uid,None)
        rows=self.catalog.pending_tickets()
        buttons=[]
        if ticket is not None:
            ids=[r["id"] for r in rows]
            if ticket not in ids:return self.ticket_panel(chat,uid,page=page,mid=mid)
            i=ids.index(ticket);r=rows[i]
            body=r["body"] or "Xabar arxivda."
            text=f"💬 Murojaat #{ticket}\n\n{body}\n\n{i+1}/{len(rows)}"
            buttons.append([{"text":"✍️ Javob yozish","callback_data":f"answer:{ticket}"}])
            nav=[]
            if i>0:nav.append({"text":"◀️","callback_data":f"ticket:{ids[i-1]}"})
            if i+1<len(ids):nav.append({"text":"▶️","callback_data":f"ticket:{ids[i+1]}"})
            if nav:buttons.append(nav)
            buttons.append([{"text":"📋 Ro‘yxat","callback_data":f"tickets:{i//5}"}])
        else:
            pages=max(1,(len(rows)+4)//5);page=max(0,min(page,pages-1))
            text=f"💬 Murojaatlar: {len(rows)}"
            for r in rows[page*5:page*5+5]:
                excerpt=" ".join((r["body"] or "Arxivdagi xabar").split())[:48]
                buttons.append([{"text":f"#{r['id']} — {excerpt}","callback_data":f"ticket:{r['id']}"}])
            text+=f"\n\n{page+1}/{pages}" if rows else "\nMurojaat yo‘q."
            nav=[]
            if page>0:nav.append({"text":"◀️","callback_data":f"tickets:{page-1}"})
            if page+1<pages:nav.append({"text":"▶️","callback_data":f"tickets:{page+1}"})
            if nav:buttons.append(nav)
            buttons.append([{"text":"🔄 Yangilash","callback_data":f"tickets:{page}"}])
        markup={"inline_keyboard":buttons}
        if mid:
            self.catalog.remember_ui(chat,mid,"menu")
            try:return self.api.call("editMessageText",chat_id=chat,message_id=mid,text=text,reply_markup=markup)
            except APIError:return
        return self.menu_message(chat,text,reply_markup=markup)


    def prompt(self, uid, chat, mode, text, value=""):
        self.pending[uid]=(mode,value)
        return self.menu_message(chat,text,reply_markup=keyboard([["❌ Bekor qilish"]]))

    def support(self, uid, chat, text):
        if not text or len(text)>3000:
            return self.prompt(uid,chat,"support","Xabar yozing (3000 belgigacha).")
        archive=self.catalog.setting("archive_channel")
        if not archive:
            return self.home(chat,uid,"Yordam vaqtincha mavjud emas.")
        try:
            target=self.api.call("getChat",chat_id=archive)
            if target.get("type")!="channel" or target.get("username") or target.get("active_usernames"):
                return self.home(chat,uid,"Yordam vaqtincha mavjud emas.")
        except APIError:
            return self.home(chat,uid,"Yordam vaqtincha mavjud emas.")
        ticket=self.catalog.new_ticket(uid,text)
        try:
            sent=self.say(archive,f"🆘 YORDAM • #{ticket}\n\n{text}",
                     reply_markup={"inline_keyboard":[[{"text":"✍️ Javob yozish",
                        "url":f"https://t.me/{BOT_USERNAME}?start=reply_{ticket}"}]]})
        except APIError:
            self.catalog.finish_ticket(ticket,"failed")
            return self.home(chat,uid,"Xabar yuborilmadi. Qayta urinib ko‘ring.")
        self.catalog.ticket_archive(ticket,sent.get("message_id",0))
        for admin_id in self.admins:
            try:self.say(admin_id,f"💬 Yangi murojaat #{ticket}",reply_markup={"inline_keyboard":[[{"text":"Ochish","callback_data":f"ticket:{ticket}"}]]})
            except APIError:pass
        return self.home(chat,uid,f"✅ Yuborildi • #{ticket}")

    def new_draft(self,uid):
        try:return json.loads(self.catalog.setting(f"upload_draft:{uid}","{}"))
        except (TypeError,ValueError):return {}

    def save_draft(self,uid,draft):
        self.catalog.set_setting(f"upload_draft:{uid}",json.dumps(draft,ensure_ascii=False))

    def draft_prompt(self,chat,uid,draft):
        # Existing drafts survive new fields and resume the saved media step.
        if draft["stage"] in ("genre","trailer","movie") and "language" not in draft:
            draft["resume_stage"]=draft["stage"];draft["stage"]="language"
        self.save_draft(uid,draft)
        self.pending[uid]=("new_flow","")
        stage=draft["stage"]
        if stage=="title":return self.menu_message(chat,"Kino nomini yozing.",reply_markup=keyboard([["❌ Bekor qilish"]]))
        if stage=="language":return self.menu_message(chat,"Tilni tanlang.",reply_markup=keyboard([list(LANGUAGES),["❌ Bekor qilish"]]))
        if stage=="release_type":return self.menu_message(chat,"Turini tanlang.",reply_markup=keyboard([list(RELEASE_TYPES),["❌ Bekor qilish"]]))
        if stage=="episode_total":return self.menu_message(chat,"Qismlar sonini yozing (2–999).",reply_markup=keyboard([["❌ Bekor qilish"]]))
        if stage=="genre":return self.menu_message(chat,"Janrni tanlang.",reply_markup=keyboard([list(GENRES[:3]),list(GENRES[3:])+["❌ Bekor qilish"]]))
        if stage=="trailer":return self.menu_message(chat,"Treyler yuboring yoki ⚡ Avtomatik treyler tugmasini bosing: kino tahrirlanadi, arxivga va Instagramga avtomatik joylanadi. Faqat tahrirlash va tarqatish huquqingiz bor videoni yuboring.",reply_markup=keyboard([["⚡ Avtomatik treyler"],["❌ Bekor qilish"]]))
        return self.menu_message(chat,"1-qismni yuboring." if draft.get("release_type")=="series" else "To‘liq kinoni yoki mavjud kino kodini yuboring.",reply_markup=keyboard([["❌ Bekor qilish"]]))

    def video_media(self,msg):
        kind="video" if msg.get("video") else "document"
        media=msg.get(kind)
        if not media:return None,None
        if kind=="document" and not ((media.get("mime_type") or "").startswith("video/") or re.search(r"\.(mp4|mkv|mov|avi|webm|m4v)$",media.get("file_name",""),re.I)):
            return None,None
        return kind,media

    def handle_new_movie(self,uid,chat,msg,txt):
        draft=self.new_draft(uid)
        if not draft:return self.draft_prompt(chat,uid,{"stage":"title"})
        stage=draft["stage"]
        if stage=="title":
            if not txt or len(txt)>160:return self.say(chat,"Kino nomini yozing (160 belgigacha).")
            draft.update(stage="language",title=txt)
            return self.draft_prompt(chat,uid,draft)
        if stage=="language":
            if txt not in LANGUAGES:return self.draft_prompt(chat,uid,draft)
            draft.update(stage="release_type",language=LANGUAGES[txt])
            return self.draft_prompt(chat,uid,draft)
        if stage=="release_type":
            if txt not in RELEASE_TYPES:return self.draft_prompt(chat,uid,draft)
            draft["release_type"]=RELEASE_TYPES[txt]
            if draft["release_type"]=="series":draft["stage"]="episode_total"
            else:draft.update(stage=draft.pop("resume_stage","genre"),episode_total=1)
            return self.draft_prompt(chat,uid,draft)
        if stage=="episode_total":
            if not txt.isascii() or not txt.isdigit() or len(txt)>3 or not 2<=int(txt)<=999:return self.draft_prompt(chat,uid,draft)
            draft.update(stage=draft.pop("resume_stage","genre"),episode_total=int(txt))
            return self.draft_prompt(chat,uid,draft)
        if stage=="genre":
            if txt not in GENRES:return self.say(chat,"Janrni tanlang.",reply_markup=keyboard([list(GENRES[:3]),list(GENRES[3:])+["❌ Bekor qilish"]]))
            draft.update(stage="trailer",genre=txt)
            return self.draft_prompt(chat,uid,draft)
        if stage=="trailer":
            if txt=="⚡ Avtomatik treyler":
                draft.update(stage="movie",trailer=None)
                return self.draft_prompt(chat,uid,draft)
            kind,media=self.video_media(msg)
            if not media:return self.say(chat,"Treylerni yuboring.")
            if media.get("duration",0)>300:return self.say(chat,"5 daqiqagacha treyler yuboring.")
            draft.update(stage="movie",trailer={k:media[k] for k in ("file_id","file_size","file_name","duration","file_unique_id") if k in media})
            return self.draft_prompt(chat,uid,draft)
        if stage=="movie":
            if not self.auto_trailer:return self.say(chat,"⚠️ Treyler xizmati sozlanmagan.")
            # Re-use a previously uploaded movie when its safe unpublished job is awaiting correction.
            if CODE.fullmatch(txt) and draft.get("release_type")!="series":
                existing=self.catalog.get(txt)
                if not existing or existing["release_type"]!="movie":return self.say(chat,"To‘liq kinoni yuboring.")
                if not self.auto_trailer.queue_existing(txt,draft["title"],draft["genre"],draft.get("trailer"),chat):
                    return self.say(chat,"To‘liq kinoni yuboring.")
                code=txt
                with self.catalog.db() as db:db.execute("UPDATE movies SET language=? WHERE code=?",(draft.get("language",""),code))
            else:
                kind,media=self.video_media(msg)
                if not media:return self.say(chat,"1-qismni yuboring." if draft.get("release_type")=="series" else "To‘liq kinoni yuboring.")
                if draft.get("trailer") and (media["file_id"]==draft["trailer"]["file_id"] or (media.get("file_unique_id") and media.get("file_unique_id")==draft["trailer"].get("file_unique_id"))):
                    return self.say(chat,"To‘liq kinoni yuboring.")
                previous=self.catalog.duplicate(media)
                if previous:return self.say(chat,f"Avval qo‘shilgan. Kodi: {previous['code']}")
                code=self.catalog.add(draft["title"],kind,media["file_id"],language=draft.get("language",""),
                    release_type=draft.get("release_type","movie"),episode_total=draft.get("episode_total",1))
                self.catalog.set_unique(code,media)
                self.catalog.update_metadata(code,draft["title"],0,draft["genre"],"manual")
                try:self.auto_trailer.queue(code,media,chat,archive=self.catalog.setting("archive_channel"),trailer=draft.get("trailer"),auto_publish=not draft.get("trailer"))
                except Exception:
                    self.catalog.delete(code)
                    return self.say(chat,"⚠️ Kinoni qayta yuboring.")
            self.save_draft(uid,{})
            self.pending.pop(uid,None)
            if draft.get("release_type")=="series":
                return self.episode_prompt(chat,uid,code,f"✅ 1-qism saqlandi. Kino kodi: {code}\nTreyler savatga qo‘shildi.")
            return self.office(chat,uid,f"✅ Savatga qo‘shildi\n🔑 Kino kodi: {code}")

    def handle(self, update):
        if hasattr(self,"pair"):
            if "my_chat_member" in update:
                return self.pair.block(update["my_chat_member"])
            cb=update.get("callback_query") or {}
            msg=cb.get("message") or update.get("message") or {}
            uid=(cb or msg).get("from",{}).get("id")
            if uid and msg.get("chat",{}).get("type")=="private" and uid==msg["chat"]["id"]:
                text=(msg.get("text") or "").strip() if not cb else ""
                command,_,arg=text.partition(" ")
                start=command.split("@")[0]=="/start"
                check=cb.get("data")=="pair_check"
                match=re.fullmatch(r"pair_check:([0-9]{5,8})",cb.get("data") or "")
                check=check or bool(match)
                code=match[1] if match else (arg.strip() if start else text)
                if check or (start and arg=="pair"):
                    required=asyncio.run(self.pair.checked_gate(uid,start,True))
                else:
                    required=self.pair.gate(uid,start)
                if required and CODE.fullmatch(code) and "reply_markup" in required:
                    required["reply_markup"]["inline_keyboard"][-1][0]["callback_data"]="pair_check:"+code
                if cb and (required or check):
                    try:self.api.call("answerCallbackQuery",callback_query_id=cb["id"])
                    except APIError:pass
                if required:return self.api.call("sendMessage",**required)
                if match:
                    if self.check_channel(uid,uid):return self.show(uid,code)
                    return
                if check:return self.welcome(uid,uid)
        callback=update.get("callback_query")
        if callback:
            uid=callback.get("from",{}).get("id")
            msg=callback.get("message") or {}
            chat=msg.get("chat",{}).get("id")
            data=callback.get("data","")
            series_match=re.fullmatch(r"series_list:([0-9]{1,9})|series_add:([0-9]{5,8})",data)
            episode_match=re.fullmatch(r"(ep|eps|eps_page):([0-9]{5,8}):([0-9]{1,4})",data)
            if series_match or episode_match:
                try:self.api.call("answerCallbackQuery",callback_query_id=callback["id"])
                except APIError:pass
                if uid!=chat:return
                if series_match:
                    if uid not in self.admins:return
                    page,code=series_match.groups()
                    if code:return self.episode_prompt(chat,uid,code)
                    return self.series_panel(chat,uid,int(page),msg.get("message_id"))
                if not self.check_channel(uid,chat):return
                action,code,n=episode_match.groups()
                if action=="ep":return self.show_episode(chat,code,int(n))
                return self.episode_panel(chat,code,int(n),msg.get("message_id") if action=="eps_page" else None)
            editing=re.fullmatch(r"edit_list:([0-9]{1,9})|edit_movie:([0-9]{5,8})|edit_field:([0-9]{5,8}):(title|language|genre)|edit_files:([0-9]{5,8}):([0-9]{1,9})|edit_part:([0-9]{5,8}):([0-9]{1,3})",data)
            studio=re.fullmatch(r"(studio|covers):([a-f0-9-]{36})|style:([a-f0-9-]{36}):([0-4])|cover_pick:([a-f0-9-]{36}):([1-3])",data)
            if editing or studio:
                try:self.api.call("answerCallbackQuery",callback_query_id=callback["id"])
                except APIError:pass
                if uid not in self.admins or uid!=chat:return
                mid=msg.get("message_id")
                if studio:
                    if not self.auto_trailer:return self.say(chat,"Treyler xizmati sozlanmagan.")
                    action,job_id,style_id,variant,cover_id,number=studio.groups()
                    if action=="studio":ok=self.auto_trailer.studio(job_id,chat)
                    elif action=="covers":ok=self.auto_trailer.cover_choices(job_id,chat)
                    elif style_id:ok=self.auto_trailer.rework(style_id,chat,int(variant))
                    else:ok=self.auto_trailer.pick_cover(cover_id,chat,int(number))
                    if not ok:return self.say(chat,"Amal mavjud emas. Treylerni qayta oching.")
                    if style_id and mid:self.remove_ui_message(chat,mid)
                    return
                page,selected,code,field,files,files_page,part_code,part=editing.groups()
                if page is not None:return self.edit_panel(chat,uid,int(page),mid)
                if selected:return self.edit_detail(chat,uid,selected,mid)
                if files:return self.edit_files(chat,uid,files,int(files_page),mid)
                if part_code:
                    if not self.catalog.editable(part_code):return self.say(chat,"Kino Savatda. Jarayonni yakunlang yoki bekor qiling.")
                    self.office_users.add(uid)
                    return self.prompt(uid,chat,"edit_file",f"{part}-qismning yangi faylini yuboring.",(part_code,int(part)))
                if not self.catalog.editable(code):return self.say(chat,"Kino Savatda. Jarayonni yakunlang yoki bekor qiling.")
                self.office_users.add(uid)
                if field=="title":return self.prompt(uid,chat,"edit_title","Yangi nomni yozing.",code)
                self.pending[uid]=("edit_"+field,code)
                rows=[list(LANGUAGES)] if field=="language" else [list(GENRES[:3]),list(GENRES[3:])]
                return self.menu_message(chat,"Tilni tanlang." if field=="language" else "Janrni tanlang.",reply_markup=keyboard(rows+[["❌ Bekor qilish"]]))
            movie_match=re.fullmatch(r"movies_del:([0-9]{1,9})|movie_del:([0-9]{5,8}):([0-9]{1,9})|movie_ok:([0-9]{5,8}):([a-f0-9]{12})|movie_exit",data)
            if movie_match:
                try:self.api.call("answerCallbackQuery",callback_query_id=callback["id"])
                except APIError:pass
                if uid not in self.admins or uid!=chat:return
                mid=msg.get("message_id")
                if data=="movie_exit":
                    self.pending.pop(uid,None)
                    if mid:
                        try:self.api.call("editMessageReplyMarkup",chat_id=chat,message_id=mid,reply_markup={"inline_keyboard":[]})
                        except APIError:pass
                    return self.movie_office(chat,uid,"Bekor qilindi.")
                page,code,selected_page,confirm_code,nonce=movie_match.groups()
                if page is not None:return self.delete_panel(chat,uid,int(page),mid)
                if code is not None:
                    self.office_users.add(uid)
                    return self.delete_select(chat,uid,code,int(selected_page),mid)
                mode,value=self.pending.get(uid,("",None))
                if mode!="delete_confirm" or not isinstance(value,tuple) or value[:2]!=(confirm_code,nonce):
                    return self.delete_panel(chat,uid,mid=mid,notice="Kinoni qayta tanlang.")
                self.pending.pop(uid,None)
                notice=self.delete_with_archive(confirm_code)
                return self.delete_panel(chat,uid,value[2],mid,notice)
            support_match=re.fullmatch(r"(tickets|ticket|answer):([0-9]{1,12})",data)
            if support_match:
                try:self.api.call("answerCallbackQuery",callback_query_id=callback["id"])
                except APIError:pass
                if uid not in self.admins or uid!=chat:return
                action,num=support_match.group(1),int(support_match.group(2))
                if action=="tickets":return self.ticket_panel(chat,uid,page=num,mid=msg.get("message_id"))
                if action=="ticket":return self.ticket_panel(chat,uid,ticket=num,mid=msg.get("message_id"))
                row=self.catalog.ticket(num)
                if not row or row["status"]!="open":return self.ticket_panel(chat,uid,mid=msg.get("message_id"))
                self.office_users.add(uid)
                return self.prompt(uid,chat,"reply",f"✍️ #{num} — javob yozing.",num)
            match=re.fullmatch(r"(approve|reject|rework):([a-f0-9-]{36})",data)
            ok=False
            if uid in self.admins and uid==chat and match and self.auto_trailer:
                action=match.group(1)
                ok=self.auto_trailer.rework(match.group(2),uid) if action=="rework" else self.auto_trailer.approval_action(match.group(2),uid,action=="approve")
            try:self.api.call("answerCallbackQuery",callback_query_id=callback["id"],
                text={"approve":"✅ Tasdiqlandi","reject":"⏹ Bekor qilindi","rework":"🔄 Qayta ishlanmoqda"}.get(match.group(1),"") if ok else "Bu amal mavjud emas yoki bajarilgan.")
            except APIError:pass
            if ok and match:
                if match.group(1) in ("rework","reject"):
                    self.remove_ui_message(chat,msg.get("message_id"))
                else:
                    try:self.api.call("editMessageReplyMarkup",chat_id=chat,message_id=msg["message_id"],reply_markup={"inline_keyboard":[]})
                    except APIError:pass
            return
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
                    return self.prompt(uid,chat,"reply",f"✍️ #{ticket} — javob yozing.",ticket)
                return self.office(chat,uid,"Murojaat topilmadi yoki unga javob berilgan.")
            if admin and re.fullmatch(r"preview_[0-9]{5,8}",arg):
                if self.auto_trailer and self.auto_trailer.preview_again(arg[8:],uid):return
                return self.office(chat,uid,"Tasdiqlanishi kutilayotgan treyler topilmadi.")
            if admin and re.fullmatch(r"(retry|cancel)_[0-9]{5,8}",arg):
                action,code=arg.split("_",1)
                if not self.auto_trailer:return self.office(chat,uid,"Treyler xizmati sozlanmagan.")
                ok=self.auto_trailer.retry(code) if action=="retry" else self.auto_trailer.cancel(code)
                return self.office(chat,uid,("✅ Savatga qaytarildi." if action=="retry" else "✅ Treyler bekor qilindi.") if ok else "Amal mavjud emas.")
            if admin and re.fullmatch(r"film_[0-9]{5,8}",arg):
                code=arg[5:]
                item=self.catalog.get(code)
                if not item or item["metadata_state"]!="pending":
                    return self.office(chat,uid,"Tahrirlanadigan kino topilmadi.")
                self.office_users.add(uid)
                return self.prompt(uid,chat,"film_metadata",
                    f"Nom | janr shaklida yuboring.\n{', '.join(GENRES)}",code)
            if CODE.fullmatch(arg):
                if not self.check_channel(uid,chat):
                    return
                return self.show(chat,arg)
            return self.welcome(chat,uid)
        if txt.startswith("/"):
            return self.home(chat,uid,"Faqat /start buyrug‘i mavjud.")
        if txt=="⚙️ Admin ofis" and admin:
            self.pending.pop(uid,None)
            return self.office(chat,uid)
        if txt in {_Q_MENU,_Q_DETAIL} and admin and uid==chat and uid in self.office_users:
            return self.qaravul_panel(chat,uid,txt==_Q_DETAIL)
        if txt=="🏠 Bosh menyu":
            self.pending.pop(uid,None)
            return self.home(chat,uid)
        if txt=="❌ Bekor qilish":
            if admin and self.new_draft(uid) and self.pending.get(uid,("",""))[0] in ("new_flow",""):self.save_draft(uid,{})
            self.pending.pop(uid,None)
            return self.office(chat,uid,"Bekor qilindi.") if admin and uid in self.office_users else self.home(chat,uid,"Bekor qilindi.")
        mode,value=self.pending.get(uid,("",""))
        if admin and not mode and self.new_draft(uid) and (msg.get("video") or msg.get("document") or txt in GENRES or txt in LANGUAGES or txt in RELEASE_TYPES or txt=="⚡ Avtomatik treyler"):
            self.office_users.add(uid);mode="new_flow"
        if admin and uid==chat and not mode and not self.new_draft(uid) and self.auto_trailer:
            kind,media=self.video_media(msg)
            if media:
                previous=self.catalog.duplicate(media)
                if previous:return self.say(chat,f"Avval qo‘shilgan. Kodi: {previous['code']}")
                from movie_metadata import clean
                hint=(msg.get("caption") or media.get("file_name") or "")[:200]
                name,sep,genre_hint=hint.partition("|")
                manual_genre=next((g for g in GENRES if g.casefold()==genre_hint.strip().casefold()),"") if sep else ""
                title,year=clean(name if manual_genre else hint)
                code=self.catalog.add(title or "Nomi aniqlanmoqda",kind,media["file_id"])
                self.catalog.set_unique(code,media)
                self.catalog.update_metadata(code,title or "Nomi aniqlanmoqda",year,manual_genre,"manual" if title and manual_genre else "pending")
                try:self.auto_trailer.queue(code,media,chat,hint=hint,archive=self.catalog.setting("archive_channel"),auto_publish=True)
                except Exception:
                    self.catalog.delete(code)
                    return self.say(chat,"⚠️ Kinoni qayta yuboring.")
                return self.office(chat,uid,f"✅ Kino avtomatik montaj savatiga qo‘shildi: {code}")
        if admin and uid in self.office_users:
            if txt=="🎬 Kino qo‘shish":
                return self.movie_office(chat,uid)
            if txt=="⬅️ Admin ofis":
                self.pending.pop(uid,None)
                return self.office(chat,uid)
            if txt=="➕ Kino qo‘shish":
                return self.draft_prompt(chat,uid,self.new_draft(uid) or {"stage":"title"})
            if txt in {"🛒 Savat","🛠 Navbat"}:
                self.pending.pop(uid,None)
                if not self.auto_trailer:return self.office(chat,uid,"Savat mavjud emas.")
                return self.auto_trailer.list_jobs(chat)
            if txt in {"💬 Murojaatlar","✍️ Murojaatga javob"}:
                return self.ticket_panel(chat,uid)
            if mode=="film_metadata":
                parts=[p.strip() for p in txt.split("|")]
                if len(parts)==2:parts=[parts[0],"0",parts[1]]
                if len(parts)!=3 or not parts[0] or len(parts[0])>200 or not parts[1].isdigit() or (int(parts[1])!=0 and not 1880<=int(parts[1])<=2040):
                    return self.say(chat,"Nom | janr shaklida yuboring.")
                genres=[g.strip().casefold() for g in parts[2].split(",")]
                if genres!=["-"] and (not genres or any(g not in {x.casefold() for x in GENRES} for g in genres)):
                    return self.say(chat,"Janrlar: "+", ".join(GENRES)+". Mos kelmasa, «-» belgisini yuboring.")
                if not self.auto_trailer or not self.auto_trailer.correct(value,parts[0],int(parts[1]),", ".join(g for g in GENRES if g.casefold() in genres)):
                    return self.office(chat,uid,"Tahrirlanadigan kino topilmadi.")
                self.pending.pop(uid,None)
                return self.office(chat,uid,"✅ Savatga qo‘shildi.")
            if txt=="📊 Statistika":
                u,m,v=self.catalog.stats()
                return self.office(chat,uid,f"📊 Foydalanuvchilar: {u}\nKinolar: {m}\nYuborishlar: {v}\nOchiq murojaatlar: {self.catalog.open_tickets()}")
            if txt=="📁 Kino arxivi":
                arc=self.catalog.setting("archive_channel") or "Sozlanmagan"
                return self.menu_message(chat,f"📁 Arxiv: {arc}\nOxirgi kinolar:\n"+"\n".join(f"{r['code']} — {r['title']}" for r in self.catalog.latest()),reply_markup=admin_menu())
            if txt=="⚙️ Majburiy kanal":
                sub=self.catalog.setting("subscribe_channel") or "Sozlanmagan"
                return self.prompt(uid,chat,"channel",f"📢 Kanal: {sub}\n@kanal yoki -100... | https://t.me/+... yuboring.\nO‘chirish: off")
            if txt=="🛡 Xatolar":
                self.pending.pop(uid,None)
                return self.error_panel(chat,uid)
            if txt=="✏️ Tahrirlash":
                return self.edit_panel(chat,uid)
            if mode in ("edit_title","edit_language","edit_genre"):
                return self.edit_value(chat,uid,mode,value,txt)
            if mode=="edit_file":
                return self.edit_media(chat,uid,value,msg)
            if mode=="edit_list":
                if txt not in ("🗑 Kino o‘chirish","➕ Qism qo‘shish","📢 Ommaviy xabar"):
                    return self.say(chat,"Ro‘yxatdan tanlang.")
            if txt=="🗑 Kino o‘chirish":
                return self.delete_panel(chat,uid)
            if txt=="➕ Qism qo‘shish":
                return self.series_panel(chat,uid)
            if mode=="series_upload":
                return self.upload_episode(chat,uid,value,msg)
            if mode=="series_list":
                return self.say(chat,"Serialni ro‘yxatdan tanlang.")
            prompts={
                "📢 Ommaviy xabar":("broadcast","Xabar yozing."),
            }
            if txt in prompts:
                a,b=prompts[txt]
                return self.prompt(uid,chat,a,b)
            if mode=="new_flow":
                return self.handle_new_movie(uid,chat,msg,txt)
            if txt=="✅ Tasdiqlash":
                self.pending.pop(uid,None)
                if mode=="broadcast_confirm":
                    self.office(chat,uid,"📢 Xabar tasdiqlandi.")
                    return self.broadcast(chat,value)
                return self.office(chat,uid,"Tasdiqlanadigan amal yo‘q.")
            if mode=="channel":
                if txt.startswith("https://t.me/") and not txt.startswith("https://t.me/+"):
                    txt="@"+txt.rstrip("/").split("/")[-1]
                self.pending.pop(uid,None)
                return self.admin_channel(chat,txt)
            if mode=="ticket":
                if not txt.isdigit():
                    return self.say(chat,"Murojaat raqamini yuboring.")
                row=self.catalog.ticket(int(txt))
                if not row or row["status"]!="open":
                    return self.say(chat,"Ochiq murojaat topilmadi.")
                return self.prompt(uid,chat,"reply",f"✍️ Murojaat #{txt} uchun javob yozing.",int(txt))
            if mode=="reply":
                if not txt or len(txt)>3000:
                    return self.say(chat,"Javob yozing (3000 belgigacha).")
                row=self.catalog.ticket(value)
                if not row or row["status"]!="open":
                    self.pending.pop(uid,None)
                    return self.office(chat,uid,"Murojaat yopilgan yoki topilmadi.")
                try:
                    self.say(row["user_id"],f"💬 KinoZoneQR administratori javobi • #{value}\n\n{txt}")
                except APIError:
                    return self.say(chat,"Javob yetkazilmadi. Qayta urinib ko‘ring.")
                self.catalog.finish_ticket(value,"answered")
                self.pending.pop(uid,None)
                try:
                    self.say(self.catalog.setting("archive_channel"),f"✅ JAVOB • #{value}\n\n{txt}")
                except APIError:
                    LOG.warning("Support reply archive unavailable")
                self.office(chat,uid,"✅ Javob yuborildi.")
                remaining=self.catalog.pending_tickets()
                next_id=next((r["id"] for r in remaining if r["id"]>value),None)
                return self.ticket_panel(chat,uid,ticket=next_id)
            if mode=="broadcast":
                if not txt or len(txt)>3500:
                    return self.say(chat,"Xabar yozing (3500 belgigacha).")
                self.pending[uid]=("broadcast_confirm",txt)
                return self.menu_message(chat,"📢 Ommaviy xabar:\n"+txt,reply_markup=keyboard([["✅ Tasdiqlash","❌ Bekor qilish"]]))
            if mode in {"delete_list","delete_confirm"}:
                return self.say(chat,"Ro‘yxatdan tanlang.")
            if mode=="broadcast_confirm":
                return self.say(chat,"Tasdiqlang yoki bekor qiling.")
            if msg.get("video") or msg.get("document"):
                return self.office(chat,uid,"Kino qo‘shishni tanlang.")
        if txt in {"2. 📸 Instagram","📸 Instagram"}:
            return self.menu_message(chat,"📸 KinoZoneQR",reply_markup={"inline_keyboard":[[{"text":"Instagram","url":INSTAGRAM}]]})
        if txt in {"3. 💬 Yordam","💬 Yordam"}:
            self.office_users.discard(uid)
            return self.prompt(uid,chat,"support","Xabar yozing.")
        if mode=="support":
            self.pending.pop(uid,None)
            return self.support(uid,chat,txt)
        if not self.check_channel(uid,chat):
            return
        if txt in {"1. 🔎 Kino kodi","1. 🔎 Kino kodi orqali izlash","🔎 Kino kodi"}:
            return self.menu_message(chat,"Kino kodini yuboring.")
        if CODE.fullmatch(txt):
            return self.show(chat,txt)
        return self.home(chat,uid,"Kino kodini yuboring.")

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
    from auto_trailer import AutoTrailer, configured
    if configured():
        bot.auto_trailer=AutoTrailer(bot,post_text)
        bot.auto_trailer.start()
    else:
        LOG.warning("Automatic Instagram trailers not configured")
    if os.getenv("UPLOAD_POST_API_KEY", "").strip() and os.getenv("INSTAGRAM_COMMENTS_ENABLED", "1") != "0":
        from instagram_comments import InstagramComments
        bot.instagram_comments = InstagramComments(bot)
        bot.instagram_comments.start()
    LOG.info("Bot started: @%s", me.get("username"))
    if os.getenv("PAIR_SYNC_SECRET"):bot.setup_pair()
    offset = 0
    while True:
        try:
            updates = api.call("getUpdates", timeout=25, offset=offset, allowed_updates=["message","callback_query","my_chat_member"])
            q_pulse()
        except APIError as exc:
            # APIError text here is intentionally constructed by Telegram.call.
            match=re.search(r"(?:HTTP |Telegram API: )(\d{3})",str(exc))
            q_fail("Telegram polling","HTTP "+match.group(1) if match else "CONNECTION_ERROR",evidence="5 soniyadan keyin qayta ulanish")
            LOG.warning("%s; 5 seconds retry", exc)
            time.sleep(5)
            continue
        for update in updates:
            try:
                bot.handle(update)
                q_recovered("Bot",evidence="Keyingi Telegram yangilanishi muvaffaqiyatli")
            except Exception as exc:
                LOG.error("Update %s failed: %s", update.get("update_id"), type(exc).__name__)
                bot.report_error("Bot",exc)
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
