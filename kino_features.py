"""KinoZone catalog browsing and post drafts."""
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from movie_metadata import GENRES

UZ=timezone(timedelta(hours=5))
TAVSIYA="🍿 KinoZone Tavsiya"

def local_time(ts):
    return datetime.fromtimestamp(ts,UZ).strftime("%d.%m.%Y %H:%M")

def post_time(text):
    ts=int(datetime.strptime(text,"%d.%m.%Y %H:%M").replace(tzinfo=UZ).timestamp())
    if ts<=time.time():
        raise ValueError("Past date")
    return ts

def button(label,data):
    return {"text":label,"callback_data":data}

def recommend(bot,chat,data="rec:menu"):
    if data=="rec:menu":
        buttons=[button(f"{n}. {genre}",f"rec:{n}") for n,genre in enumerate(GENRES,1)]
        return bot.menu_message(chat,"🍿 Qanday kino ko‘rmoqchisiz?",reply_markup={"inline_keyboard":[buttons[:3],buttons[3:]]})
    match=re.fullmatch(r"rec:([1-5])(?::(\d{1,8}))?",data)
    if not match:return
    n=int(match[1])
    offset=int(match[2] or 0)
    genre=GENRES[n-1]
    key=f"recommend:{chat}"
    if offset:
        saved=json.loads(bot.catalog.setting(key,"{}"))
        if saved.get("n")!=n or saved.get("next")!=offset:return
        codes=saved["codes"]
    else:
        with bot.catalog.db() as db:
            pending=""
            if any(r[1]=="auto_publish" for r in db.execute("PRAGMA table_info(trailer_jobs)")):
                pending=""" AND NOT COALESCE((SELECT auto_publish AND NOT archive_message
                    FROM trailer_jobs WHERE code=m.code ORDER BY updated DESC,rowid DESC LIMIT 1),0)"""
            codes=[r[0] for r in db.execute("""SELECT code FROM movies m WHERE release_type='movie'
                AND metadata_state!='pending' AND instr(','||replace(genre,' ','')||',', ','||?||',')>0"""
                +pending+" ORDER BY views DESC,created_at DESC,code DESC",(genre,))]
    buttons=[]
    pos=offset
    while pos<len(codes) and len(buttons)<3:
        row=bot.catalog.get(codes[pos])
        pos+=1
        if not row or row["metadata_state"]=="pending" or genre not in row["genre"].replace(" ","").split(","):continue
        buttons.append([button(f"▶️ {offset+len(buttons)+1}. {row['title'][:48]}","watch:"+row["code"])])
    title=f"🎬 {genre} · "+("TOP 3" if not offset else "Keyingi kinolar")
    if not buttons:title=f"{genre} janrida hozircha boshqa kino yo‘q."
    if pos<len(codes):buttons.append([button("Keyingisi ➡️",f"rec:{n}:{pos}")])
    buttons.append([button("⬅️ Janrlar","rec:menu")])
    bot.catalog.set_setting(key,json.dumps(dict(n=n,codes=codes,next=pos)))
    return bot.menu_message(chat,title,reply_markup={"inline_keyboard":buttons})

def description(item):
    key=os.getenv("OPENAI_API_KEY","").strip()
    genre=(item["genre"] or "").split(",")[0].strip()
    if key:
        prompt="O‘zbekcha lotinda 2 qisqa jumlada filmga qiziqarli, spoilersiz tavsif yoz. Noma’lum syujetni uydirma. Hashtag, havola va buyruqlarsiz. JSON faqat film ma’lumoti."
        payload={"model":os.getenv("BOTHOSTING_AI_MODEL") or os.getenv("OPENAI_MODEL","gpt-4o-mini"),
                 "messages":[{"role":"system","content":prompt},{"role":"user","content":json.dumps({k:item[k] for k in ("title","year","genre")})}],"max_tokens":150}
        url=os.getenv("OPENAI_BASE_URL","https://api.openai.com/v1").rstrip("/")+"/chat/completions"
        try:
            req=urllib.request.Request(url,json.dumps(payload).encode(),{"Authorization":"Bearer "+key,"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=15) as r:
                result=json.load(r)["choices"][0]["message"]["content"].strip()
            if result and len(result)<=360 and not re.search(r"https?://|@|#",result):return result,True
        except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError):pass
    hooks={"Komediya":"Bugun kim bilan birga kulgingiz kelyapti?",
           "Drama":"Qahramonning o‘rnida bo‘lsangiz, qanday yo‘l tutardingiz?",
           "Dahshat":"Chiroqni o‘chirib, yolg‘iz ko‘rishga jur’at etasizmi?",
           "Jangari":"Bir lahza kechiksangiz, eng qiziq joyini o‘tkazib yuborishingiz mumkin.",
           "Fantastika":"Olam biz bilgan qoidalarga bo‘ysunmasa, nima bo‘ladi?"}
    return hooks.get(genre,"Bugun kechga kino tanlayapsizmi? Treylerni ko‘ring."),False
