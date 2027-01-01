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
        # Six timeline windows, four short seek samples each; O(1) work
        # rather than decoding every frame of a feature-length film.
        out=[]
        for slot in range(6):
            previous=None
            for fraction in (.18,.39,.60,.81):
                t=(slot+fraction)*duration/6
                try:
                    frame=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-ss",str(t),"-threads","1","-i",str(source),
                        "-frames:v","1","-vf","scale=96:54,format=gray","-threads","1","-f","rawvideo","pipe:1"],timeout=10)
                    if len(frame)!=96*54:continue
                    mean=sum(frame)/len(frame)
                    contrast=math.sqrt(sum((v-mean)**2 for v in frame)/len(frame))
                    motion=sum(abs(a-b) for a,b in zip(frame,previous))/len(frame) if previous else 0
                    out.append((t,min(motion,30)*1.15+min(contrast,55)*.65,mean<14 or contrast<3,motion))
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
    # Select 7–8 second windows across the timeline using motion and contrast;
    # preserve chronological order and avoid cutting into excluded intervals.
    count=6;length=8.5;total=duration;selected=[]
    for slot in range(count):
        lo=total*slot/count;hi=total*(slot+1)/count
        options=[]
        for a,b in allowed:
            low=max(a,lo);high=min(b,hi)
            if high-low<3:continue
            span=min(length,high-low)
            starts=([max(low,min(high-span,t-span/2)) for t,_,_,_ in metrics if low<=t<high]+[low] if duration>300 else [low+i*2 for i in range(int(max(0,high-low-span)//2)+1)])
            starts.append(high-span)
            for start in starts:
                frames=[(score,dark) for t,score,dark,motion in metrics if start<=t<start+span]
                score=sum(0 if dark else x for x,dark in frames)/len(frames) if frames else 0
                score+=min(span,length)*1.2
                options.append((score,start,start+span))
        if options:
            _,a,b=max(options,key=lambda x:x[0]);selected.append((a,b))
    selected=merge(selected,duration)
    # If too little survives the windows, use the clean intervals sequentially, never exceed 60 seconds.
    if sum(b-a for a,b in selected)<min(25,available):
        selected=[];left=min(55,available)
        for a,b in allowed:
            if left<1:break
            end=min(b,a+left)
            if end-a>=1:selected.append((a,end));left-=end-a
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

