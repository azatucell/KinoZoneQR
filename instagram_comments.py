"""Bounded Instagram replies, insult alerts and explicit advertising moderation."""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
from auto_trailer import upload_api

LOG = logging.getLogger("kinozoneqr.comments")
PATH = "/api/uploadposts/"
OWN = "kinozoneqr"
POLL = 120
MAX_REPLIES = 5
MAX_ALERTS = 10
MAX_DAILY_REPLIES = 30

# Criticism and service complaints are not insults.
ABUSE = r"\b(?:ahmoq\w*|axmoq\w*|haromi\w*|la['ʻ]?nati\w*|itvachcha\w*|eshshak|dalbayob\w*|suka|blyat\w*|xuy\w*|pidor\w*|gandon\w*|idiot\w*|тупиц\w*|идиот\w*|дебил\w*|мудак\w*|сука|хуй\w*|пизд\w*|ебан\w*|ёбан\w*|бля\w*|пидор\w*|ахмоқ\w*|ҳароми\w*|ақымақ\w*)\b|🖕"
COMPLAINT = r"\b(?:yomon|rasvo|sifatsiz|aldov|yolg['ʻ]?on|ishlamay\w*|topilmay\w*|topolmad\w*|ochilmay\w*|chiqmay\w*|bo['ʻ]?lmayapti|нету|обман\w*|плох\w*|не\s+(?:работает|открывается|наш[её]л|нашла|могу)|жаман|ашылмай\w*|істемей\w*|ишлама\w*|ёмон)\b|👎"
LINK = r"(?:https?://|www\.|t\.me/|telegram\.me/|wa\.me/|@[a-z0-9_.]+)"
PROMOTION = r"\b(?:obuna bo['ʻ]?l\w*|kanalimizga|kanalimga|profilimga|profilimizga|bizning kanal|mening kanal|reklama uchun|buyurtma bering|sotib oling|sotaman|sotiladi|chegirma\w*|promo\s*kod\w*|promokod\w*|pul ishlash|daromad ol\w*|stavka\w*|kazino|казино|заработок|заработай\w*|подпиш\w*|закаж\w*|купите|скидк\w*|промокод\w*|продам|жазылыңыз|арнама)\b"
STRONG_PROMOTION = r"\b(?:reklama uchun (?:yoz\w*|murojaat\w*)|(?:tez|oson|kafolatli) pul ishlash|(?:kuniga|har kuni) \d+\s*(?:\$|dollar|so['ʻ]?m)|(?:1xbet|mostbet|melbet|pin-up)\b|гарантированный заработок|заработай \d+|продам\s+(?:аккаунт|товар))"
CODE = r"\b(?:kod\w*|код\w*|коди|code)\b"
WHERE = r"\b(?:qayer\w*|qaydan|qanaqa ol\w*|qanday (?:ko['ʻ]?r\w*|yukla\w*|top\w*)|qayerdan|ссылка|где|как (?:найти|смотреть|посмотреть|скачать)|қайда\w*|қалай (?:көру|табу)|қаер\w*|хавола|havola|link|silka)\b"
TITLE = r"\b(?:nomi|nima nom\w*|qanaqa kino|qaysi kino|название|как называется|что за фильм|аты қандай|қандай кино|номи|қанақа кино)\b"
PRAISE = r"\b(?:rahmat|raxmat|zo['ʻ]?r|zur|ajoyib|super|klass|gap yo['ʻ]?q|maza|chiroyli|yaxshi|спасибо|класс\w*|супер|отлично|круто|рахмет|керемет|жақсы|раҳмат|зўр)\b"

def normalize(text):
    return str(text or "").casefold().translate(str.maketrans({"’":"'","‘":"'","ʻ":"'","ʼ":"'","`":"'"}))

def is_advertisement(s):
    # A link, a mention, or a question about ads is not evidence of solicitation.
    if re.search(r"\?|\b(?:reklama qilmang|reklama tarqatmang|reklama emas|не рекламируйте|не реклама)\b",s):
        return False
    return bool(re.search(STRONG_PROMOTION,s) or (re.search(PROMOTION,s) and re.search(LINK,s)))

def classify(text, item):
    """Only insults alert admin; clear ads are moderated; uncertain text is ignored."""
    s = normalize(text)
    if is_advertisement(s):
        return "spam", ""
    if re.search(ABUSE,s):
        return "abuse", ""
    if re.search(COMPLAINT,s):
        return "reply", "Noqulaylik uchun uzr. Telegramda @kinozoneqrbot orqali Yordam bo‘limiga yozing."

    if not s.strip() or re.fullmatch(r"\s*(?:@[\w.]+\s*)+",s):
        return "ignored", ""
    if re.search(r"https?://|t\.me/|www\.",s):
        return "ignored", ""
    lang = "kk" if re.search(r"[әғқңөүұі]|\b(?:рахмет|керемет)\b",s) else "ru" if re.search(r"\b(?:код|где|что|как|спасибо|название|ссылка|класс|супер|отлично|круто)\b",s) else "uz"
    code = str(item["code"]) if item else ""
    title = str(item["title"]) if item else ""
    if re.search(CODE,s) or re.search(WHERE,s):
        if not code:
            return "ignored", ""
        replies = {
            "uz": f"🎬 Kino kodi: {code}. Telegramda @kinozoneqrbot ni ochib, kodni yuboring.",
            "ru": f"🎬 Код фильма: {code}. Откройте @kinozoneqrbot в Telegram и отправьте код.",
            "kk": f"🎬 Кино коды: {code}. Telegram-дағы @kinozoneqrbot ботына кодты жіберіңіз.",
        }
        return "reply", replies[lang]
    if re.search(TITLE,s):
        if not item:
            return "ignored", ""
        return "reply", {"uz":f"🎬 Kino nomi: {title}. Kodi: {code}.","ru":f"🎬 Название: {title}. Код: {code}.","kk":f"🎬 Кино атауы: {title}. Коды: {code}."}[lang]
    if (re.search(PRAISE,s) and not re.search(r"\?|\b(?:emas|lekin|ammo|но|не|бірақ|емес)\b",s)) or re.fullmatch(r"[\s❤❤️🔥👏😍👍🥰🤩💯😂🤣✨🙌]+",s):
        return "reply", {"uz":"Rahmat! Yoqganidan xursandmiz. 🍿","ru":"Спасибо! Рады, что вам понравилось. 🍿","kk":"Рақмет! Ұнағанына қуаныштымыз. 🍿"}[lang]
    return "ignored", ""

def post_key(url):
    p = urllib.parse.urlparse(str(url or ""))
    m = re.fullmatch(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)/?",p.path)
    return m.group(1) if p.scheme == "https" and p.hostname in ("instagram.com","www.instagram.com") and m else ""

def author(comment):
    user = comment.get("user") or comment.get("from") or {}
    return str((user.get("username") if isinstance(user,dict) else user) or comment.get("username") or "").lstrip("@").casefold()

class CommentAPIError(RuntimeError):
    pass

class InstagramComments:
    def __init__(self,bot,api=upload_api):
        self.bot=bot
        self.catalog=bot.catalog
        self.api=api
        self.media_cursor=None
        self.cooldown=0
        self.profile=os.getenv("UPLOAD_POST_USER","default")
        with self.catalog.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS instagram_comments (
                id TEXT PRIMARY KEY, post_id TEXT NOT NULL, state TEXT NOT NULL,
                updated INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS instagram_comments_rate ON instagram_comments(state,updated)")
            db.execute("""CREATE TABLE IF NOT EXISTS instagram_comment_media (
                id TEXT PRIMARY KEY, caption TEXT NOT NULL, permalink TEXT NOT NULL,
                scanned INTEGER NOT NULL DEFAULT 0, cursor TEXT NOT NULL DEFAULT '')""")

    def start(self):
        threading.Thread(target=self.run,name="instagram-comments",daemon=True).start()

    def request(self,edge,**params):
        try:
            result=self.api(PATH+edge+"?"+urllib.parse.urlencode({"platform":"instagram","user":self.profile,**params}),timeout=25)
        except urllib.error.HTTPError as exc:
            if exc.code in (401,403,429) or exc.code>=500:self.backoff(exc)
            raise
        if not isinstance(result,dict) or result.get("success") is not True:
            raise CommentAPIError("Instagram request not confirmed")
        return result

    def backoff(self,exc):
        delay=3600 if exc.code in (401,403) else 300
        if exc.code==429:
            try: delay=max(300,int(exc.headers.get("Retry-After","3600")))
            except (ValueError,AttributeError):delay=3600
        self.cooldown=max(self.cooldown,time.time()+delay)

    def refresh(self):
        data=self.request("media",limit=100)
        pages=[data]
        pagination=data.get("pagination") or {}
        if pagination.get("has_more") and pagination.get("next_cursor"):
            cursor=self.media_cursor or pagination["next_cursor"]
            extra=self.request("media",limit=100,cursor=cursor)
            pages.append(extra)
            p=extra.get("pagination") or {}
            self.media_cursor=p.get("next_cursor") if p.get("has_more") else None
        with self.catalog.db() as db:
            for page in pages:
                for m in page.get("media",[]):
                    pid=str(m.get("id") or "")
                    url=str(m.get("permalink") or "")
                    if pid and post_key(url):
                        db.execute("""INSERT INTO instagram_comment_media(id,caption,permalink) VALUES(?,?,?)
                         ON CONFLICT(id) DO UPDATE SET caption=excluded.caption,permalink=excluded.permalink""",
                         (pid,str(m.get("caption") or "")[:5000],url))

    def movie(self,post):
        key=post_key(post["permalink"])
        with self.catalog.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trailer_jobs'").fetchone():
                for row in db.execute("SELECT code,detail FROM trailer_jobs WHERE state='published'"):
                    if key and post_key(row["detail"])==key:
                        return self.catalog.get(row["code"])
        match=re.search(r"(?im)\b(?:kino kodi|кино коди|код фильма)\s*[:：]\s*(\d{3,10})\b",post["caption"])
        return self.catalog.get(match.group(1)) if match else None

    def known(self,cid):
        with self.catalog.db() as db:
            return db.execute("SELECT state FROM instagram_comments WHERE id=?",(cid,)).fetchone()

    def claim(self,cid,pid,state):
        with self.catalog.db() as db:
            return bool(db.execute("INSERT OR IGNORE INTO instagram_comments VALUES(?,?,?,?)",(cid,pid,state,int(time.time()))).rowcount)

    def mark(self,cid,state):
        with self.catalog.db() as db:
            db.execute("UPDATE instagram_comments SET state=?,updated=? WHERE id=?",(state,int(time.time()),cid))

    def reply(self,cid,message):
        body=json.dumps({"platform":"instagram","user":self.profile,"comment_id":cid,"message":message},ensure_ascii=False).encode()
        try:
            data=self.api(PATH+"comments/public-reply",body,{"Content-Type":"application/json"},timeout=25)
        except urllib.error.HTTPError as exc:
            self.backoff(exc)
            raise
        if not isinstance(data,dict) or data.get("success") is not True or not data.get("id"):
            raise CommentAPIError("Public reply not confirmed")

    def post_action(self,edge,**params):
        body=json.dumps({"platform":"instagram","user":self.profile,**params},ensure_ascii=False).encode()
        try:
            result=self.api(PATH+edge,body,{"Content-Type":"application/json"},timeout=25)
        except urllib.error.HTTPError as exc:
            self.backoff(exc)
            raise
        if not isinstance(result,dict) or result.get("success") is not True:
            raise CommentAPIError("Moderation not confirmed")
        return result

    def warn_ad(self,pid,name,text):
        if not re.fullmatch(r"[a-z0-9_.]{1,30}",name):
            raise CommentAPIError("Invalid Instagram username")
        s=normalize(text)
        msg="Iltimos, izohlarda reklama tarqatmang."
        if re.search(r"[әғқңөүұі]",s):msg="Пікірлерде жарнама таратпауыңызды сұраймыз."
        elif re.search(r"\b(?:подпиш\w*|заработ\w*|закаж\w*|продам|скидк\w*|купите)\b",s):msg="Пожалуйста, не размещайте рекламу в комментариях."
        # A separate comment in the same thread stays visible when spam is deleted.
        result=self.post_action("comments/create",post_id=pid,message=f"@{name}, {msg}")
        if not result.get("id"):raise CommentAPIError("Warning not confirmed")

    def delete_ad(self,cid):
        self.post_action("comments/delete",comment_id=cid)

    def alert_abuse(self,post,name,text,item):
        context=f"🎬 {item['title']} · {item['code']}\n" if item else ""
        notice=f"⚠️ Instagramda haqoratli izoh\n\n{context}👤 @{name[:80]}\n💬 {text[:2000]}\n\n{post['permalink']}"
        delivered=False
        for admin in self.bot.admins:
            try:
                self.bot.say(admin,notice,disable_web_page_preview=True)
                delivered=True
            except Exception as exc:
                self.bot.report_error("Instagram izohlari",exc)
        return delivered

    def process(self,post,comment,item,budget):
        cid=str(comment.get("id") or "")
        name=author(comment)
        if not cid:return True
        known=self.known(cid)
        if known and known["state"]!="spam_warned":return True
        pid=post["id"]
        if not name or name==OWN or comment.get("is_owned_by_me"):
            self.claim(cid,pid,"ignored")
            return True
        text=str(comment.get("text") or "")
        action,message=classify(text,item)
        if known and action!="spam":
            self.mark(cid,"spam_changed")
            return True
        if action=="spam":
            # A warning must be acknowledged before permanently deleting the ad.
            if not known:
                if budget["reply"]<=0:return False
                abusive=bool(re.search(ABUSE,normalize(text)))
                if abusive and budget["alert"]<=0:return False
                if not self.claim(cid,pid,"spam_warning_sending"):return True
                budget["reply"]-=1
                if abusive:
                    budget["alert"]-=1
                    self.alert_abuse(post,name,text,item)
                try:
                    self.warn_ad(pid,name,text)
                except Exception as exc:
                    self.mark(cid,"spam_warning_uncertain")
                    self.bot.report_error("Instagram izohlari",exc)
                    raise
                self.mark(cid,"spam_warned")
            try:
                self.delete_ad(cid)
            except Exception as exc:
                # The original ID can be rechecked on the next poll; no new warning.
                self.bot.report_error("Instagram izohlari",exc)
                raise
            self.mark(cid,"spam_deleted")
            return True
        if action=="ignored":
            self.claim(cid,pid,"ignored")
            return True
        if action=="reply":
            if budget["reply"]<=0:
                return False
            # Verify existing replies first, including manual replies from the owner.
            replies=self.request("comments",post_id=pid,comment_id=cid,limit=50)
            existing=replies.get("comments",replies.get("replies"))
            if not isinstance(existing,list):raise CommentAPIError("Replies were not returned")
            if any(author(r)==OWN or r.get("is_owned_by_me") for r in existing) or (replies.get("pagination") or {}).get("has_next"):
                self.claim(cid,pid,"already_replied")
                return True
            if not self.claim(cid,pid,"sending"):
                return True
            budget["reply"]-=1
            try:
                self.reply(cid,message)
            except Exception as exc:
                # An uncertain POST must never be repeated automatically.
                self.mark(cid,"uncertain")
                self.bot.report_error("Instagram izohlari",exc)
                raise
            self.mark(cid,"replied")
            return True
        if action!="abuse":
            self.claim(cid,pid,"ignored")
            return True
        if budget["alert"]<=0:return False
        if not self.claim(cid,pid,"alerting"):return True
        budget["alert"]-=1
        delivered=self.alert_abuse(post,name,text,item)
        self.mark(cid,"alerted" if delivered else "alert_failed")
        return True

    def tick(self):
        self.refresh()
        healthy=True
        now=int(time.time())
        with self.catalog.db() as db:
            recent=db.execute("SELECT count(*) FROM instagram_comments WHERE state IN ('sending','replied','uncertain','spam_warning_sending','spam_warning_uncertain','spam_warned','spam_deleted','spam_changed') AND updated>?",(now-86400,)).fetchone()[0]
            posts=db.execute("SELECT * FROM instagram_comment_media ORDER BY scanned,id LIMIT 5").fetchall()
        budget={"reply":max(0,min(MAX_REPLIES,MAX_DAILY_REPLIES-recent)),"alert":MAX_ALERTS}
        for post in posts:
            params={"post_id":post["id"],"limit":50}
            # Each visit reads the newest page and one older page if available.
            try:
                data=self.request("comments",**params)
            except urllib.error.HTTPError as exc:
                if exc.code not in (400,404):raise
                healthy=False
                self.bot.report_error("Instagram izohlari",exc)
                with self.catalog.db() as db:
                    db.execute("UPDATE instagram_comment_media SET scanned=?,cursor='' WHERE id=?",(now,post["id"]))
                continue
            pages=[data]
            if post["cursor"]:
                try:pages.append(self.request("comments",**params,after=post["cursor"]))
                except urllib.error.HTTPError as exc:
                    if exc.code!=400:raise
                    healthy=False
            item=self.movie(post)
            complete=True
            for page in pages:
                for comment in page.get("comments",[]):
                    if not self.process(post,comment,item,budget):complete=False
            last=pages[-1].get("pagination") or {}
            cursor=(last.get("next_cursor") or "") if last.get("has_next") else ""
            with self.catalog.db() as db:
                db.execute("UPDATE instagram_comment_media SET scanned=?,cursor=? WHERE id=?",(now,cursor if complete else post["cursor"],post["id"]))
        return healthy and bool(posts)

    def run(self):
        LOG.info("Instagram comments monitor started")
        while True:
            try:
                if time.time()>=self.cooldown:
                    if self.tick():
                        from qaravul import recovered
                        recovered("Instagram izohlari",evidence="Izohlar API muvaffaqiyatli tekshirildi")
            except Exception as exc:
                LOG.warning("Instagram comments check failed: %s",type(exc).__name__)
                self.bot.report_error("Instagram izohlari",exc)
            time.sleep(POLL)

