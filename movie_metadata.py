"""Conservative title identification using the uploaded file and Wikidata metadata."""
import json
import os
import re
import shutil
import subprocess
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

GENRES=("Komediya","Drama","Dahshat","Jangari","Fantastika")
LANGS="en|ru|uz"
API="https://www.wikidata.org/w/api.php"
YEAR=re.compile(r"\b(19[0-9]{2}|20[0-3][0-9])\b")


def norm(s):
    return " ".join(re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",s).casefold(),re.UNICODE))


def clean(s):
    s=Path(str(s or "").strip()).name
    s=re.sub(r"\.(mp4|mkv|avi|mov|webm|m4v|ts)$","",s,flags=re.I)
    s=re.sub(r"[._]+"," ",s)
    year=YEAR.search(s)
    s=re.split(r"\b(?:19[0-9]{2}|20[0-3][0-9]|2160p|1080p|720p|480p|BluRay|WEB[- ]?DL|WEBRip|HDRip|x264|x265|HEVC|H264|H265|DVDRip|AAC|UZBEK|UZBEKCHA|TARJIMA)\b",s,1,flags=re.I)[0]
    s=re.sub(r"[@#][\w]+|https?://\S+","",s).strip(" -_[]()")
    n=norm(s)
    if len(n)<3 or len(n)>100 or n.isdigit() or re.fullmatch(r"(video|movie|film|kino|telegram|untitled|output|source|file)( \d+)?",n):
        return "",0
    return s, int(year.group()) if year else 0


def get(**params):
    url=API+"?"+urllib.parse.urlencode({"format":"json",**params})
    request=urllib.request.Request(url,headers={"User-Agent":"KinoZoneQR/1.0 (film metadata lookup; contact @kinozoneqrbot)"})
    with urllib.request.urlopen(request,timeout=8) as response:
        return json.load(response)


def values(entity,prop):
    return [x["mainsnak"]["datavalue"]["value"] for x in entity.get("claims",{}).get(prop,[])
            if x.get("rank")!="deprecated" and "datavalue" in x.get("mainsnak",{})]


def genres_from_labels(labels):
    g=" ".join(labels).casefold()
    out=[]
    for name,pattern in [
        ("Komediya",r"comed|комед|komedi"),
        ("Drama",r"drama|драм|melodrama"),
        ("Dahshat",r"horror|ужас|dahshat|qo.rqinch"),
        ("Jangari",r"action|martial arts|бойев|боевик|jangari"),
        ("Fantastika",r"science fiction|sci-fi|fantasy|фантаст|фэнтези|fantastika")]:
        if re.search(pattern,g): out.append(name)
    return out


def title_lookup(title,year=0):
    target=norm(title)
    if not target: return None
    ids=[]
    languages=("ru","en","uz") if re.search(r"[А-Яа-яЁё]",title) else ("en","uz","ru")
    for language in languages:
        data=get(action="wbsearchentities",search=title,language=language,limit=10,type="item")
        for row in data.get("search",[]):
            if norm(row.get("label",""))==target or norm(row.get("match",{}).get("text",""))==target:
                if row["id"] not in ids: ids.append(row["id"])
        if len(ids)>=12: break
    if not ids: return None
    entities=get(action="wbgetentities",ids="|".join(ids[:20]),props="labels|aliases|descriptions|claims",languages=LANGS).get("entities",{})
    matches=[]
    for q,e in entities.items():
        labels=[x["value"] for x in e.get("labels",{}).values()]
        aliases=[x["value"] for a in e.get("aliases",{}).values() for x in a]
        titles=[x.get("text","") for x in values(e,"P1476") if isinstance(x,dict)]
        if target not in {norm(x) for x in labels+aliases+titles}: continue
        types={x.get("id") for x in values(e,"P31") if isinstance(x,dict)}
        desc=" ".join(x["value"] for x in e.get("descriptions",{}).values()).casefold()
        if not (types.intersection({"Q11424","Q24869","Q506240","Q18011172"}) or
                (values(e,"P345") and re.search(r"\bfilm\b|movie|фильм|кинофильм|film[i]?",desc))): continue
        years=sorted({int(x["time"][1:5]) for x in values(e,"P577") if isinstance(x,dict) and re.match(r"\+[0-9]{4}",x.get("time",""))})
        if year and (not years or min(abs(y-year) for y in years)>1): continue
        if not years: continue
        label=e.get("labels",{}).get("uz",{}).get("value") or e.get("labels",{}).get("en",{}).get("value") or (titles+labels+[title])[0]
        gids=[x.get("id") for x in values(e,"P136") if isinstance(x,dict) and x.get("id")]
        matches.append((q,label,year if year in years else years[0],gids,min((abs(y-year) for y in years),default=100) if year else 0))
    if year and matches:
        best=min(m[4] for m in matches); matches=[m for m in matches if m[4]==best]
    if len(matches)!=1: return None
    q,label,y,gids,_=matches[0]
    if not gids: return {"title":label,"year":y,"genre":"","source":q}
    data=get(action="wbgetentities",ids="|".join(dict.fromkeys(gids[:30])),props="labels",languages=LANGS).get("entities",{})
    all_labels=[v["value"] for e in data.values() for v in e.get("labels",{}).values()]
    return {"title":label,"year":y,"genre":", ".join(genres_from_labels(all_labels)),"source":q}


def ocr_candidates(source,duration,tmp,db_path,progress=None):
    binary=shutil.which("tesseract")
    env=os.environ.copy()
    if not binary:
        root=Path(db_path).resolve().parent/"ocr"/"usr"
        binary=str(root/"bin"/"tesseract")
        if not Path(binary).exists(): return []
        env["LD_LIBRARY_PATH"]=str(root/"lib"/"x86_64-linux-gnu")+":"+env.get("LD_LIBRARY_PATH","")
        env["TESSDATA_PREFIX"]=str(root/"share"/"tesseract-ocr"/"5"/"tessdata")
    if duration<5: return []
    counts={}
    image=Path(tmp)/"ocr.jpg"
    stamps=[sec for sec in (5,12,20,32,45,60,80,105,135,175,220,270) if sec<duration*0.25]
    for index,sec in enumerate(stamps):
        if progress:progress(index,len(stamps))
        try:
            subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-threads","1","-ss",str(sec),"-i",str(source),"-frames:v","1","-vf","scale=960:-2","-threads","1",str(image)],timeout=20,check=True,capture_output=True)
            txt=subprocess.check_output([binary,str(image),"stdout","-l","eng+rus+uzb","--psm","11"],env=env,timeout=10,stderr=subprocess.DEVNULL).decode(errors="ignore")
        except (OSError,subprocess.SubprocessError): continue
        lines=[x.strip() for x in txt.splitlines() if x.strip()]
        for line in lines[:8]:
            c,_=clean(line)
            # Title cards are short; ignore common credit/subtitle lines.
            if len(c)<5 or not 1<=len(c.split())<=7 or re.search(r"present|production|studio|directed|copyright|pictures|www|subtit|режисс|студи",c,re.I): continue
            n=norm(c)
            if not n or sum(x.isalpha() for x in n)<5: continue
            counts[n]=(c,counts.get(n,("",0))[1]+1)
    if progress:progress(len(stamps),len(stamps))
    return [c for c,count in sorted(counts.values(),key=lambda x:(x[1],len(x[0])),reverse=True) if count>=2][:6]


def identify(source,info,filename,hint,tmp,db_path,lookup=title_lookup,progress=None):
    tags=info.get("format",{}).get("tags",{})
    candidates=[]
    for raw in (hint,filename,tags.get("title"),tags.get("TITLE")):
        c,y=clean(raw)
        if c and (c,y) not in candidates: candidates.append((c,y))
    for c,y in candidates:
        try:
            found=lookup(c,y)
            if found: return found
        except (OSError,ValueError,KeyError): pass
    duration=float(info.get("format",{}).get("duration") or 0)
    for c in ocr_candidates(source,duration,tmp,db_path,progress):
        try:
            found=lookup(c,0)
            if found: return found
        except (OSError,ValueError,KeyError): pass
    return None
