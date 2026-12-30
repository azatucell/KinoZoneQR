import tempfile
import unittest
from pathlib import Path
from main import Bot, Catalog


class FakeAPI:
    def __init__(self):
        self.calls = []
    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "getMe": return {"id":99}
        if method == "getChat": return {"id":-1001234567890,"type":"channel"}
        if method == "getChatMember": return {"status":"administrator" if params["user_id"]==99 else "left","can_post_messages":True}
        return {}


class KinoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Catalog(str(Path(self.temp.name) / "test.db"))
        self.api = FakeAPI()
        self.bot = Bot(self.api, self.db, {1})

    def message(self, uid, text=None, **fields):
        self.bot.handle({"message":{"from":{"id":uid},"chat":{"id":uid,"type":"private"},
                                   "text":text, **fields}})

    def test_auto_code_and_persistence(self):
        code = self.db.add("Test", "video", "file123")
        self.assertRegex(code, r"^[0-9]{5}$")
        self.assertEqual(Catalog(self.db.path).get(code)["title"], "Test")
        with self.assertRaises(ValueError):
            self.db.add("Duplicate","video","f",code)

    def test_admin_auth(self):
        self.message(2, "/addlink Secret | https://example.org/")
        self.assertEqual(self.db.stats()[1], 0)
        self.assertIn("Ruxsat", self.api.calls[-1][1]["text"])
        self.message(1,"/admin")
        self.assertIn("keyboard",self.api.calls[-1][1]["reply_markup"])
        self.message(1,"/channel @testchannel")
        self.message(2,"/start")
        self.assertIn("obuna",self.api.calls[-1][1]["text"])
        self.message(1,"/channel off")
        self.message(1,"/broadcast Test preview")
        self.assertIn("/confirm",self.api.calls[-1][1]["text"])
        self.message(1,"/cancel")
        self.assertNotIn(1,self.bot.pending)

    def test_admin_video_and_deep_link(self):
        self.message(1,"/archive -1001234567890")
        self.message(1, video={"file_id":"v"}, caption="Original film",message_id=12)
        self.assertTrue(any(method=="copyMessage" for method,_ in self.api.calls))
        code = self.db.latest()[0]["code"]
        self.message(2, "/start " + code)
        self.assertEqual(self.api.calls[-1][0], "sendVideo")
        self.assertEqual(self.api.calls[-1][1]["video"], "v")
        self.assertEqual(self.db.stats(), (2,1,1))

    def test_link_validation_search_and_post(self):
        self.message(1, "/addlink Movie | http://bad.example")
        self.assertEqual(self.db.stats()[1], 0)
        self.message(1, "/addlink Movie | https://example.org/watch")
        code = self.db.search("movie")[0]["code"]
        self.assertIn("?start="+code,self.api.calls[-1][1]["text"])
        self.message(2, code)
        self.assertEqual(self.api.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["url"],
                         "https://example.org/watch")

    def test_delete_and_missing(self):
        code = self.db.add("Film","video","f")
        self.message(1, "/delete "+code)
        self.message(2, code)
        self.assertIn("topilmadi",self.api.calls[-1][1]["text"])
        self.assertEqual(self.db.stats()[1],0)


if __name__ == "__main__":
    unittest.main()
