import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from aiohttp.test_utils import TestClient, TestServer
import bot
import aiosqlite

class AdminListingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "test.db")
        with sqlite3.connect(self.path) as db:
            db.executescript("""
            CREATE TABLE properties(id INTEGER PRIMARY KEY,owner_user_id INTEGER,
              deal_type TEXT,property_type TEXT,area TEXT,size_m2 INTEGER,price_toman INTEGER,
              details TEXT,photo_file_id TEXT,status TEXT,phone TEXT);
            INSERT INTO properties VALUES(7,42,'فروش','زمین','صدرا فاز ۱',100,1000,'old','photo-id','published','private-phone');
            INSERT INTO properties VALUES(8,42,'فروش','زمین','صدرا فاز ۱',100,1000,'draft',NULL,'draft','private-phone');
            """)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE leads(id INTEGER PRIMARY KEY)")
        async with aiosqlite.connect(self.path) as db:
            await bot.ensure_geography_columns(db)
            await db.commit()
        self.patcher = patch.object(bot, "DB_PATH", self.path)
        self.patcher.start()
        self.client = TestClient(TestServer(bot.web_application(None, "test-secret")))
        await self.client.start_server()
        self.auth = {"Authorization": "Bearer test-secret"}

    async def asyncTearDown(self):
        await self.client.close()
        self.patcher.stop()
        self.temp.cleanup()

    async def test_admin_edit(self):
        res = await self.client.get("/admin/listings")
        self.assertEqual(res.status, 401)
        res = await self.client.get("/admin/listings", headers=self.auth)
        self.assertEqual(res.status, 200)
        rows = (await res.json())["listings"]
        self.assertEqual([x["id"] for x in rows], [7])
        self.assertNotIn("phone", rows[0])
        self.assertNotIn("owner_user_id", rows[0])
        self.assertNotIn("photo_file_id", rows[0])
        body = {"area": rows[0]["area"], "size": 150, "price": 2000,
                "details": "edited", "revision": rows[0]["revision"], "photo": None}
        res = await self.client.post("/admin/listings/7", json=body)
        self.assertEqual(res.status, 401)
        res = await self.client.post("/admin/listings/7", json={**body, "size": -1}, headers=self.auth)
        self.assertEqual(res.status, 400)
        res = await self.client.post("/admin/listings/7", json=body, headers=self.auth)
        self.assertEqual(res.status, 200)
        res = await self.client.post("/admin/listings/7", json=body, headers=self.auth)
        self.assertEqual(res.status, 409)
        res = await self.client.post("/admin/listings/8", json=body, headers=self.auth)
        self.assertEqual(res.status, 404)
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT owner_user_id,status,size_m2,price_toman,details,photo_file_id,phone FROM properties WHERE id=7").fetchone()
            self.assertEqual(row, (42,"published",150,2000,"edited",None,"private-phone"))

if __name__ == "__main__":
    unittest.main()

