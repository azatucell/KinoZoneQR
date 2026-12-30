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
import math
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from movie_metadata import identify
from smart_edit import analyze_trailer, SmartEditError

LOG=logging.getLogger("kinozoneqr.auto_trailer")
BASE="https://api.upload-post.com"


def configured():
    return all(os.getenv(k,"").strip() for k in ("API_ID","API_HASH","BOT_TOKEN","UPLOAD_POST_API_KEY"))


def probe(path):
    return json.loads(subprocess.check_output(["ffprobe","-v","error","-show_format","-show_streams","-of","json",str(path)],timeout=60))


STYLE_GENRES={
    "Komediya":("Kulishga tayyormisiz?","Kayfiyatingizni ko‘taradigan kino qidiryapsizmi?","Komediya"),
    "Drama":("Davomi sizni kutmoqda!","Bu voqea qanday yakunlanadi deb o‘ylaysiz?","Drama"),
    "Dahshat":("Oxirigacha ko‘ra olasizmi?","Sirli va qo‘rqinchli voqealar sizga yoqadimi?","DahshatKino"),
    "Jangari":("Haqiqiy harakat boshlandi!","Jangari kinolarni yoqtirasizmi?","JangariKino"),
}

def genre_style(item):
    genre=(item["genre"] or "").split(",")[0].strip() if item and "genre" in item.keys() else ""
    return STYLE_GENRES.get(genre,("Davomi Telegramda!","Keyingi voqeani o‘tkazib yubormang!","Kinolar"))


def instagram_caption(item):
    _,hook,tag=genre_style(item)
    genre=item["genre"] or ""
    title=item["title"]
    language={"uz":"O‘zbekcha","ru":"Русский","kk":"Қазақша"}.get(item["language"],"") if "language" in item.keys() else ""
    return (f"🎬 {title}\n{hook}\n"+(f"🎭 {genre}\n" if genre else "")+(f"🌐 {language}\n" if language else "")+
            f"\n🔑 Kino kodi: {item['code']}\n📲 Telegramda @kinozoneqrbot ni oching va kodni yuboring.\n"
            "🍿 Kinoni birga tomosha qiladigan do‘stingizga ulashing!\n"
            "Yangi kinolar uchun @KinoZoneQr ga obuna bo‘ling.\n\n"
            f"#KinoZoneQr #KinoKod #KinoTavsiyasi #Kino #{tag}")


def font_option():
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf","/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"):
        if Path(p).is_file():return "fontfile="+p+":"
    return "font=Sans Bold:"


def frame_layout(info):
    """Fit display aspect ratio (including rotation/SAR), never crop or stretch."""
    stream=next(x for x in info["streams"] if x.get("codec_type")=="video")
    w,h=int(stream["width"]),int(stream["height"])
    if min(w,h)<=0:raise ValueError("Video o‘lchami noto‘g‘ri")
    try:
        n,d=map(int,(stream.get("sample_aspect_ratio") or "1:1").split(":"))
        sar=n/d if n>0 and d>0 else 1
    except (ValueError,ZeroDivisionError):sar=1
    w*=sar
    rotation=next((side["rotation"] for side in stream.get("side_data_list",[]) if "rotation" in side),stream.get("tags",{}).get("rotate",0))
    try:
        if round(float(rotation)/90)%2:w,h=h,w
    except (ValueError,TypeError):pass
    scale=min(1080/w,1920/h)
    width=max(2,min(1080,round(w*scale/2)*2))
    height=max(2,min(1920,round(h*scale/2)*2))
    top=(1920-height)//2
    # Keep labels clear of the top/bottom Instagram interface. Place outside
    # the image when space permits, otherwise use small translucent labels.
    code_y=max(190,min(550,top-90))
    handle_y=min(1320,top+height+38)
    return width,height,top,code_y,handle_y


def write_brand_text(tmp,code,item=None):
    (Path(tmp)/"brand_code.txt").write_text(f"Kino kodi: {code}",encoding="utf-8")
    (Path(tmp)/"brand_handle.txt").write_text("@KinoZoneQr",encoding="utf-8")
    (Path(tmp)/"brand_hook.txt").write_text("To‘liq kino: @kinozoneqrbot",encoding="utf-8")


def picture_filter(info):
    width,height,top,_,_=frame_layout(info)
    return (f"scale={width}:{height}:flags=lanczos,setsar=1,"
            f"pad=1080:1920:(ow-iw)/2:{top}:color=black")


def brand_label(filename,size,y,spacing=0):
    return (f"drawtext={font_option()}textfile={filename}:expansion=none:fontcolor=white:"
            f"fontsize={size}:line_spacing={spacing}:x=(w-tw)/2:y={y}:"
            "box=1:boxcolor=black@0.72:boxborderw=12")


def branded_filter(info):
    _,_,_,code_y,handle_y=frame_layout(info)
    return ",".join([picture_filter(info),"fps=30",
                     brand_label("brand_code.txt",54,code_y),
                     brand_label("brand_handle.txt",45,handle_y),
                     brand_label("brand_hook.txt",34,handle_y+68)])


def encode_brand(source,output,code,tmp,progress=None,item=None,start=None,length=None):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    info=probe(source);duration=float(info["format"]["duration"])
    if not any(x.get("codec_type")=="video" for x in info["streams"]):raise ValueError("Video yaroqsiz")
    if length is None:
        if not 0.5<=duration<=300:raise ValueError("Treyler 5 daqiqagacha bo‘lishi kerak")
    else:duration=min(float(length),duration-max(0,start or 0))
    if duration<=0:raise ValueError("Video davomiyligi yaroqsiz")
    write_brand_text(tmp,code,item)
    args=["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-y","-threads","2"]
    if start is not None:args.extend(["-ss",str(start)])
    args.extend(["-i",str(source)])
    if length is not None:args.extend(["-t",str(duration)])
    args.extend(["-filter_threads","1","-vf",branded_filter(info),"-map","0:v:0","-map","0:a:0?",
          "-c:v","libx264","-preset","veryfast","-crf","19","-maxrate","10000k","-bufsize","20000k",
          "-threads","2","-pix_fmt","yuv420p","-c:a","aac","-ar","48000","-ac","2","-b:a","192k",
          "-movflags","+faststart","-progress","pipe:1","-nostats",str(output)])
    with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,cwd=tmp) as proc:
        timer=threading.Timer(max(180,duration*6),proc.kill);timer.daemon=True;timer.start()
        try:
            for line in proc.stdout:
                if progress and line.startswith("out_time_us="):
                    try:elapsed=int(line.split("=",1)[1])/1_000_000
                    except ValueError:continue
                    progress(max(0,min(elapsed,duration)),duration)
            if proc.wait()!=0:raise OSError("Treylerga ishlov berilmadi")
        except BaseException:
            if proc.poll() is None:proc.kill()
            proc.wait()
            raise
        finally:timer.cancel()
    if not output.exists() or not 1000<output.stat().st_size<300*1024*1024:raise ValueError("Treyler fayli yaroqsiz")
    if progress:progress(duration,duration)


def brand_supplied(source,output,code,tmp,progress=None,item=None):
    encode_brand(source,output,code,tmp,progress,item)


def smart_brand(source,output,code,tmp,item,db_path,analysis_progress=None,render_progress=None):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    duration=float(probe(source)["format"]["duration"])
    if not .5<=duration<=300:raise SmartEditError("Treyler 5 daqiqagacha bo‘lishi kerak.")
    plan=analyze_trailer(source,duration,tmp,db_path,analysis_progress)
    spans=plan["segments"];total=plan["output_seconds"]
    if len(spans)==1 and spans[0][0]<.1 and abs(spans[0][1]-duration)<.1:
        brand_supplied(source,output,code,tmp,render_progress,item)
        return plan
    completed=0.;segments=[]
    for i,(a,b) in enumerate(spans):
        length=b-a
        part=tmp/f"smart_part{i}.mp4"
        def local_progress(n,t,base=completed):
            if render_progress:render_progress(min(total,base+n),total)
        encode_brand(source,part,code,tmp,local_progress,item,a,length)
        segments.append(part);completed+=length
    manifest=tmp/"smart_segments.txt";manifest.write_text("".join(f"file '{p.name}'\n" for p in segments))
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","concat","-safe","1","-i",str(manifest),
                    "-c","copy","-movflags","+faststart",str(output)],check=True,timeout=60,capture_output=True)
    if not output.exists() or output.stat().st_size<1000:raise SmartEditError("Montajlangan video yaroqsiz.")
    if render_progress:render_progress(total,total)
    return plan


def render(source,output,code,tmp,progress=None,item=None):
    info=probe(source);duration=float(info["format"]["duration"])
    if duration<4:raise ValueError("Video yaroqsiz")
    length=min(5.5,duration/7);count=6 if duration>=30 else max(1,min(6,int(duration//5)))
    if count==1:length=min(5.5,duration)
    starts=[max(0,min(duration-length,duration*(0.12+i*0.12))) for i in range(count)]
    segments=[]
    for i,start in enumerate(starts):
        if progress:progress(i,count)
        out=Path(tmp)/f"part{i}.mp4"
        encode_brand(source,out,code,tmp,None,item,start,length)
        segments.append(out)
        if progress:progress(i+1,count)
    manifest=Path(tmp)/"segments.txt";manifest.write_text("".join(f"file '{p.name}'\n" for p in segments))
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","concat","-safe","1","-i",str(manifest),
                    "-c","copy","-movflags","+faststart",str(output)],check=True,timeout=60,capture_output=True)


def best_cover_time(source,duration,cover_times=None):
    best=(float("-inf"),max(0,duration*0.2))
    candidates=cover_times or [duration*x for x in (0.15,0.3,0.5,0.68)]
    for value in candidates[:6]:
        t=max(0,min(duration-0.1,value))
        try:
            data=subprocess.check_output(["ffmpeg","-nostdin","-loglevel","error","-threads","1","-ss",str(t),"-i",str(source),
                        "-frames:v","1","-vf","scale=80:45,format=gray","-f","rawvideo","pipe:1"],timeout=12)
            if len(data)!=3600:continue
            mean=sum(data)/len(data);variance=sum((x-mean)**2 for x in data)/len(data)
            score=variance**0.5-abs(mean-115)*0.3
            if score>best[0]:best=(score,t)
        except (OSError,subprocess.SubprocessError):pass
    return best[1]


def make_cover(source,output,item,tmp,cover_times=None):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    info=probe(source);duration=float(info["format"]["duration"])
    write_brand_text(tmp,item["code"],item)
    title=item["title"]
    lines=textwrap.wrap(title,width=22)
    if len(lines)>3:lines=lines[:3];lines[-1]=lines[-1][:21]+"…"
    (tmp/"cover_title.txt").write_text("\n".join(lines),encoding="utf-8")
    _,_,top,_,_=frame_layout(info)
    title_y=max(230,min(400,top-185))
    graph=",".join([picture_filter(info),
                   brand_label("cover_title.txt",46,title_y,8),
                   brand_label("brand_code.txt",54,1230),
                   brand_label("brand_handle.txt",40,1318)])
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-threads","2","-ss",str(best_cover_time(source,duration,cover_times)),"-i",str(source),
                    "-filter_threads","1","-vf",graph,"-map","0:v:0","-frames:v","1","-threads","1","-q:v","2",str(output)],
                    cwd=tmp,check=True,capture_output=True,timeout=90)


def archive_version(path,tmp):
    # Keep the Instagram master untouched. Telegram's cloud upload cap is 50 MB.
    if path.stat().st_size<46*1024*1024:return path
    duration=float(probe(path)["format"]["duration"])
    rate=max(250,int((40*1024*1024*8/max(1,duration)/1000)-128))
    dest=Path(tmp)/"archive_trailer.mp4"
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-threads","2","-i",str(path),
        "-c:v","libx264","-preset","veryfast","-b:v",f"{rate}k","-maxrate",f"{rate}k","-bufsize",f"{rate*2}k",
        "-pix_fmt","yuv420p","-threads","2","-c:a","aac","-b:a","96k","-movflags","+faststart",str(dest)],
        check=True,capture_output=True,timeout=max(180,int(duration*6)))
    if dest.stat().st_size>=49*1024*1024:raise ValueError("Arxiv treyleri hajmi juda katta")
    return dest


CHUNK=1024*1024


async def download_large(file_id,dest,size,progress):
    from pyrogram import Client
    from pyrogram.errors import FloodWait
    dest=Path(dest)
    existing=dest.stat().st_size if dest.exists() else 0
    if size and existing==size: progress(existing,size); return
    if size and existing>size: raise ValueError("Yuklangan fayl hajmi mos emas")
    # Only keep complete MTProto chunks; they can safely be resumed.
    current=existing//CHUNK*CHUNK
    with open(dest,"ab") as f: f.truncate(current)
    progress(current,size)
    async with Client("kino-mtproto",api_id=int(os.environ["API_ID"]),api_hash=os.environ["API_HASH"],
                      bot_token=os.environ["BOT_TOKEN"],in_memory=True,no_updates=True,max_concurrent_transmissions=4) as app:
        if not size:
            async for chunk in app.stream_media(file_id,offset=current//CHUNK):
                if shutil.disk_usage(dest.parent).free<180*CHUNK: raise OSError("Disk full")
                with open(dest,"ab") as f:f.write(chunk)
                current+=len(chunk);progress(current,0)
            if not current: raise ValueError("Fayl bo‘sh")
            return
        async def block(offset,limit):
            chunks=[]
            async for chunk in app.stream_media(file_id,offset=offset,limit=limit): chunks.append(chunk)
            data=b"".join(chunks)
            expected=min(size-offset*CHUNK,limit*CHUNK)
            if len(data)!=expected: raise OSError("Incomplete download block")
            return data
        parallel=4
        while current<size:
            if shutil.disk_usage(dest.parent).free<size-current+180*CHUNK: raise OSError("Disk full")
            ranges=[];offset=current//CHUNK
            for _ in range(parallel):
                left=math.ceil(size/CHUNK)-offset
                if left<=0: break
                number=min(12,left);ranges.append((offset,number));offset+=number
            try:
                blocks=await asyncio.gather(*(block(o,n) for o,n in ranges),return_exceptions=True)
                error=next((x for x in blocks if isinstance(x,BaseException)),None)
                if error: raise error
            except FloodWait as exc:
                parallel=1; await asyncio.sleep(min(exc.value,120));continue
            except Exception:
                if parallel==1: raise
                parallel=1;continue
            with open(dest,"ab") as f:
                for data in blocks:
                    f.write(data);current+=len(data);progress(current,size)
                f.flush()
            if current>size: raise ValueError("Video hajmi mos emas")
    if dest.stat().st_size!=size: raise ValueError("Kino to‘liq yuklanmadi")


def delete_archived_messages(refs):
    """Fallback for known archive messages the HTTP API could not delete."""
    if not all(os.getenv(k) for k in ("API_ID","API_HASH","BOT_TOKEN")):return False
    async def remove():
        from pyrogram import Client
        async with Client("kino-archive-delete",api_id=int(os.environ["API_ID"]),api_hash=os.environ["API_HASH"],
                          bot_token=os.environ["BOT_TOKEN"],in_memory=True,no_updates=True) as app:
            for archive,mid in refs:
                peer=int(archive) if str(archive).lstrip("-").isdigit() else archive
                result=await app.get_messages(peer,int(mid))
                if not result or getattr(result,"empty",False):continue
                await app.delete_messages(peer,[int(mid)],revoke=True)
                result=await app.get_messages(peer,int(mid))
                if result and not getattr(result,"empty",False):return False
            return True
    try:return asyncio.run(asyncio.wait_for(remove(),timeout=45))
    except Exception:LOG.warning("Archive deletion could not be confirmed");return False


def upload_api(path, data=None, headers=None,timeout=90):
    req=urllib.request.Request(BASE+path,data=data,headers={"Authorization":"Apikey "+os.environ["UPLOAD_POST_API_KEY"],**(headers or {})})
    with urllib.request.urlopen(req,timeout=timeout) as resp:
        return json.load(resp)


def submit(path,caption,request_id,cover=None):
    boundary="kino"+uuid.uuid4().hex
    values={"user":"default","platform[]":"instagram","title":caption,"instagram_description":caption,
            "media_type":"REELS","share_to_feed":"true","async_upload":"true","request_id":request_id}
    parts=[f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k,v in values.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="trailer.mp4"\r\nContent-Type: video/mp4\r\n\r\n'.encode())
    parts.append(Path(path))
    if cover:
        parts.append(f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="cover_image"; filename="cover.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode())
        parts.append(Path(cover))
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    size=sum(p.stat().st_size if isinstance(p,Path) else len(p) for p in parts)
    def body():
        for part in parts:
            if isinstance(part,Path):
                with part.open("rb") as source:
                    while True:
                        chunk=source.read(256*1024)
                        if not chunk:break
                        yield chunk
            else:yield part
    return upload_api("/api/upload",body(),{"Content-Type":"multipart/form-data; boundary="+boundary,
       "Content-Length":str(size),"X-Request-Id":request_id},timeout=300)


def minutes(seconds):
    if seconds is None: return "hisoblanmoqda"
    if seconds<60: return f"{max(0,int(seconds))} soniya"
    return f"{math.ceil(seconds/60)} daqiqa"


STAGES=("Kino yuklash","Nom va janrni aniqlash","Treyler tayyorlash","Instagram muqovasi","Arxivga saqlash","Instagramga joylash")
STAGE_ICONS=("📥","🔎","🎞","🖼","📁","📲")


class Progress:
    def __init__(self,worker,job):
        self.worker=worker;self.job=job;self.message_id=job["progress_message"] or 0
        self.stage="";self.start=time.monotonic();self.last=0;self.base=0;self.last_text=job["progress_text"] or ""
    def step(self,index,done=False):
        with self.worker.catalog.db() as db:
            if done:
                db.execute("UPDATE trailer_jobs SET stage_index=?,stage_mask=stage_mask|? WHERE id=?",(index,1<<index,self.job["id"]))
            else:
                db.execute("UPDATE trailer_jobs SET stage_index=? WHERE id=?",(index,self.job["id"]))
    def set(self,stage,current=0,total=0,force=False,estimated=None):
        now=time.monotonic()
        changed=stage!=self.stage
        if changed:
            self.stage=stage;self.start=now;self.base=current;self.last=0
            for index,icon in enumerate(STAGE_ICONS):
                if stage.startswith(icon):self.step(index);break
        elapsed=now-self.start
        if not (force or changed or (total and current>=total)) and now-self.last<10:return
        pct=min(100,int(current*100/total)) if total else None
        rate=(current-self.base)/elapsed if elapsed>2 and current>self.base else 0
        eta=(total-current)/rate if total and rate else (0 if total and current>=total else estimated)
        bar=("█"*(pct//10)+"░"*(10-pct//10))+f" {pct}%" if pct is not None else "⏳ Foiz: hisoblanmoqda"
        msg=f"🎬 Kino kodi: {self.job['code']}\n{stage}\n{bar}\n⏱ O‘tgan: {minutes(elapsed)}\n⌛ Qolgan: {minutes(eta)}"
        if stage in ("📥 Kino yuklanmoqda","📥 Treyler yuklanmoqda") and total:
            msg+=f"\n📦 {current/CHUNK:.0f} / {total/CHUNK:.0f} MB"
            if rate: msg+=f" • {rate/CHUNK:.1f} MB/s"
        self.send(msg)
        self.last=now
    def send(self,text,markup=None):
        if text==self.last_text:return
        with self.worker.catalog.db() as db:
            db.execute("UPDATE trailer_jobs SET progress_text=? WHERE id=?",(text,self.job["id"]))
        try:
            if self.message_id:
                self.worker.bot.api.call("editMessageText",chat_id=self.job["chat"],message_id=self.message_id,text=text,**({"reply_markup":markup} if markup else {}))
            else:
                result=self.worker.bot.say(self.job["chat"],text,**({"reply_markup":markup} if markup else {}))
                self.message_id=result.get("message_id",0)
                if self.message_id:
                    with self.worker.catalog.db() as db:
                        db.execute("UPDATE trailer_jobs SET progress_message=? WHERE id=?",(self.message_id,self.job["id"]))
            self.last_text=text
        except Exception:LOG.warning("Progress notification unavailable")
    def finish(self,text,markup=None):self.send(text,markup)


class AutoTrailer:
    def __init__(self, bot, caption):
        self.bot=bot
        self.catalog=bot.catalog
        self.caption=caption
        self.wake=threading.Event()
        self.queue_views={}
        self.queue_lock=threading.Lock()
        with self.catalog.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS trailer_jobs (
                id TEXT PRIMARY KEY, code TEXT NOT NULL, file_id TEXT NOT NULL, file_size INTEGER NOT NULL,
                chat INTEGER NOT NULL, state TEXT NOT NULL, updated INTEGER NOT NULL, detail TEXT DEFAULT '')""")
            columns={r[1] for r in db.execute("PRAGMA table_info(trailer_jobs)")}
            for name,definition in (("filename","TEXT DEFAULT ''"),("hint","TEXT DEFAULT ''"),("archive_chat","TEXT DEFAULT ''"),("archive_message","INTEGER DEFAULT 0"),("progress_message","INTEGER DEFAULT 0"),("trailer_archive_message","INTEGER DEFAULT 0"),("attempts","INTEGER DEFAULT 0"),("next_attempt","INTEGER DEFAULT 0"),("post_started","INTEGER DEFAULT 0"),("progress_text","TEXT DEFAULT ''"),("stage_index","INTEGER DEFAULT -1"),("stage_mask","INTEGER DEFAULT 0"),("trailer_file_id","TEXT DEFAULT ''"),("movie_file_size","INTEGER DEFAULT 0"),("preview_message","INTEGER DEFAULT 0"),("approved_at","INTEGER DEFAULT 0")):
                if name not in columns: db.execute(f"ALTER TABLE trailer_jobs ADD COLUMN {name} {definition}")
            db.execute("UPDATE trailer_jobs SET stage_index=1,stage_mask=stage_mask|1 WHERE state='await_metadata'")
            db.execute("UPDATE trailer_jobs SET stage_index=5,stage_mask=stage_mask|31 WHERE state IN ('posting','unknown')")
            db.execute("UPDATE trailer_jobs SET stage_index=5,stage_mask=63 WHERE state='published'")
            db.execute("UPDATE trailer_jobs SET post_started=1 WHERE state IN ('posting','published','unknown') OR (state='failed' AND detail IN ('completed','failed','retryable','instagram_failed','pending_approval','draft'))")
            db.execute("UPDATE trailer_jobs SET state='queued' WHERE state='rendering'")

    def start(self):
        threading.Thread(target=self.loop,daemon=True,name="auto-trailer").start()
        threading.Thread(target=self.poll_loop,daemon=True,name="instagram-status").start()
        threading.Thread(target=self.queue_view_loop,daemon=True,name="queue-view").start()

    def queue(self,code,media,chat,hint="",archive="",archive_message=0,trailer=None):
        source=trailer or media
        with self.catalog.db() as db:
            db.execute("""INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message,trailer_file_id,movie_file_size,stage_mask)
                       VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()),code,media["file_id"],int(source.get("file_size") or 0),chat,int(time.time()),source.get("file_name",""),hint,archive,archive_message,
                        trailer["file_id"] if trailer else "",int(media.get("file_size") or 0),2 if trailer else 0))
        self.wake.set()

    def queue_existing(self,code,title,genre,trailer,chat):
        with self.catalog.db() as db:
            item=db.execute("SELECT * FROM movies WHERE code=? AND kind IN ('video','document')",(code,)).fetchone()
            job=db.execute("SELECT * FROM trailer_jobs WHERE code=? ORDER BY updated DESC,rowid DESC LIMIT 1",(code,)).fetchone()
            if not item or not job or job["post_started"] or job["state"] not in ("await_metadata","failed","cancelled","queued","retry_wait"):return False
            # Preserve the existing full-movie file_id and previous archive message.
            db.execute("UPDATE movies SET title=?,year=0,genre=?,metadata_state='manual',metadata_source='' WHERE code=?",(title,genre,code))
            db.execute("UPDATE trailer_jobs SET state='superseded',updated=? WHERE id=?",(int(time.time()),job["id"]))
            db.execute("""INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message,trailer_file_id,movie_file_size,stage_mask)
                       VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()),code,item["payload"],int(trailer.get("file_size") or 0),chat,int(time.time()),trailer.get("file_name",""),title,
                        job["archive_chat"],job["archive_message"],trailer["file_id"],job["movie_file_size"] or job["file_size"],2))
        self.wake.set();return True

    def cache_dir(self):
        p=Path(self.catalog.path).resolve().parent/"kino-cache";p.mkdir(exist_ok=True);return p

    def active(self,job):
        with self.catalog.db() as db:
            row=db.execute("SELECT state FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
        return row and row["state"]=="rendering" and self.catalog.get(job["code"]) is not None

    def retry(self,code):
        with self.catalog.db() as db:
            row=db.execute("SELECT * FROM trailer_jobs WHERE code=? ORDER BY updated DESC,rowid DESC LIMIT 1",(code,)).fetchone()
            if not row or row["state"] not in ("failed","cancelled","retry_wait") or row["post_started"]:return False
            if not db.execute("SELECT 1 FROM movies WHERE code=?",(code,)).fetchone():return False
            db.execute("UPDATE trailer_jobs SET state='queued',approved_at=0,attempts=0,next_attempt=0,updated=?,detail='' WHERE id=?",(int(time.time()),row["id"]))
        self.wake.set();return True

    def cancel(self,code):
        with self.catalog.db() as db:
            row=db.execute("SELECT id,state FROM trailer_jobs WHERE code=? ORDER BY updated DESC,rowid DESC LIMIT 1",(code,)).fetchone()
            if not row or row["state"] not in ("queued","rendering","retry_wait","await_metadata","await_approval","approved","failed"):return False
            changed=db.execute("UPDATE trailer_jobs SET state='cancelled',updated=? WHERE id=? AND state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','failed')",(int(time.time()),row["id"])).rowcount
        self.wake.set();return bool(changed)

    def approval_action(self,job_id,chat,approve):
        if chat not in self.bot.admins:return False
        with self.catalog.db() as db:
            row=db.execute("SELECT * FROM trailer_jobs WHERE id=? AND chat=?",(job_id,chat)).fetchone()
            if not row or row["post_started"]:return False
            if approve:
                if row["state"]!="await_approval":return False
                changed=db.execute("UPDATE trailer_jobs SET state='approved',approved_at=?,updated=? WHERE id=? AND state='await_approval'",
                                   (int(time.time()),int(time.time()),job_id)).rowcount
            else:
                if row["state"] not in ("await_approval","approved"):return False
                changed=db.execute("UPDATE trailer_jobs SET state='cancelled',updated=?,detail='admin_cancel' WHERE id=? AND state IN ('await_approval','approved')",
                                   (int(time.time()),job_id)).rowcount
        if changed:
            Progress(self,row).finish(f"✅ Kino {row['code']}: Instagramga joylash tasdiqlandi." if approve else f"⏹ Kino {row['code']}: Instagram posti bekor qilindi.")
            self.wake.set()
        return bool(changed)

    def send_preview(self,job,item):
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        message=job["trailer_archive_message"]
        if not archive or not message:raise OSError("Treyler arxivda topilmadi")
        markup={"inline_keyboard":[[
            {"text":"📲 Instagramga joylash","callback_data":"approve:"+job["id"]},
            {"text":"❌ Bekor qilish","callback_data":"reject:"+job["id"]}]]}
        caption="🎞 TREYLER TAYYOR — tasdiqlashingiz kutilmoqda\n\n"+instagram_caption(item)
        sent=self.bot.api.call("copyMessage",chat_id=job["chat"],from_chat_id=archive,message_id=message,
                              caption=caption[:1024],reply_markup=markup)
        with self.catalog.db() as db:
            db.execute("UPDATE trailer_jobs SET preview_message=? WHERE id=?",(sent.get("message_id",0),job["id"]))
        return sent

    def preview_again(self,code,chat):
        if chat not in self.bot.admins:return False
        with self.catalog.db() as db:
            job=db.execute("SELECT * FROM trailer_jobs WHERE code=? AND chat=? AND state='await_approval' ORDER BY updated DESC,rowid DESC LIMIT 1",(code,chat)).fetchone()
        if not job:return False
        item=self.catalog.get(code)
        if not item:return False
        try:self.send_preview(job,item);return True
        except Exception:return False

    def queue_content(self):
        with self.catalog.db() as db:
            rows=db.execute("""SELECT j.code,j.state,j.post_started,j.progress_text,j.next_attempt,
                j.detail,j.stage_index,j.stage_mask,j.trailer_file_id,m.title FROM trailer_jobs j LEFT JOIN movies m ON m.code=j.code WHERE j.state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','posting','failed','unknown') AND m.code IS NOT NULL
                ORDER BY CASE j.state WHEN 'rendering' THEN 0 WHEN 'posting' THEN 1
                WHEN 'await_approval' THEN 2 WHEN 'approved' THEN 3 WHEN 'retry_wait' THEN 4 WHEN 'failed' THEN 5 WHEN 'await_metadata' THEN 6 WHEN 'unknown' THEN 7 WHEN 'queued' THEN 8 ELSE 9 END,
                CASE WHEN j.state='queued' THEN j.updated ELSE -j.updated END LIMIT 10""").fetchall()
            counts={r[0]:r[1] for r in db.execute("SELECT j.state,count(*) FROM trailer_jobs j JOIN movies m ON m.code=j.code WHERE j.state IN ('queued','rendering','retry_wait','await_metadata','await_approval','approved','posting','failed','unknown') GROUP BY j.state")}
        labels={"queued":"Navbatda","rendering":"Tayyorlanmoqda","retry_wait":"Qayta urinish kutilmoqda","await_metadata":"Nom yoki janr kutilmoqda","posting":"Instagramda tekshirilmoqda","published":"Joylandi","await_approval":"👀 Tasdiqlashingiz kutilmoqda","approved":"Tasdiqlandi, post navbatda","failed":"⚠️ Yuklanmay qoldi","unknown":"Natija noaniq","cancelled":"Bekor qilindi","duplicate":"Takroriy kino"}
        msg=("🛒 Savat\n📊 Statistika\n"
             f"📥 Ishlanmoqda: {counts.get('rendering',0)} | ⏳ Navbatda: {counts.get('queued',0)}\n"
             f"⚠️ Yuklanmay qolgan: {counts.get('failed',0)+counts.get('retry_wait',0)} | 📝 Ma’lumot kutilmoqda: {counts.get('await_metadata',0)}\n"
             f"👀 Tasdiq kutilmoqda: {counts.get('await_approval',0)} | ⏳ Tasdiqlangan: {counts.get('approved',0)}\n"
             f"📲 Instagramda: {counts.get('posting',0)}\n"
             f"❔ Natija noaniq: {counts.get('unknown',0)}\n"
             "Har 10 soniyada yangilanadi.")
        buttons=[]
        place=0
        for row in rows:
            code=row["code"];state=row["state"]
            title=row["title"] or ""
            msg+=f"\n\n🎬 {code}"+(f" — {title[:80]}" if title and title!="Aniqlanmoqda" else "")+f"\n{labels.get(state,state)}"
            if state=="queued":
                place+=1
                msg+=f" • Navbat: {place}"
            if state=="retry_wait":
                msg+=f" • {minutes(max(0,row['next_attempt']-time.time()))}"
            index=row["stage_index"]
            mask=row["stage_mask"]
            if state=="await_metadata":index=1;mask|=1
            elif state in ("posting","unknown","await_approval","approved"):index=5;mask|=31
            elif state=="published":index=5;mask=63
            elif index<0 and state!="queued":index=0
            if state not in ("duplicate","cancelled") or index>=0:
                for i,step in enumerate(("Treyler yuklash","Nom va janr kiritildi","Aqlli montaj va watermark","Instagram muqovasi","Arxivga saqlash","Instagramga joylash") if row["trailer_file_id"] else STAGES):
                    done=bool(mask & (1<<i))
                    if i==index and state!="published" and not done:
                        symbol={"await_metadata":"⚠️","failed":"❌","unknown":"❔","cancelled":"⏹","retry_wait":"⏳","queued":"⏳","await_approval":"👀","approved":"⏳"}.get(state,"🔄")
                    else:symbol="✅" if done else "⬜"
                    msg+=f"\n{symbol} {step}"+(" — 100%" if done else "")
                    if i==index and state in ("rendering","posting","retry_wait","await_metadata","await_approval","approved","failed","unknown") and row["progress_text"]:
                        lines=row["progress_text"].splitlines()
                        if lines and lines[0].startswith("🎬 Kino kodi:"):lines=lines[1:]
                        details="\n".join(lines)[:250]
                        if details:msg+="\n    "+details.replace("\n","\n    ")
            if state=="await_metadata":buttons.append([{"text":f"✏️ {code} ma’lumot","url":f"https://t.me/kinozoneqrbot?start=film_{code}"}])
            if state=="await_approval":
                buttons.append([{"text":f"👀 {code} treylerni ko‘rish","url":f"https://t.me/kinozoneqrbot?start=preview_{code}"}])
            if state in ("queued","rendering","retry_wait","await_metadata","await_approval","approved","failed"):
                buttons.append([{"text":f"⏹ {code} bekor qilish","url":f"https://t.me/kinozoneqrbot?start=cancel_{code}"}])
            if state in ("failed","cancelled","retry_wait") and not row["post_started"]:
                buttons.append([{"text":f"🔄 {code} qayta urinish","url":f"https://t.me/kinozoneqrbot?start=retry_{code}"}])
        return (msg[:3900] if rows else msg+"\nSavat bo‘sh."),{"inline_keyboard":buttons}

    def list_jobs(self,chat):
        msg,markup=self.queue_content()
        sent=self.bot.say(chat,msg,reply_markup=markup)
        message_id=sent.get("message_id",0)
        if message_id:
            with self.queue_lock:self.queue_views[chat]=(message_id,msg,markup,time.monotonic())
        return sent

    def queue_view_loop(self):
        while True:
            time.sleep(10)
            try:
                with self.queue_lock:views=list(self.queue_views.items())
                if not views:continue
                msg,markup=self.queue_content()
                for chat,(mid,previous,previous_markup,opened) in views:
                    if time.monotonic()-opened>14400:
                        with self.queue_lock:self.queue_views.pop(chat,None)
                        continue
                    if (msg,markup)==(previous,previous_markup):continue
                    try:
                        self.bot.api.call("editMessageText",chat_id=chat,message_id=mid,text=msg,reply_markup=markup)
                        with self.queue_lock:
                            current=self.queue_views.get(chat)
                            if current and current[0]==mid:self.queue_views[chat]=(mid,msg,markup,opened)
                    except Exception:
                        LOG.warning("Queue view refresh unavailable")
            except Exception as exc:LOG.warning("Queue view worker: %s",type(exc).__name__)

    def cleanup(self):
        now=time.time();cache=self.cache_dir()
        with self.catalog.db() as db:
            rows=db.execute("SELECT id,state,updated FROM trailer_jobs").fetchall()
        for row in rows:
            # Keep interrupted downloads for a day, but stop them from filling the disk indefinitely.
            remove=row["state"] in ("published","cancelled","unknown","duplicate","superseded") or (row["state"] in ("failed","await_metadata") and (now-row["updated"]>86400 or shutil.disk_usage(cache).free<350*CHUNK))
            if remove:
                for suffix in (".mp4",".trailer.mp4",".cover.jpg"):
                    (cache/(row["id"]+suffix)).unlink(missing_ok=True)

    def free_space(self,needed,keep):
        cache=self.cache_dir()
        if shutil.disk_usage(cache).free>=needed:return
        with self.catalog.db() as db:
            candidates=db.execute("SELECT id FROM trailer_jobs WHERE state IN ('await_metadata','failed','cancelled','duplicate','published','unknown') AND id!=? ORDER BY updated",(keep,)).fetchall()
        for row in candidates:
            path=cache/(row["id"]+".mp4")
            path.unlink(missing_ok=True)
            if shutil.disk_usage(cache).free>=needed:break

    def schedule_retry(self,job,status,exc):
        with self.catalog.db() as db:
            row=db.execute("SELECT state,attempts FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
            if not row or row["state"]=="cancelled":return
            attempt=row["attempts"]+1
            delay=min(180,30*attempt)
            state="retry_wait" if attempt<=3 else "failed"
            db.execute("UPDATE trailer_jobs SET state=?,attempts=?,next_attempt=?,updated=?,detail=? WHERE id=?",
                       (state,attempt,int(time.time())+delay,int(time.time()),type(exc).__name__,job["id"]))
        if state=="retry_wait":
            status.finish(f"🔄 Kino {job['code']}: {delay} soniyadan keyin qayta urinish ({attempt}/3).")
        else:
            status.finish(f"⚠️ Kino {job['code']}: 3 urinishdan keyin to‘xtadi. Savatdan qayta urining.")

    def correct(self,code,title,year,genre):
        with self.catalog.db() as db:
            job=db.execute("SELECT id FROM trailer_jobs WHERE code=? AND state='await_metadata'",(code,)).fetchone()
            if not job: return False
            db.execute("UPDATE movies SET title=?,year=?,genre=?,metadata_state='manual',metadata_source='' WHERE code=?",(title,year,genre,code))
            db.execute("UPDATE trailer_jobs SET state='queued',updated=? WHERE id=?",(int(time.time()),job["id"]))
        self.wake.set()
        return True

    def archive_metadata(self,job,item):
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        if not archive:raise OSError("Archive not configured")
        caption="🎬 KINO ARXIVI\n"+self.caption(item)
        if "release_type" in item.keys() and item["release_type"]=="series":caption+=f"\n🎞 Qism: 1/{item['episode_total']}"
        try:
            if job["archive_message"]:
                self.bot.api.call("editMessageCaption",chat_id=archive,message_id=job["archive_message"],caption=caption)
            else:
                method="sendVideo" if item["kind"]=="video" else "sendDocument"
                sent=self.bot.api.call(method,chat_id=archive,caption=caption,**{item["kind"]:item["payload"]})
                with self.catalog.db() as db:
                    db.execute("UPDATE trailer_jobs SET archive_chat=?,archive_message=? WHERE id=?",(str(archive),sent["message_id"],job["id"]))
        except Exception:
            LOG.warning("Movie archive unavailable")
            self.notify(job,f"⚠️ Kino {job['code']}: arxivga saqlashda xato.")
            if not job["archive_message"]:raise OSError("Movie archive unavailable")

    def archive_trailer(self,job,item,output):
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        if not archive:raise OSError("Archive not configured")
        if job["trailer_archive_message"]:return
        try:
            with tempfile.TemporaryDirectory(prefix="kino-archive-",dir=self.cache_dir()) as tmp:
                archived=archive_version(Path(output),tmp)
                sent=self.bot.api.upload_video(archive,archived,"🎞 TREYLER ARXIVI\n"+self.caption(item))
            with self.catalog.db() as db:
                db.execute("UPDATE trailer_jobs SET trailer_archive_message=? WHERE id=?",(sent["message_id"],job["id"]))
        except Exception:
            LOG.warning("Trailer archive unavailable")
            self.notify(job,f"⚠️ Kino {job['code']}: treyler arxiviga yuborilmadi.")
            raise OSError("Trailer archive unavailable")

    def mark(self,job,state,detail=""):
        with self.catalog.db() as db:
            return bool(db.execute("UPDATE trailer_jobs SET state=?,updated=?,detail=? WHERE id=? AND state NOT IN ('published','cancelled')",(state,int(time.time()),detail,job["id"])).rowcount)

    def finalize_post(self,job,state,detail=""):
        with self.catalog.db() as db:
            return bool(db.execute("UPDATE trailer_jobs SET state=?,updated=?,detail=? WHERE id=? AND state='posting'",(state,int(time.time()),detail,job["id"])).rowcount)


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
            if not self.finalize_post(job,"published",url):return True
            with self.catalog.db() as db:db.execute("UPDATE trailer_jobs SET stage_index=5,stage_mask=63 WHERE id=?",(job["id"],))
            Progress(self,job).finish(f"✅ Instagram Reels joylandi! 100%\n🎬 Kino kodi: {job['code']}\n"+(url or "https://instagram.com/kinozoneqr"))
            self.notify(job,f"✅ Instagram Reels joylandi!\n🎬 Kino kodi: {job['code']}\n"+(url or "https://instagram.com/kinozoneqr"))
            return True
        if status in {"completed","failed","retryable","rejected","withdrawn","expired","draft","pending_approval"} or (isinstance(results,dict) and ig.get("success") is False):
            if not self.finalize_post(job,"failed",str(status or "instagram_failed")):return True
            Progress(self,job).finish(f"⚠️ Kino {job['code']}: Instagram joylashni tasdiqlamadi.")
            self.notify(job,f"⚠️ Kino {job['code']}: Instagram joylashni tasdiqlamadi. Avtomatik takrorlanmaydi.")
            return True
        return False

    def poll(self,job):
        try:
            data=upload_api("/api/uploadposts/status?"+urllib.parse.urlencode({"request_id":job["id"]}))
            if self.result(job,data): return
        except Exception: pass
        # The platform does not expose a reliable percentage while processing.
        with self.catalog.db() as db:
            fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=? AND state='posting'",(job["id"],)).fetchone()
        if not fresh:return
        job=fresh
        elapsed=max(0,time.time()-job["updated"])
        Progress(self,job).finish(f"🎬 Kino kodi: {job['code']}\n📲 Instagram tasdiqlashi kutilmoqda\n⏱ O‘tgan: {minutes(elapsed)}\n⌛ Qolgan: Instagramga bog‘liq")
        # Never submit again when the server may have accepted an earlier request.
        if time.time()-job["updated"]>7200:
            if not self.finalize_post(job,"unknown"):return
            self.notify(job,f"⚠️ Kino {job['code']}: Instagram natijasi aniqlanmadi. Profilni tekshiring; qayta post qilinmadi.")

    def process(self,job):
        item=self.catalog.get(job["code"])
        if not item or item["payload"]!=job["file_id"]:
            self.mark(job,"cancelled");return
        if not self.mark(job,"rendering"):return
        status=Progress(self,job)
        if not configured():
            self.mark(job,"failed");status.finish("⚠️ Instagram kalitlari sozlanmagan.");return
        cache=self.cache_dir()
        source=cache/(job["id"]+".mp4")
        ready=cache/(job["id"]+".trailer.mp4")
        ready_cover=cache/(job["id"]+".cover.jpg")
        supplied=bool(job["trailer_file_id"])
        source_id=job["trailer_file_id"] or job["file_id"]
        download_stage="📥 Treyler yuklanmoqda" if supplied else "📥 Kino yuklanmoqda"
        def download_progress(n,t):
            if not self.active(job):raise InterruptedError("Cancelled")
            status.set(download_stage,n,t)
        size=job["file_size"]
        with self.bot.trailer_lock:
            with tempfile.TemporaryDirectory(prefix="kino-auto-",dir=cache.parent) as work:
                tmp=Path(work);output=tmp/"trailer.mp4";cover=tmp/"cover.jpg"
                try:
                    if not self.active(job):raise InterruptedError("Cancelled")
                    if item["metadata_state"]!="pending" and ready.is_file() and ready_cover.is_file():
                        status.set("🎞 Tayyor treyler tiklandi",1,1,True)
                        for index in range(4):status.step(index,True)
                        output=ready;cover=ready_cover
                    else:
                        ready.unlink(missing_ok=True);ready_cover.unlink(missing_ok=True)
                        existing=source.stat().st_size if source.exists() else 0
                        if size:
                            needed=max(0,size-existing)+250*CHUNK
                            self.free_space(needed,job["id"])
                            if shutil.disk_usage(cache).free<needed:raise OSError("Disk full")
                        if size and existing==size:status.set("📥 Treyler yuklandi" if supplied else "📥 Kino yuklandi",size,size,True)
                        elif size and size<=20*CHUNK:
                            status.set(download_stage,0,size,True)
                            self.bot.api.download_clip(source_id,str(source),download_progress)
                        else:
                            asyncio.run(asyncio.wait_for(download_large(source_id,source,size,download_progress),timeout=14400))
                        status.step(0,True)
                        if not supplied:status.set("🔎 Kino nomi va janri aniqlanmoqda",0,1,True,180)
                        if not supplied and item["metadata_state"]=="pending":
                            found=identify(source,probe(source),job["filename"],job["hint"],tmp,self.catalog.path,progress=lambda n,t:status.set("🔎 Kino titrlari o‘qilmoqda",n,t))
                            if not found or not found["genre"]:
                                if found:self.catalog.update_metadata(job["code"],found["title"],found["year"],"","pending",found["source"])
                                self.mark(job,"await_metadata")
                                known=(f"\nTopilgan nom: {found['title']} ({found['year']})" if found else "")
                                # Keep the downloaded film so correction need not download it again.
                                status.finish(f"⚠️ Kino {job['code']}: nomi yoki janri ishonchli aniqlanmadi."+known+"\nInstagramga hali joylanmadi.",{"inline_keyboard":[[{"text":"✏️ Kino ma’lumotini kiritish","url":f"https://t.me/kinozoneqrbot?start=film_{job['code']}"}]]})
                                return
                            self.catalog.update_metadata(job["code"],found["title"],found["year"],found["genre"],"verified",found["source"])
                        item=self.catalog.get(job["code"])
                        if item and item["metadata_source"]:
                            with self.catalog.db() as db:
                                prior=db.execute("SELECT m.code FROM movies m JOIN trailer_jobs j ON j.code=m.code WHERE m.metadata_source=? AND m.code!=? AND j.state='published' LIMIT 1",(item["metadata_source"],item["code"])).fetchone()
                            if prior:
                                self.mark(job,"duplicate",prior["code"])
                                status.finish(f"⚠️ Bu kino oldin Instagramga joylangan. Oldingi kod: {prior['code']}. Takroriy post yuborilmadi.")
                                source.unlink(missing_ok=True);return
                        if not item:
                            self.mark(job,"cancelled");source.unlink(missing_ok=True);return
                        status.step(1,True)
                        status.set("🔎 Nom va janr kiritildi" if supplied else "🔎 Kino nomi va janri aniqlandi",1,1,True)
                        plan=None
                        if supplied:
                            status.set("🎞 Treyler tahlil qilinmoqda",0,1,True)
                            def analysis_progress(label,n,t):
                                if not self.active(job):raise InterruptedError("Cancelled")
                                status.set("🎞 "+label,n,t)
                            def render_progress(n,t):
                                if not self.active(job):raise InterruptedError("Cancelled")
                                status.set("🎞 Aqlli montaj va watermark",n,t)
                            plan=smart_brand(source,output,job["code"],tmp,item,self.catalog.path,analysis_progress,render_progress)
                            result=f"🎞 Kino {job['code']}: montaj tayyor — {plan['source_seconds']:.0f} soniyadan {plan['output_seconds']:.0f} soniya."
                            if plan["ad_segments"]:result+=f"\nReklama belgisi aniqlangan {plan['ad_segments']} ta bo‘lak olib tashlandi."
                            elif plan["ocr_available"]:result+="\nNamunaviy kadrlarda aniq reklama belgisi topilmadi."
                            else:result+="\nReklama yozuvlarini tekshirish imkoni bo‘lmadi."
                            self.notify(job,result)
                        else:render(source,output,job["code"],tmp,lambda n,t:status.set("🎞 Treyler tayyorlanmoqda",n,t),item)
                        status.step(2,True)
                        status.set("🖼 Instagram muqovasi tayyorlanmoqda",0,1,True,30)
                        make_cover(source,cover,item,tmp,plan["cover_times"] if plan else None)
                        status.step(3,True)
                        status.set("🖼 Muqova tayyor",1,1,True)
                        os.replace(output,ready);os.replace(cover,ready_cover)
                        output=ready;cover=ready_cover
                    if not self.active(job):raise InterruptedError("Cancelled")
                    status.set("📁 Kino va treyler arxivga saqlanmoqda",0,1,True,30)
                    self.archive_metadata(job,item)
                    self.archive_trailer(job,item,output)
                    status.step(4,True)
                    status.set("📁 Treyler tayyor",1,1,True)
                    source.unlink(missing_ok=True)
                except Exception as exc:
                    if isinstance(exc,SmartEditError):
                        self.mark(job,"failed",type(exc).__name__)
                        status.finish(f"⚠️ Kino {job['code']}: {exc} Yangi treyler yuboring; Instagramga joylanmadi.")
                        return
                    if isinstance(exc,InterruptedError) or not self.active(job):
                        self.mark(job,"cancelled")
                        status.finish(f"⏹ Kino {job['code']}: bekor qilindi.")
                        return
                    LOG.warning("Movie trailer preparation failed: %s",type(exc).__name__)
                    self.schedule_retry(job,status,exc)
                    return
                if not self.active(job):
                    self.mark(job,"cancelled");return
                with self.catalog.db() as db:
                    if not db.execute("UPDATE trailer_jobs SET state='await_approval',stage_index=5,stage_mask=stage_mask|31,updated=? WHERE id=? AND state='rendering'",
                                      (int(time.time()),job["id"])).rowcount:return
                    fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
                try:
                    status.finish(f"👀 Kino {job['code']}: Treyler tayyor. Tasdiqlang.")
                    self.send_preview(fresh,item)
                except Exception as exc:
                    # A timed-out preview may still arrive. Do not approve or publish implicitly.
                    with self.catalog.db() as db:
                        changed=db.execute("UPDATE trailer_jobs SET state=CASE WHEN attempts>=3 THEN 'failed' ELSE 'retry_wait' END,attempts=attempts+1,next_attempt=?,updated=?,detail=? WHERE id=? AND state='await_approval'",
                            (int(time.time())+30,int(time.time()),type(exc).__name__,job["id"])).rowcount
                    if changed:status.finish(f"⚠️ Kino {job['code']}: tayyor videoni yuborishda xato. Savatni tekshiring.")

    def publish_approved(self,job):
        if job["state"]!="approved" or not job["approved_at"]:return
        item=self.catalog.get(job["code"])
        cache=self.cache_dir();output=cache/(job["id"]+".trailer.mp4");cover=cache/(job["id"]+".cover.jpg")
        status=Progress(self,job)
        if not item or not output.is_file() or not cover.is_file():
            self.mark(job,"failed","preview_artifact_missing")
            status.finish(f"⚠️ Kino {job['code']}: tayyor fayl topilmadi. Savatdan qayta urining.")
            return
        with self.catalog.db() as db:
            if not db.execute("UPDATE trailer_jobs SET state='posting',post_started=1,updated=? WHERE id=? AND state='approved' AND approved_at>0",
                              (int(time.time()),job["id"])).rowcount:return
        status.set("📲 Instagramga yuborilmoqda",0,0,True)
        try:
            data=submit(output,instagram_caption(item),job["id"],cover)
            with self.catalog.db() as db:
                fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
            self.result(fresh,data)
        except urllib.error.HTTPError as exc:
            if exc.code in (400,401,403,413,422,429):
                if self.finalize_post(job,"failed",str(exc.code)):
                    with self.catalog.db() as db:db.execute("UPDATE trailer_jobs SET post_started=0,approved_at=0 WHERE id=?",(job["id"],))
                status.finish(f"⚠️ Kino {job['code']}: Instagramga joylanmadi ({exc.code}).")
            else:LOG.warning("Upload response uncertain; checking status")
        except Exception:LOG.warning("Upload response uncertain; checking status")

    def poll_loop(self):
        while True:
            try:
                with self.catalog.db() as db:jobs=db.execute("SELECT * FROM trailer_jobs WHERE state='posting' ORDER BY updated").fetchall()
                for job in jobs:self.poll(job)
            except Exception as exc:LOG.warning("Instagram status worker: %s",type(exc).__name__)
            time.sleep(20)

    def loop(self):
        LOG.info("Automatic Instagram trailer worker started")
        while True:
            try:
                self.cleanup()
                with self.catalog.db() as db:
                    job=db.execute("SELECT * FROM trailer_jobs WHERE state IN ('queued','approved') OR (state='retry_wait' AND next_attempt<=?) ORDER BY CASE WHEN state='approved' THEN 0 ELSE 1 END,updated LIMIT 1",(int(time.time()),)).fetchone()
                if job:
                    if job["state"]=="approved":self.publish_approved(job)
                    else:self.process(job)
            except Exception as exc:LOG.warning("Trailer worker: %s",type(exc).__name__)
            self.wake.wait(10);self.wake.clear()




