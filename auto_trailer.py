"""One-at-a-time automatic trailer jobs: durable queue, no duplicate submissions."""
import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from kino_features import button, description, local_time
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
from smart_edit import analyze_trailer, SmartEditError, sample_metrics, scene_plan
from film_edit import scan as scan_film_ads, clean_film, blur_graph

LOG=logging.getLogger("kinozoneqr.auto_trailer")
BASE="https://api.upload-post.com"
STYLE_NAMES=("Klassik","Mos rang","Ixcham animatsiya","Oltin aksent","Sovuq aksent")
STYLE_COUNT=len(STYLE_NAMES)
FOOTER_PNG_B64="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"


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


def instagram_caption(item,blurb=""):
    _,hook,tag=genre_style(item)
    hook=blurb or hook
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


def frame_layout(info,variant=0,cover=False):
    """Preserve the full original image; use natural blank space for the labels."""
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
    variant=int(variant)%STYLE_COUNT
    top_zone,max_h=(365,1120) if cover else (0,1920)
    scale=min(1080/w,max_h/h)
    width=max(2,min(1080,round(w*scale/2)*2))
    height=max(2,min(max_h,round(h*scale/2)*2))
    top=top_zone+(max_h-height)//2
    if cover:return width,height,top,top-78,top+height+22
    # No shrinking of portrait clips, no crop. Use the existing margins where
    # possible; otherwise use unobtrusive outlined labels on the video itself.
    code_y=max(160,min(550,top-78))
    bottom=top+height
    handle_y=bottom+22 if bottom+22<=1600 else (1420,1450,1480,1410,1460)[variant]
    return width,height,top,code_y,handle_y


def choose_palette(source,duration,variant):
    """Select a muted shade from the supplied frame, never obscure the picture."""
    variant=variant%STYLE_COUNT
    if variant==0:return "0x000000","white"
    if variant==3:return "0x161311","0xF9E6B6"
    if variant==4:return "0x101820","0xDAEEFF"
    try:
        raw=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-threads","1","-ss",str(max(0,min(duration-.05,duration*.18))),"-i",str(source),
            "-frames:v","1","-vf","scale=1:1,format=rgb24","-f","rawvideo","pipe:1"],timeout=8)
        r,g,b=raw[:3]
        spread=max(r,g,b)-min(r,g,b)
        if spread<12:return "0x101318","0xF5F7FA"
        if g>=r and g>=b:return "0x101C19","0xCFEFDC" if variant%3==1 else "0xF4F8F5"
        if b>=r and b>=g:return "0x111C2A","0xD8EBFF" if variant%3==1 else "0xF4F8FF"
        return "0x211719","0xFFE1C9" if variant%3==1 else "0xFFF5F0"
    except (ValueError,OSError,subprocess.SubprocessError):return "0x101318","white"


FOOTER_HOOKS={
    "Komediya":("Kayfiyatni ko‘taring!","Kulishga tayyormisiz?","Kulgili lahzalar!","Birga kulamiz!","Maroqli tomosha!"),
    "Drama":("Davomini ko‘ring!","Hikoya davom etadi!","Qiziq voqea!","Keyin nima bo‘ladi?","Davomi Telegramda!"),
    "Dahshat":("Sirni oching!","Oxirigacha ko‘ring!","Dahshat boshlanadi!","Jasoratni sinang!","Sirli hikoya!"),
    "Jangari":("Harakat boshlandi!","Davomini ko‘ring!","Hayajonni his eting!","Kurash davom etadi!","O‘tkazib yubormang!"),
}
def write_brand_text(tmp,code,item=None,variant=0):
    variant%=STYLE_COUNT
    label=(f"Kino kodi: {code}",f"Kino kodi: {code}",f"KINO KODI: {code}",f"Kino kodi • {code}",f"Kino kodi: {code}")[variant]
    genre=(item["genre"] or "").split(",")[0].strip() if item is not None and "genre" in item.keys() else ""
    hook=FOOTER_HOOKS.get(genre,("Davomini ko‘ring!","Yangi hikoya!","Maroqli tomosha!","To‘liq kino Telegramda!","O‘tkazib yubormang!"))[variant]
    (Path(tmp)/"brand_code.txt").write_text(label,encoding="utf-8")
    (Path(tmp)/"brand_hook.txt").write_text("KinoZoneQrbot — "+hook,encoding="utf-8")
    (Path(tmp)/"brand_footer.png").write_bytes(base64.b64decode(FOOTER_PNG_B64))


def picture_filter(info,variant=0,background="black",cover=False):
    width,height,top,_,_=frame_layout(info,variant,cover)
    return (f"scale={width}:{height}:flags=lanczos,setsar=1,"
            f"pad=1080:1920:(ow-iw)/2:{top}:color={background}")


def brand_label(filename,size,y,spacing=0,color="white",animate=False):
    # Only the opening label can fade in subtly; never repeat on segment cuts.
    fade=":alpha='0.65+0.35*min(t/0.35,1)'" if animate else ""
    return (f"drawtext={font_option()}textfile={filename}:expansion=none:fontcolor={color}:"
            f"fontsize={size}:line_spacing={spacing}:x=(w-tw)/2:y={y}:"
            "borderw=2:bordercolor=black@0.82:shadowcolor=black@0.5:shadowx=1:shadowy=2"+fade)


def footer_graph(canvas,handle_y,variant,cover=False):
    # The small icon replaces @; text and genre-specific hook share one line.
    size=(30,28,29,30,28)[variant%STYLE_COUNT]
    label=(f"drawtext={font_option()}textfile=brand_hook.txt:expansion=none:fontcolor=white:"
           f"fontsize={size}:x=174:y={handle_y+8}:borderw=2:bordercolor=black@0.82")
    return (f"[0:v]{canvas},{label}[canvas];[1:v]crop=52:60:0:0,scale=44:50:flags=lanczos[logo];"
            f"[canvas][logo]overlay=x=122:y={handle_y-4}:eof_action=repeat[v]")


def branded_filter(info,variant=0,palette=("black","white"),animate=False):
    _,_,_,code_y,handle_y=frame_layout(info,variant)
    bg,accent=palette
    size=(58,54,50,56,52)[variant%STYLE_COUNT]
    canvas=",".join([picture_filter(info,variant,bg),"fps=30",
                     brand_label("brand_code.txt",size,code_y,color=accent,animate=animate)])
    return footer_graph(canvas,handle_y,variant)


def masked_graph(graph,info,regions,start,length):
    relevant=[r for r in regions if r[0]<start+length and r[1]>start]
    if not relevant:return graph
    video=next(v for v in info["streams"] if v["codec_type"]=="video")
    w,h=video["width"],video["height"]
    if any(abs(int(d.get("rotation",0)))%180==90 for d in video.get("side_data_list",[])):w,h=h,w
    prefix,label=blur_graph(relevant,w,h,start)
    if not prefix:return graph
    return prefix+";"+graph.replace("[0:v]",f"[{label}]",1)


def encode_brand(source,output,code,tmp,progress=None,item=None,start=None,length=None,variant=0,palette=None,animate=False,regions=()):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    info=probe(source);duration=float(info["format"]["duration"])
    if not any(x.get("codec_type")=="video" for x in info["streams"]):raise ValueError("Video yaroqsiz")
    if length is None:
        if not 0.5<=duration<=300:raise ValueError("Treyler 5 daqiqagacha bo‘lishi kerak")
    else:duration=min(float(length),duration-max(0,start or 0))
    if duration<=0:raise ValueError("Video davomiyligi yaroqsiz")
    write_brand_text(tmp,code,item,variant)
    palette=palette or choose_palette(source,duration,variant)
    args=["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-y","-threads","2"]
    if start is not None:args.extend(["-ss",str(start)])
    args.extend(["-i",str(source),"-i","brand_footer.png"])
    if length is not None:args.extend(["-t",str(duration)])
    args.extend(["-filter_complex_threads","1","-filter_complex",masked_graph(branded_filter(info,variant,palette,animate),info,regions,start or 0,duration),"-map","[v]","-map","0:a:0?",
          "-c:v","libx264","-preset","veryfast","-g","30","-crf","19","-maxrate","10000k","-bufsize","20000k",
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


def brand_supplied(source,output,code,tmp,progress=None,item=None,variant=0,palette=None):
    encode_brand(source,output,code,tmp,progress,item,variant=variant,palette=palette,animate=variant%STYLE_COUNT==2)


def smart_brand(source,output,code,tmp,item,db_path,analysis_progress=None,render_progress=None,variant=0):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    duration=float(probe(source)["format"]["duration"])
    if not .5<=duration<=300:raise SmartEditError("Treyler 5 daqiqagacha bo‘lishi kerak.")
    plan=analyze_trailer(source,duration,tmp,db_path,analysis_progress)
    palette=choose_palette(source,duration,variant)
    spans=plan["segments"];total=plan["output_seconds"]
    if len(spans)==1 and spans[0][0]<.1 and abs(spans[0][1]-duration)<.1:
        encode_brand(source,output,code,tmp,render_progress,item,variant=variant,palette=palette,animate=variant%STYLE_COUNT==2,regions=plan["regions"])
        return plan
    completed=0.;segments=[]
    for i,(a,b) in enumerate(spans):
        length=b-a
        part=tmp/f"smart_part{i}.mp4"
        def local_progress(n,t,base=completed):
            if render_progress:render_progress(min(total,base+n),total)
        encode_brand(source,part,code,tmp,local_progress,item,a,length,variant,palette,regions=plan["regions"],animate=(i==0 and variant%STYLE_COUNT==2))
        segments.append(part);completed+=length
    manifest=tmp/"smart_segments.txt";manifest.write_text("".join(f"file '{p.name}'\n" for p in segments))
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","concat","-safe","1","-i",str(manifest),
                    "-c","copy","-movflags","+faststart",str(output)],check=True,timeout=60,capture_output=True)
    if not output.exists() or output.stat().st_size<1000:raise SmartEditError("Montajlangan video yaroqsiz.")
    if render_progress:render_progress(total,total)
    return plan


def render(source,output,code,tmp,progress=None,item=None,variant=0,scan_result=None):
    info=probe(source);duration=float(info["format"]["duration"])
    if duration<4:raise ValueError("Video yaroqsiz")
    palette=choose_palette(source,duration,variant)
    metrics=sample_metrics(source,duration)
    plan=scan_result.result() if scan_result else {"trim":0,"regions":[]}
    spans=scene_plan(duration,[(0,plan["trim"])] if plan["trim"] else [],metrics)
    total=sum(b-a for a,b in spans)
    segments=[];completed=0.
    for i,(start,end) in enumerate(spans):
        out=Path(tmp)/f"part{i}.mp4"
        def update(n,t,base=completed):
            if progress:progress(min(total,base+n),total)
        encode_brand(source,out,code,tmp,update,item,start,end-start,variant,palette,regions=plan["regions"],animate=(i==0 and variant%STYLE_COUNT==2))
        segments.append(out);completed+=end-start
        if progress:progress(completed,total)
    manifest=Path(tmp)/"segments.txt";manifest.write_text("".join(f"file '{p.name}'\n" for p in segments))
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","concat","-safe","1","-i",str(manifest),
                    "-c","copy","-movflags","+faststart",str(output)],check=True,timeout=60,capture_output=True)


def cuts(master,tmp):
    # Two overlapping chronological edits from a single master. One-second GOP.
    duration=float(probe(master)["format"]["duration"])
    for name,start,end in (("short",0,duration*.67),("final",int(duration*.34),duration)):
        path=Path(tmp)/(name+".mp4")
        subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-ss",str(start),"-i",str(master),
                        "-t",str(end-start),"-c","copy","-movflags","+faststart",str(path)],
                       check=True,capture_output=True,timeout=60)
        if path.stat().st_size<1000:raise ValueError("Empty trailer")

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


def make_cover(source,output,item,tmp,cover_times=None,variant=0,regions=()):
    source=Path(source).resolve();output=Path(output).resolve();tmp=Path(tmp).resolve()
    info=probe(source);duration=float(info["format"]["duration"])
    write_brand_text(tmp,item["code"],item,variant)
    title=item["title"]
    lines=textwrap.wrap(title,width=25)
    if len(lines)>3:lines=lines[:3];lines[-1]=lines[-1][:24]+"…"
    (tmp/"cover_title.txt").write_text("\n".join(lines),encoding="utf-8")
    _,_,top,code_y,handle_y=frame_layout(info,variant,cover=True)
    bg,accent=choose_palette(source,duration,variant)
    title_y=code_y-155
    canvas=",".join([picture_filter(info,variant,bg,cover=True),
                   brand_label("cover_title.txt",40,title_y,5),
                   brand_label("brand_code.txt",50,code_y,color=accent)])
    moment=best_cover_time(source,duration,cover_times)
    graph=masked_graph(footer_graph(canvas,handle_y,variant,cover=True),info,regions,moment,.05)
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-threads","2","-ss",str(moment),"-i",str(source),
                    "-i","brand_footer.png","-filter_complex_threads","1","-filter_complex",graph,"-map","[v]","-frames:v","1","-threads","1","-q:v","2",str(output)],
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


async def upload_clean_movie(path,archive,caption,progress):
    from pyrogram import Client
    async with Client("kino-clean-upload",api_id=int(os.environ["API_ID"]),api_hash=os.environ["API_HASH"],
                      bot_token=os.environ["BOT_TOKEN"],in_memory=True,no_updates=True,max_concurrent_transmissions=1) as app:
        async def on_progress(current,total):progress(current,total)
        if Path(path).suffix==".mp4":
            sent=await app.send_video(int(archive) if str(archive).lstrip("-").isdigit() else archive,
                str(path),caption=caption[:1024],supports_streaming=True,progress=on_progress,parse_mode=None)
            kind="video";media=sent.video
        else:
            sent=await app.send_document(int(archive) if str(archive).lstrip("-").isdigit() else archive,
                str(path),caption=caption[:1024],progress=on_progress,parse_mode=None)
            kind="document";media=sent.document
        if not media or not media.file_id:raise OSError("Clean movie upload returned no file id")
        return kind,media.file_id,sent.id,int(media.file_size or Path(path).stat().st_size)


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
        self.description_lock=threading.Lock()
        with self.catalog.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS trailer_jobs (
                id TEXT PRIMARY KEY, code TEXT NOT NULL, file_id TEXT NOT NULL, file_size INTEGER NOT NULL,
                chat INTEGER NOT NULL, state TEXT NOT NULL, updated INTEGER NOT NULL, detail TEXT DEFAULT '')""")
            columns={r[1] for r in db.execute("PRAGMA table_info(trailer_jobs)")}
            for name,definition in (("choice","INTEGER DEFAULT 1"),("options","TEXT DEFAULT ''"),("blurb","TEXT DEFAULT ''"),("filename","TEXT DEFAULT ''"),("hint","TEXT DEFAULT ''"),("archive_chat","TEXT DEFAULT ''"),("archive_message","INTEGER DEFAULT 0"),("progress_message","INTEGER DEFAULT 0"),("trailer_archive_message","INTEGER DEFAULT 0"),("attempts","INTEGER DEFAULT 0"),("next_attempt","INTEGER DEFAULT 0"),("post_started","INTEGER DEFAULT 0"),("progress_text","TEXT DEFAULT ''"),("stage_index","INTEGER DEFAULT -1"),("stage_mask","INTEGER DEFAULT 0"),("trailer_file_id","TEXT DEFAULT ''"),("movie_file_size","INTEGER DEFAULT 0"),("preview_message","INTEGER DEFAULT 0"),("approved_at","INTEGER DEFAULT 0"),("style_variant","INTEGER NOT NULL DEFAULT 0"),("film_checked","INTEGER NOT NULL DEFAULT 0"),("film_scan_ok","INTEGER NOT NULL DEFAULT 0"),("original_file_id","TEXT DEFAULT ''"),("auto_publish","INTEGER NOT NULL DEFAULT 0")):
                if name not in columns: db.execute(f"ALTER TABLE trailer_jobs ADD COLUMN {name} {definition}")
            db.execute("UPDATE trailer_jobs SET stage_index=1,stage_mask=stage_mask|1 WHERE state='await_metadata'")
            db.execute("UPDATE trailer_jobs SET stage_index=5,stage_mask=stage_mask|31 WHERE state IN ('posting','unknown')")
            db.execute("UPDATE trailer_jobs SET stage_index=5,stage_mask=63 WHERE state='published'")
            db.execute("UPDATE trailer_jobs SET post_started=1 WHERE state IN ('posting','published','unknown') OR (state='failed' AND detail IN ('completed','failed','retryable','instagram_failed','pending_approval','draft'))")
            db.execute("UPDATE trailer_jobs SET state='queued' WHERE state='rendering'")

    def start(self):
        threading.Thread(target=self.publish_loop,daemon=True,name="scheduled-posts").start()
        threading.Thread(target=self.refresh_preview_buttons,daemon=True,name="preview-buttons").start()
        threading.Thread(target=self.loop,daemon=True,name="auto-trailer").start()
        threading.Thread(target=self.poll_loop,daemon=True,name="instagram-status").start()
        threading.Thread(target=self.queue_view_loop,daemon=True,name="queue-view").start()

    def queue(self,code,media,chat,hint="",archive="",archive_message=0,trailer=None,auto_publish=False):
        source=trailer or media
        with self.catalog.db() as db:
            db.execute("""INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message,trailer_file_id,movie_file_size,stage_mask,auto_publish)
                       VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()),code,media["file_id"],int(source.get("file_size") or 0),chat,int(time.time()),source.get("file_name",""),hint,archive,archive_message,
                        trailer["file_id"] if trailer else "",int(media.get("file_size") or 0),2 if trailer else 0,int(bool(auto_publish and not trailer))))
        self.wake.set()

    def queue_existing(self,code,title,genre,trailer,chat):
        with self.catalog.db() as db:
            item=db.execute("SELECT * FROM movies WHERE code=? AND kind IN ('video','document')",(code,)).fetchone()
            job=db.execute("SELECT * FROM trailer_jobs WHERE code=? ORDER BY updated DESC,rowid DESC LIMIT 1",(code,)).fetchone()
            if not item or not job or job["post_started"] or job["state"] not in ("await_metadata","failed","cancelled","queued","retry_wait"):return False
            # Preserve the existing full-movie file_id and previous archive message.
            db.execute("UPDATE movies SET title=?,year=0,genre=?,metadata_state='manual',metadata_source='' WHERE code=?",(title,genre,code))
            db.execute("UPDATE trailer_jobs SET state='superseded',updated=? WHERE id=?",(int(time.time()),job["id"]))
            db.execute("""INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message,trailer_file_id,movie_file_size,stage_mask,film_checked,film_scan_ok,original_file_id)
                       VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()),code,item["payload"],int(trailer.get("file_size") or 0) if trailer else job["movie_file_size"] or job["file_size"],chat,int(time.time()),trailer.get("file_name","") if trailer else job["filename"],title,
                        job["archive_chat"],job["archive_message"],trailer["file_id"] if trailer else "",job["movie_file_size"] or job["file_size"],2 if trailer else 0,job["film_checked"],job["film_scan_ok"],job["original_file_id"]))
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

    def video_path(self,job):
        suffix={2:".short.mp4",3:".final.mp4"}.get(job["choice"],".trailer.mp4")
        return self.cache_dir()/(job["id"]+suffix)

    def send_options(self,job):
        chat=job["chat"]
        jid=job["id"]
        scope="options:"+jid
        self.bot.clear_ui(chat,scope)
        ids=[]
        with tempfile.TemporaryDirectory(dir=self.cache_dir()) as tmp:
            for n,label in enumerate(("To‘liq","Kirish va rivoj","Keskin sahnalar"),1):
                path=self.video_path(dict(job,choice=n))
                sent=self.bot.api.upload_video(chat,archive_version(path,tmp),f"🎞 {job['code']} · {n}/3 · {label}")
                self.bot.remember_ui(chat,sent,scope)
                ids.append(sent["video"]["file_id"])
        with self.catalog.db() as db:
            if not db.execute("UPDATE trailer_jobs SET options=? WHERE id=? AND state='await_approval' AND choice=0",
                              (json.dumps(ids),jid)).rowcount:return
        buttons=[[button(str(n),f"pick:{jid}:{n}") for n in (1,2,3)],[button("❌ Bekor qilish","reject:"+jid)]]
        self.bot.remember_ui(chat,self.bot.say(chat,f"🎬 {job['code']} · Qaysi treylerni tanlaysiz?",reply_markup={"inline_keyboard":buttons}),scope)

    def choose(self,job,n):
        chat,jid=job["chat"],job["id"]
        if chat not in self.bot.admins or job["choice"] or not job["options"] or n not in (1,2,3):return
        item=self.catalog.get(job["code"])
        if not item:return
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        sent=self.bot.api.call("sendVideo",chat_id=archive,video=json.loads(job["options"])[n-1],
                               caption="🎞 TREYLER ARXIVI\n"+self.caption(item))
        with self.catalog.db() as db:
            changed=db.execute("""UPDATE trailer_jobs SET choice=?,trailer_archive_message=?
                WHERE id=? AND chat=? AND state='await_approval' AND choice=0""",
                (n,sent["message_id"],jid,chat)).rowcount
        if not changed:
            self.bot.api.call("deleteMessage",chat_id=archive,message_id=sent["message_id"])
            return
        self.bot.clear_ui(chat,"options:"+jid)
        fresh=self.waiting_job(jid,chat)
        if fresh:self.send_preview(fresh,item)

    def describe(self,job):
        jid,chat=job["id"],job["chat"]
        def work():
            try:
                item=self.catalog.get(job["code"])
                if not item:return
                text,ai=description(item)
                with self.catalog.db() as db:
                    if not db.execute("UPDATE trailer_jobs SET blurb=? WHERE id=? AND state='await_approval'",(text,jid)).rowcount:return
                fresh=self.waiting_job(jid,chat)
                if fresh:
                    self.send_preview(fresh,item)
                    if not ai:self.bot.say(chat,"AI ulanmagan yoki javob bermadi. Janrga mos tayyor matn qo‘yildi.")
            finally:self.description_lock.release()
        if self.description_lock.acquire(False):
            threading.Thread(target=work,daemon=True).start()
        else:self.bot.say(chat,"Tavsif tayyorlanmoqda.")

    def due_job(self):
        with self.catalog.db() as db:
            return db.execute("""SELECT * FROM trailer_jobs WHERE state='approved' AND approved_at>0
                AND approved_at<=? ORDER BY approved_at LIMIT 1""",(int(time.time()),)).fetchone()

    def publish_loop(self):
        while True:
            try:
                job=self.due_job()
                if job:self.publish_approved(job)
            except Exception as exc:
                LOG.warning("Post worker: %s",type(exc).__name__)
            time.sleep(3)

    def approval_action(self,job_id,chat,approve,scheduled=0):
        if chat not in self.bot.admins:return False
        with self.catalog.db() as db:
            row=db.execute("SELECT * FROM trailer_jobs WHERE id=? AND chat=?",(job_id,chat)).fetchone()
            if not row or row["post_started"]:return False
            if approve:
                if row["state"]!="await_approval" or not row["choice"] or not row["trailer_archive_message"]:return False
                changed=db.execute("UPDATE trailer_jobs SET state='approved',approved_at=?,updated=? WHERE id=? AND state='await_approval'",
                                   (scheduled or int(time.time()),int(time.time()),job_id)).rowcount
            else:
                if row["state"] not in ("await_approval","approved"):return False
                changed=db.execute("UPDATE trailer_jobs SET state='cancelled',updated=?,detail='admin_cancel' WHERE id=? AND state IN ('await_approval','approved')",
                                   (int(time.time()),job_id)).rowcount
        if changed:
            self.bot.clear_ui(chat,"cover:"+job_id)
            self.bot.clear_ui(chat,"studio:"+job_id)
            self.bot.clear_ui(chat,"options:"+job_id)
            if not approve:self.bot.clear_ui(chat,"preview:"+job_id,extra=(row["preview_message"],))
            elif scheduled:
                try:self.bot.api.call("editMessageReplyMarkup",chat_id=chat,message_id=row["preview_message"],reply_markup={"inline_keyboard":[]})
                except Exception:pass
            Progress(self,row).finish(f"📅 {row['code']} · {local_time(scheduled)} (Toshkent)" if scheduled else f"✅ Kino {row['code']}: Instagramga joylash tasdiqlandi." if approve else f"⏹ Kino {row['code']}: Instagram posti bekor qilindi.")
            self.wake.set()
        return bool(changed)

    def preview_markup(self,job):
        return {"inline_keyboard":[[button("📅 Avtopost","plan:"+job["id"]),button("📝 AI tavsif","desc:"+job["id"])],[
            {"text":"📲 Instagramga joylash","callback_data":"approve:"+job["id"]},
            {"text":"🔄 Qayta ishlash","callback_data":"rework:"+job["id"]},
            {"text":"❌ Bekor qilish","callback_data":"reject:"+job["id"]}],
            [{"text":"🎨 Uslub tanlash","callback_data":"studio:"+job["id"]},
             {"text":"🖼 Muqova tanlash","callback_data":"covers:"+job["id"]}]]}

    def refresh_preview_buttons(self):
        with self.catalog.db() as db:
            rows=db.execute("SELECT * FROM trailer_jobs WHERE state='await_approval' AND post_started=0 AND preview_message>0").fetchall()
        for row in rows:
            if row["chat"] not in self.bot.admins:continue
            try:self.bot.api.call("editMessageReplyMarkup",chat_id=row["chat"],message_id=row["preview_message"],reply_markup=self.preview_markup(row))
            except Exception:LOG.warning("Preview button refresh unavailable")

    def rework(self,job_id,chat,variant=None):
        if chat not in self.bot.admins or (variant is not None and not 0<=variant<STYLE_COUNT):return False
        with self.catalog.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM trailer_jobs WHERE id=? AND chat=? AND state='await_approval' AND post_started=0",(job_id,chat)).fetchone()
            if not row or not db.execute("SELECT 1 FROM movies WHERE code=?",(row["code"],)).fetchone():return False
            db.execute("UPDATE trailer_jobs SET state='superseded',updated=?,detail='rework' WHERE id=?",(int(time.time()),job_id))
            db.execute("""INSERT INTO trailer_jobs(id,code,file_id,file_size,chat,state,updated,filename,hint,archive_chat,archive_message,trailer_file_id,movie_file_size,stage_mask,style_variant,film_checked,film_scan_ok,original_file_id)
                        VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()),row["code"],row["file_id"],row["file_size"],chat,int(time.time()),row["filename"],row["hint"],row["archive_chat"],row["archive_message"],
                        row["trailer_file_id"],row["movie_file_size"],2 if row["trailer_file_id"] else 0,(int(row["style_variant"])+1)%STYLE_COUNT if variant is None else variant,row["film_checked"],row["film_scan_ok"],row["original_file_id"]))
        self.bot.clear_ui(chat,"cover:"+job_id)
        self.bot.clear_ui(chat,"studio:"+job_id)
        self.bot.clear_ui(chat,"preview:"+job_id,extra=(row["preview_message"],row["progress_message"]))
        self.wake.set()
        return True

    def waiting_job(self,job_id,chat):
        if chat not in self.bot.admins:return None
        with self.catalog.db() as db:
            return db.execute("SELECT * FROM trailer_jobs WHERE id=? AND chat=? AND state='await_approval' AND post_started=0",(job_id,chat)).fetchone()

    def studio(self,job_id,chat):
        job=self.waiting_job(job_id,chat)
        if not job:return False
        choices=[{"text":name+(" ✓" if i==job["style_variant"] else ""),"callback_data":f"style:{job_id}:{i}"} for i,name in enumerate(STYLE_NAMES)]
        buttons=[choices[i:i+3] for i in range(0,len(choices),3)]
        self.bot.clear_ui(chat,"studio:"+job_id)
        self.bot.clear_ui(chat,"cover:"+job_id)
        self.bot.remember_ui(chat,self.bot.say(chat,"🎨 Uslubni tanlang.",reply_markup={"inline_keyboard":buttons}),"studio:"+job_id)
        return True

    def cover_choices(self,job_id,chat):
        job=self.waiting_job(job_id,chat)
        if not job:return False
        source=self.video_path(job)
        if not source.is_file():return False
        self.bot.clear_ui(chat,"cover:"+job_id)
        self.bot.clear_ui(chat,"studio:"+job_id)
        try:
            duration=float(probe(source)["format"]["duration"])
            for n,fraction in enumerate((0.16,0.48,0.78),1):
                target=self.cache_dir()/(job_id+f".cover-choice-{n}.jpg")
                subprocess.run(["ffmpeg","-nostdin","-v","error","-y","-threads","1","-ss",str(max(0,min(duration-.05,duration*fraction))),"-i",str(source),"-frames:v","1","-q:v","2","-threads","1",str(target)],check=True,timeout=20,capture_output=True)
                sent=self.bot.api.upload_photo(chat,target,f"🖼 Muqova {n}/3",{"inline_keyboard":[[{"text":"✅ Tanlash","callback_data":f"cover_pick:{job_id}:{n}"}]]})
                self.bot.remember_ui(chat,sent,"cover:"+job_id)
            return True
        except Exception as exc:
            self.bot.clear_ui(chat,"cover:"+job_id)
            self.bot.report_error("Muqova",exc,job["code"])
            return False

    def pick_cover(self,job_id,chat,number):
        job=self.waiting_job(job_id,chat)
        if not job or number not in (1,2,3):return False
        candidate=self.cache_dir()/(job_id+f".cover-choice-{number}.jpg")
        if not candidate.is_file():return False
        target=self.cache_dir()/(job_id+".cover.jpg")
        temporary=target.with_suffix(".tmp")
        shutil.copyfile(candidate,temporary);os.replace(temporary,target)
        self.bot.clear_ui(chat,"cover:"+job_id)
        self.bot.clear_ui(chat,"studio:"+job_id)
        item=self.catalog.get(job["code"])
        caption=f"🎞 TREYLER TAYYOR • ✅ {number}-muqova tanlandi\n\n"+instagram_caption(item,job["blurb"])
        try:
            if not job["preview_message"]:raise ValueError("Preview missing")
            self.bot.api.call("editMessageCaption",chat_id=chat,message_id=job["preview_message"],caption=caption[:1024],reply_markup=self.preview_markup(job))
        except Exception:
            # Preserve the main video and keep control buttons available.
            self.bot.remember_ui(chat,self.bot.say(chat,f"✅ {number}-muqova tanlandi.",reply_markup=self.preview_markup(job)),"studio:"+job_id)
        return True

    def clear_previous_trailers(self,job):
        # Preserve previous IDs if removal fails so movie deletion can retry.
        with self.catalog.db() as db:
            old=db.execute("SELECT id,archive_chat,trailer_archive_message FROM trailer_jobs WHERE code=? AND state='superseded' AND trailer_archive_message>0",(job["code"],)).fetchall()
        for row in old:
            if not row["archive_chat"] or row["trailer_archive_message"]==job["trailer_archive_message"]:continue
            try:
                if self.bot.api.call("deleteMessage",chat_id=row["archive_chat"],message_id=row["trailer_archive_message"]) is True:
                    with self.catalog.db() as db:db.execute("UPDATE trailer_jobs SET trailer_archive_message=0 WHERE id=?",(row["id"],))
            except Exception:LOG.warning("Previous trailer retained in archive")

    def send_preview(self,job,item):
        if not job["choice"]:return self.send_options(job)
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        message=job["trailer_archive_message"]
        if not archive or not message:raise OSError("Treyler arxivda topilmadi")
        markup=self.preview_markup(job)
        caption="🎞 TREYLER TAYYOR — tasdiqlashingiz kutilmoqda\n\n"+instagram_caption(item,job["blurb"])
        self.bot.clear_ui(job["chat"],"preview:"+job["id"],extra=(job["preview_message"],))
        sent=self.bot.api.call("copyMessage",chat_id=job["chat"],from_chat_id=archive,message_id=message,
                              caption=caption[:1024],reply_markup=markup)
        self.bot.remember_ui(job["chat"],sent,"preview:"+job["id"])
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
            rows=db.execute("""SELECT j.code,j.state,j.approved_at,j.post_started,j.progress_text,j.next_attempt,
                j.detail,j.stage_index,j.stage_mask,j.trailer_file_id,m.title FROM trailer_jobs j LEFT JOIN movies m ON m.code=j.code WHERE j.state IN ('queued','rendering','retry_wait','await_approval','approved','posting') AND m.code IS NOT NULL
                ORDER BY CASE j.state WHEN 'rendering' THEN 0 WHEN 'posting' THEN 1
                WHEN 'await_approval' THEN 2 WHEN 'approved' THEN 3 WHEN 'retry_wait' THEN 4 WHEN 'failed' THEN 5 WHEN 'await_metadata' THEN 6 WHEN 'unknown' THEN 7 WHEN 'queued' THEN 8 ELSE 9 END,
                CASE WHEN j.state='queued' THEN j.updated ELSE -j.updated END LIMIT 10""").fetchall()
        labels={"queued":"Navbatda","rendering":"Tayyorlanmoqda","retry_wait":"Qayta urinish kutilmoqda","posting":"Instagramda tekshirilmoqda","await_approval":"Tasdiqlash kutilmoqda","approved":"Instagramga yuborish navbatida"}
        msg="🛒 Savat"
        buttons=[]
        place=0
        for row in rows:
            code=row["code"];state=row["state"]
            title=row["title"] or ""
            msg+=f"\n\n🎬 {code}"+(f" — {title[:80]}" if title and title!="Aniqlanmoqda" else "")+f"\n{labels.get(state,state)}"
            if state=="queued":
                place+=1
                msg+=f" • Navbat: {place}\n⌛ Qolgan: navbatga bog‘liq"
            if state=="retry_wait":
                msg+=f"\n⌛ Qayta urinishgacha: {minutes(max(0,row['next_attempt']-time.time()))}"
            elif state=="await_approval":
                msg+="\n⌛ Qolgan: tasdiqlashingizga bog‘liq"
            elif state=="approved":
                msg+="\n📅 "+local_time(row["approved_at"])+" · Toshkent" if row["approved_at"]>time.time() else "\n⌛ Instagramga yuborilmoqda"
            elif state in ("rendering","posting") and not row["progress_text"]:
                msg+="\n⏳ Foiz: hisoblanmoqda\n⌛ Qolgan: hisoblanmoqda"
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
        sent=self.bot.menu_message(chat,msg,reply_markup=markup)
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
                for suffix in (".short.mp4",".final.mp4",".mp4",".trailer.mp4",".cover.jpg",".cover-choice-1.jpg",".cover-choice-2.jpg",".cover-choice-3.jpg",".clean.mp4",".clean.mkv",".clean.json",".clean.working.mp4",".clean.working.mkv",".clean.tmp"):
                    (cache/(row["id"]+suffix)).unlink(missing_ok=True)

    def free_space(self,needed,keep):
        cache=self.cache_dir()
        if shutil.disk_usage(cache).free>=needed:return
        with self.catalog.db() as db:
            candidates=db.execute("SELECT id FROM trailer_jobs WHERE state IN ('await_metadata','failed','cancelled','duplicate','published','unknown') AND id!=? ORDER BY updated",(keep,)).fetchall()
        for row in candidates:
            for ext in (".mp4",".clean.mp4",".clean.mkv",".clean.working.mp4",".clean.working.mkv",".clean.json"):
                (cache/(row["id"]+ext)).unlink(missing_ok=True)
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
        self.bot.report_error("Treyler",exc,job["code"])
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
        # Movies edited before a new render can already have a tracked archive post.
        if not job["archive_message"] and "archive_message" in item.keys() and item["archive_message"]:
            with self.catalog.db() as db:
                db.execute("UPDATE trailer_jobs SET archive_chat=?,archive_message=? WHERE id=?",(item["archive_chat"],item["archive_message"],job["id"]))
                job=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
            archive=job["archive_chat"] or archive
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

    def prepare_movie(self,job,source,tmp,status,scan_result):
        if job["film_checked"]:
            scan_result.set_result({"trim":0,"regions":[]})
            return source
        base=self.cache_dir()/(job["id"]+".clean")
        plan_path=Path(str(base)+".json")
        def check_progress(label,n,t):
            if not self.active(job):raise InterruptedError("Cancelled")
            status.set(label,n,t)
        if plan_path.is_file():
            plan=json.loads(plan_path.read_text())
        else:
            info=probe(source);duration=float(info["format"]["duration"])
            plan=scan_film_ads(source,duration,tmp,self.catalog.path,lambda n,t:check_progress("🎞 Reklama tekshirilmoqda",n,t))
            partial=plan_path.with_suffix(".tmp")
            partial.write_text(json.dumps(plan))
            os.replace(partial,plan_path)
        if not plan["ocr_available"]:
            # Low-confidence scan never publishes automatically or edits video.
            plan["trim"]=0.;plan["regions"]=[]
        scan_result.set_result(plan)
        if not plan["trim"] and not plan["regions"]:
            with self.catalog.db() as db:
                db.execute("UPDATE trailer_jobs SET film_checked=?,film_scan_ok=? WHERE id=? AND state='rendering'",
                           (int(plan["ocr_available"]),int(plan["ocr_available"]),job["id"]))
            plan_path.unlink(missing_ok=True)
            if not plan["ocr_available"]:self.notify(job,"⚠️ Reklama OCR ishlamadi. Kino o‘zgartirilmadi; treylerni tekshiring.")
            return source
        # Keep a verified output between archive/upload retries. Do not recode twice.
        cleaned=next((Path(str(base)+ext) for ext in (".mp4",".mkv") if Path(str(base)+ext).is_file()),None)
        if not cleaned:
            cleaned=clean_film(source,Path(str(base)+".mp4"),probe(source),plan,
                               lambda n,t:check_progress("🎞 Kino montaj qilinmoqda",n,t))
        self.notify(job,f"🎞 Reklama montaji: boshidan {plan['trim']:.2f} soniya, {len(plan['regions'])} ta lokal xiralashtirish bo‘lagi. Asl video saqlandi.")
        return cleaned or source

    def archive_clean_movie(self,job,item,source,cleaned,status):
        if cleaned==source:return job,item
        archive=job["archive_chat"] or self.catalog.setting("archive_channel")
        if not archive:raise OSError("Archive not configured")
        def upload_progress(n,t):
            if not self.active(job):raise InterruptedError("Cancelled")
            status.set("📁 Tahrirlangan kino yuklanmoqda",n,t)
        caption="🎬 KINO ARXIVI\n"+self.caption(item)
        kind,file_id,mid,size=asyncio.run(asyncio.wait_for(upload_clean_movie(cleaned,archive,caption,upload_progress),timeout=14400))
        # Update both catalog and job in one transaction; original file remains
        # available as an internal reference. Never change the catalog on failed/cancelled upload.
        with self.catalog.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state,file_id FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
            if not row or row["state"]!="rendering" or row["file_id"]!=item["payload"]:raise InterruptedError("Cancelled")
            if not db.execute("UPDATE movies SET kind=?,payload=?,archive_chat=?,archive_message=? WHERE code=? AND payload=?",
                (kind,file_id,str(archive),mid,job["code"],item["payload"])).rowcount:raise InterruptedError("Movie changed")
            db.execute("UPDATE trailer_jobs SET original_file_id=CASE WHEN original_file_id='' THEN file_id ELSE original_file_id END,file_id=?,file_size=?,movie_file_size=?,archive_chat=?,archive_message=?,film_checked=1,film_scan_ok=1 WHERE id=?",
                       (file_id,size,size,str(archive),mid,job["id"]))
            fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
        source.unlink(missing_ok=True)
        cleaned.unlink(missing_ok=True)
        (self.cache_dir()/(job["id"]+".clean.json")).unlink(missing_ok=True)
        return fresh,self.catalog.get(job["code"])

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
                    cleaned=next((cache/(job["id"]+ext) for ext in (".clean.mp4",".clean.mkv") if (cache/(job["id"]+ext)).is_file()),source) if not job["film_checked"] else source
                    if item["metadata_state"]!="pending" and ready.is_file() and ready_cover.is_file() and (supplied or all((cache/(job["id"]+ext)).is_file() for ext in (".short.mp4",".final.mp4"))):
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
                            plan=smart_brand(source,output,job["code"],tmp,item,self.catalog.path,analysis_progress,render_progress,job["style_variant"])
                            result=f"🎞 Kino {job['code']}: montaj tayyor — {plan['source_seconds']:.0f} soniyadan {plan['output_seconds']:.0f} soniya."
                            if plan["ad_segments"]:result+=f"\nReklama belgisi aniqlangan {plan['ad_segments']} ta bo‘lak olib tashlandi."
                            elif plan["ocr_available"]:result+="\nNamunaviy kadrlarda aniq reklama belgisi topilmadi."
                            else:result+="\nReklama yozuvlarini tekshirish imkoni bo‘lmadi."
                            self.notify(job,result)
                        else:
                            # Reuse one encode for all three chronological cuts.
                            scan_result=Future()
                            def build():
                                def check(n,t):
                                    if not self.active(job):raise InterruptedError()
                                render(source,output,job["code"],tmp,check,item,job["style_variant"],scan_result)
                                cuts(output,tmp)
                            # Select scenes during OCR. Both encoders use the same verified coordinates.
                            with ThreadPoolExecutor(max_workers=1) as pool:
                                staged=pool.submit(build)
                                try:
                                    cleaned=self.prepare_movie(job,source,tmp,status,scan_result)
                                finally:
                                    if not scan_result.done():scan_result.cancel()
                                staged.result()
                            if not self.active(job):raise InterruptedError()
                            for name in ("short","final"):
                                os.replace(tmp/(name+".mp4"),cache/(job["id"]+"."+name+".mp4"))
                        status.step(2,True)
                        status.set("🖼 Instagram muqovasi tayyorlanmoqda",0,1,True,30)
                        make_cover(cleaned if not supplied else source,cover,item,tmp,plan["cover_times"] if plan else None,job["style_variant"],plan["regions"] if plan else ())
                        status.step(3,True)
                        status.set("🖼 Muqova tayyor",1,1,True)
                        os.replace(output,ready);os.replace(cover,ready_cover)
                        output=ready;cover=ready_cover
                    if not self.active(job):raise InterruptedError("Cancelled")
                    status.set("📁 Kino va treyler arxivga saqlanmoqda",0,1,True,30)
                    if not supplied and cleaned!=source:
                        job,item=self.archive_clean_movie(job,item,source,cleaned,status)
                    self.archive_metadata(job,item)
                    if supplied or job["trailer_archive_message"]:
                        self.archive_trailer(job,item,output)
                    else:
                        with self.catalog.db() as db:
                            db.execute("UPDATE trailer_jobs SET choice=0 WHERE id=?",(job["id"],))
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
                    fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
                    if not db.execute("UPDATE trailer_jobs SET state='await_approval',approved_at=0,stage_index=5,stage_mask=stage_mask|31,updated=? WHERE id=? AND state='rendering'",
                                      (int(time.time()),job["id"])).rowcount:return
                    fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
                try:
                    status.finish(f"👀 Kino {job['code']}: "+("Treyler tayyor. Tasdiqlang." if fresh["choice"] else "3 ta treyler tayyor. Bittasini tanlang."))
                    self.send_preview(fresh,item)
                    self.clear_previous_trailers(fresh)
                except Exception as exc:
                    # A timed-out preview may still arrive. Do not approve or publish implicitly.
                    with self.catalog.db() as db:
                        changed=db.execute("UPDATE trailer_jobs SET state=CASE WHEN attempts>=3 THEN 'failed' ELSE 'retry_wait' END,attempts=attempts+1,next_attempt=?,updated=?,detail=? WHERE id=? AND state='await_approval'",
                            (int(time.time())+30,int(time.time()),type(exc).__name__,job["id"])).rowcount
                    if changed:status.finish(f"⚠️ Kino {job['code']}: tayyor videoni yuborishda xato. Savatni tekshiring.")

    def publish_approved(self,job):
        if job["state"]!="approved" or not 0<job["approved_at"]<=time.time():return
        item=self.catalog.get(job["code"])
        cache=self.cache_dir();output=self.video_path(job);cover=cache/(job["id"]+".cover.jpg")
        status=Progress(self,job)
        if not item or not output.is_file() or not cover.is_file():
            self.mark(job,"failed","preview_artifact_missing")
            self.bot.report_error("Instagram",FileNotFoundError(),job["code"])
            status.finish(f"⚠️ Kino {job['code']}: tayyor fayl topilmadi. Savatdan qayta urining.")
            return
        with self.catalog.db() as db:
            if not db.execute("UPDATE trailer_jobs SET state='posting',post_started=1,updated=? WHERE id=? AND state='approved' AND approved_at>0",
                              (int(time.time()),job["id"])).rowcount:return
        status.set("📲 Instagramga yuborilmoqda",0,0,True)
        try:
            data=submit(output,instagram_caption(item,job["blurb"]),job["id"],cover)
            with self.catalog.db() as db:
                fresh=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
            self.result(fresh,data)
        except urllib.error.HTTPError as exc:
            self.bot.report_error("Instagram",exc,job["code"])
            if exc.code in (400,401,403,413,422,429):
                if self.finalize_post(job,"failed",str(exc.code)):
                    with self.catalog.db() as db:db.execute("UPDATE trailer_jobs SET post_started=0,approved_at=0 WHERE id=?",(job["id"],))
                status.finish(f"⚠️ Kino {job['code']}: Instagramga joylanmadi ({exc.code}).")
            else:LOG.warning("Upload response uncertain; checking status")
        except Exception as exc:
            self.bot.report_error("Instagram",exc,job["code"]);LOG.warning("Upload response uncertain; checking status")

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
                    job=db.execute("SELECT * FROM trailer_jobs WHERE state='queued' OR (state='retry_wait' AND next_attempt<=?) ORDER BY updated LIMIT 1",(int(time.time()),)).fetchone()
                if job:
                    self.process(job)
            except Exception as exc:
                LOG.warning("Trailer worker: %s",type(exc).__name__)
                self.bot.report_error("Treyler",exc)
            self.wake.wait(10);self.wake.clear()






