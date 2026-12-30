import tempfile
import unittest
from pathlib import Path
from main import Bot, Catalog


class FakeAPI:
    def __init__(self):
        self.calls = []
    def call(self, method, **params):
        self.calls.append((method, params))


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

    def test_admin_video_and_deep_link(self):
        self.message(1, video={"file_id":"v"}, caption="Original film")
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
