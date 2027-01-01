"""Conservative, offline scene sampling and promotional-card detection for supplied trailers."""
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

class SmartEditError(ValueError):
    pass

PROMO=re.compile(r"obuna\s*(?:bo.l|bol|qil)|kanal(?:ga|imiz)|subscribe|follow\s+(?:us|our|me)|join\s+(?:our|the)\s+channel|подпиш|подпис|вступайте|телеграм\s*канал|reklama|реклам|promo\s*code|promokod|промокод|yuklab\s*oling|скачивайте",re.I)
CONTACT=re.compile(r"https?://|www\.|t\s*\.\s*me[/\s]|@[a-z0-9_]{4,}|telegram|телеграм|instagram|инстаграм|youtube|ютуб|\bkanal\b|\bchannel\b|канал|\.uz\b|\.com\b",re.I)
EXPLICIT=re.compile(r"\b(?:reklama|реклама|promokod|промокод)\b|promo\s*code",re.I)

def promo_card(text):
    text=" ".join((text or "").casefold().split())
    # A bare website/username or credit is not sufficient evidence of a separate advert.
    return bool(EXPLICIT.search(text) or (PROMO.search(text) and CONTACT.search(text)))

def merge(intervals,duration):
    out=[]
    for a,b in sorted((max(0,a),min(duration,b)) for a,b in intervals if b>a):
        if b<=a:continue
        if out and a<=out[-1][1]+0.2:out[-1]=(out[-1][0],max(out[-1][1],b))
        else:out.append((a,b))
    return out

def complement(intervals,duration):
    start=0.;out=[]
    for a,b in merge(intervals,duration):
        if a-start>=1.0:out.append((start,a))
        start=max(start,b)
    if duration-start>=1.0:out.append((start,duration))
    return out

def sample_metrics(source,duration):
    if duration>300:
        # Sample short contiguous bursts: motion is measured within a shot,
        # not between unrelated scenes minutes apart. Bound decoder work.
        out=[]
        stride=96*54
        for slot in range(16):
            t=duration*(.04+.82*(slot+.5)/16)
            try:
                data=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-ss",str(t),"-threads","1","-i",str(source),
                    "-t","6","-vf","fps=1,scale=96:54,format=gray","-an","-threads","1","-f","rawvideo","pipe:1"],timeout=15)
                previous=None
                for i in range(0,len(data)-stride+1,stride):
                    frame=data[i:i+stride]
                    mean=sum(frame)/stride
                    contrast=math.sqrt(sum((v-mean)**2 for v in frame)/stride)
                    motion=sum(abs(a-b) for a,b in zip(frame,previous))/stride if previous else 0
                    score=min(motion,24)*1.1+min(contrast,55)*.65-max(0,motion-35)*.6
                    out.append((t+i//stride,score,mean<14 or contrast<3,motion))
                    previous=frame
            except (OSError,subprocess.SubprocessError):continue
        return out
    try:
        data=subprocess.check_output(["ffmpeg","-nostdin","-loglevel","error","-threads","2","-i",str(source),
               "-t",str(duration),"-vf","fps=1/2,scale=96:54,format=gray","-an","-f","rawvideo","pipe:1"],
               timeout=max(30,int(duration*.7+15)))
    except (OSError,subprocess.SubprocessError):return []
    stride=96*54;out=[];last=None
    for i in range(0,len(data)-stride+1,stride):
        frame=data[i:i+stride];mean=sum(frame)/stride
        contrast=math.sqrt(sum((x-mean)**2 for x in frame)/stride)
        motion=sum(abs(a-b) for a,b in zip(frame,last))/stride if last else 0.
        # Sharp scene changes are allowed; flat black or blank cards are not interesting.
        score=min(motion,30)*1.15+min(contrast,55)*.65
        dark=mean<14 or contrast<3
        out.append((i//stride*2+1,score,dark,motion))
        last=frame
    return out

def ocr_location(db_path):
    binary=shutil.which("tesseract");env=os.environ.copy()
    env["OMP_THREAD_LIMIT"]="1"
    if binary:return binary,env
    root=Path(db_path).resolve().parent/"ocr"/"usr"
    path=root/"bin"/"tesseract"
    if not path.is_file():return None,env
    env["LD_LIBRARY_PATH"]=str(root/"lib"/"x86_64-linux-gnu")+":"+env.get("LD_LIBRARY_PATH","")
    env["TESSDATA_PREFIX"]=str(root/"share"/"tesseract-ocr"/"5"/"tessdata")
    return str(path),env

def scan_promos(source,duration,tmp,db_path,progress=None):
    binary,env=ocr_location(db_path)
    if not binary:return [],False
    # Examine opening/ending and distributed frames, with a strict bounded sample count.
    stamps=sorted({float(round(max(.1,min(duration-.15,t)),1)) for t in
                   [0.5,2.5,duration-2,duration-0.6]+[duration*i/12 for i in range(1,12)] if duration>.5})
    adverts=[];success=0
    image=Path(tmp)/"promo_scan.jpg"
    for i,t in enumerate(stamps):
        if progress:progress(i,max(1,len(stamps)))
        try:
            # Central crop excludes most persistent corner credits; only clear promotional text counts.
            subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-threads","1","-ss",str(t),"-i",str(source),
                "-frames:v","1","-vf","crop=trunc(iw*0.90/2)*2:trunc(ih*0.84/2)*2,scale=960:-2","-threads","1",str(image)],
                timeout=12,check=True,capture_output=True)
            txt=subprocess.check_output([binary,str(image),"stdout","-l","eng+rus+uzb","--psm","11"],env=env,timeout=8,stderr=subprocess.DEVNULL).decode(errors="ignore")
            success+=1
            if promo_card(txt):adverts.append((max(0,t-2.5),min(duration,t+3.5)))
        except (OSError,subprocess.SubprocessError):continue
    if progress:progress(len(stamps),max(1,len(stamps)))
    return merge(adverts,duration),bool(success)

def scene_plan(duration,adverts,metrics):
    if duration<.5:raise SmartEditError("Treyler juda qisqa.")
    excluded=list(adverts)
    # Only trim sustained black/blank frames at the ends (not narrative dark scenes).
    if metrics:
        front=0.
        for t,score,dark,motion in metrics:
            if t>10 or not dark:break
            front=t+1
        tail=duration
        for t,score,dark,motion in reversed(metrics):
            if t<duration-10 or not dark:break
            tail=max(0,t-1)
        if front>=4:excluded.append((0,front))
        if duration-tail>=4:excluded.append((tail,duration))
    allowed=complement(excluded,duration)
    available=sum(b-a for a,b in allowed)
    if not allowed or available<max(1.0,min(8.,duration*.25)):raise SmartEditError("Treylerda yetarli toza sahna qolmadi.")
    # Preserve a short clip (except confirmed promotional or blank segments).
    if available<=60:return allowed
    # Prefer longer coherent excerpts and chronological escalation.
    # Keep the ending of feature films out of the candidate pool.
    limit=duration*.86 if duration>300 else duration
    candidates=[]
    for a,b in allowed:
        b=min(b,limit)
        if b-a<6:continue
        span=min(16.,b-a)
        starts={max(a,min(b-span,t-3)) for t,_,dark,_ in metrics if a<=t<b and not dark}
        for start in sorted(starts):
            frames=[(score,dark,motion) for t,score,dark,motion in metrics if start<=t<start+span]
            if len(frames)<2 or sum(d for _,d,_ in frames)>len(frames)/4:continue
            scores=[s for s,d,_ in frames if not d]
            if not scores:continue
            strength=.65*sum(scores)/len(scores)+.35*max(scores)
            strength-=sum(m>40 for _,_,m in frames)*2
            candidates.append((strength,start,start+span))
    # Three connected excerpts instead of six disconnected flashes.
    selected=[]
    for score,a,b in sorted(candidates,reverse=True):
        if any(a<end+3 and b>start-3 for start,end in selected):continue
        selected.append((a,b))
        if len(selected)==3:break
    selected=sorted(selected)
    if sum(b-a for a,b in selected)<min(25,available):
        # Fall back to a contiguous clean excerpt rather than random cuts.
        pool=[(a,min(b,limit)) for a,b in allowed if min(b,limit)-a>=1]
        if not pool:raise SmartEditError("Treyler uchun xavfsiz sahna topilmadi.")
        a,b=max(pool,key=lambda p:p[1]-p[0])
        selected=[(a,min(b,a+55))]
    return selected

def analyze_trailer(source,duration,tmp,db_path,progress=None):
    if progress:progress("Kadrlar tahlil qilinmoqda",0,1)
    metrics=sample_metrics(source,duration)
    if progress:progress("Kadrlar tahlil qilinmoqda",1,1)
    adverts,ocr_ok=scan_promos(source,duration,tmp,db_path,
         (lambda n,t:progress("Reklama yozuvlari tekshirilmoqda",n,t)) if progress else None)
    spans=scene_plan(duration,adverts,metrics)
    return {"segments":spans,"source_seconds":duration,"output_seconds":sum(b-a for a,b in spans),
            "ad_segments":len(adverts),"ocr_available":ocr_ok,
            "cover_times":[a+(b-a)*.45 for a,b in spans]}

