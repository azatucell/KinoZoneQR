import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from qaravul import Monitor
from qaravul_repair import RepairQueue, classify, read, write

class RepairTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.monitor=Monitor("SkachatQr",self.root/"qaravul-live.json")
        with patch("qaravul_repair.current_commit",return_value="a"*40):
            self.worker=RepairQueue(self.monitor,self.root/"main.py")

    def test_safe_classification(self):
        self.assertEqual(classify({"code":"BOT_VERIFICATION_REQUIRED"}),"blocked_external")
        self.assertEqual(classify({"code":"HTTP 429"}),"blocked_external")
        self.assertEqual(classify({"code":"FORWARD_RESTRICTED"}),"blocked_external")
        self.assertEqual(classify({"code":"NETWORK","service":"Download retry"}),"local_retry")
        self.assertEqual(classify({"code":"TypeError","service":"download"}),"queued")
        self.monitor.release_started=10
        self.monitor.release_check(now=200)
        self.assertEqual(self.monitor.release["state"],"startup_check_failed")
        self.assertTrue(any(r["service"]=="Release guard" for r in self.monitor.active.values()))

    def test_durable_queue_and_recovery(self):
        self.monitor.fail("download","TypeError","tiktok.com",stage="platform_download",error_code="TypeError")
        self.worker.ingest();self.worker.ingest()
        self.assertEqual(len(self.worker.items),1)
        row=next(iter(self.worker.items.values()))
        self.assertEqual(row["state"],"queued");self.assertEqual(row["stage"],"platform_download")
        self.assertEqual(len(read(self.worker.path)["items"]),1)
        self.monitor.recover("download","tiktok.com","Keyingi sorov muvaffaqiyatli")
        self.worker.ingest()
        self.assertEqual(row["state"],"queued")
        self.monitor.fail("download","NETWORK","tiktok.com")
        self.worker.ingest()
        self.monitor.recover("download","tiktok.com","Keyingi sorov muvaffaqiyatli")
        self.worker.ingest()
        self.assertEqual(row["state"],"queued")
        self.assertTrue(any(x["state"]=="recovered" and x["code"]=="NETWORK" for x in self.worker.items.values()))

    def test_blocked_does_not_enter_ai_queue(self):
        self.monitor.fail("download","BOT_VERIFICATION_REQUIRED","tiktok.com",error_code="platform_auth")
        self.worker.ingest()
        self.assertEqual(next(iter(self.worker.items.values()))["state"],"blocked_external")
        with patch.dict("os.environ",{"GROQ_API_KEY":"fake"}),patch("qaravul_repair.propose_with_groq") as ai,patch("qaravul_repair.urllib.request.urlopen",side_effect=OSError):
            self.worker.ai_tick();ai.assert_not_called()

    def test_receipt_requires_verified_commit_poll_and_tests(self):
        self.monitor.fail("download","TypeError","tiktok.com");self.worker.ingest()
        row=next(iter(self.worker.items.values()))
        receipt={"id":row["id"],"state":"deployed_verified","commit":"b"*40,"tests":3,"deployed_at":10,"functional_verified":False}
        write(self.worker.results,{"results":[receipt]})
        with patch("qaravul_repair.current_commit",return_value="b"*40):
            self.worker.apply_results({"state":"running","last_poll_at":5},100)
            self.assertEqual(row["state"],"queued")
            self.worker.apply_results({"state":"running","last_poll_at":15},106)
            self.assertEqual(row["state"],"deployed_verified")
        self.assertTrue(any("Haqiqiy media so‘rovi hali tekshirilmagan" in x["text"] for x in self.monitor.outbox))
        self.assertFalse(self.monitor.active)

    def test_synthetic_media_encode_decode(self):
        from qaravul_health import media_smoke
        self.assertEqual(media_smoke("KinoZoneQR",self.root),"ok")

if __name__=="__main__":unittest.main()
