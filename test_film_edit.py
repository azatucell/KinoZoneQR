import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from film_edit import ad_text, scan, clean_film, blur_graph, stationary_logos, persistent
from auto_trailer import AutoTrailer, probe, render
from main import Bot, Catalog, DEFAULT_ARCHIVE, post_text
from test_bot import FakeAPI

class FilmTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)

    def test_credit_and_ad(self):
        self.assertTrue(ad_text("Advertisement promo code SALE20"))
        self.assertFalse(ad_text("@studio_account"))
        self.assertFalse(ad_text("Copyright advertisement promo code"))
        self.assertFalse(ad_text("Telegram kanalga obuna bo‘ling"))
        graph,label=blur_graph([[2,4,[.1,.8,.5,.9]]],640,360,1)
        self.assertIn("between(t,1.000,3.000)",graph)
        self.assertIn("boxblur",graph)

    def test_logo_without_text(self):
        frames=[]
        for n in range(8):
            data=bytearray([45+n*20])*(320*180)
            frames.append((320,180,data))
        self.assertFalse(stationary_logos(frames))
        for _,_,data in frames:
            for y in range(152,172):
                for x in range(284,308):
                    data[y*320+x]=255 if (x//3+y//3)%2 else 0
        boxes=stationary_logos(frames)
        self.assertTrue(any(x>.7 and y>.6 for x,y,r,b in boxes),boxes)
        self.assertFalse(stationary_logos([frames[0]]*8))

    def test_repeated_unknown_brand(self):
        label=dict(text="qwertyx",card=False,weak=True,box=(.02,.84,.16,.94))
        stamps=list(range(10))
        self.assertFalse(persistent(stamps,{0:[label]},10,0))
        self.assertEqual(persistent(stamps,{i:[label] for i in stamps},10,0),[(0,10,label["box"])])

    @unittest.skipUnless(shutil.which("ffmpeg"),"requires ffmpeg")
    def test_three_simultaneous_blurs(self):
        regions=[(0,2,box) for box in [(0,.8933,.1725,1),(.8325,0,1,.12),(.9075,.84,.9975,.9733)]]
        graph,label=blur_graph(regions,640,360)
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=640x360:r=2:d=1",
                        "-filter_complex_threads","1","-filter_complex",graph,"-map",f"[{label}]",
                        "-f","null","-"],check=True,timeout=15)

    def test_no_edits_no_encoding(self):
        with patch("film_edit.subprocess.Popen") as run:
            self.assertIsNone(clean_film(self.path/"not-needed.mp4",self.path/"out.mp4",{},{"trim":0,"regions":[]}))
            run.assert_not_called()

    def test_admin_direct_upload(self):
        catalog=Catalog(str(self.path/"test.db"))
        catalog.set_setting("archive_channel",DEFAULT_ARCHIVE)
        api=FakeAPI();bot=Bot(api,catalog,{1});bot.auto_trailer=AutoTrailer(bot,post_text)
        media={"file_id":"film","file_size":1000,"file_unique_id":"original1"}
        def send(uid):bot.handle({"message":{"from":{"id":uid},"chat":{"id":uid,"type":"private"},"message_id":12,"video":media,"caption":"Original"}})
        send(2);self.assertFalse(catalog.latest())
        send(1);code=catalog.latest()[0]["code"]
        with catalog.db() as db:job=db.execute("SELECT * FROM trailer_jobs").fetchone()
        self.assertEqual(job["file_id"],"film");self.assertEqual(job["trailer_file_id"],"")
        self.assertEqual(job["auto_publish"],1)
        self.assertTrue(bot.auto_movie_pending(code))
        send(1);self.assertEqual(len(catalog.latest()),1)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and shutil.which("tesseract"),"local media tools unavailable")
    def test_opening_card_and_banner(self):
        ad=self.path/"ad.mp4";story=self.path/"story.mp4";source=self.path/"film.mp4"
        self._video(ad,"color=black:s=640x360:r=15:d=3","drawtext=text='ADVERTISEMENT':fontsize=42:fontcolor=white:x=(w-tw)/2:y=100,drawtext=text='Promo code SALE20':fontsize=32:fontcolor=white:x=(w-tw)/2:y=155")
        self._video(story,"testsrc2=s=640x360:r=15:d=6","drawtext=text='Promo code SALE20':fontsize=25:fontcolor=white:box=1:boxcolor=black:boxborderw=8:x=20:y=318")
        (self.path/"list.txt").write_text("file 'ad.mp4'\nfile 'story.mp4'\n")
        subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-safe","1","-i",str(self.path/"list.txt"),"-c","copy",str(source)],check=True,timeout=20)
        plan=scan(source,9,self.path,self.path/"test.db")
        self.assertTrue(plan["ocr_available"],plan)
        self.assertGreaterEqual(plan["trim"],2)
        self.assertLess(plan["trim"],3.1)
        self.assertTrue(plan["regions"],plan)
        out=clean_film(source,self.path/"clean.mp4",probe(source),plan)
        self.assertTrue(out.is_file());self.assertTrue(source.is_file())
        self.assertAlmostEqual(float(probe(out)["format"]["duration"]),9-plan["trim"],delta=.3)
        self.assertEqual(probe(out)["streams"][0]["width"],640)
        self.assertEqual(probe(out)["streams"][0]["height"],360)
        self.assertFalse((self.path/"clean.working.mp4").exists())

    def _video(self,path,source,vf):
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",source,"-vf",vf,"-c:v","libx264","-threads","1",str(path)],check=True,timeout=20)

if __name__=="__main__":unittest.main()
