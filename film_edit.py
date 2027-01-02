"""Bounded, conservative advertisement detection for admin-supplied media.

Commercial text and the requested click TV corner overlay are eligible; credits, studio marks, bare handles and
unrecognized images never trigger edits. Never remove ownership marks.
"""
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import time
import threading
from pathlib import Path
from smart_edit import ocr_location

AD = re.compile(r"\b(?:advertisement|paid promotion|sponsored ad|promo\s*code|promokod|reklama|реклама|промокод)\b", re.I)
ACTION = re.compile(r"\b(?:buy|order|discount|sale|bonus|code|shop|offer|chegirma|sotib|buyurtma|bonus|купи|скидка|заказ|бонус|код|акция)\b", re.I)
CREDIT = re.compile(r"copyright|©|all rights reserved|rights reserved|watermark|production|studio|studios|pictures|directed by|present[s]?\b|distribution|distributor|translation|translator|tarjima|dublyaj|озвуч|перевод|студи|прав[ао]|режисс", re.I)
LABEL = re.compile(r"\b(?:advertisement|paid promotion|sponsored ad|reklama|реклама)\b", re.I)

def ad_text(text):
    return bool(AD.search(text) and ACTION.search(text) and not CREDIT.search(text))

def read_regions(tsv, width, height, offset_y=0, full_height=None):
    """Return normalized candidate regions from a single text block."""
    blocks={}
    all_text=[]
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        try:
            word=row["text"].strip()
            if not word or float(row["conf"])<45:continue
            x,y,w,h=(int(row[k]) for k in ("left","top","width","height"))
            if min(w,h)<=0:continue
            blocks.setdefault((row["page_num"],row["block_num"]),[]).append((word,x,y,w,h))
            all_text.append(word)
        except (KeyError,ValueError,TypeError):continue
    # Don't change frames carrying explicit credit/ownership text.
    if CREDIT.search(" ".join(all_text)):return []
    out=[]
    full_height=full_height or height
    groups=list(blocks.values())
    # OCR often places separate lines of one advertisement in separate blocks.
    # Combine only nearby horizontally aligned blocks, never the entire frame.
    def bounds(words):
        return (min(a[1] for a in words),min(a[2] for a in words),
                max(a[1]+a[3] for a in words),max(a[2]+a[4] for a in words))
    # Look for the specific small corner legend even if OCR splits it into blocks.
    corner=[w for group in groups for w in group if w[1]+w[3]<=width*.19 and w[2]+w[4]+offset_y<=full_height*.16]
    label="".join(w[0] for w in sorted(corner,key=lambda w:w[1])).casefold()
    if re.search(r"cl[i1l]ck[.·_-]*tv",label):
        out.append({"card":False,"box":(0.,0.,.15,.125),"text":"click tv"})
    combined=[]
    for i,left in enumerate(groups):
        x,y,r,b=bounds(left)
        for right in groups[i+1:]:
            X,Y,R,B=bounds(right)
            gap=max(0,Y-b,y-B)
            overlap=min(r,R)-max(x,X)
            if gap<=height*.10 and overlap>=min(r-x,R-X)*.55:
                combined.append(sorted(left+right,key=lambda w:(w[2]//max(1,height//35),w[1])))
    for words in groups+combined:
        text=" ".join(a[0] for a in words)
        if not ad_text(text):continue
        x=min(a[1] for a in words)/width
        y=(min(a[2] for a in words)+offset_y)/full_height
        r=max(a[1]+a[3] for a in words)/width
        b=(max(a[2]+a[4] for a in words)+offset_y)/full_height
        w=r-x;h=b-y
        # Large centrally positioned, explicitly labeled ad card; not subtitles.
        card=bool(LABEL.search(text) and w>=.30 and h>=.10 and .25<y+h/2<.75)
        edge=bool(y<.22 or b>.78 or x<.12 or r>.88)
        if card or (edge and w*h<.22 and h<.23):
            pad=.007
            out.append({"card":card,"box":(max(0,x-pad),max(0,y-pad),min(1,r+pad),min(1,b+pad)),
                        "text":" ".join(text.casefold().split())})
    return out

def same(a,b):
    return a["text"]==b["text"] and a["card"]==b["card"] and max(abs(x-y) for x,y in zip(a["box"],b["box"]))<.045

def scan(source,duration,tmp,db_path,progress=None):
    """Scan up to ~60 low-resolution frames, seek rather than decode full film."""
    binary,env=ocr_location(db_path)
    plan={"trim":0.,"regions":[],"ocr_available":False,"samples":0}
    if not binary or duration<2:return plan
    try:
        langs=subprocess.check_output([binary,"--list-langs"],env=env,stderr=subprocess.DEVNULL,timeout=5).decode().splitlines()
    except (OSError,subprocess.SubprocessError):return plan
    lang="+".join(x for x in ("eng","rus","uzb") if x in langs)
    if not lang:return plan
    cache={}
    frame=Path(tmp)/"ad_frame.pgm"
    def frame_at(t):
        t=round(max(.1,min(duration-.1,t)),2)
        if t in cache:return cache[t]
        if progress:progress(len(cache),64)
        try:
            subprocess.run(["ffmpeg","-nostdin","-v","error","-y","-ss",str(t),"-threads","1","-i",str(source),
                            "-frames:v","1","-vf","scale=800:-2,format=gray","-threads","1",str(frame)],
                           check=True,timeout=12,capture_output=True)
            with frame.open("rb") as f:
                header=f.readline(); size=f.readline()
                while size.startswith(b"#"):size=f.readline()
                w,h=map(int,size.split())
                depth=f.readline().strip()
                pixels=f.read()
            if header.strip()!=b"P5" or depth!=b"255" or len(pixels)!=w*h:raise ValueError("Not 8-bit PGM")
            result=subprocess.check_output([binary,str(frame),"stdout","-l",lang,"--psm","11","tsv"],
                                           env=env,timeout=8,stderr=subprocess.DEVNULL).decode(errors="replace")
            candidates=read_regions(result,w,h)
            # Small lower/upper banners sometimes get lost in a busy full
            # frame. Recheck only the two edge bands on distributed samples.
            # Never use this fallback if ownership text appeared in the frame.
            if not candidates and t>=2 and not CREDIT.search(result):
                edge=Path(tmp)/"ad_edge.pgm";rows=max(1,int(h*.24))
                for offset in (h-rows,0):
                    edge.write_bytes(f"P5\n{w} {rows}\n255\n".encode()+pixels[offset*w:(offset+rows)*w])
                    try:
                        txt=subprocess.check_output([binary,str(edge),"stdout","-l",lang,"--psm","11","tsv"],
                                    env=env,timeout=5,stderr=subprocess.DEVNULL).decode(errors="replace")
                        candidates.extend(r for r in read_regions(txt,w,rows,offset,h) if not r["card"])
                    except (OSError,subprocess.SubprocessError):pass
                    if candidates:break
            cache[t]=candidates;plan["ocr_available"]=True
        except (OSError,ValueError,subprocess.SubprocessError):cache[t]=None
        return cache[t]
    # Only remove a contiguous, confirmed opening card. Never jump past a
    # clean or unreadable frame. Two matching positive observations required.
    first=frame_at(.25) or []
    second=frame_at(.9) or []
    card=next((a for a in first if a["card"] and any(same(a,b) for b in second)),None)
    if card:
        last=.9
        for t in range(2,min(31,int(duration-1))+1,2):
            results=frame_at(t)
            if not results or not any(same(card,x) for x in results):
                # Refine to quarter seconds; don't cut the first clean frame.
                for u in (last+.25,last+.5,last+.75,last+1,last+1.25,last+1.5):
                    if u>=t:break
                    if not any(same(card,x) for x in (frame_at(u) or [])):break
                    last=u
                break
            last=float(t)
        if last>=.9 and last<min(30,duration-1):plan["trim"]=last
    # Sparse distributed checks. A banner is blurred only within a short,
    # locally verified run, not the entire duration based on a single frame.
    intervals=[]
    stamps=sorted({round(.7+(duration-1.4)*i/16,2) for i in range(17) if duration>1.4})
    # Repeated instances across the film form a persistent small overlay.
    hits=[t for t in stamps if any(r["text"]=="click tv" for r in (frame_at(t) or []))]
    if len(hits)>=3 and hits[-1]-hits[0]>=duration*.45:
        intervals.append((plan["trim"],duration,(0.,0.,.15,.125)))
    for t in stamps:
        if t<plan["trim"] or len(cache)>54:continue
        regions=frame_at(t) or []
        for region in regions:
            if region["card"] or (region["text"]=="click tv" and intervals and intervals[0][1]==duration):continue
            end=min(duration-.1,t+1)
            if end<t+.3 or not any(same(region,b) for b in (frame_at(end) or [])):continue
            start=t
            for u in (t-1,t-2):
                if u<plan["trim"] or u<.1 or len(cache)>60:break
                if not any(same(region,b) for b in (frame_at(u) or [])):break
                start=u
            for u in (t+2,t+3,t+4):
                if u>=duration-.1 or len(cache)>60:break
                if not any(same(region,b) for b in (frame_at(u) or [])):break
                end=u
            intervals.append((start,end,region["box"]))
            break
    # Merge overlapping confirmations with identical (within tolerance) box.
    for a,b,box in sorted(intervals):
        match=next((x for x in plan["regions"] if a<=x[1]+.05 and max(abs(i-j) for i,j in zip(box,x[2]))<.025),None)
        if match:match[1]=max(match[1],b)
        else:plan["regions"].append([a,b,box])
    plan["samples"]=len(cache)
    plan["ocr_available"]=bool(cache) and sum(v is not None for v in cache.values())>=max(2,math.ceil(len(cache)*.8))
    if progress:progress(64,64)
    return plan

def blur_graph(regions, width, height, trim=0):
    """Localized soft blur, with timeline relative to the trimmed output."""
    graph=[];label="0:v:0"
    for i,(start,end,box) in enumerate(regions):
        if end<=trim:continue
        x,y,r,b=box
        px=max(0,min(width-2,int(x*width)//2*2))
        py=max(0,min(height-2,int(y*height)//2*2))
        pw=min(width-px,max(2,math.ceil((r*width-px)/2)*2))
        ph=min(height-py,max(2,math.ceil((b*height-py)/2)*2))
        pw-=pw%2;ph-=ph%2
        if min(pw,ph)<4:continue
        rad=max(1,min(12,pw//4,ph//4))
        graph.append(f"[{label}]split=2[base{i}][roi{i}];[roi{i}]crop={pw}:{ph}:{px}:{py},boxblur={rad}:2[blur{i}];"
                     f"[base{i}][blur{i}]overlay={px}:{py}:enable='between(t,{max(0,start-trim):.3f},{end-trim:.3f})'[v{i}]")
        label=f"v{i}"
    return ";".join(graph),label

def clean_film(source,target,info,plan,progress=None):
    """One pass at source resolution. No encode at all when no ad is found.
    The caller uploads only after verifying this new file; source stays intact.
    """
    trim=plan["trim"];regions=plan["regions"]
    if not trim and not regions:return None
    streams=info["streams"]
    video=next(s for s in streams if s.get("codec_type")=="video" and not s.get("disposition",{}).get("attached_pic"))
    # Preserve unsupported/rotated/HDR/multivideo sources untouched rather than
    # silently drop tracks or alter colors. Matroska retains subtitle tracks.
    if sum(s.get("codec_type")=="video" for s in streams)!=1 or video.get("color_transfer") in ("smpte2084","arib-std-b67") or video.get("tags",{}).get("rotate") or any(s.get("rotation") for s in video.get("side_data_list",[])):
        raise ValueError("Video formati xavfsiz montajga mos emas")
    duration=float(info["format"]["duration"])-trim
    width,height=int(video["width"]),int(video["height"])
    if width%2 or height%2:raise ValueError("Video o‘lchami mos emas")
    graph,label=blur_graph(regions,width,height,trim)
    # Simple sources use streamable MP4; other sources use an MKV document.
    mp4=all(s.get("codec_type") in ("video","audio") for s in streams)
    final=Path(target).with_suffix(".mp4" if mp4 else ".mkv")
    target=final.with_name(final.stem+".working"+final.suffix)
    target.unlink(missing_ok=True)
    guess=Path(source).stat().st_size
    if shutil.disk_usage(target.parent).free<guess+200*1024*1024:raise OSError("Disk full for clean movie")
    args=["ffmpeg","-nostdin","-v","error","-y","-ss",str(trim),"-threads","1","-i",str(source),"-filter_complex_threads","1"]
    if graph:args+=["-filter_complex",graph,"-map",f"[{label}]"]
    else:args+=["-map","0:v:0"]
    args+=["-map","0:a?"]
    if not mp4:args+=["-map","0:s?","-map","0:t?","-c:s","copy","-c:t","copy"]
    maxrate=max(160,int(min(guess*1.1,1800*1024*1024)*8/max(1,duration)/1000)-160*sum(s.get("codec_type")=="audio" for s in streams))
    args+=["-map_metadata","0","-c:v","libx264","-preset","superfast","-crf","21","-maxrate",f"{maxrate}k","-bufsize",f"{maxrate*2}k","-threads","1","-pix_fmt","yuv420p",
           "-c:a","aac","-b:a","160k"]
    if mp4:args+=["-movflags","+faststart"]
    args+=["-progress","pipe:1","-nostats",str(target)]
    deadline=time.monotonic()+max(240,duration*12)
    try:
        with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True) as proc:
            timer=threading.Timer(max(240,duration*12),proc.kill)
            timer.daemon=True;timer.start()
            try:
                for line in proc.stdout:
                    if time.monotonic()>deadline:raise TimeoutError("Movie encode timed out")
                    if line.startswith("out_time_us="):
                        try:n=int(line.split("=",1)[1])/1e6
                        except ValueError:continue
                        if shutil.disk_usage(target.parent).free<80*1024*1024:raise OSError("Disk full during encode")
                        if progress:progress(min(duration,max(0,n)),duration)
                if proc.wait()!=0:raise OSError("Movie encode failed")
            finally:
                timer.cancel()
                if proc.poll() is None:proc.kill();proc.wait()
        if not target.is_file() or target.stat().st_size<1000 or target.stat().st_size>=2000*1024*1024:raise OSError("Clean movie size invalid")
        output=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_format","-show_streams","-of","json",str(target)],timeout=30))
        if abs(float(output["format"]["duration"])-duration)>max(1.5,duration*.002):raise OSError("Clean movie duration mismatch")
        for typ in ("audio","subtitle","attachment"):
            if sum(s.get("codec_type")==typ for s in streams)!=sum(s.get("codec_type")==typ for s in output["streams"]):raise OSError("Clean movie track mismatch")
        if progress:progress(duration,duration)
        os.replace(target,final)
        return final
    except BaseException:
        target.unlink(missing_ok=True)
        raise
