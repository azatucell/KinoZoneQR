import tempfile
import time
import unittest
from unittest.mock import patch,MagicMock
from pathlib import Path
from main import Bot,Catalog,post_text
from auto_trailer import AutoTrailer
from kino_features import TAVSIYA,post_time,local_time,description
from film_edit import read_regions

class Features(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cat=Catalog(Path(tmp.name)/'db')
        self.api=MagicMock()
        self.api.call.return_value={"message_id":8}
        self.bot=Bot(self.api,self.cat,[1])
        self.w=self.bot.auto_trailer=AutoTrailer(self.bot,post_text)
        for n in range(8):
            code=str(10000+n)
            self.cat.add("Movie "+code,"video",code,code)
            self.cat.update_metadata(code,code,0,"Drama, Fantastika","pending" if n==7 else "manual")
            for _ in range(n):self.cat.viewed(code)

    def tap(self,data,uid=2):
        self.bot.handle({"callback_query":{"id":"1","from":{"id":uid},"message":{"chat":{"id":uid},"message_id":8},"data":data}})
    def rows(self):
        return self.api.call.call_args.kwargs["reply_markup"]["inline_keyboard"]

    def test_browse(self):
        self.bot.handle({"message":{"from":{"id":2},"chat":{"id":2,"type":"private"},"text":TAVSIYA}})
        self.assertEqual([len(row) for row in self.rows()],[3,2])
        self.tap("rec:5")
        self.assertEqual([r[0]["callback_data"] for r in self.rows()[:3]],["watch:10006","watch:10005","watch:10004"])
        self.cat.viewed("10003")
        self.cat.viewed("10003")
        self.tap("rec:5:3")
        self.assertEqual(self.rows()[0][0]["callback_data"],"watch:10003")
        self.tap("rec:5:6")
        self.assertEqual(len(self.rows()),2)
        self.tap("watch:10000")
        self.assertEqual(self.cat.get("10000")["views"],1)
        self.tap("rec:1")
        self.assertEqual(len(self.rows()),1)

    def test_subscription(self):
        with patch.object(self.bot,"check_channel",return_value=False):
            self.tap("watch:10000")
            self.assertEqual(self.cat.get("10000")["views"],0)

    def test_date(self):
        self.assertEqual(local_time(post_time("01.01.2099 14:00")),"01.01.2099 14:00")
        with self.assertRaises(ValueError):post_time("01.01.2000 01:01")

    def test_selection_and_schedule(self):
        self.w.queue("10001",dict(file_id="10001"),1,archive="-100")
        with self.cat.db() as db:
            db.execute("""UPDATE trailer_jobs SET state='await_approval',choice=0,options='["a","b","c"]'""")
            jid=db.execute("SELECT id FROM trailer_jobs").fetchone()[0]
        self.assertFalse(self.w.approval_action(jid,1,True))
        self.tap("pick:"+jid+":3",2)
        self.assertEqual(self.w.waiting_job(jid,1)["choice"],0)
        self.tap("pick:"+jid+":3",1)
        self.assertEqual(self.w.waiting_job(jid,1)["choice"],3)
        self.tap("plan:"+jid,1)
        self.bot.handle({"message":{"from":{"id":1},"chat":{"id":1,"type":"private"},"text":"01.01.2099 14:00"}})
        self.assertIn("01.01.2099 14:00",self.w.queue_content()[0])
        self.assertFalse(self.w.approval_action(jid,1,True))
        self.assertIsNone(AutoTrailer(self.bot,post_text).due_job())
        with self.cat.db() as db:db.execute("UPDATE trailer_jobs SET approved_at=?",(int(time.time())-1,))
        self.assertEqual(self.w.due_job()["choice"],3)
        self.assertTrue(self.w.cancel("10001"))
        self.assertIsNone(self.w.due_job())

    def test_corner(self):
        tsv="text\tconf\tleft\ttop\twidth\theight\tpage_num\tblock_num\nclick\t90\t2\t8\t40\t12\t1\t1\nTV\t93\t44\t8\t20\t12\t1\t2"
        self.assertTrue(read_regions(tsv,800,450))
        self.assertTrue(read_regions(tsv.replace("click","other"),800,450))
        self.assertFalse(read_regions(tsv.replace("click","copyright"),800,450))

    def test_description(self):
        with patch.dict("os.environ",OPENAI_API_KEY=""):
            self.assertFalse(description(self.cat.get("10000"))[1])
        with patch.dict("os.environ",OPENAI_API_KEY="mock"),patch("urllib.request.urlopen") as call:
            call.return_value.__enter__.return_value.read.return_value=b'{"choices":[{"message":{"content":"Kino tavsifi."}}]}'
            self.assertEqual(description(self.cat.get("10000")),("Kino tavsifi.",True))
