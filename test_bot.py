import tempfile
import unittest
import subprocess
import shutil
from pathlib import Path
from main import Bot, Catalog, DEFAULT_ARCHIVE, post_text
from auto_trailer import AutoTrailer, instagram_caption, frame_layout, brand_supplied, make_cover, probe
from movie_metadata import clean, genres_from_labels
from smart_edit import promo_card, scene_plan

class FakeAPI:
    def __init__(self): self.calls=[]
    def upload_photo(self,chat,path,caption,markup):
        self.calls.append(("sendPhoto",{"chat_id":chat,"caption":caption,"reply_markup":markup}))
        return {"message_id":100+len(self.calls)}
    def upload_animation(self,chat,caption,markup):
        self.calls.append(("sendAnimationUpload",{"chat_id":chat,"caption":caption,"reply_markup":markup}))
        return {"animation":{"file_id":"welcome-file-id"}}
    def call(self, method, **params):
        self.calls.append((method, params))
        if method=="getMe": return {"id":99}
        if method=="deleteMessage":return True
        if method in ("sendVideo","sendDocument","sendMessage","copyMessage"):return {"message_id":100+len(self.calls)}
        if method=="getChat": return {"id":-1005973142233,"type":"channel"}
        if method=="getChatMember": return {"status":"administrator" if params["user_id"]==99 else "left","can_post_messages":True}
        return {}

class KinoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=Catalog(str(Path(self.temp.name)/"test.db"))
        self.db.set_setting("archive_channel",DEFAULT_ARCHIVE)
        self.api=FakeAPI(); self.bot=Bot(self.api,self.db,{1})

    def message(self,uid,text=None,**fields):
        self.bot.handle({"message":{"from":{"id":uid},"chat":{"id":uid,"type":"private"},"message_id":12,"text":text,**fields}})

    def test_roles_and_only_start(self):
        self.message(1,"/start")
        self.assertEqual(self.api.calls[-1][0],"sendAnimationUpload")
        self.assertIn("Maroqli tomosha",self.api.calls[-1][1]["caption"])
        self.assertIn("⚙️ Admin ofis",str(self.api.calls[-1]))
        self.assertNotIn("Kino qo‘shish",str(self.api.calls[-1]))
        self.message(1,"⚙️ Admin ofis")
        self.assertIn("🛒 Savat",str(self.api.calls[-1]))
        for removed in ("📸 Post yuklash","🔗 Havola qo‘shish","🎞 Treyler yasash","🎭 Janrlar","🗑 Kino o‘chirish"):
            self.assertNotIn(removed,str(self.api.calls[-1]))
        old_menu=self.db.ui_ids(1,"menu")
        self.message(1,"🎬 Kino qo‘shish")
        self.assertTrue(old_menu)
        self.assertTrue(all(any(m=="deleteMessage" and p.get("message_id")==mid for m,p in self.api.calls) for mid in old_menu))
        self.assertIn("🗑 Kino o‘chirish",str(self.api.calls[-1]))
        self.message(2,"/start")
        self.assertEqual(self.api.calls[-1][0],"sendAnimation")
        self.assertEqual(self.api.calls[-1][1]["animation"],"welcome-file-id")
        self.assertNotIn("Kino qo‘shish",str(self.api.calls[-1]))
        self.assertNotIn("Admin ofis",str(self.api.calls[-1]))
        self.message(2,"/admin")
        self.assertIn("Faqat /start",str(self.api.calls[-1]))
        self.message(1,"⚙️ Majburiy kanal")
        self.message(1,"@testchannel")
        self.message(2,"12345")
        self.assertNotIn("obuna",str(self.api.calls[-1]))
        self.message(1,"⚙️ Majburiy kanal")
        self.message(1,"on")
        self.message(2,"12345")
        self.assertIn("obuna",str(self.api.calls[-1]))

    def test_archive_and_movie_code(self):
        self.bot.auto_trailer=AutoTrailer(self.bot,post_text)
        self.message(1,"⚙️ Admin ofis")
        self.message(1,"➕ Kino qo‘shish")
        self.message(1,"Original")
        self.assertIn("Русский",str(self.api.calls[-1]))
        self.message(1,"🇺🇿 O‘zbekcha")
        self.message(1,"🎬 Kino")
        self.assertIn("Komediya",str(self.api.calls[-1]))
        self.message(1,"Jangari")
        self.message(1,video={"file_id":"clip","file_size":1000,"duration":35})
        self.assertIn("To‘liq kino",str(self.api.calls[-1]))
        self.assertFalse(self.db.latest())
        self.message(1,video={"file_id":"movie","file_size":1624439231})
        code=self.db.latest()[0]["code"]
        self.assertFalse(any(m=="copyMessage" for m,_ in self.api.calls))
        item=self.db.get(code)
        self.assertEqual(item["title"],"Original")
        self.assertEqual(item["year"],0)
        self.assertEqual(item["genre"],"Jangari")
        caption=instagram_caption(item)
        # Layout checks for portrait, landscape, square and rotated content.
        for w,h,expected in ((1080,1920,(1080,1920)),(1920,1080,(1080,608)),(1080,1080,(1080,1080))):
            info={"streams":[{"codec_type":"video","width":w,"height":h}]}
            self.assertEqual(frame_layout(info)[:2],expected)
        rotated={"streams":[{"codec_type":"video","width":1920,"height":1080,"side_data_list":[{"rotation":90}]}]}
        self.assertEqual(frame_layout(rotated)[:2],(1080,1920))
        for variant in range(5):
            tall={"streams":[{"codec_type":"video","width":720,"height":1280}]}
            self.assertEqual(frame_layout(tall,variant)[:3],(1080,1920,0))

        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            work=Path(self.temp.name)
            for variant,(w,h) in enumerate(((180,320),(320,180),(240,240))):
                source=work/f"source-{w}-{h}.mp4";output=work/f"output-{w}-{h}.mp4";cover=work/f"cover-{w}-{h}.jpg"
                subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",f"color=c=blue:s={w}x{h}:r=25:d=0.6","-c:v","libx264","-threads","1",str(source)],check=True,timeout=20)
                brand_supplied(source,output,code,work,item=item,variant=variant)
                make_cover(source,cover,item,work,variant=variant)
                for path in (output,cover):
                    stream=probe(path)["streams"][0]
                    self.assertEqual((stream["width"],stream["height"]),(1080,1920))
        self.assertEqual(caption.count("#"),5)
        self.assertIn("#JangariKino",caption)
        self.assertIn("@kinozoneqrbot",caption)
        self.assertTrue(promo_card("Telegram kanalga obuna bo‘ling t.me/other"))
        self.assertFalse(promo_card("@cinema_credit"))
        edited=scene_plan(150,[(0,8),(140,150)],[])
        self.assertLessEqual(sum(b-a for a,b in edited),60)
        self.assertTrue(all(a>=8 and b<=140 for a,b in edited))
        self.assertEqual(scene_plan(30,[],[]),[(0,30)])
        self.message(2,"/start "+code)
        self.assertEqual(self.api.calls[-1][0],"sendVideo")
        self.assertEqual(self.api.calls[-1][1]["video"],"movie")
        with self.db.db() as db:
            job=db.execute("SELECT * FROM trailer_jobs").fetchone()
            self.assertEqual(job["file_id"],"movie")
            self.assertEqual(job["trailer_file_id"],"clip")
            self.assertEqual(job["file_size"],1000)
        self.assertTrue(self.bot.auto_trailer.cancel(code))
        self.assertTrue(self.bot.auto_trailer.retry(code))
        self.assertFalse(self.bot.auto_trailer.retry(code))
        with self.db.db() as db:
            db.execute("UPDATE trailer_jobs SET state='await_approval',trailer_archive_message=12 WHERE id=?",(job["id"],))
            waiting=db.execute("SELECT * FROM trailer_jobs WHERE id=?",(job["id"],)).fetchone()
        self.bot.auto_trailer.send_preview(waiting,item)
        self.assertEqual(self.api.calls[-1][0],"copyMessage")
        self.assertIn("Instagramga joylash",str(self.api.calls[-1][1]))
        self.assertIn("Qayta ishlash",str(self.api.calls[-1][1]))
        self.assertIn("Muqova tanlash",str(self.api.calls[-1][1]))
        self.assertTrue(self.bot.auto_trailer.studio(job["id"],1))
        self.assertIn("Sovuq aksent",str(self.api.calls[-1]))
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            cache=self.bot.auto_trailer.cache_dir()
            shutil.copyfile(output,cache/(job["id"]+".trailer.mp4"))
            self.assertTrue(self.bot.auto_trailer.cover_choices(job["id"],1))
            self.assertEqual(sum(m=="sendPhoto" for m,_ in self.api.calls),3)
            mids=self.db.ui_ids(1,"cover:"+job["id"])
            self.assertEqual(len(mids),3)
            self.assertTrue(self.bot.auto_trailer.pick_cover(job["id"],1,2))
            self.assertFalse(self.db.ui_ids(1,"cover:"+job["id"]))
            removed={p["message_id"] for m,p in self.api.calls if m=="deleteMessage" and p["chat_id"]==1}
            self.assertTrue(set(mids)<=removed)
            self.assertTrue((cache/(job["id"]+".cover.jpg")).is_file())
        self.assertFalse(self.bot.auto_trailer.studio(job["id"],2))
        self.bot.auto_trailer.publish_approved(waiting)
        self.assertFalse(self.bot.auto_trailer.rework(job["id"],2))
        preview_ids=self.db.ui_ids(1,"preview:"+job["id"])
        self.assertTrue(preview_ids)
        self.assertTrue(self.bot.auto_trailer.rework(job["id"],1))
        self.assertFalse(self.db.ui_ids(1,"preview:"+job["id"]))
        self.assertFalse(self.bot.auto_trailer.approval_action(job["id"],1,True))
        self.assertFalse(self.bot.auto_trailer.rework(job["id"],1))
        with self.db.db() as db:
            rerender=db.execute("SELECT * FROM trailer_jobs WHERE code=? AND state='queued'",(code,)).fetchone()
            self.assertNotEqual(rerender["id"],job["id"])
            self.assertEqual(rerender["style_variant"],1)
            self.assertEqual(rerender["trailer_file_id"],job["trailer_file_id"])
            self.assertEqual(rerender["post_started"],0)
            db.execute("UPDATE trailer_jobs SET state='await_approval',trailer_archive_message=13 WHERE id=?",(rerender["id"],))
        self.assertFalse(self.bot.auto_trailer.approval_action(rerender["id"],2,True))
        self.assertTrue(self.bot.auto_trailer.approval_action(rerender["id"],1,True))
        self.assertFalse(self.bot.auto_trailer.approval_action(rerender["id"],1,True))
        self.assertTrue(self.bot.auto_trailer.approval_action(rerender["id"],1,False))

        self.message(1,"➕ Kino qo‘shish")
        self.message(1,"Original")
        self.message(1,"🇷🇺 Русский")
        self.message(1,"🎬 Kino")
        self.message(1,"Drama")
        self.message(1,video={"file_id":"clip2","file_size":2000})
        self.message(1,video={"file_id":"movie","file_size":1624439231})
        self.assertIn("Avval qo‘shilgan",str(self.api.calls[-1]))
        self.assertEqual(len(self.db.latest()),1)
        self.bot.save_draft(1,{})
        self.message(1,"⚙️ Admin ofis")
        self.message(1,"🎬 Kino qo‘shish")
        self.message(1,"✏️ Tahrirlash")
        self.assertIn("Original",str(self.api.calls[-1]))
        self.bot.handle({"callback_query":{"id":"test","from":{"id":1},"message":{"chat":{"id":1},"message_id":10},"data":f"edit_field:{code}:title"}})
        self.message(1,"Tahrirlangan kino")
        self.assertEqual(self.db.get(code)["title"],"Tahrirlangan kino")
        self.bot.handle({"callback_query":{"id":"test","from":{"id":1},"message":{"chat":{"id":1},"message_id":10},"data":f"edit_files:{code}:0"}})
        self.message(1,video={"file_id":"replacement"})
        self.assertEqual(self.db.get(code)["payload"],"replacement")
        self.bot.report_error("Treyler",OSError("secret-token"),code)
        self.bot.report_error("Treyler",OSError("secret-token"),code)
        self.assertEqual(self.db.errors()[0]["count"],2)
        self.message(1,"🛡 Xatolar")
        self.assertIn("OSError",str(self.api.calls[-1]))
        self.assertNotIn("secret-token",str(self.api.calls[-1]))


    def test_support_and_reply_permissions(self):
        self.message(2,"💬 Yordam")
        self.assertEqual(self.api.calls[-1][1]["text"],"Xabar yozing.")
        self.message(2,"Salom")
        self.assertEqual(self.db.ticket(1)["body"],"Salom")
        for n in range(6):self.db.new_ticket(3,f"Xabar {n}")
        self.message(1,"⚙️ Admin ofis");self.message(1,"💬 Murojaatlar")
        self.assertIn("1/2",self.api.calls[-1][1]["text"])
        def callback(uid,data):
            self.bot.handle({"callback_query":{"id":"test","from":{"id":uid},"message":{"chat":{"id":uid},"message_id":10},"data":data}})
        callback(2,"ticket:1")
        self.assertEqual(self.api.calls[-1][0],"answerCallbackQuery")
        callback(1,"ticket:1")
        self.assertIn("Salom",self.api.calls[-1][1]["text"])
        self.assertIn("ticket:2",str(self.api.calls[-1]))
        callback(1,"answer:1")
        self.assertEqual(self.bot.pending[1],("reply",1))
        messages=[p for m,p in self.api.calls if m=="sendMessage" and str(p["chat_id"])==DEFAULT_ARCHIVE]
        self.assertIn("🆘 YORDAM",messages[-1]["text"])
        self.assertIn("reply_1",str(messages[-1]))
        self.message(2,"/start reply_1")
        self.assertNotIn(2,self.bot.pending)
        self.message(1,"/start reply_1")
        self.message(1,"Javob")
        self.assertEqual(self.db.ticket(1)["status"],"answered")
        self.assertTrue(any(p.get("chat_id")==2 and "Javob" in p.get("text","") for _,p in self.api.calls))

    def test_basket_and_existing_link(self):
        self.bot.auto_trailer=AutoTrailer(self.bot,post_text)
        code=self.db.add("Archive film","link","https://t.me/c/5973142233/42")
        self.message(2,code)
        self.assertEqual(self.api.calls[-1][0],"copyMessage")
        self.assertEqual(self.api.calls[-1][1]["from_chat_id"],"-1005973142233")
        for title,state in (("Active","rendering"),("Finished","published"),("Cancelled","cancelled"),("Failed","failed")):
            c=self.db.add(title,"video",title)
            self.bot.auto_trailer.queue(c,{"file_id":title},1)
            with self.db.db() as db:db.execute("UPDATE trailer_jobs SET state=? WHERE code=?",(state,c))
        self.message(1,"⚙️ Admin ofis");self.message(1,"🛒 Savat")
        body=self.api.calls[-1][1]["text"]
        self.assertIn("Active",body)
        self.assertNotIn("Finished",body)
        self.assertNotIn("Cancelled",body)
        self.assertNotIn("Failed",body)
        self.assertNotIn("📊 Statistika",body)
        self.assertIn("Foiz:",body)
        self.message(1,"➕ Kino qo‘shish");self.message(1,"Serial")
        self.message(1,"🇰🇿 Қазақша");self.message(1,"📺 Serial");self.message(1,"3");self.message(1,"Drama")
        self.message(1,video={"file_id":"series-clip","file_size":1000,"duration":10})
        self.message(1,video={"file_id":"episode1"})
        serial=self.db.search("Serial")[0]["code"]
        self.assertEqual(self.db.get(serial)["language"],"kk")
        self.assertEqual(self.db.get(serial)["episode_total"],3)
        self.message(2,serial)
        self.assertEqual(self.api.calls[-1][1]["video"],"episode1")
        self.assertNotIn("2-qism",str(self.api.calls[-1][1]["reply_markup"]))
        self.message(1,video={"file_id":"episode2"})
        self.message(1,video={"file_id":"episode3"})
        self.assertEqual(len(self.db.episode_rows(serial)),3)
        self.message(2,serial)
        self.assertIn("2-qism",str(self.api.calls[-1][1]["reply_markup"]))
        self.bot.handle({"callback_query":{"id":"test","from":{"id":2},"message":{"chat":{"id":2},"message_id":11},"data":f"ep:{serial}:2"}})
        self.assertEqual(self.api.calls[-1][1]["video"],"episode2")
        self.assertIn("1-qism",str(self.api.calls[-1][1]["reply_markup"]))
        self.assertIn("3-qism",str(self.api.calls[-1][1]["reply_markup"]))
        self.assertIn("Қазақша",self.api.calls[-1][1]["caption"])
        with self.db.db() as db:
            db.execute("UPDATE trailer_jobs SET archive_chat=?,archive_message=901,trailer_archive_message=902 WHERE code=?",(DEFAULT_ARCHIVE,serial))
        refs=self.db.prepare_archive_delete(serial)
        self.assertEqual(len(refs),4)
        self.assertIn("arxivdan",self.bot.delete_with_archive(serial))
        self.assertIsNone(self.db.get(serial))
        self.assertEqual(len(self.db.episode_rows(serial)),0)
        deleted=[p["message_id"] for m,p in self.api.calls if m=="deleteMessage" and str(p["chat_id"])==DEFAULT_ARCHIVE]
        self.assertIn(901,deleted);self.assertIn(902,deleted)
        self.assertEqual(len(deleted),4)


    def test_broadcast_and_deletion_confirmation(self):
        self.message(1,"⚙️ Admin ofis")
        code=self.db.add("Film","video","f")
        self.message(1,"📢 Ommaviy xabar"); self.message(1,"Test")
        self.assertEqual(self.bot.pending[1][0],"broadcast_confirm")
        self.message(1,"❌ Bekor qilish")
        self.message(1,"🎬 Kino qo‘shish"); self.message(1,"🗑 Kino o‘chirish")
        self.assertIn("Film",str(self.api.calls[-1]))
        def callback(uid,data):
            self.bot.handle({"callback_query":{"id":"test","from":{"id":uid},"message":{"chat":{"id":uid},"message_id":10},"data":data}})
        callback(2,f"movie_del:{code}:0")
        self.assertNotIn(2,self.bot.pending)
        callback(1,f"movie_del:{code}:0")
        self.assertIsNotNone(self.db.get(code))
        confirm=self.api.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        callback(1,"movies_del:0")
        callback(1,confirm)
        self.assertIsNotNone(self.db.get(code))
        callback(1,f"movie_del:{code}:0")
        confirm=self.api.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        callback(2,confirm)
        self.assertIsNotNone(self.db.get(code))
        callback(1,confirm)
        self.assertIsNone(self.db.get(code))

if __name__=="__main__": unittest.main()




