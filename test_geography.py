import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import aiosqlite
from aiohttp.test_utils import TestClient, TestServer

import bot

PAYLOAD = {
    "provinces": [{"id":"07","name":"فارس"}, {"id":"23","name":"تهران"}, {"id":"02","name":"مازندران"}, {"id":"01","name":"گیلان"}],
    "cities": [{"id":"1309","provinceId":"07","name":"شیراز"}, {"id":"2015","provinceId":"07","name":"صدرا"},
               {"id":"1000","provinceId":"23","name":"تهران"},
               {"id":"1001","provinceId":"02","name":"بابل"},{"id":"1002","provinceId":"01","name":"رشت"},
               {"id":"1003","provinceId":"07","name":"شهر مشابه","countyName":"لارستان"},
               {"id":"1004","provinceId":"07","name":"شهر مشابه","countyName":"شیراز"}],
    "districts": [{"id":"d-t1","cityId":"1000","name":"منطقه ۱"}, {"id":"d-b1","cityId":"1001","name":"منطقه ۱"}],
}
AUTH = {"Authorization":"Bearer test-only"}

class Site:
    async def get(self):
        return bot.geography_index(PAYLOAD)

class Down:
    async def get(self):
        raise RuntimeError("offline")

class FakeTelegram:
    async def send_message(self, *args, **kwargs):
        return None

class State:
    def __init__(self):
        self.data = {}
    async def update_data(self, **selected):
        self.data.update(selected)

class Message:
    async def answer(self, text, **kwargs):
        self.last = text
        self.markup = kwargs.get("reply_markup")

class GeographyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "bot-test.db")
        self.patcher = patch.object(bot, "DB_PATH", self.path)
        self.patcher.start()
        self.owner = patch.object(bot, "OWNER_ID", "123")
        self.owner.start()
        await bot.init_db()
        # Simulate stored records and upgrade a pre-geography database.
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT INTO properties (id,owner_user_id,deal_type,property_type,area,status,created_at,phone) VALUES (19,42,'فروش','زمین','صدرا فاز ۲، هنرستان','published','legacy','private-test-value')")
            conn.execute("INSERT INTO leads (id,user_id,request_text,created_at) VALUES (19,42,'legacy-demand','legacy')")
            for tab in ("properties", "leads"):
                conn.execute(f"DROP INDEX IF EXISTS {tab}_geo_city")
                for col in bot.GEOGRAPHY_COLUMNS:
                    conn.execute(f"ALTER TABLE {tab} DROP COLUMN {col}")
        await bot.init_db()
        await bot.init_db()
        self.client = TestClient(TestServer(bot.web_application(FakeTelegram(), "test-only", geography=Site())))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.owner.stop()
        self.patcher.stop()
        self.temp.cleanup()

    def payload(self, **extra):
        return {"mode":"sell","kind":"زمین","size":"72","price":"30000","details":"",
                "phone":"09123456789","requestId":str(uuid4()), **extra}

    async def post(self, **extra):
        return await self.client.post("/requests", json=self.payload(**extra), headers=AUTH)

    async def test_migration_and_legacy(self):
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT id,owner_user_id,area,status,city_id FROM properties WHERE id=19").fetchone()
            self.assertEqual(row,(19,42,"صدرا فاز ۲، هنرستان","published",None))
            row = conn.execute("SELECT id,user_id,request_text,city_id FROM leads WHERE id=19").fetchone()
            self.assertEqual(row,(19,42,"legacy-demand",None))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual((await self.post(city="صدرا فاز ۲",neighborhood="هنرستان")).status,201)
        self.assertEqual((await self.post(city="تهران")).status,400)
        self.assertEqual((await self.client.get("/catalog")).status,401)
        listings = (await (await self.client.get("/catalog", headers=AUTH)).json())["listings"]
        self.assertEqual([x["id"] for x in listings],[19])
        self.assertNotIn("phone",listings[0])
        self.assertIsNone(listings[0]["cityId"])

    async def test_all_four_fixtures_and_buyer(self):
        for province, city, display in [("23","1000","تهران"),("02","1001","بابل"),("01","1002","رشت"),("07","1309","شیراز")]:
            payload = self.payload(provinceId=province,cityId=city,city="MISLEADING TEXT",districtId=None)
            req = await self.client.post("/requests",json=payload,headers=AUTH)
            self.assertEqual(req.status,201)
            listing = (await req.json())["id"]
            self.assertEqual((await (await self.client.post("/requests",json=payload,headers=AUTH)).json())["id"],listing)
            with sqlite3.connect(self.path) as conn:
                row = conn.execute("SELECT area,province_id,city_id,status FROM properties WHERE id=?",(listing,)).fetchone()
                self.assertEqual(row,(display,province,city,"draft"))
                conn.execute("UPDATE properties SET status='published' WHERE id=?",(listing,))
        r = (await (await self.client.get("/catalog", headers=AUTH)).json())["listings"]
        new_rows = [item for item in r if item["id"]!=19]
        self.assertEqual({row["cityId"] for row in new_rows},{"1000","1001","1002","1309"})
        self.assertTrue(all(not {"phone", "owner_user_id", "photo_file_id"}.intersection(row) for row in new_rows))
        req = await self.post(mode="buy",provinceId="23",cityId="1000",districtId="d-t1")
        self.assertEqual(req.status,201)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT province_id,city_id,district_id,request_text FROM leads WHERE id>19").fetchone()
            self.assertEqual(row[:3],("23","1000","d-t1"))
            self.assertIn("تهران، منطقه ۱",row[3])

    async def test_invalid_parent_and_optional_district(self):
        for ids in [dict(provinceId="07",cityId="1000"),dict(provinceId="23",cityId="1000",districtId="d-b1"),
                    dict(provinceId="23",cityId="invalid"),dict(cityId="1000"),dict(provinceId=23,cityId="1000")]:
            self.assertEqual((await self.post(**ids)).status,400)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM properties").fetchone(),(1,))

    async def test_outage_no_write_and_legacy_available(self):
        async with TestClient(TestServer(bot.web_application(FakeTelegram(), "test-only", geography=Down()))) as app:
            self.assertEqual((await app.post("/requests",json=self.payload(provinceId="23",cityId="1000"),headers=AUTH)).status,503)
            self.assertEqual((await app.post("/requests",json=self.payload(city="شیراز"),headers=AUTH)).status,201)

    async def test_city_id_search_and_sadra_phase(self):
        res = await self.post(provinceId="07",cityId="2015",city="صدرا فاز ۲",neighborhood="هنرستان")
        self.assertEqual(res.status,201)
        listing_id = (await res.json())["id"]
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT area,city_id FROM properties WHERE id=?",(listing_id,)).fetchone()
            self.assertEqual(row,("صدرا فاز ۲، هنرستان","2015"))
            conn.execute("UPDATE properties SET status='published' WHERE id=?",(listing_id,))
        self.assertEqual([r["id"] for r in await bot.inventory({"geo_ids":["07","2015",None],"area":"صدرا فاز ۲"})],[listing_id,19])
        self.assertEqual(await bot.inventory({"geo_ids":["23","1000",None]}),[])

    async def test_pinned_website_advisor_sync(self):
        if not hasattr(bot, "public_advisor_rows"):
            self.skipTest("Test is for consolidated bot release with website advisor feed")
        source = [
            {"id":"SLD-M1","kind":"زمین","deal":"فروش","area":"تهران","size":70,"price":30000,"provinceId":"23","cityId":"1000"},
            {"id":"SLD-M2","kind":"زمین","deal":"فروش","area":"تهران","size":70,"price":30000,"provinceId":"02","cityId":"1001"},
            {"id":"SLD-M3","kind":"زمین","deal":"فروش","area":"صدرا فاز ۲، هنرستان","size":70,"price":30000},
        ]
        all_rows = bot.public_advisor_rows({"listings":source})
        self.assertEqual(len(all_rows), 3)
        rows = bot.public_advisor_rows({"listings":source}, {"geo_ids":["23","1000",None], "area":"تهران"})
        self.assertEqual([x["id"] for x in rows], ["SLD-M1"])
        rows = bot.public_advisor_rows({"listings":source}, {"geo_ids":["07","2015",None], "area":"صدرا فاز ۲"})
        self.assertEqual([x["id"] for x in rows], ["SLD-M3"])

    async def test_picker_district_and_duplicate_city_labels(self):
        msg, state = Message(), State()
        with patch.object(bot,"SITE_GEOGRAPHY",Site()):
            await bot.geo_picker(msg,state,bot.GEO_SEARCH,state.data)
            await bot.geo_picker(msg,state,"تهران",state.data)
            await bot.geo_picker(msg,state,"تهران",state.data)
            self.assertEqual(state.data["geo_stage"],"district")
            result = await bot.geo_picker(msg,state,"منطقه ۱",state.data)
            self.assertEqual(result,"تهران، منطقه ۱")
            self.assertEqual(state.data["geo_ids"],["23","1000","d-t1"])
            await bot.geo_picker(msg,state,bot.GEO_SEARCH,state.data)
            await bot.geo_picker(msg,state,"فارس",state.data)
            await bot.geo_picker(msg,state,"شهر مشابه",state.data)
            self.assertIn("شهر مشابه (لارستان)",state.data["geo_options"])
            self.assertIn("شهر مشابه (شیراز)",state.data["geo_options"])
            self.assertEqual(await bot.geo_picker(msg,state,"شهر مشابه (لارستان)",state.data),"شهر مشابه")
            self.assertEqual(state.data["geo_ids"],["07","1003",None])

if __name__ == "__main__":
    unittest.main()

