import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import SendMessage

import bot
from sadra_radar import Radar, LABEL, read_feed, render, listing


def message(uid=20, text="", chat_type="private"):
    return SimpleNamespace(chat=SimpleNamespace(type=chat_type, id=uid),
                           from_user=SimpleNamespace(id=uid), text=text, answer=AsyncMock())


class RadarCases(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.r = Radar(str(self.folder / "db"), "10", self.folder)
        await self.r.init()
        self.now = int(time.time())
        self.base = dict(token="12345678", seller="personal", city="sadra", district="فاز ۲",
                         kind="apartment", seen=self.now, size=92, toman=4000000000)
        self.feed([self.base])
        self.client = AsyncMock()

    def feed(self, rows, status="ok", age=0):
        (self.folder/"sheypoor.json").write_text(json.dumps(
            dict(source="sheypoor", checked=self.now-age, status=status, rows=rows)))

    async def test_roles_and_menu(self):
        with patch.object(bot, "radar", self.r):
            def menu(uid):
                return [btn.text for row in bot.main_menu(uid).keyboard for btn in row]
            self.assertIn(LABEL, menu(10))
            self.assertNotIn(LABEL, menu(20))
            await self.r.manage(message(40, "/radar_add 20"))
            self.assertFalse(self.r.allowed(20))
            await self.r.manage(message(10, "/radar_add 20"))
            self.assertIn(LABEL, menu(20))
            self.assertNotIn(bot.REVIEW, menu(20))
            await self.r.init()
            self.assertTrue(self.r.allowed(20))
            await self.r.manage(message(10, "/radar_remove 20"))
            self.assertNotIn(LABEL, menu(20))

    async def test_private_guard(self):
        for uid, kind in ((20, "private"), (10, "group")):
            msg = message(uid, chat_type=kind)
            await self.r.menu(msg, AsyncMock())
            await self.r.callback(SimpleNamespace(message=msg, from_user=msg.from_user, data="sr:on",
                                                  answer=AsyncMock()))
            msg.answer.assert_not_awaited()

    async def test_aiogram_route(self):
        dp = Dispatcher()
        self.r.register(dp)
        tg = Bot("100:unit-test")
        msg = {"message_id": 1, "date": self.now, "chat": {"type": "private", "id": 10},
               "from": {"id": 10, "is_bot": False, "first_name": "T"}, "text": LABEL}
        with patch.object(tg.session, "make_request", new_callable=AsyncMock) as send:
            await dp.feed_update(tg, Update.model_validate({"update_id": 2, "message": msg}))
            self.assertEqual(send.await_count, 1)
            self.assertIn(LABEL, send.await_args.args[1].text)
            self.assertEqual(send.await_args.args[1].chat_id, 10)
        await tg.session.close()

    def test_strict_filter_and_links(self):
        for bad in (dict(token="../x"), dict(token="https://example.org/123456"),
                    dict(city="shiraz"), dict(seen=self.now-1900), dict(seen=self.now+100),
                    dict(seller="unknown"), dict(seller="agent", discount=25, samples=4)):
            self.assertIsNone(listing("sheypoor", {**self.base, **bad}, self.now))
        item = listing("divar", dict(self.base, token="abc_xyz1", url="https://bad",
                                    district="09170000000", seller="possible"), self.now)
        self.assertIn("احتمالاً", item["text"])
        self.assertNotIn("0917", item["text"])
        self.assertEqual(item["url"], "https://divar.ir/v/abc_xyz1")
        self.assertFalse(item["deal"])

    def test_categories_pagination_and_staleness(self):
        self.feed([self.base, self.base] + [dict(self.base, token=str(900000+i), signal="urgent",
                                                 seller="agent") for i in range(7)])
        rows, _ = read_feed(self.folder, self.now)
        self.assertEqual(len(rows), 8)
        self.assertEqual(render(rows, "deal", 1, False)["text"].count("فوری"), 3)
        self.assertEqual(render(rows, "personal", 0, False)["text"].count("شخصی"), 1)
        self.feed([self.base], age=601)
        self.assertFalse(read_feed(self.folder, self.now)[0])
        self.feed([self.base], status="error")
        self.assertFalse(read_feed(self.folder, self.now)[0])

    async def test_alerts_grant_restart_revoke(self):
        await self.r.manage(message(10, "/radar_add 20"))
        await self.r.show(message(20), 20, "on")
        await self.r.notify(self.client)
        self.client.send_message.assert_not_awaited()
        row = dict(self.base, token="12345679", discount=12, samples=6)
        self.feed([row, row, self.base])
        await self.r.notify(self.client)
        restored = Radar(self.r.path, "10", self.folder)
        await restored.init()
        await restored.notify(self.client)
        self.client.send_message.assert_awaited_once()
        data = self.client.send_message.await_args.kwargs
        self.assertEqual(data["chat_id"], 20)
        self.assertIn("12٪", data["text"])
        self.assertIn("شخصی", data["text"])
        self.assertEqual(data["reply_markup"].inline_keyboard[0][0].url, "https://www.sheypoor.com/v/12345679")
        await restored.manage(message(10, "/radar_remove 20"))
        self.feed([dict(self.base, token="12345680")])
        await restored.notify(self.client)
        self.client.send_message.assert_awaited_once()

    async def test_rate_limit_failure_and_opt_out(self):
        await self.r.show(message(10), 10, "on")
        self.feed([dict(self.base, token="12345690")])
        exc = TelegramRetryAfter(method=SendMessage(chat_id=10,text="x"), message="retry", retry_after=10)
        self.client.send_message.side_effect = [exc, TimeoutError(), None]
        await self.r.notify(self.client)
        await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 1)
        self.r.retry_after = 0
        for _ in range(3):
            await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 3)
        await self.r.show(message(10), 10, "off")
        self.feed([dict(self.base, token="12345691")])
        await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 3)

    async def test_blocked_chat_pauses(self):
        await self.r.show(message(10), 10, "on")
        self.feed([dict(self.base, token="12345690")])
        self.client.send_message.side_effect = TelegramForbiddenError(
            method=SendMessage(chat_id=10,text="x"), message="blocked")
        await self.r.notify(self.client)
        await self.r.notify(self.client)
        self.client.send_message.assert_awaited_once()

    def test_partial_sources_distinguished(self):
        for mode, text in (("site", "رادار سایت"), ("search", "جزئیات"), ("retrying","تلاش")):
            state = "ok" if mode != "retrying" else "error"
            (self.folder/"sheypoor.json").write_text(json.dumps(dict(source="sheypoor",
                checked=self.now, mode=mode, status=state, rows=[self.base], reason="private")))
            cards, messages = read_feed(self.folder, self.now)
            self.assertEqual(len(cards), int(mode != "retrying"))
            self.assertIn(text, " ".join(messages))
            self.assertNotIn("private", " ".join(messages))

    async def test_group_opt_in_public_links_and_restart(self):
        with patch.dict("os.environ", {"SADRA_RADAR_GROUP_ENABLED": "0", "SADRA_RADAR_GROUP_ID": "-10012345"}):
            self.assertIsNone(Radar(self.r.path, "10", self.folder).group_id)
        self.r.group_id = -10012345
        self.client.get_chat.return_value = SimpleNamespace(id=-10012345, type="supergroup")
        await self.r.notify(self.client)  # no backlog
        self.client.send_message.assert_not_awaited()
        row = dict(self.base, token="12345679", seller="agent", signal="urgent",
                   title="PRIVATE", phone="09170000000")
        self.feed([row, self.base, row])
        await self.r.notify(self.client)
        self.client.send_message.assert_awaited_once()
        data = self.client.send_message.await_args.kwargs
        self.assertEqual(data["chat_id"], -10012345)
        self.assertEqual(data["text"], LABEL+"\nhttps://www.sheypoor.com/v/12345679")
        self.assertNotIn("reply_markup", data)
        restored = Radar(self.r.path, "10", self.folder)
        restored.group_id = -10012345
        await restored.init()
        await restored.notify(self.client)
        self.client.send_message.assert_awaited_once()
        self.feed([dict(row, token="12345680")], age=601)
        await restored.notify(self.client)
        self.client.send_message.assert_awaited_once()

    async def test_group_uncertain_delivery_no_replay_and_private_independence(self):
        self.r.group_id = -10012345
        self.client.get_chat.return_value = SimpleNamespace(id=-10012345, type="group")
        await self.r.notify(self.client)
        await self.r.show(message(10), 10, "on")
        self.feed([dict(self.base, token="12345679")])
        self.client.send_message.side_effect = [TimeoutError(), None]
        await self.r.notify(self.client)
        await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 2)
        self.assertEqual(self.client.send_message.await_args_list[0].kwargs["chat_id"], -10012345)
        self.assertEqual(self.client.send_message.await_args_list[1].kwargs["chat_id"], 10)

    async def test_group_retry_after_and_group_type_check(self):
        self.r.group_id = -10012345
        self.client.get_chat.return_value = SimpleNamespace(id=-10012345, type="supergroup")
        await self.r.notify(self.client)
        self.feed([dict(self.base, token="12345679")])
        exc = TelegramRetryAfter(method=SendMessage(chat_id=-10012345,text="x"), message="retry", retry_after=10)
        self.client.send_message.side_effect = [exc, None]
        await self.r.notify(self.client)
        await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 1)
        self.r.group_retry_after = 0
        await self.r.notify(self.client)
        self.assertEqual(self.client.send_message.await_count, 2)
        self.client.get_chat.return_value = SimpleNamespace(id=-10012345, type="channel")
        self.feed([dict(self.base, token="12345680")])
        await self.r.notify(self.client)
        self.assertIsNone(self.r.group_id)
        self.assertEqual(self.client.send_message.await_count, 2)
