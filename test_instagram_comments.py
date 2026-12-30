import json
import tempfile
import unittest
from urllib.parse import urlparse,parse_qs
from pathlib import Path
from main import Catalog
from instagram_comments import InstagramComments,classify

ITEM={"code":"12345","title":"Sinov kino"}
POST={"id":"111","caption":"Kino kodi: 12345","permalink":"https://www.instagram.com/reel/Test123/"}

def comment(cid,text,name="viewer"):
    return {"id":cid,"text":text,"user":{"username":name}}

class FakeBot:
    def __init__(self,catalog):
        self.catalog=catalog
        self.admins={123}
        self.messages=[]
        self.errors=[]
    def say(self,admin,text,**kwargs):self.messages.append((admin,text))
    def report_error(self,*args):self.errors.append(args)

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.bot=FakeBot(Catalog(str(Path(self.tmp.name)/"test.sqlite")))
        self.sent=[]
        self.paths=[]
        self.replies=[]
        self.fail=False
        self.worker=InstagramComments(self.bot,self.api)
        self.budget={"reply":5,"alert":10}
    def tearDown(self):self.tmp.cleanup()
    def api(self,path,data=None,headers=None,timeout=None):
        if data:
            self.sent.append(json.loads(data))
            self.paths.append(path)
            if self.fail:raise TimeoutError()
            return {"success":True,"id":"reply"}
        self.assertIn("comment_id",parse_qs(urlparse(path).query))
        return {"success":True,"comments":self.replies,"pagination":{}}
    def test_intents(self):
        for raw in ("Kino kodi nechchi?","Где посмотреть?","Қайда көруге болады?","Kino nomi nima?"):
            action,message=classify(raw,ITEM)
            self.assertEqual(action,"reply")
            self.assertIn("12345",message)
        self.assertEqual(classify("Zo‘r",ITEM)[0],"reply")
        self.assertEqual(classify("kod?",None)[0],"ignored")
    def test_only_abuse_alerts(self):
        self.assertEqual(classify("Zo‘r emas, bot ishlamayapti",ITEM)[0],"reply")
        self.worker.process(POST,comment("a","Ahmoq"),ITEM,self.budget)
        self.worker.process(POST,comment("a","Ahmoq"),ITEM,self.budget)
        self.worker.process(POST,comment("b","Boshqa kinolar bormi?"),ITEM,self.budget)
        self.worker.process(POST,comment("c","Yomon"),ITEM,self.budget)
        self.assertEqual(len(self.bot.messages),1)
        self.assertIn("Ahmoq",self.bot.messages[0][1])
        self.assertEqual(len(self.sent),1)
    def test_ad_warn_then_delete(self):
        for raw in ("Kino kodi?", "Kino haqida https://example.com", "Reklama qilmang @example"):
            self.assertNotEqual(classify(raw,ITEM)[0],"spam")
        ad=comment("a","Kanalimizga obuna bo‘ling t.me/example")
        self.worker.process(POST,ad,ITEM,self.budget)
        restarted=InstagramComments(self.bot,self.api)
        restarted.process(POST,ad,ITEM,self.budget)
        self.assertEqual(self.paths,["/api/uploadposts/comments/create","/api/uploadposts/comments/delete"])
        self.assertIn("@viewer",self.sent[0]["message"])
        self.assertEqual(self.sent[0]["post_id"],"111")
        self.assertEqual(self.sent[1]["comment_id"],"a")
        self.assertFalse(self.bot.messages)
    def test_persistent_no_duplicate(self):
        self.worker.process(POST,comment("a","Kino kodi?"),ITEM,self.budget)
        restarted=InstagramComments(self.bot,self.api)
        restarted.process(POST,comment("a","Kino kodi?"),ITEM,self.budget)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0]["comment_id"],"a")
        self.sent.clear()
        self.worker.process(POST,comment("own","Kodi?","KinoZoneQr"),ITEM,self.budget)
        self.replies=[comment("existing","Javob","kinozoneqr")]
        self.worker.process(POST,comment("b","Kodi?"),ITEM,self.budget)
        self.assertFalse(self.sent)
    def test_uncertain_and_cap(self):
        self.fail=True
        with self.assertRaises(TimeoutError):self.worker.process(POST,comment("a","Kodi?"),ITEM,self.budget)
        self.fail=False
        self.worker.process(POST,comment("a","Kodi?"),ITEM,self.budget)
        self.budget["reply"]=0
        self.assertFalse(self.worker.process(POST,comment("b","Kodi?"),ITEM,self.budget))
        self.assertEqual(len(self.sent),1)
        self.budget["reply"]=5
        self.fail=True
        with self.assertRaises(TimeoutError):self.worker.process(POST,comment("ad","Kanalimizga obuna bo‘ling t.me/example"),ITEM,self.budget)
        self.assertNotIn("/api/uploadposts/comments/delete",self.paths)

if __name__=="__main__":unittest.main()
