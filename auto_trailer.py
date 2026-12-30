"""One-at-a-time automatic trailer jobs: durable queue, no duplicate submissions."""
import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from movie_metadata import identify

LOG=logging.getLogger("kinozoneqr.auto_trailer")
BASE="https://api.upload-post.com"


def configured():
    return all(os.getenv(k,"").strip() for k in ("API_ID","API_HASH","BOT_TOKEN","UPLOAD_POST_API_KEY"))


def probe(path):
    return json.loads(subprocess.check_output(["ffprobe","-v","error","-show_format","-show_streams","-of","json",str(path)],timeout=60))


def render(source, output, code, tmp):
    """Select six spaced, non-ending excerpts, preserving the supplied picture and audio."""
    info=probe(source)
    duration=float(info["format"]["duration"])
    if duration<4 or not any(s.get("codec_type")=="video" for s in info["streams"]):
        raise ValueError("Video yaroqsiz.")
    audio=any(s.get("codec_type")=="audio" for s in info["streams"])
    logo=Path(tmp)/"logo.jpg"
    logo.write_bytes(base64.b64decode(Path(__file__).with_name("logo.b64").read_text()))
    length=min(5.5,duration/7)
    count=6 if duration>=30 else max(1,min(6,int(duration//5)))
    if count==1: length=min(5.5,duration)
    starts=[max(0,min(duration-length,duration*(0.12+i*0.12))) for i in range(count)]
    segments=[]
    for i,start in enumerate(starts):
        part=Path(tmp)/f"part{i}.mp4"
        graph=(" [0:v]scale=720:850:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               "pad=720:1280:(ow-iw)/2:180+(850-ih)/2:color=0x101827,setsar=1,fps=30[v];"
               "[1:v]scale=190:190[logo];[v][logo]overlay=(W-w)/2:1035,"
               f"drawtext=fontcolor=white:fontsize=50:text='KINO KODI {code}':x=(w-tw)/2:y=95[out]").strip()
        args=["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-y","-threads","2","-ss",str(start),"-i",str(source),
              "-i",str(logo)]
        if not audio: args.extend(["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"])
        args.extend(["-t",str(length),"-filter_complex_threads","1","-filter_complex",graph,
                     "-map","[out]","-map","0:a:0" if audio else "2:a:0","-c:v","libx264","-preset","veryfast",
                     "-crf","25","-maxrate","1600k","-bufsize","3200k","-threads","2","-pix_fmt","yuv420p",
                     "-c:a","aac","-ar","48000","-ac","2","-b:a","96k",str(part)])
        subprocess.run(args,check=True,timeout=180,capture_output=True)
        segments.append(part)
    manifest=Path(tmp)/"segments.txt"
    manifest.write_text("".join(f"file '{p.name}'\n" for p in segments))
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","concat","-safe","1","-i",str(manifest),
                    "-c","copy","-movflags","+faststart",str(output)],check=True,timeout=60,capture_output=True)
    if not output.exists() or not 1000<output.stat().st_size<25*1024*1024:
        raise ValueError("Treyler hajmi yaroqsiz.")


async def download_large(file_id, dest, size):
    from pyrogram import Client
    async with Client("kino-mtproto",api_id=int(os.environ["API_ID"]),api_hash=os.environ["API_HASH"],
                      bot_token=os.environ["BOT_TOKEN"],in_memory=True,no_updates=True) as app:
        async def progress(current,total):
            if shutil.disk_usage(dest.parent).free<180*1024*1024:
                app.stop_transmission()
        result=await app.download_media(file_id,file_name=str(dest),progress=progress)
        if not result or not dest.is_file() or (size and dest.stat().st_size!=size):
            raise ValueError("Kino fayli to‘liq yuklanmadi.")


def upload_api(path, data=None, headers=None):
    req=urllib.request.Request(BASE+path,data=data,headers={"Authorization":"Apikey "+os.environ["UPLOAD_POST_API_KEY"],**(headers or {})})
    with urllib.request.urlopen(req,timeout=90) as resp:
        return json.load(resp)


def submit(path, caption, request_id):
    boundary="kino"+uuid.uuid4().hex
    values={"user":"default","platform[]":"instagram","title":caption,"instagram_description":caption,
            "media_type":"REELS","share_to_feed":"true","async_upload":"true","request_id":request_id}
    parts=[f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k,v in values.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="trailer.mp4"\r\nContent-Type: video/mp4\r\n\r\n'.encode())
    parts.append(path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return upload_api("/api/upload",b"".join(parts),{"Content-Type":"multipart/form-data; boundary="+boundary,"X-Request-Id":request_id})


class AutoTrailer:
    def __init__(self, bot, caption):
        self.bot=bot
        self.catalog=bot.catalog
        self.caption=caption
        self.wake=threading.Event()
        with self.catalog.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS trailer_jobs (
                id TEXT PRIMARY KEY, code TEXT NOT NULL, file_id TEXT NOT NULL, file_size INTEGER NOT NULL,
                chat INTEGER NOT NULL, state TEXT NOT NULL, updated INTEGER NOT NULL, detail TEXT DEFAULT '')""")
            columns={r[1] for r in db.execute("PRAGMA table_info(trailer_jobs)")}
            for name,definition in (("filename","TEXT DEFAULT ''"),("hint","TEXT DEFAULT ''"),("archive_chat","TEXT DEFAULT ''"),("archive_message","INTEGER DEFAULT 0")):
                if name not in columns: db.execute(f"ALTER TABLE trailer_jobs ADD COLUMN {name} {definition}")
            db.execute("UPDATE trailer_jobs SET state='queued' WHERE state='rendering'")

    def start(self):
        threading.Thread(target=self.loop,daemon=True,name="auto-trailer").start()

    def queue(self, code, media, chat, hint="",archive="",archive_message=0):
        with self.catalog.db() as db:
            db.execute("INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message) VALUES(?,?,?,?,?,'queued',?,?,?,?,?)",
                       (str(uuid.uuid4()),code,media["file_id"],int(media.get("file_size") or 0),chat,int(time.time()),media.get("file_name",""),hint,archive,archive_message))
        self.wake.set()

    def correct(self,code,title,year,genre):
        with self.catalog.db() as db:
            job=db.execute("SELECT id FROM trailer_jobs WHERE code=? AND state='await_metadata'",(code,)).fetchone()
            if not job: return False
            db.execute("UPDATE movies SET title=?,year=?,genre=?,metadata_state='manual',metadata_source='' WHERE code=?",(title,year,genre,code))
            db.execute("UPDATE trailer_jobs SET state='queued',updated=? WHERE id=?",(int(time.time()),job["id"]))
        self.wake.set()
        return True

    def archive_metadata(self,job,item):
        if job["archive_chat"] and job["archive_message"]:
            try: self.bot.api.call("editMessageCaption",chat_id=job["archive_chat"],message_id=job["archive_message"],
                                  caption="🎬 KINO ARXIVI\n"+self.caption(item))
            except Exception: LOG.warning("Archive metadata update failed")

    def mark(self,job,state,detail=""):
        with self.catalog.db() as db:
            db.execute("UPDATE trailer_jobs SET state=?,updated=?,detail=? WHERE id=?",(state,int(time.time()),detail,job["id"]))

    def notify(self,job,message):
        try: self.bot.say(job["chat"],message)
        except Exception: LOG.warning("Trailer notification failed")

    def result(self,job,data):
        status=data.get("status")
        results=data.get("results") or []
        ig=results.get("instagram",{}) if isinstance(results,dict) else next((x for x in results if x.get("platform")=="instagram"),{})
        if ig.get("success") is True and (status=="completed" or isinstance(results,dict) or ig.get("status")=="completed"):
            url=ig.get("post_url") or ig.get("url") or ""
            if not url.startswith(("https://www.instagram.com/","https://instagram.com/")): url=""
            self.mark(job,"published",url)
            self.notify(job,f"✅ Instagram Reels joylandi!\n🎬 Kino kodi: {job['code']}\n"+(url or "https://instagram.com/kinozoneqr"))
            return True
        if status in {"completed","failed","retryable","rejected","withdrawn","expired","draft","pending_approval"} or (isinstance(results,dict) and ig.get("success") is False):
            self.mark(job,"failed",str(status or "instagram_failed"))
            self.notify(job,f"⚠️ Kino {job['code']}: Instagram joylashni tasdiqlamadi. Avtomatik takrorlanmaydi.")
            return True
        return False

    def poll(self,job):
        try:
            data=upload_api("/api/uploadposts/status?"+urllib.parse.urlencode({"request_id":job["id"]}))
            if self.result(job,data): return
        except Exception: pass
        # Never submit again when the server may have accepted an earlier request.
        if time.time()-job["updated"]>7200:
            self.mark(job,"unknown")
            self.notify(job,f"⚠️ Kino {job['code']}: Instagram natijasi aniqlanmadi. Profilni tekshiring; qayta post qilinmadi.")

    def process(self,job):
        item=self.catalog.get(job["code"])
        if not item or item["payload"]!=job["file_id"]:
            self.mark(job,"cancelled"); return
        self.mark(job,"rendering")
        if not configured():
            self.mark(job,"failed"); self.notify(job,"⚠️ Instagram kalitlari sozlanmagan."); return
        with self.bot.trailer_lock:
            with tempfile.TemporaryDirectory(prefix="kino-auto-",dir=Path(self.catalog.path).resolve().parent) as work:
                tmp=Path(work)
                source=tmp/"source.mp4"; output=tmp/"trailer.mp4"
                size=job["file_size"]
                try:
                    if size and shutil.disk_usage(tmp).free<size+250*1024*1024:
                        raise ValueError("Diskda yetarli joy yo‘q")
                    if size and size<=20*1024*1024:
                        self.bot.api.download_clip(job["file_id"],str(source))
                    else:
                        asyncio.run(asyncio.wait_for(download_large(job["file_id"],source,size),timeout=3600))
                    if item["metadata_state"]=="pending":
                        found=identify(source,probe(source),job["filename"],job["hint"],tmp,self.catalog.path)
                        if not found or not found["genre"]:
                            if found:
                                self.catalog.update_metadata(job["code"],found["title"],found["year"],"","pending",found["source"])
                            self.mark(job,"await_metadata")
                            known=(f"\nTopilgan nom: {found['title']} ({found['year']})" if found else "")
                            try:
                                self.bot.say(job["chat"],f"⚠️ Kino {job['code']}: nomi yoki janri ishonchli aniqlanmadi."+known+"\nInstagramga hali joylanmadi.",
                                    reply_markup={"inline_keyboard":[[{"text":"✏️ Kino ma’lumotini kiritish","url":f"https://t.me/kinozoneqrbot?start=film_{job['code']}"}]]})
                            except Exception: LOG.warning("Metadata correction notification failed")
                            return
                        self.catalog.update_metadata(job["code"],found["title"],found["year"],found["genre"],"verified",found["source"])
                        item=self.catalog.get(job["code"])
                        self.notify(job,"✅ Kino aniqlandi!\n"+self.caption(item))
                    else:
                        item=self.catalog.get(job["code"])
                    if not item:
                        self.mark(job,"cancelled"); return
                    self.archive_metadata(job,item)
                    render(source,output,job["code"],tmp)
                except Exception as exc:
                    self.mark(job,"failed",type(exc).__name__)
                    LOG.warning("Movie trailer preparation failed: %s",type(exc).__name__)
                    self.notify(job,f"⚠️ Kino {job['code']}: treyler tayyorlanmadi. Fayl yoki server diskini tekshiring.")
                    return
                if not self.catalog.get(job["code"]):
                    self.mark(job,"cancelled"); return
                self.mark(job,"posting")
                try:
                    data=submit(output,self.caption(item),job["id"])
                    self.result(job,data)
                except urllib.error.HTTPError as exc:
                    if exc.code in (400,401,403,413,422,429):
                        self.mark(job,"failed",str(exc.code))
                        self.notify(job,f"⚠️ Kino {job['code']}: Instagram joylanmadi (API {exc.code}). Limit yoki sozlamalarni tekshiring.")
                    else: LOG.warning("Upload response uncertain; checking status")
                except Exception: LOG.warning("Upload response uncertain; checking status")

    def loop(self):
        LOG.info("Automatic Instagram trailer worker started")
        while True:
            try:
                with self.catalog.db() as db:
                    jobs=db.execute("SELECT * FROM trailer_jobs WHERE state='posting' ORDER BY updated").fetchall()
                    job=db.execute("SELECT * FROM trailer_jobs WHERE state='queued' ORDER BY updated LIMIT 1").fetchone()
                for waiting in jobs: self.poll(waiting)
                if job: self.process(job)
            except Exception as exc: LOG.warning("Trailer worker: %s",type(exc).__name__)
            self.wake.wait(15); self.wake.clear()
