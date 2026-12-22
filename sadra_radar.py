"""Private Telegram UI. No provider credentials or free-text ads in this process."""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import aiosqlite
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup
from aiogram import F

LABEL = "📡 رادار ملک صدرا"
SOURCES = {"sheypoor": "شیپور", "divar": "دیوار"}
KINDS = {"apartment": "آپارتمان", "house": "خانه و ویلا", "land": "زمین", "shop": "مغازه",
         "office": "اداری", "garden": "باغ", "property": "ملک", "industrial": "صنعتی"}
PERSONAL = {"personal": "👤 آگهی شخصی", "possible": "👤 احتمالاً شخصی"}
SIGNALS = {"urgent": "فروش فوری", "special": "اکازیون", "below": "زیر قیمت", "deal": "دلالی"}
TZ = ZoneInfo("Asia/Tehran")
PAGE = 4
MAX_AGE = 30 * 60


def positive(value, ceiling):
    return type(value) is int and 0 < value <= ceiling


def listing(source, row, now):
    if not isinstance(row, dict) or row.get("city") != "sadra":
        return
    token = row.get("token")
    pattern = r"[1-9][0-9]{5,19}" if source == "sheypoor" else r"[a-zA-Z0-9_-]{6,32}"
    if not isinstance(token, str) or not re.fullmatch(pattern, token):
        return
    stamp = row.get("seen")
    if type(stamp) is not int or not now - MAX_AGE <= stamp <= now:
        return
    origin = "www.sheypoor.com" if source == "sheypoor" else "divar.ir"
    # Never forward a URL, title, contact field, or description supplied by an advertiser.
    url = f"https://{origin}/v/{token}"
    area = row.get("district")
    place = "صدرا"
    if isinstance(area, str) and re.fullmatch(r"[آ-غف-یۀءئؤأإ۰-۹0-9 ،‌-]{1,48}", area) and not re.search(r"\d{4}", area):
        place += "، " + area
    heading = [KINDS.get(str(row.get("kind")), "ملک"), place]
    if row.get("rent") is True:
        heading.append("رهن و اجاره")
    if positive(row.get("size"), 1000000):
        heading.append(f"{row['size']:,} متر")
    if positive(row.get("toman"), 10**15) and row.get("rent") is not True:
        heading.append(f"{row['toman']:,} تومان")
    personal = PERSONAL.get(str(row.get("seller")))
    signal = SIGNALS.get(str(row.get("signal")))
    notes = [personal] if personal else []
    pct, count = row.get("discount"), row.get("samples")
    measured = positive(pct, 39) and pct >= 8 and positive(count, 2000) and count >= 5
    if measured:
        notes.append(f"💰 متری {pct}٪ کمتر از میانهٔ {count} آگهی مشابه")
    elif signal:
        notes.append(f"💰 «{signal}» در متن آگهی، نیازمند بررسی")
    if not notes:
        return
    when = row.get("published")
    if type(when) is int and 946684800 < when <= now:
        date = "انتشار " + datetime.fromtimestamp(when, TZ).strftime("%Y/%m/%d %H:%M")
    else:
        date = "مشاهده " + datetime.fromtimestamp(stamp, TZ).strftime("%H:%M")
    return dict(key=source + ":" + token, url=url, source=SOURCES[source],
                personal=bool(personal), deal=bool(signal or measured), stamp=stamp,
                text=" | ".join(heading) + "\n" + " · ".join(notes) + "\n" + SOURCES[source] + " · " + date)


def read_feed(directory, now):
    rows, status = {}, []
    for source, name in SOURCES.items():
        try:
            with (directory / (source + ".json")).open("rb") as stream:
                raw = stream.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError
            report = json.loads(raw)
            if not isinstance(report, dict) or report.get("source") != source:
                raise ValueError
            if report.get("status") == "disabled":
                status.append(name + " هنوز متصل نیست.")
                continue
            if report.get("mode") == "retrying" and report.get("status") == "error":
                status.append("اتصال به " + name + " برقرار نیست. ربات خودکار دوباره تلاش می‌کند.")
                continue
            stamp = report.get("checked")
            if (report.get("status") != "ok" or type(stamp) is not int or
                    not now - 600 <= stamp <= now or not isinstance(report.get("rows"), list)):
                raise ValueError
            if report.get("mode") == "site":
                status.append(name + " فعلاً فقط فرصت‌های مقایسهٔ قیمت از رادار سایت را نشان می‌دهد.")
            elif report.get("mode") == "search":
                status.append("دریافت جزئیات بعضی از آگهی‌های " + name + " کامل نشده است.")
            for raw_row in report["rows"][:2000]:
                item = listing(source, raw_row, now)
                if item and item["stamp"] > rows.get(item["key"], {}).get("stamp", 0):
                    rows[item["key"]] = item
        except (ValueError, OSError, RecursionError):
            status.append("دادهٔ تازه از " + name + " در دسترس نیست.")
    return sorted(rows.values(), key=lambda r: (-r["stamp"], r["key"])), status


def button(label, cmd):
    return [Button(text=label, callback_data="sr:" + cmd)]


def render(rows, section="all", page=0, alerts=None, status=()):
    filtered = [r for r in rows if section == "all" or r[section]]
    start = page * PAGE
    cards = filtered[start:start + PAGE]
    lines, keys = [LABEL], []
    for index, item in enumerate(cards, start + 1):
        lines.append(f"{index}. {item['text']}")
        keys.append([Button(text=f"🔗 آگهی {index} در {item['source']}", url=item["url"])])
    if alerts is not None:
        if not cards:
            lines.append("در این بخش آگهی تازه‌ای برای نمایش نیست.")
        lines.append("اعلان خصوصی روشن است." if alerts else "برای دریافت خودکار آگهی‌های بعدی، اعلان را روشن کنید.")
        if status:
            lines.append("\n".join(status))
        nav = []
        if page:
            nav.append(button("قبلی", f"{section}:{page-1}")[0])
        if start + PAGE < len(filtered):
            nav.append(button("بعدی", f"{section}:{page+1}")[0])
        if nav:
            keys.append(nav)
        keys.extend([button("👤 آگهی‌های شخصی و احتمالی", "personal:0"),
                     button("💰 فرصت‌های دلالی", "deal:0"), button("🆕 همهٔ فرصت‌ها", "all:0"),
                     button("🔕 توقف اعلان‌ها" if alerts else "🔔 دریافت اعلان‌های تازه",
                            "off" if alerts else "on")])
    else:
        keys.append(button("نمایش رادار", "all:0"))
    return {"text": "\n\n".join(lines), "reply_markup": Markup(inline_keyboard=keys),
            "protect_content": True, "disable_web_page_preview": True}


class Radar:
    def __init__(self, path, owner, directory):
        self.path, self.owner = path, owner
        self.directory = Path(directory) if directory else None
        self.members = set()
        self.lock = asyncio.Lock()
        self.retry_after = 0
        self.group_retry_after = 0
        target = os.getenv('SADRA_RADAR_GROUP_ID', '')
        self.group_id = (int(target) if os.getenv('SADRA_RADAR_GROUP_ENABLED') == '1'
                         and re.fullmatch(r'-[1-9][0-9]{0,15}', target) else None)

    def allowed(self, uid):
        return self.directory is not None and (str(uid) == self.owner or uid in self.members)

    async def init(self):
        if not self.directory:
            return
        async with aiosqlite.connect(self.path) as db:
            await db.executescript("""
              CREATE TABLE IF NOT EXISTS sr_users(uid INTEGER PRIMARY KEY, alerts INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS sr_sent(uid INTEGER, digest TEXT, sent INTEGER,
                PRIMARY KEY(uid,digest));
              CREATE INDEX IF NOT EXISTS sr_age ON sr_sent(sent);
              CREATE TABLE IF NOT EXISTS sr_group_seed(chat INTEGER, source TEXT,
                PRIMARY KEY(chat,source));
              CREATE TABLE IF NOT EXISTS sr_group_sent(chat INTEGER, digest TEXT,
                PRIMARY KEY(chat,digest));
            """)
            await db.execute("INSERT OR IGNORE INTO sr_users(uid) VALUES(?)", (int(self.owner),))
            await db.commit()
            self.members = {r[0] for r in await db.execute_fetchall("SELECT uid FROM sr_users")}

    async def manage(self, message):
        if str(message.from_user.id) != self.owner or not self.directory or message.chat.type != "private":
            return
        parts = message.text.split()
        if len(parts) != 2 or not re.fullmatch("[1-9][0-9]{0,15}", parts[1]) or parts[1] == self.owner:
            await message.answer("پس از دستور، شناسه عددی تلگرام مشاور را بنویسید. مشاور با /id آن را می‌بیند.")
            return
        uid = int(parts[1])
        grant = parts[0].split("@")[0] == "/radar_add"
        async with self.lock, aiosqlite.connect(self.path) as db:
            if grant:
                await db.execute("INSERT OR IGNORE INTO sr_users(uid) VALUES(?)", (uid,))
            else:
                await db.execute("DELETE FROM sr_users WHERE uid=?", (uid,))
                await db.execute("DELETE FROM sr_sent WHERE uid=?", (uid,))
            await db.commit()
            (self.members.add if grant else self.members.discard)(uid)
        await message.answer("دسترسی ثبت شد. مشاور در گفت‌وگوی خصوصی /start را بزند." if grant
                             else "دسترسی و اعلان مشاور لغو شد.")

    async def menu(self, message, state):
        uid = message.from_user.id
        if message.chat.type != "private" or not self.allowed(uid):
            return
        await state.clear()
        await self.show(message, uid, "all:0")

    async def callback(self, query):
        msg, uid = query.message, query.from_user.id
        if not msg or msg.chat.type != "private" or msg.chat.id != uid or not self.allowed(uid):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer()
        await self.show(msg, uid, query.data[3:])

    async def show(self, msg, uid, action):
        if msg.chat.type != "private" or uid != msg.chat.id or not self.allowed(uid):
            return
        rows, status = await asyncio.to_thread(read_feed, self.directory, int(time.time()))
        async with self.lock, aiosqlite.connect(self.path) as db:
            if not self.allowed(uid):
                return
            if action in ("on", "off"):
                if action == "on":
                    await self.mark(db, uid, rows)  # No bulk replay on initial opt-in.
                await db.execute("UPDATE sr_users SET alerts=? WHERE uid=?", (int(action == "on"), uid))
                await db.commit()
                action = "all:0"
            enabled = await db.execute_fetchall("SELECT alerts FROM sr_users WHERE uid=?", (uid,))
            if not enabled:
                return
            section, page = action.split(":")
            if uid == int(self.owner):
                status.append("مدیریت مشاوران با /radar_add و /radar_remove به همراه شناسهٔ تلگرام")
            await msg.answer(**render(rows, section, int(page), bool(enabled[0][0]), status))

    @staticmethod
    def digest(row):
        return hashlib.sha256(row["key"].encode()).hexdigest()

    async def mark(self, db, uid, rows):
        now = int(time.time())
        await db.executemany("INSERT OR IGNORE INTO sr_sent VALUES(?,?,?)",
                             [(uid, self.digest(r), now) for r in rows])

    async def notify_group(self, bot, rows, now):
        """Opt-in group sharing: one batch of public source links, no private fields."""
        if self.group_id is None or self.group_retry_after > now or not rows:
            return
        chat = self.group_id
        async with aiosqlite.connect(self.path) as db:
            seeded = {r[0] for r in await db.execute_fetchall(
                "SELECT source FROM sr_group_seed WHERE chat=?", (chat,))}
            # Baseline the first healthy nonempty feed per source; never replay a backlog.
            for source in {row["key"].split(":", 1)[0] for row in rows} - seeded:
                await db.executemany("INSERT OR IGNORE INTO sr_group_sent VALUES(?,?)",
                    [(chat, self.digest(r)) for r in rows if r["key"].split(":", 1)[0] == source])
                await db.execute("INSERT OR IGNORE INTO sr_group_seed VALUES(?,?)", (chat, source))
            await db.commit()
            known = {r[0] for r in await db.execute_fetchall(
                "SELECT digest FROM sr_group_sent WHERE chat=?", (chat,))}
            batch = [r for r in rows if self.digest(r) not in known][:PAGE]
            if not batch:
                return
            try:
                target = await asyncio.wait_for(bot.get_chat(chat), timeout=10)
                if target.id != chat or target.type not in ("group", "supergroup"):
                    logging.warning("Radar group destination invalid; delivery disabled")
                    self.group_id = None
                    return
            except (TelegramAPIError, TimeoutError, OSError):
                self.group_retry_after = now + 60
                return
            # Reserve before network send: an uncertain Telegram outcome must not duplicate
            # the same public links. A definitive flood-limit response can be retried.
            claims = [(chat, self.digest(r)) for r in batch]
            await db.executemany("INSERT OR IGNORE INTO sr_group_sent VALUES(?,?)", claims)
            await db.commit()
            try:
                await asyncio.wait_for(bot.send_message(chat_id=chat,
                    text=LABEL + "\n" + "\n".join(r["url"] for r in batch),
                    disable_web_page_preview=True), timeout=15)
            except TelegramRetryAfter as exc:
                await db.executemany("DELETE FROM sr_group_sent WHERE chat=? AND digest=?", claims)
                await db.commit()
                self.group_retry_after = now + exc.retry_after
            except TelegramForbiddenError:
                self.group_id = None
                logging.warning("Radar group delivery forbidden; disabled until restart")
            except (TelegramAPIError, TimeoutError, OSError) as exc:
                logging.warning("Radar group delivery uncertain; no replay: %s", type(exc).__name__)

    async def notify(self, bot):
        now = int(time.time())
        if not self.directory or self.retry_after > now:
            return
        rows, _ = await asyncio.to_thread(read_feed, self.directory, now)
        try:
            await self.notify_group(bot, rows, now)
        except Exception as exc:
            logging.warning('Radar group deferred: %s', type(exc).__name__)
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM sr_sent WHERE sent<?", (now - 7 * 86400,))
            await db.commit()
            users = await db.execute_fetchall("SELECT uid FROM sr_users WHERE alerts=1")
            if not rows:
                return
            for (uid,) in users:
                async with self.lock:
                    if not self.allowed(uid) or not await db.execute_fetchall(
                            "SELECT 1 FROM sr_users WHERE uid=? AND alerts=1", (uid,)):
                        continue
                    sent = {r[0] for r in await db.execute_fetchall(
                        "SELECT digest FROM sr_sent WHERE uid=?", (uid,))}
                    batch = [r for r in rows if self.digest(r) not in sent][:PAGE]
                    if not batch:
                        continue
                    try:
                        await bot.send_message(chat_id=uid, **render(batch))
                    except TelegramForbiddenError:
                        await db.execute("UPDATE sr_users SET alerts=0 WHERE uid=?", (uid,))
                    except TelegramRetryAfter as exc:
                        self.retry_after = time.time() + exc.retry_after
                        return
                    except (TelegramAPIError, TimeoutError, OSError) as exc:
                        logging.warning("Radar delivery deferred: %s", type(exc).__name__)
                        continue
                    else:
                        await self.mark(db, uid, batch)
                    await db.commit()
                await asyncio.sleep(.08)

    def register(self, dp):
        dp.message.register(self.menu, Command("radar"), F.chat.type == "private")
        dp.message.register(self.menu, F.text == LABEL, F.chat.type == "private")
        dp.message.register(self.manage, Command("radar_add", "radar_remove"), F.chat.type == "private")
        dp.callback_query.register(self.callback, F.data.regexp(r"^sr:(?:(?:all|deal|personal):[0-9]{1,3}|on|off)$"))
