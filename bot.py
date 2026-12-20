import asyncio
import base64
import binascii
import hmac
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from html import escape
from io import BytesIO
from pathlib import Path
from textwrap import wrap
from zoneinfo import ZoneInfo

import aiosqlite
import arabic_reshaper
from aiohttp import ClientError, ClientSession, ClientTimeout, web
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (BotCommand, BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters,
                           KeyboardButton, Message, ReplyKeyboardMarkup)
from aiogram.fsm.strategy import FSMStrategy
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from bidi.algorithm import get_display
from dotenv import load_dotenv
from openai import AsyncOpenAI
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

load_dotenv()
logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
OWNER_ID = os.getenv("OWNER_ID", "").strip() or (
    str(next(iter(ADMIN_IDS))) if len(ADMIN_IDS) == 1 else ""
)
DB_PATH = os.getenv("DB_PATH", "amlak.db")
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
AI_BASE_URL = os.getenv("AI_BASE_URL", "").strip() or None
VOICE_MODEL = os.getenv("VOICE_MODEL", "gpt-4o-mini-transcribe").strip()
VOICE_LIMIT_BYTES = 5_000_000
VOICE_LIMIT_SECONDS = 60
AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini").strip()
TZ = ZoneInfo("Asia/Tehran")

dp = Dispatcher(fsm_strategy=FSMStrategy.USER_IN_CHAT, events_isolation=SimpleEventIsolation())
dp.message.filter(
    (F.chat.type == "private")
    | (F.chat.type.in_({"group", "supergroup"})
       & F.text.regexp(r"^/sldgroup(?:@[A-Za-z0-9_]+)?$"))
)
publication_lock = asyncio.Lock()

CATALOG = "🏘 ملک‌های موجود"
CONSULT = "📩 درخواست مشاور"
AGENCY = "🏢 پنل املاک همکار"
AGENCY_OFFER = "ثبت ملک دفتر همکار"
AGENCY_WANT = "ثبت تقاضای مشتری دفتر"
BUYER_PDF = "📄 PDF ملک‌های مناسب من"
FIND = "🔎 پیدا کردن ملک"
ADD = "🏠 فروشنده‌ام"
LEAD = "🔎 خریدارم"
MINE = "📋 ثبت‌های من"
REVIEW = "✅ بررسی آگهی‌ها"
INBOX = "📥 درخواست مشتریان"
OFFICE_VISIT = "📝 ثبت مراجعه"
DAILY_REPORT = "📄 گزارش مشتریان امروز"
VISIT_TYPES = ("خریدار", "فروشنده")
VISIT_SOURCES = ("حضوری", "تلفنی")
VISIT_STATUSES = ("در انتظار پیگیری", "پیگیری شد")
MENU = "↩️ منوی اصلی"
ANY = "همه موارد"
PICK_MAP = "📍 انتخاب روی نقشه"
MAP_AREA = "موقعیت ثبت شده نزد دفتر"
PHASE_ONE = "صدرا فاز ۱"
PHASE_TWO = "صدرا فاز ۲"
SHIRAZ = "شیراز"
REGIONS = (SHIRAZ, PHASE_ONE, PHASE_TWO)
SHIRAZ_ROWS_PER_PAGE = 10
OTHER_SHIRAZ_NEIGHBORHOODS = "سایر محله‌ها"
BACK_TO_DISTRICTS = "↩️ انتخاب منطقه"
SHIRAZ_DISTRICTS = tuple(
    f"منطقه {number}" for number in ("۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹", "۱۰", "۱۱")
)
NEXT_NEIGHBORHOODS = "محله‌های بعدی ▶️"
PREVIOUS_NEIGHBORHOODS = "◀️ محله‌های قبلی"
SKIP_NEIGHBORHOOD = "بدون انتخاب محله"
PHASE_ONE_ROWS = (
    ("100 هکتاری", "128 هکتاری"),
    ("14 هکتاری", "180 هکتاری"),
    ("200 هکتاری", "25 هکتاری"),
    ("40 هکتاری", "45 هکتاری"),
    ("50 هکتاری", "55 هکتاری"),
    ("58 هکتاری", "60 هکتاری"),
    ("80 هکتاری", "90 هکتاری شمالی"),
    ("90 هکتاری جنوبی", "نیرو انتظامی فاز یک"),
    ("زعفرانیه",),
)
# Source: the neighborhood filter on https://divar.ir/s/shiraz
SHIRAZ_ROWS = (
    ('آبزنگی', 'آبیاری'),
    ('آزادگان', 'آزادی'),
    ('ابیوردی', 'احمدآباد'),
    ('احمدی جنوبی', 'ارم'),
    ('اصلاح\u200cنژاد', 'اکبر آباد'),
    ('امام حسین', 'انجیر'),
    ('انجیره', 'باباکوهی'),
    ('باجگاه', 'بازار'),
    ('باغ تخت', 'باغشهر اهل بیت'),
    ('باغشهر قصر سبز', 'بالا کفت'),
    ('باهنر', 'برمشور علیا'),
    ('بریجستون', 'بعثت'),
    ('بهارستان', 'بوتان گاز'),
    ('بید زرد', 'بیمارستان اعصاب و روان محرری'),
    ('بیمارستان غدیر', 'پادگان بعثت'),
    ('پادگان نیروی هوایی بعثت', 'پادگان ولیعصر'),
    ('پارک آزادی', 'پارک کوهستانی بوستان'),
    ('پانصد دستگاه ارتش', 'پایانه مسافربری سعدی'),
    ('پشم شیشه', 'پودنک'),
    ('تاچارا', 'تپه تلویزیون'),
    ('تحویلی', 'ترمینال باربری'),
    ('تل حسین\u200cآباد', 'تلخ داش'),
    ('تندگویان', 'جانبازان'),
    ('جرسقان', 'جمال آباد'),
    ('جمهوری', 'جوادیه'),
    ('چشمه سید صفری', 'چنچنه'),
    ('چوگیاه', 'حافظیه'),
    ('حجت آباد', 'حسن آباد'),
    ('حومه شیراز', 'خلدبرین'),
    ('خلیلی', 'دارالرحمه'),
    ('داریون', 'دانشکده دامپزشکی شیراز'),
    ('دانشکده کشاورزی دانشگاه شیراز', 'دانشکده موشکی امام صادق (ع)'),
    ('دانشگاه شیراز', 'دباغ خانه'),
    ('درکی', 'دروازه اصفهان'),
    ('دروازه قران', 'دست خضر'),
    ('دشت چنار', 'دکتر حسابی'),
    ('دلجو', 'دلگشا'),
    ('ده پیاله', 'دودمان'),
    ('دوکوهک', 'دینکان'),
    ('رازی', 'راهنمایی'),
    ('رحمت\u200cآباد', 'رکن\u200cآباد'),
    ('ریاستی', 'ریشمک'),
    ('زرگری', 'زرهی'),
    ('زند', 'زیباشهر'),
    ('سایت اداری', 'ستارخان'),
    ('سجادیه', 'سرو'),
    ('سعدیه جنوبی', 'سعدیه شمالی'),
    ('سفیرشمالی', 'سلطان آباد'),
    ('سهل\u200cآباد', 'سیاه سنگ'),
    ('سیلو', 'سینما سعدی'),
    ('شاپورجان', 'شاهجیان'),
    ('شاهچراغ', 'شاه قلی بیگی'),
    ('شریف\u200cآباد', 'شهدای شهرک سعدی'),
    ('شهرک آرین', 'شهرک استقلال'),
    ('شهرک امام حسن', 'شهرک امام حسین'),
    ('شهرک امیر کبیر', 'شهرک ایثار'),
    ('شهرک برف فروشان', 'شهرک برق'),
    ('شهرک بزین', 'شهرک بهار'),
    ('شهرک بهشتی', 'شهرک پردیس'),
    ('شهرک پرواز', 'شهرک ترکان'),
    ('شهرک جماران', 'شهرک دارایی'),
    ('شهرک رضوان', 'شهرک زینبیه'),
    ('شهرک سراج', 'شهرک سعدی'),
    ('شهرک صادقیه', 'شهرک صدا و سیما'),
    ('شهرک صنعتی', 'شهرک صنعتی شیراز'),
    ('شهرک عرفان', 'شهرک فجر'),
    ('شهرک فرزانگان', 'شهرک فرهنگیان'),
    ('شهرک قمشه', 'شهرک کوثر'),
    ('شهرک کوشکک', 'شهرک گلدشت حافظ'),
    ('شهرک گلدشت محمدی', 'شهرک گلستان'),
    ('شهرک گلستان شمالی', 'شهرک گلشن'),
    ('شهرک گلها', 'شهرک مخابرات'),
    ('شهرک مدرس', 'شهرک مطهری'),
    ('شهرک مفتح', 'شهرک مهدی\u200cآباد'),
    ('شهرک مهدیه', 'شهرک مهرگان'),
    ('شهرک نفت ۲', 'شهرک نیایش'),
    ('شهرک نیروی انتظامی', 'شهرک والفجر'),
    ('شهرک ولیعصر', 'شهرک ویلایی بهاران'),
    ('شهرک یاس طلاییه', 'شیخ روزبهان'),
    ('شیخ علی چوپان', 'شیشه\u200cگری'),
    ('شیمی گیاه', 'صاحب الزمان'),
    ('صدا و سیما', 'صنایع الکترونیک'),
    ('طلاب', 'ظفرآباد'),
    ('عادل آباد', 'عفیف\u200cآباد'),
    ('علوم پزشکی', 'علی آباد'),
    ('غدیر جنوبی', 'غدیر شمالی'),
    ('فاضل', 'فخرآباد (دروازه کازرون)'),
    ('فرگاز', 'فرهنگ شهر'),
    ('فرهنگیان', 'فرودگاه شهید دستغیب شیراز'),
    ('فضل\u200cآباد', 'فلکه گاز'),
    ('قالیشویی', 'قدوسی شرقی'),
    ('قدوسی غربی', 'قصرالدشت'),
    ('قلات', 'قلعه شاهزاده بیگم'),
    ('قلعه نو', 'کاراندیش'),
    ('کرونی(خاتونک)', 'کفترک'),
    ('کلاهدوز', 'کودیان'),
    ('کوزه گری', 'کوشک بیدک'),
    ('کوشک میدان', 'کوهسار'),
    ('کوهستان', 'کوی آزادگان'),
    ('کوی زهرا', 'کوی فرهنگیان'),
    ('کوی قضات', 'کوی وحدت'),
    ('کیان آباد', 'کیان شهر'),
    ('گچی', 'گلدشت معالی\u200cآباد'),
    ('گلستان', 'گل سرخ'),
    ('گلشن', 'گلکوب'),
    ('گود خزینه', 'گود عربان'),
    ('گویم', 'لاله'),
    ('لب آب', 'لشکری'),
    ('ماه فیروزان', 'مبعث'),
    ('مجتمع شهید پرویزی', 'محراب'),
    ('محمدیه', 'محمودآباد'),
    ('محمودیه', 'مسکن مهر شیراز'),
    ('مسلم', 'معالی\u200cآباد'),
    ('ملاصدرا', 'منصورآباد'),
    ('منطقه هوایی شهید دوران', 'منطقه ویژه اقتصادی'),
    ('مهدی\u200cآباد', 'میانرود'),
    ('میدان قائم', 'میرزاکوچک خان'),
    ('نارنجستان', 'نجم آباد'),
    ('نشاط', 'نصر'),
    ('نصرآباد', 'نیایش'),
    ('نیستان', 'هفت تنان'),
    ('وحدت', 'وزیرآباد'),
    ('وصال', 'ویلاشهر'),
    ('یخ سازی',),
)
# Match Divar labels to published maps and district descriptions.
# OpenStreetMap district maps: https://www.topomap.ir/?l=osm&r=6556143
# Supplementary descriptions: https://shiraz.kadol.ir/manateq/
SHIRAZ_DISTRICT_NAMES = dict(zip(SHIRAZ_DISTRICTS, (
    'ابیوردی|ارم|تپه تلویزیون|جمهوری|چنچنه|چوگیاه|خلدبرین|رحمت\u200cآباد|زرگری|سینما سعدی|عفیف\u200cآباد|قدوسی غربی|قصرالدشت|ملاصدرا|فلکه گاز|نشاط|تلخ داش|ستارخان'.split("|"),
    'تحویلی|فخرآباد (دروازه کازرون)|دشت چنار|محراب|رازی|زند|دباغ خانه|شهرک بهار|شهرک مفتح|شیخ علی چوپان|شیشه\u200cگری|فرودگاه شهید دستغیب شیراز|فضل\u200cآباد|قلعه شاهزاده بیگم|کوزه گری|کوی زهرا|گلکوب|منطقه هوایی شهید دوران|وصال'.split("|"),
    'آبزنگی|باباکوهی|باغ تخت|حافظیه|دروازه اصفهان|دروازه قران|راهنمایی|سعدیه جنوبی|سعدیه شمالی|شهدای شهرک سعدی|شهرک سعدی|هفت تنان|نیستان'.split("|"),
    'آبیاری|اصلاح\u200cنژاد|شهرک جماران|شهرک مهدیه|ترمینال باربری|درکی|ریشمک|زرهی|شهرک سراج|سفیرشمالی|شهرک ایثار|شهرک گلشن|شهرک مخابرات|فرگاز|فرهنگیان|قالیشویی|کلاهدوز|مبعث'.split("|"),
    'احمدی جنوبی|پانصد دستگاه ارتش|دارالرحمه|شهرک گلها|شهرک مطهری|عادل آباد|کوشک میدان|مسلم|ده پیاله'.split("|"),
    'تاچارا|جوادیه|دینکان|منصورآباد|فرهنگ شهر|کوی وحدت|گلدشت معالی\u200cآباد|معالی\u200cآباد'.split("|"),
    'فاضل|شهرک ترکان|قلعه نو|دست خضر|نصرآباد|سهل\u200cآباد|شریف\u200cآباد|شهرک امام حسین|شهرک کوشکک|گل سرخ|وزیرآباد|کفترک'.split("|"),
    'سیاه سنگ|شاهچراغ|گود عربان|بازار|بالا کفت|لب آب'.split("|"),
    'احمدآباد|بهارستان|پشم شیشه|حجت آباد|سجادیه|محمدیه|شهرک برق|شهرک دارایی|شهرک رضوان|شهرک فرهنگیان|شهرک مدرس|شهرک مهدی\u200cآباد|شهرک والفجر|شیخ روزبهان|میانرود|شهرک فرزانگان'.split("|"),
    'شهرک آرین|شهرک گلستان|شهرک بهشتی|شهرک بزین|شهرک گلدشت حافظ|گویم|دوکوهک|شهرک قمشه|شهرک عرفان'.split("|"),
    'آزادگان|ریاستی|شهرک پرواز|پودنک|شهرک صدا و سیما|شهرک نیروی انتظامی|طلاب|کیان شهر|نصر'.split("|"),
)))
SHIRAZ_ASSIGNED_NAMES = {
    name for names in SHIRAZ_DISTRICT_NAMES.values() for name in names
}
SHIRAZ_DISTRICT_NAMES[OTHER_SHIRAZ_NEIGHBORHOODS] = [
    name for row in SHIRAZ_ROWS for name in row if name not in SHIRAZ_ASSIGNED_NAMES
]
SHIRAZ_DISTRICT_ROWS = {
    district: tuple(tuple(names[i:i + 2]) for i in range(0, len(names), 2))
    for district, names in SHIRAZ_DISTRICT_NAMES.items()
}
NEIGHBORHOOD_ROWS = {
    SHIRAZ: SHIRAZ_ROWS,
    PHASE_ONE: PHASE_ONE_ROWS,
    PHASE_TWO: (
        ("115 هکتاری", "26 هکتاری"),
        ("28 هکتاری", "ارتش"),
        ("هوابرد", "هلال احمر"),
        ("هنرستان", "جهاد"),
        ("جهاد کشاورزی", "کاشی حافظ"),
        ("کشاورزی", "مخابرات یک"),
        ("مخابرات دو", "نادر محمدی"),
        ("ندسا", "نیروی انتظامی"),
        ("علوم پزشکی", "تربیت بدنی"),
        ("زمین شهری", "زمزم"),
        ("زون", "تعاون و امور عشایر"),
    ),
}
PUBLIC_NEIGHBORHOOD_AREAS = {
    f"{region}، {name}"
    for region, rows in NEIGHBORHOOD_ROWS.items()
    for row in rows
    for name in row
} | {f"{SHIRAZ}، {district}" for district in SHIRAZ_DISTRICTS}
DEALS = ("فروش", "رهن و اجاره", "پیش‌فروش")
TYPES = ("آپارتمان", "زمین", "مغازه", "ویلا", "خانه ویلایی", "فروش یکجای ساختمان", "اداری", "سایر")
STATUS = {"draft": "در انتظار بررسی", "scheduled": "زمان‌بندی‌شده",
          "published": "تأییدشده", "reviewed": "پاسخ دفتر ارسال شد",
          "rejected": "ردشده", "closed": "بسته‌شده"}



GEOGRAPHY_URL = "https://sldamlak.ir/api/geography"
GEOGRAPHY_FIELDS = ("provinceId", "cityId", "districtId")
GEOGRAPHY_COLUMNS = ("province_id", "city_id", "district_id")
GEO_SEARCH = "🇮🇷 انتخاب استان و شهر"
GEO_CANCEL = "↩️ بازگشت به محدوده‌ها"
GEO_NEXT = "شهرهای بعدی ▶️"
GEO_PREV = "◀️ شهرهای قبلی"
GEO_NONE = "بدون منطقه یا محله"
GEO_LIMIT = 1_500_000


def geography_key(value):
    return "".join(unicodedata.normalize("NFKC", value).translate(str.maketrans(
        "يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")).split()).replace("\u200c", "")


def geography_index(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid geography")
    result = {}
    counts = {"provinces": 31, "cities": 3500, "districts": 15000}
    for plural, limit in counts.items():
        rows = payload.get(plural, [])
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("Invalid geography rows")
        table = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid geography row")
            ident, name = row.get("id"), row.get("name")
            if (not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", ident)
                    or ident in table or not isinstance(name, str)
                    or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 or c in "،,<>&" for c in name)
                    or any(unicodedata.category(c) in {"Cf", "Cs"} and c != "\u200c" for c in name)):
                raise ValueError("Invalid geography record")
            if plural == "cities" and row.get("provinceId") not in result["provinces"]:
                raise ValueError("City parent mismatch")
            if plural == "districts" and row.get("cityId") not in result["cities"]:
                raise ValueError("Location parent mismatch")
            county_name = row.get("countyName")
            if county_name is not None and (not isinstance(county_name, str) or not re.fullmatch(r"[آ-غف-یۀءئؤأإ‌ \-]{1,80}", county_name)):
                raise ValueError("Invalid county label")
            table[ident] = row
        result[plural] = table
    if not result["provinces"] or not result["cities"]:
        raise ValueError("Incomplete geography")
    return result


class SiteGeography:
    def __init__(self):
        self.data = None
        self.expires = 0
        self.retry_after = 0
        self.lock = asyncio.Lock()

    async def get(self):
        async with self.lock:
            now = asyncio.get_running_loop().time()
            if now < self.expires:
                return self.data
            if now < self.retry_after:
                raise RuntimeError("Geography unavailable")
            try:
                async with ClientSession(timeout=ClientTimeout(total=4)) as client:
                    async with client.get(GEOGRAPHY_URL, allow_redirects=False) as response:
                        if response.status != 200:
                            raise ValueError("Geography unavailable")
                        buf = bytearray()
                        async for chunk in response.content.iter_chunked(16384):
                            buf.extend(chunk)
                            if len(buf) > GEO_LIMIT:
                                raise ValueError("Geography response too large")
                self.data = geography_index(json.loads(buf))
            except (ClientError, TimeoutError, ValueError, UnicodeError, TypeError) as exc:
                self.retry_after = now + 30
                raise RuntimeError("Geography unavailable") from exc
            self.expires = now + 300
            return self.data


SITE_GEOGRAPHY = SiteGeography()


def structured_geography(fields, index):
    values = (fields.get("provinceId"), fields.get("cityId"), fields.get("districtId") if fields.get("districtId") is not None else "")
    if not all(isinstance(value, str) and len(value) <= 48 for value in values):
        raise ValueError("Invalid geography identifiers")
    province_id, city_id, district_id = values
    province, city = index["provinces"].get(province_id), index["cities"].get(city_id)
    if not province or not city or city["provinceId"] != province_id:
        raise ValueError("Invalid province/city")
    district = index["districts"].get(district_id) if district_id else None
    if district_id and (not district or district["cityId"] != city_id):
        raise ValueError("Invalid district")
    # Keep curated Sadra phases, distinct from official city and municipal districts.
    city_label = city["name"]
    legacy_city = fields.get("city")
    if city_id == "2015" and legacy_city in (PHASE_ONE, PHASE_TWO):
        city_label = legacy_city
    labels = [city_label, district["name"] if district else "", ""]
    if not district_id and city_label in (SHIRAZ, PHASE_ONE, PHASE_TWO):
        d, n = fields.get("district", ""), fields.get("neighborhood", "")
        if d or n:
            if not valid_legacy_qualification(city_label, d, n):
                raise ValueError("Invalid local qualification")
            labels[1:] = d, n
    return tuple(value or None for value in values), "، ".join(filter(None, labels))


def valid_legacy_qualification(city, district, neighborhood):
    if city == SHIRAZ:
        if district and district not in SHIRAZ_DISTRICTS:
            return False
        groups = SHIRAZ_DISTRICT_ROWS.get(district) if district else SHIRAZ_ROWS
        return not neighborhood or any(neighborhood in row for row in groups or ())
    return not district and (not neighborhood or
        any(neighborhood in row for row in NEIGHBORHOOD_ROWS.get(city, ())))


def row_geography(row):
    # Return stable IDs only, never the private Telegram account/file identifier.
    return dict(zip(GEOGRAPHY_FIELDS, (row[column] for column in GEOGRAPHY_COLUMNS)))

def geo_picker_filter(records, needle=""):
    key = geography_key(needle)
    return sorted((record for record in records if key in geography_key(record["name"])),
                  key=lambda p: (geography_key(p["name"]), p["id"]))


def geo_rows(labels):
    return tuple(tuple(labels[i:i + 2]) for i in range(0, len(labels), 2))


async def geo_picker_show(message, state, candidates, page=0, query=""):
    size = 10
    last_page = max(0, (len(candidates) - 1) // size)
    page = max(0, min(page, last_page))
    names = Counter(geography_key(row["name"]) for row in candidates)
    labels = [row["name"] if names[geography_key(row["name"])] == 1
              else f"{row['name']} ({row.get('countyName') or row['id']})" for row in candidates]
    repeats = Counter(labels)
    options = {(label if repeats[label] == 1 else f"{label} [{row['id']}]"): row["id"]
               for label, row in zip(labels[page * size:(page + 1) * size],
                                     candidates[page * size:(page + 1) * size])}
    await state.update_data(geo_query=query, geo_page=page, geo_options=options)
    buttons = geo_rows(list(options))
    nav = tuple(label for ok, label in ((page > 0, GEO_PREV), (page < last_page, GEO_NEXT)) if ok)
    if nav:
        buttons += (nav,)
    await message.answer(
        "نام شهر را جست‌وجو کنید یا یک شهر را انتخاب کنید." if options else "شهری پیدا نشد؛ نام دیگری را بنویسید.",
        reply_markup=keyboard(*buttons, (GEO_CANCEL, MENU)),
    )


async def geo_picker_finish(message, state, index, **fields):
    ids, area = structured_geography(fields, index)
    await state.update_data(geo_stage=None, geo_ids=list(ids), geo_options={})
    return area


async def geo_picker(message, state, text, data):
    if text == GEO_CANCEL:
        await state.update_data(geo_stage=None, geo_ids=None, geo_options={},
                                selected_region=None, selected_district=None, neighborhood_page=0)
        await ask_region(message)
        return None
    try:
        index = await SITE_GEOGRAPHY.get()
    except RuntimeError:
        await state.update_data(geo_stage=None, geo_options={})
        await message.answer("فهرست شهرها فعلاً در دسترس نیست؛ بعداً دوباره انتخاب استان و شهر را بزنید.",
                             reply_markup=keyboard((GEO_SEARCH, MENU), (SHIRAZ, PICK_MAP), REGIONS[1:]))
        return None
    stage = data.get("geo_stage")
    provinces = index["provinces"]
    if text == GEO_SEARCH:
        await state.update_data(geo_stage="province", geo_ids=None, geo_selection={},
                                selected_region=None, selected_district=None, neighborhood_page=0)
        await message.answer("استان ملک را انتخاب کنید یا نام آن را بنویسید.",
                             reply_markup=keyboard(*geo_rows([x["name"] for x in geo_picker_filter(provinces.values())]), (GEO_CANCEL, MENU)))
        return None
    if stage == "province":
        candidates = geo_picker_filter(provinces.values(), text[:80])
        province = next((p for p in candidates if geography_key(p["name"]) == geography_key(text)), None)
        if not province and len(candidates) == 1:
            province = candidates[0]
        if province:
            await state.update_data(geo_stage="city", geo_selection={"provinceId": province["id"]})
            await geo_picker_show(message, state, geo_picker_filter(
                p for p in index["cities"].values() if p["provinceId"] == province["id"]))
        else:
            await message.answer("نام استان را کامل‌تر بنویسید یا انتخاب کنید.",
                                 reply_markup=keyboard(*geo_rows([p["name"] for p in candidates]), (GEO_CANCEL, MENU)))
        return None
    fields = dict(data.get("geo_selection") or {})
    if stage == "city":
        all_cities = [p for p in index["cities"].values() if p["provinceId"] == fields["provinceId"]]
        options = data.get("geo_options") or {}
        chosen = next((p for p in all_cities if p["id"] == options.get(text)), None)
        if not chosen and text not in (GEO_NEXT, GEO_PREV):
            exact = [p for p in all_cities if geography_key(p["name"]) == geography_key(text)]
            if len(exact) == 1:
                chosen = exact[0]
        if not chosen:
            query = data.get("geo_query", "") if text in (GEO_NEXT, GEO_PREV) else text[:80]
            page = data.get("geo_page", 0) + (1 if text == GEO_NEXT else -1) if text in (GEO_NEXT, GEO_PREV) else 0
            await geo_picker_show(message, state, geo_picker_filter(all_cities, query), page, query)
            return None
        fields["cityId"] = chosen["id"]
        if chosen["id"] == "2015":
            await state.update_data(geo_stage="sadra", geo_selection=fields)
            await message.answer("فاز صدرا را انتخاب کنید یا بدون انتخاب فاز ادامه دهید.",
                                 reply_markup=keyboard((PHASE_ONE, PHASE_TWO), (GEO_NONE, GEO_CANCEL), (MENU,)))
            return None
        districts = [p for p in index["districts"].values() if p["cityId"] == chosen["id"]]
        if not districts:
            return await geo_picker_finish(message, state, index, **fields)
        await state.update_data(geo_selection=fields, geo_stage="district")
        await geo_picker_local(message, state, index, fields, "")
        return None
    if stage == "sadra":
        if text in (PHASE_ONE, PHASE_TWO, GEO_NONE):
            if text != GEO_NONE:
                fields["city"] = text
                await state.update_data(geo_stage="sadra-neighborhood", geo_selection=fields)
                await message.answer("محلهٔ صدرا را انتخاب کنید یا بدون محله ادامه دهید.",
                                     reply_markup=keyboard(*NEIGHBORHOOD_ROWS[text], (GEO_NONE, GEO_CANCEL), (MENU,)))
                return None
            return await geo_picker_finish(message, state, index, **fields)
        await message.answer("یکی از فازها یا گزینهٔ بدون منطقه را بزنید.")
        return None
    if stage == "sadra-neighborhood":
        if text != GEO_NONE:
            if not valid_legacy_qualification(fields["city"], "", text):
                await message.answer("یکی از محله‌های همین فاز یا گزینهٔ بدون محله را بزنید.")
                return None
            fields["neighborhood"] = text
        return await geo_picker_finish(message, state, index, **fields)
    if stage == "district":
        if text == GEO_NONE:
            return await geo_picker_finish(message, state, index, **fields)
        record = index["districts"].get((data.get("geo_options") or {}).get(text))
        if not record:
            await geo_picker_local(message, state, index, fields, text[:80])
            return None
        fields["districtId"] = record["id"]
        return await geo_picker_finish(message, state, index, **fields)
    return None


async def geo_picker_local(message, state, index, fields, query):
    records = [row for row in index["districts"].values() if row["cityId"] == fields["cityId"]]
    matches = geo_picker_filter(records, query)
    names = Counter(geography_key(row["name"]) for row in matches)
    options = {
        row["name"] if names[geography_key(row["name"])] == 1
        else f"{row['name']} [{row['id']}]": row["id"]
        for row in matches[:24]
    }
    await state.update_data(geo_options=options)
    await message.answer("نام منطقه را جست‌وجو یا انتخاب کنید؛ انتخاب این بخش اختیاری است.",
                         reply_markup=keyboard(*geo_rows(list(options)), (GEO_NONE, GEO_CANCEL), (MENU,)))


def keyboard(*rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
    )


async def ask_region(message):
    await message.answer(
        with_voice_option("محدودهٔ ملک را انتخاب کنید یا شهر و محله را بنویسید."),
        reply_markup=keyboard((GEO_SEARCH,), (REGIONS[0], PICK_MAP), REGIONS[1:], (MENU,)),
    )


async def registration_area(message, state):
    text = (message.text or "").strip()
    if text == PICK_MAP:
        await message.answer(
            "از گیرهٔ 📎 کنار پیام، «موقعیت مکانی» را باز کنید. "
            "پین را روی ملک یا محدودهٔ دلخواه بگذارید و موقعیت انتخاب‌شده را بفرستید."
        )
        return None
    data = await state.get_data()
    region = data.get("selected_region")
    district = data.get("selected_district")
    page = data.get("neighborhood_page", 0)
    if text == GEO_SEARCH or data.get("geo_stage"):
        return await geo_picker(message, state, text, data)
    navigation = (PREVIOUS_NEIGHBORHOODS, NEXT_NEIGHBORHOODS)

    if text == SHIRAZ or (region == SHIRAZ and text == BACK_TO_DISTRICTS):
        await state.update_data(selected_region=SHIRAZ, selected_district=None, neighborhood_page=0)
        district_buttons = SHIRAZ_DISTRICTS + (OTHER_SHIRAZ_NEIGHBORHOODS,)
        rows = tuple(district_buttons[i:i + 2] for i in range(0, len(district_buttons), 2))
        await message.answer(
            with_voice_option("منطقهٔ شیراز را انتخاب کنید یا نام محله را بنویسید."),
            reply_markup=keyboard(*rows, (SKIP_NEIGHBORHOOD, MENU)),
        )
        return None

    if text in REGIONS:
        region, district, page = text, None, 0
    elif region == SHIRAZ and text in SHIRAZ_DISTRICT_ROWS:
        district, page = text, 0
    elif region == SHIRAZ and district and text in navigation:
        rows = SHIRAZ_DISTRICT_ROWS[district]
        last_page = (len(rows) - 1) // SHIRAZ_ROWS_PER_PAGE
        step = 1 if text == NEXT_NEIGHBORHOODS else -1
        page = min(last_page, max(0, page + step))
    elif region and text:
        if text == SKIP_NEIGHBORHOOD:
            if district in SHIRAZ_DISTRICTS:
                return f"{SHIRAZ}، {district}"
            return region
        return f"{region}، {text}"
    else:
        return text

    await state.update_data(selected_region=region, selected_district=district, neighborhood_page=page)
    rows = SHIRAZ_DISTRICT_ROWS[district] if district else NEIGHBORHOOD_ROWS[region]
    prompt = "محله را انتخاب کنید یا نام آن را بنویسید."
    if district:
        prompt = f"{district}\n{prompt}"
        start = page * SHIRAZ_ROWS_PER_PAGE
        end = start + SHIRAZ_ROWS_PER_PAGE
        total_pages = (len(rows) + SHIRAZ_ROWS_PER_PAGE - 1) // SHIRAZ_ROWS_PER_PAGE
        controls = tuple(
            label for label, visible in zip(navigation, (page > 0, end < len(rows)))
            if visible
        )
        rows = rows[start:end]
        if controls:
            rows += (controls,)
            prompt += f" (صفحهٔ {page + 1} از {total_pages})"
        rows += ((BACK_TO_DISTRICTS,),)
    await message.answer(
        with_voice_option(prompt),
        reply_markup=keyboard(*rows, (SKIP_NEIGHBORHOOD, MENU)),
    )
    return None


def map_line(latitude, longitude):
    if latitude is None or longitude is None:
        return ""
    return f"📍 نقشه: https://www.google.com/maps?q={latitude:.6f},{longitude:.6f}\n"


async def ask_registration_size(message, state, area, *, latitude=None, longitude=None):
    buyer = await state.get_state() == BuyerRequest.area.state
    await state.update_data(area=area, latitude=latitude, longitude=longitude)
    await state.set_state(BuyerRequest.size if buyer else AddProperty.size)
    prompt = (
        "متراژ دلخواه را به متر مربع وارد کنید. اگر فرقی ندارد، صفر بفرستید."
        if buyer else "متراژ را به عدد وارد کن. اگر مشخص نیست، 0 بنویس."
    )
    if latitude is not None:
        prompt = "📍 موقعیت روی نقشه دریافت شد.\n" + prompt
    await message.answer(prompt, reply_markup=keyboard((MENU,)))




def main_menu(user_id):
    rows = [(LEAD, ADD), (FIND, CATALOG), (BUYER_PDF,), (CONSULT, AGENCY), (MINE,)]
    if is_admin(user_id):
        rows.extend([(REVIEW, INBOX), (OFFICE_VISIT, DAILY_REPORT)])
    return keyboard(*rows)


class SearchProperty(StatesGroup):
    deal = State()
    kind = State()
    area = State()
    budget = State()


class BuyerRequest(StatesGroup):
    deal = State()
    property_type = State()
    area = State()
    size = State()
    budget = State()
    description = State()
    viewing = State()
    phone = State()


class WebsiteQuestion(StatesGroup):
    text = State()


class OwnerReply(StatesGroup):
    text = State()


class OfficeVisit(StatesGroup):
    kind = State()
    source = State()
    details = State()
    phone = State()
    status = State()


scheduler = AsyncIOScheduler(timezone=TZ)


SKIP_PROPERTY_PHOTO = "بدون عکس ادامه بده"
MAX_PROPERTY_PHOTO = 1_500_000


class AddProperty(StatesGroup):
    deal_type = State()
    property_type = State()
    area = State()
    size = State()
    price = State()
    details = State()
    phone = State()
    photo = State()


def is_admin(user_id: int) -> bool:
    return str(user_id) == OWNER_ID


async def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS properties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_user_id INTEGER NOT NULL,
            deal_type TEXT NOT NULL,
            property_type TEXT NOT NULL,
            area TEXT NOT NULL,
            size_m2 INTEGER,
            price_toman INTEGER,
            details TEXT,
            phone TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            scheduled_at TEXT,
            created_at TEXT NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            request_text TEXT NOT NULL,
            phone TEXT,
            replied_at TEXT,
            created_at TEXT NOT NULL
        )
        """)
        async with db.execute("PRAGMA table_info(leads)") as cursor:
            columns = {row[1] for row in await cursor.fetchall()}
        if "phone" not in columns:
            await db.execute("ALTER TABLE leads ADD COLUMN phone TEXT")
        if "replied_at" not in columns:
            await db.execute("ALTER TABLE leads ADD COLUMN replied_at TEXT")
        await db.execute("""
        CREATE TABLE IF NOT EXISTS office_visits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            source TEXT NOT NULL,
            details TEXT NOT NULL,
            phone TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS listing_group (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            chat_id INTEGER NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS listing_group_posts (
            property_id INTEGER PRIMARY KEY,
            posted_at TEXT
        )
        """)
        # Older releases approved listings for internal use only. Queue them
        # once for explicit approval before making the catalog public.
        async with db.execute("PRAGMA table_info(properties)") as cursor:
            property_columns = {row[1] for row in await cursor.fetchall()}
        if "catalog_version" not in property_columns:
            await db.commit()
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("PRAGMA table_info(properties)") as cursor:
                current = {row[1] for row in await cursor.fetchall()}
            if "catalog_version" not in current:
                await db.execute("ALTER TABLE properties ADD COLUMN catalog_version INTEGER DEFAULT 1")
                await db.execute("UPDATE properties SET status='draft', scheduled_at=NULL WHERE status IN ('published','scheduled')")
        await db.commit()
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("PRAGMA table_info(properties)") as cursor:
            columns = {row[1] for row in await cursor.fetchall()}
        for column in ("latitude", "longitude"):
            if column not in columns:
                await db.execute(f"ALTER TABLE properties ADD COLUMN {column} REAL")
        if "photo_file_id" not in columns:
            await db.execute("ALTER TABLE properties ADD COLUMN photo_file_id TEXT")
        if "web_request_id" not in columns:
            await db.execute("ALTER TABLE properties ADD COLUMN web_request_id TEXT")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS properties_web_request_id ON properties(web_request_id)")
        await ensure_geography_columns(db)
        await db.commit()


async def ensure_geography_columns(db):
    for table in ("properties", "leads"):
        async with db.execute(f"PRAGMA table_info({table})") as cur:
            columns = {row[1] for row in await cur.fetchall()}
        for name in GEOGRAPHY_COLUMNS:
            if name not in columns:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")
    await db.execute("CREATE INDEX IF NOT EXISTS properties_geo_city ON properties(city_id,status,id)")
    await db.execute("CREATE INDEX IF NOT EXISTS leads_geo_city ON leads(city_id,id)")


def toman_number(text: str):
    value = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:[,٬،][0-9]{3})+)", value.strip()):
        return None
    digits = re.sub(r"[,٬،]", "", value)
    return int(digits) if len(digits.strip()) <= 15 else None


def format_price(price):
    if not price:
        return "توافقی / ثبت نشده"
    return f"{price:,} تومان"


def mobile_number(text):
    digits = text.strip().translate(
        str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    )
    return digits if re.fullmatch(r"(?:0|\+98)9[0-9]{9}", digits) else None


def lead_phone_number(message: Message):
    contact = message.contact
    if contact and contact.user_id == message.from_user.id:
        number = contact.phone_number
        return mobile_number("+" + number if number.startswith("98") else number)
    return mobile_number(message.text or "")


def phone_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="ارسال شمارهٔ خودم", request_contact=True)],
            [KeyboardButton(text=MENU)],
        ],
        resize_keyboard=True,
    )


def with_voice_option(prompt: str) -> str:
    if AI_API_KEY:
        return prompt + "\nبرای تبدیل ویس فارسی به متن، همین‌جا ویس بفرستید. صدا برای تبدیل به سرویس هوش مصنوعی ارسال می‌شود."
    return prompt


def reply_button(kind, record_id):
    buttons = [[InlineKeyboardButton(text="✉️ ارسال پاسخ", callback_data=f"ownerreply:{kind}:{record_id}")]]
    if kind == "seller":
        buttons.append([InlineKeyboardButton(text="تأیید برای فهرست خریداران", callback_data=f"approve:{record_id}"),
                        InlineKeyboardButton(text="رد", callback_data=f"reject:{record_id}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def notify_owner(bot, text, markup):
    try:
        await bot.send_message(int(OWNER_ID), text, reply_markup=markup)
    except TelegramAPIError:
        logging.warning("Could not notify the owner; submission is available in the bot inbox")


def property_text(row, *, admin=False):
    phone = row["phone"] if admin else None
    location = map_line(row["latitude"], row["longitude"]) if admin else ""
    return (
        f"🏠 <b>آگهی شماره {row['id']}</b>\n"
        f"معامله: {escape(row['deal_type'])}\n"
        f"ملک: {escape(row['property_type'])}\n"
        f"منطقه: {escape(row['area'])}\n"
        f"{escape(location)}"
        f"متراژ: {row['size_m2'] or 'ثبت نشده'} متر\n"
        f"{'رهن / مبلغ ثبت‌شده' if row['deal_type'] == 'رهن و اجاره' else 'قیمت'}: {format_price(row['price_toman'])}\n"
        f"توضیحات: {escape(row['details'] or 'ندارد')}\n"
        f"تماس: {escape(phone or 'از طریق مشاور')}"
    )


async def get_property(property_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM properties WHERE id=?", (property_id,))
        return await cur.fetchone()


async def publish_property(bot: Bot, property_id: int, *, due_at=None):
    async with publication_lock:
        row = await get_property(property_id)
        if not row or row["status"] not in ("draft", "reviewed", "scheduled"):
            return False
        if due_at and (row["status"] != "scheduled" or row["scheduled_at"] > due_at):
            return False
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE properties SET status='published', scheduled_at=NULL WHERE id=?",
                (property_id,),
            )
            if row["web_request_id"]:
                await db.execute("INSERT OR IGNORE INTO listing_group_posts (property_id) VALUES (?)", (property_id,))
            await db.commit()
        return True


async def publish_due_jobs(bot: Bot):
    now = datetime.now(TZ).isoformat(timespec="minutes")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id FROM properties WHERE status='scheduled' AND scheduled_at<=?",
            (now,)
        )
        rows = await cur.fetchall()
    for row in rows:
        await publish_property(bot, row["id"], due_at=now)


@dp.message(Command("sldgroup"), F.chat.type.in_({"group", "supergroup"}))
async def connect_listing_group(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO listing_group (singleton, chat_id) VALUES (1, ?) "
            "ON CONFLICT(singleton) DO UPDATE SET chat_id=excluded.chat_id",
            (message.chat.id,),
        )
        await db.commit()
    await message.answer("گروه آگهی‌های SLD متصل شد. آگهی‌ها با کد ملک منتشر می‌شوند.")


async def send_listing_group_posts(bot: Bot):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        destination = await db.execute_fetchall("SELECT chat_id FROM listing_group")
        if not destination:
            return
        rows = await db.execute_fetchall("""
            SELECT p.id, p.deal_type, p.property_type, p.area, p.size_m2, p.price_toman
            FROM listing_group_posts AS posts
            JOIN properties AS p ON p.id = posts.property_id
            WHERE posts.posted_at IS NULL AND p.status NOT IN ('closed', 'rejected')
            ORDER BY p.id LIMIT 20
        """)
        if not rows:
            return
        try:
            username = (await bot.me()).username
            for row in rows:
                code = row["id"]
                markup = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(
                        text="پیگیری از دفتر",
                        url=f"https://t.me/{username}?start=listing_{code}",
                    )
                ]])
                await bot.send_message(
                    destination[0]["chat_id"],
                    "🏠 " + "\n".join(public_lines(row))
                    + "\n\nبرای اطلاعات بیشتر یا هماهنگی بازدید، کد ملک را به شهر املاک پناهی اعلام کنید."
                    + "\nنشانی دفتر: صدرا، فاز ۲، بلوار پارسه، ساختمان افرا",
                    reply_markup=markup,
                )
                await db.execute(
                    "UPDATE listing_group_posts SET posted_at=? WHERE property_id=?",
                    (datetime.now(TZ).isoformat(timespec="seconds"), code),
                )
                await db.commit()
        except TelegramAPIError as exc:
            logging.warning("SLD group post deferred: %s", type(exc).__name__)


@dp.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^listing_[0-9]{1,15}$")))
async def inquire_group_listing(message: Message, state: FSMContext, command: CommandObject):
    await state.clear()
    property_id = int(command.args.removeprefix("listing_"))
    async with aiosqlite.connect(DB_PATH) as db:
        available = await db.execute_fetchall("""
            SELECT 1 FROM listing_group_posts AS posts
            JOIN properties AS p ON p.id = posts.property_id
            WHERE p.id = ? AND posts.posted_at IS NOT NULL AND p.status NOT IN ('closed', 'rejected')
        """, (property_id,))
    if not available:
        await message.answer("این ملک در دسترس نیست.", reply_markup=main_menu(message.from_user.id))
        return
    await state.set_state(BuyerRequest.description)
    await state.update_data(category=f"پیگیری گروه SLD، کد ملک {property_id}")
    await message.answer(
        f"برای پیگیری ملک با کد {property_id}، درخواست خود را برای دفتر بنویسید.",
        reply_markup=keyboard((MENU,)),
    )


@dp.message(CommandStart(deep_link=True, magic=F.args == "ask_website"))
async def start_website_question(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(WebsiteQuestion.text)
    await message.answer(
        "سؤال ملکی‌ات را در یک پیام بنویس تا برای دفتر شهر املاک پناهی بفرستم.",
        reply_markup=keyboard((MENU,)),
    )


@dp.message(WebsiteQuestion.text, F.text, ~F.text.startswith("/"), F.text != MENU)
async def save_website_question(message: Message, state: FSMContext):
    question = message.text.strip()
    if not 0 < len(question) <= 1800:
        await message.answer("سؤال را در یک پیام حداکثر ۱۸۰۰ نویسه بفرست.")
        return
    request_text = "سؤال از سایت SLD\n" + question
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO leads (user_id, username, request_text, created_at) VALUES (?, ?, ?, ?)",
            (message.from_user.id, message.from_user.username, request_text,
             datetime.now(TZ).isoformat(timespec="minutes")),
        )
        lead_id = cursor.lastrowid
        await db.commit()
    await state.clear()
    await notify_owner(message.bot, f"💬 پیام سایت #{lead_id}\n{request_text}",
                       reply_button("buyer", lead_id))
    await message.answer(
        f"سؤال شماره {lead_id} ثبت شد. پاسخ دفتر در همین گفتگو به تو می‌رسد.",
        reply_markup=main_menu(message.from_user.id),
    )


@dp.message(CommandStart())
@dp.message(F.text == MENU)
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "به شهر املاک پناهی خوش آمدید 🏠\nخدمات خرید، فروش و اجاره ملک در صدرا و شیراز",
        reply_markup=main_menu(message.from_user.id),
    )


@dp.message(Command("id"))
async def user_id(message: Message):
    await message.answer(f"شناسه تلگرام شما: {message.from_user.id}")


def public_lines(row):
    # Only structured fields are public. Legacy locations containing arbitrary
    # contact information are replaced with a general location label.
    area = row["area"].strip()
    if str(row["id"]).startswith("SLD-M"):
        return [f"کد ملک {row['id']}  |  {row['property_type']}  |  {row['deal_type']}", area,
                f"{row['size_m2']} متر مربع  |  {format_price(row['price_toman'])}"]
    if not ("city_id" in row.keys() and row["city_id"]) and area not in PUBLIC_NEIGHBORHOOD_AREAS and not re.fullmatch(
        r"[آ-غف-یۀءئؤأإ\u200c ]{1,70}(?: [۰-۹0-9]{1,2})?", area
    ):
        area = "محدوده با هماهنگی دفتر"
    kind = row["property_type"] if row["property_type"] in TYPES else "ملک"
    deal = row["deal_type"] if row["deal_type"] in DEALS else "معامله"
    return [f"کد ملک {row['id']}  |  {kind}  |  {deal}", area,
            f"{row['size_m2'] or 'نامشخص'} متر مربع  |  {format_price(row['price_toman'])}"]


# Advisor records remain owned by the website. Do not copy them into the
# Telegram properties table: SLD-M IDs have their own namespace and lifecycle.
ADVISOR_FEED = "https://sldamlak.ir/api/advisors/properties"
ADVISOR_SITE = "https://sldamlak.ir/property?id="


def advisor_matches_geography(item, area, ids):
    if item.get("cityId"):
        return all(not expected or item.get(key) == expected
                   for key, expected in zip(GEOGRAPHY_FIELDS, ids))
    # Legacy advisor rows can only be inferred for their known Fars locations.
    if len(ids) != 3 or ids[0] != "07" or ids[2]:
        return False
    legacy = {"1309": (SHIRAZ,), "2015": (PHASE_ONE, PHASE_TWO, "صدرا")}.get(ids[1], ())
    return area.split("،", 1)[0].strip() in legacy


def public_advisor_rows(payload, filters=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("listings"), list):
        raise ValueError("invalid advisor catalog")
    filters = filters or {}
    rows = {}
    def normalized(value):
        return " ".join(str(value).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹ي ك", "0123456789ی ک")).replace("،", " ").replace("\u200c", " ").split())
    for item in payload["listings"]:
        if not isinstance(item, dict):
            continue
        code = item.get("id")
        if not isinstance(code, str) or not re.fullmatch(r"SLD-M[1-9][0-9]{0,14}", code):
            continue
        kind, deal = item.get("kind"), item.get("deal")
        size, price = item.get("size"), item.get("price")
        area = item.get("area")
        if kind not in TYPES or deal not in DEALS or type(size) is not int or not 1 <= size <= 100000 or type(price) is not int or not 1 <= price <= 10**15:
            continue
        if not isinstance(area, str) or not 0 < len(area) <= 120 or not re.fullmatch(r"[آ-غف-یۀءئؤأإ۰-۹0-9،\u200c ]+", area) or re.search(r"[۰-۹0-9]{4,}", area):
            area = "محدوده با هماهنگی دفتر"
        fields = {"deal_type": deal, "property_type": kind, "area": area}
        ids = filters.get("geo_ids")
        if ids and not advisor_matches_geography(item, area, ids):
            continue
        if any(filters.get(k) and not (k == "area" and structured_filter_only(filters))
               and not all(term in normalized(v) for term in normalized(filters[k]).split()) for k,v in fields.items()):
            continue
        maximum, minimum = filters.get("max_price_toman"), filters.get("min_size_m2")
        if type(maximum) is int and maximum > 0 and price > maximum:
            continue
        if type(minimum) is int and minimum > 0 and size < minimum:
            continue
        words = filters.get("keywords")
        if isinstance(words,list) and not any(filters.get(k) for k in ("area","property_type","deal_type","max_price_toman","min_size_m2")):
            words = [normalized(w) for w in words if len(str(w).strip()) >= 2][:6]
            if words and not any(w in normalized(" ".join(fields.values())) for w in words):
                continue
        rows[code] = {"id":code, **fields, "size_m2":size, "price_toman":price, "photo_file_id":None}
    return sorted(rows.values(),key=lambda row:int(row["id"][5:]),reverse=True)


async def advisor_inventory(filters=None):
    try:
        async with ClientSession(timeout=ClientTimeout(total=10)) as session:
            async with session.get(ADVISOR_FEED) as response:
                response.raise_for_status()
                payload = await response.json()
        return public_advisor_rows(payload, filters)
    except (Exception,) as exc:
        logging.warning("SLD advisor catalog unavailable: %s", type(exc).__name__)
        return None


def advisor_button(row):
    return InlineKeyboardButton(text="مشاهده ملک "+row["id"]+" و ارتباط با مشاور",
                                url=ADVISOR_SITE+row["id"])


async def advisor_catalog_page(message, before=None):
    rows = await advisor_inventory()
    if rows is None:
        await message.answer("فهرست مشاوران سایت موقتاً در دسترس نیست.")
        return
    if before is not None:
        rows = [r for r in rows if int(r["id"][5:]) < before]
    if not rows:
        if before is not None:
            await message.answer("آگهی دیگری از مشاوران موجود نیست.")
        return
    buttons = [[advisor_button(r)] for r in rows[:5]]
    if len(rows) > 5:
        buttons.append([InlineKeyboardButton(text="ملک‌های بعدی مشاوران",callback_data="advisorcatalog:"+rows[4]["id"][5:])])
    await message.answer("آگهی‌های مشاوران سایت SLD\n\n"+"\n\n".join("\n".join(public_lines(r)) for r in rows[:5]),
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

def structured_filter_only(filters):
    ids = filters.get("geo_ids")
    area = str(filters.get("area") or "")
    return bool(ids and not area.startswith((PHASE_ONE, PHASE_TWO)))


def add_geography_filters(sql, params, filters):
    ids = filters.get("geo_ids")
    if not ids:
        return sql, params
    for name, value in zip(GEOGRAPHY_COLUMNS, ids):
        if not value:
            continue
        legacy = {"1309": (SHIRAZ,), "2015": (PHASE_ONE, PHASE_TWO)}.get(value, ())
        if name == "province_id" and value == "07" and ids[1] in ("1309", "2015"):
            sql += " AND (province_id=? OR province_id IS NULL)"
            params.append(value)
        elif name == "city_id" and legacy and not any(ids[2:]):
            markers = ",".join("?" for _ in legacy)
            sql += f" AND (city_id=? OR (city_id IS NULL AND trim(substr(area,1,instr(area||'،','،')-1)) IN ({markers})))"
            params.extend((value,*legacy))
        else:
            sql += f" AND {name}=?"
            params.append(value)
    return sql, params


async def inventory(filters, before=None, limit=None):
    sql = """SELECT id, deal_type, property_type, area, size_m2, price_toman, photo_file_id,
                    province_id,city_id,district_id
             FROM properties WHERE status='published'"""
    args = []
    sql, args = add_geography_filters(sql, args, filters)
    for key in ("deal_type", "property_type", "area"):
        if key == "area" and structured_filter_only(filters):
            continue
        if filters.get(key):
            sql += f" AND instr({key}, ?) > 0"
            args.append(filters[key])
    if filters.get("max_price_toman"):
        sql += " AND price_toman > 0 AND price_toman <= ?"
        args.append(filters["max_price_toman"])
    if before:
        sql += " AND id < ?"
        args.append(before)
    sql += " ORDER BY id DESC"
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        return await (await db.execute(sql, args)).fetchall()


async def answer_property_card(message, row, markup):
    caption = "\n".join(public_lines(row))
    if row["photo_file_id"]:
        try:
            await message.answer_photo(row["photo_file_id"], caption=caption, reply_markup=markup)
            return
        except TelegramAPIError:
            logging.warning("Property photo was unavailable for listing %s", row["id"])
    await message.answer(caption, reply_markup=markup)


async def catalog_page(message, before=None):
    rows = await inventory({}, before, 6)
    if not rows:
        await message.answer("فعلاً ملک تأییدشده‌ای در این صفحه موجود نیست.")
        return
    if any(row["photo_file_id"] for row in rows[:5]):
        for row in rows[:5]:
            button = InlineKeyboardButton(text=f"بازدید ملک {row['id']}", callback_data=f"visit:{row['id']}")
            await answer_property_card(message, row, InlineKeyboardMarkup(inline_keyboard=[[button]]))
        if len(rows) > 5:
            button = InlineKeyboardButton(text="ملک‌های بعدی", callback_data=f"catalog:{rows[4]['id']}")
            await message.answer("صفحهٔ بعدی فهرست", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))
        return
    cards = ["\n".join(public_lines(row)) for row in rows[:5]]
    buttons = [[InlineKeyboardButton(text=f"بازدید ملک {r['id']}", callback_data=f"visit:{r['id']}")] for r in rows[:5]]
    if len(rows) > 5:
        buttons.append([InlineKeyboardButton(text="ملک‌های بعدی", callback_data=f"catalog:{rows[4]['id']}")])
    await message.answer("\n\n".join(cards), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.message(F.text == CATALOG)
async def open_catalog(message: Message, state: FSMContext):
    await state.clear()
    await catalog_page(message)
    await advisor_catalog_page(message)


@dp.callback_query(F.data.regexp(r"^advisorcatalog:[1-9][0-9]{0,14}$"), F.message.chat.type == "private")
async def next_advisor_catalog(query: CallbackQuery):
    await query.answer()
    await advisor_catalog_page(query.message, int(query.data.split(":")[1]))


@dp.callback_query(F.data.regexp(r"^catalog:[0-9]{1,19}$"), F.message.chat.type == "private")
async def next_catalog(query: CallbackQuery):
    await query.answer()
    await catalog_page(query.message, int(query.data.split(":")[1]))


@dp.message(F.text == AGENCY)
async def agency_panel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("پنل همکاری دفاتر املاک | فایل یا تقاضای مشتری را ثبت کنید. دفتر پناهی بررسی می‌کند.",
                         reply_markup=keyboard((AGENCY_OFFER, AGENCY_WANT), (MINE, MENU)))


@dp.message(F.text == AGENCY_OFFER)
async def agency_offer(message: Message, state: FSMContext):
    await add_start(message, state)
    await state.update_data(agency=True)


@dp.message(F.text.in_({CONSULT, AGENCY_WANT}))
async def contact_office(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(BuyerRequest.description)
    await state.update_data(category="مشاوره" if message.text == CONSULT else "تقاضای دفتر همکار")
    prompt = ("موضوع مشاوره را بنویسید." if message.text == CONSULT else
              "نام دفتر و مشخصات ملک درخواستی مشتری را بنویسید.")
    await message.answer(with_voice_option(prompt),
                         reply_markup=keyboard((MENU,)))


def buyer_pdf(rows):
    output = BytesIO()
    font = "BuyerReport"
    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font, "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    pdf = Canvas(output, pagesize=A4)
    for index, row in enumerate(rows):
        if index % 8 == 0:
            if index:
                pdf.showPage()
            pdf.setFont(font, 15)
            pdf.drawRightString(550, 795, pdf_rtl("شهر املاک پناهی | ملک‌های مطابق درخواست شما"))
            pdf.setFont(font, 10)
            pdf.drawRightString(550, 770, pdf_rtl(f"تعداد ملک: {len(rows)}   |   صفحه {index // 8 + 1}"))
        y = 725 - (index % 8) * 85
        for line in public_lines(row):
            pdf.setFont(font, 11)
            while pdf.stringWidth(pdf_rtl(line), font, 11) > 500 and len(line) > 1:
                line = line[:-2] + "…"
            pdf.drawRightString(550, y, pdf_rtl(line))
            y -= 18
    pdf.save()
    return output.getvalue()


@dp.message(F.text.in_({FIND, BUYER_PDF}))
async def start_find(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(wants_pdf=message.text == BUYER_PDF)
    await state.set_state(SearchProperty.deal)
    await message.answer("نوع معامله را انتخاب کنید.", reply_markup=keyboard(DEALS, (ANY, MENU)))


BUYER_DEAL_TO_LISTING = {"خرید": "فروش", "رهن و اجاره": "رهن و اجاره", "پیش‌خرید": "پیش‌فروش"}
BUYER_DEALS = tuple(BUYER_DEAL_TO_LISTING)


@dp.message(F.text == LEAD)
async def start_lead(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(BuyerRequest.deal)
    await message.answer("نوع معامله را انتخاب کنید.", reply_markup=keyboard(BUYER_DEALS, (MENU,)))


@dp.message(BuyerRequest.deal, F.text, ~F.text.startswith("/"))
async def lead_deal(message: Message, state: FSMContext):
    if message.text not in BUYER_DEALS:
        await message.answer("یکی از دکمه‌های نوع معامله را انتخاب کنید.")
        return
    await state.update_data(deal=message.text)
    await state.set_state(BuyerRequest.property_type)
    await message.answer("دنبال چه نوع ملکی هستید؟", reply_markup=keyboard(TYPES[:3], TYPES[3:], (MENU,)))


@dp.message(BuyerRequest.property_type, F.text, ~F.text.startswith("/"))
async def lead_property_type(message: Message, state: FSMContext):
    if message.text not in TYPES:
        await message.answer("یکی از دکمه‌های نوع ملک را انتخاب کنید.")
        return
    await state.update_data(property_type=message.text)
    await state.set_state(BuyerRequest.area)
    await ask_region(message)


@dp.message(BuyerRequest.area, F.location)
@dp.message(AddProperty.area, F.location)
async def registration_location(message: Message, state: FSMContext):
    location = message.location
    if location.live_period or not (
        -90 <= location.latitude <= 90 and -180 <= location.longitude <= 180
    ):
        await message.answer("یک پین ثابت از روی نقشه بفرستید.")
        return
    await state.update_data(geo_stage=None, geo_ids=None, geo_options={})
    await ask_registration_size(
        message, state, MAP_AREA,
        latitude=location.latitude, longitude=location.longitude,
    )


@dp.message(BuyerRequest.area, F.text, ~F.text.startswith("/"))
async def lead_area(message: Message, state: FSMContext):
    area = await registration_area(message, state)
    if area is None:
        return
    if not 0 < len(area) <= 120:
        await message.answer("شهر و محله را در حداکثر ۱۲۰ نویسه بنویسید.")
        return
    await ask_registration_size(message, state, area)


@dp.message(BuyerRequest.size, F.text, ~F.text.startswith("/"))
async def lead_size(message: Message, state: FSMContext):
    size = toman_number(message.text)
    if size is None or size > 100000:
        await message.answer("متراژ را به عدد بین صفر و ۱۰۰٬۰۰۰ وارد کنید.")
        return
    await state.update_data(size=size)
    await state.set_state(BuyerRequest.budget)
    data = await state.get_data()
    amount = "سقف مبلغ رهن" if data["deal"] == "رهن و اجاره" else "سقف بودجهٔ خرید"
    await message.answer(f"{amount} را به تومان وارد کنید. اگر مشخص نیست، صفر بفرستید.")


@dp.message(BuyerRequest.budget, F.text, ~F.text.startswith("/"))
async def lead_budget(message: Message, state: FSMContext):
    budget = toman_number(message.text)
    if budget is None:
        await message.answer("مبلغ کامل را به تومان وارد کنید. اگر مشخص نیست، صفر بفرستید.")
        return
    data = await state.get_data()
    size = f"{data['size']:,} متر مربع" if data["size"] else "فرقی ندارد"
    amount = "سقف رهن" if data["deal"] == "رهن و اجاره" else "سقف بودجه"
    budget_text = f"{budget:,} تومان" if budget else "مشخص نشده"
    request = (
        f"{data['deal']} | {data['property_type']}\n"
        f"شهر و محله: {data['area']}\n"
        f"{map_line(data.get('latitude'), data.get('longitude'))}"
        f"متراژ: {size}\n"
        f"{amount}: {budget_text}"
    )
    await state.update_data(budget=budget)
    await message.answer("خلاصهٔ درخواست شما\n" + request)
    await ask_buyer_phone(message, state, request)


@dp.message(F.text.in_({MINE, REVIEW, INBOX}))
async def menu_action(message: Message, state: FSMContext):
    await state.clear()
    if message.text == MINE:
        await my_ads(message)
    elif message.text == REVIEW:
        await pending(message)
    else:
        await admin_leads(message)


@dp.message(F.text == OFFICE_VISIT)
async def start_office_visit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.clear()
    await state.set_state(OfficeVisit.kind)
    await message.answer("مراجعه مربوط به خریدار است یا فروشنده؟", reply_markup=keyboard(VISIT_TYPES, (MENU,)))


@dp.message(F.text == DAILY_REPORT)
async def send_daily_report(message: Message):
    if not is_admin(message.from_user.id):
        return
    today = datetime.now(TZ).date()
    records = await daily_records(today)
    pdf = await asyncio.to_thread(build_daily_report, today, records)
    await message.answer_document(
        BufferedInputFile(pdf, filename=f"shahr-amlak-{today.isoformat()}.pdf"),
        caption="گزارش مشتریان امروز به وقت تهران",
        protect_content=True,
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "فرمان‌ها:\n"
        "/add - ثبت آگهی\n"
        "/lead متن درخواست - ثبت درخواست مشتری\n"
        "/myads - آگهی‌های ثبت‌شده توسط شما\n"
        "/close شماره - بستن آگهی خودتان در ربات\n"
        "/leads - درخواست‌های مشتری (مدیر)\n"
        "فرمان‌های مدیر:\n"
        "/pending - آگهی‌های پیش‌نویس\n"
        "از «بررسی آگهی‌ها» و «درخواست مشتریان» می‌توانید به ثبت‌کننده پاسخ دهید.\n"
        "ثبت حضوری و تلفنی و دریافت PDF امروز از منوی مدیریت انجام می‌شود.\n"
        "/cancel - لغو فرم فعلی"
    )


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("فرم لغو شد.", reply_markup=main_menu(message.from_user.id))


@dp.message(OfficeVisit.kind, F.text, ~F.text.startswith("/"))
async def office_visit_kind(message: Message, state: FSMContext):
    if message.text not in VISIT_TYPES:
        await message.answer("«خریدار» یا «فروشنده» را انتخاب کنید.")
        return
    await state.update_data(kind=message.text)
    await state.set_state(OfficeVisit.source)
    await message.answer("روش مراجعه را انتخاب کنید.", reply_markup=keyboard(VISIT_SOURCES, (MENU,)))


@dp.message(OfficeVisit.source, F.text, ~F.text.startswith("/"))
async def office_visit_source(message: Message, state: FSMContext):
    if message.text not in VISIT_SOURCES:
        await message.answer("«حضوری» یا «تلفنی» را انتخاب کنید.")
        return
    await state.update_data(source=message.text)
    await state.set_state(OfficeVisit.details)
    await message.answer(
        "مشخصات ملک یا نیاز مشتری را در یک پیام بنویسید. نام مشتری، محله، متراژ و قیمت یا بودجه را در صورت دسترسی اضافه کنید.",
        reply_markup=keyboard((MENU,)),
    )


@dp.message(OfficeVisit.details, F.text, ~F.text.startswith("/"))
async def office_visit_details(message: Message, state: FSMContext):
    details = message.text.strip()
    if not 0 < len(details) <= 1400:
        await message.answer("مشخصات را در یک پیام حداکثر ۱۴۰۰ نویسه بفرستید.")
        return
    await state.update_data(details=details)
    await state.set_state(OfficeVisit.phone)
    await message.answer("شماره موبایل مشتری را با 09 یا +98 وارد کنید.")


@dp.message(OfficeVisit.phone, F.text, ~F.text.startswith("/"))
async def office_visit_phone(message: Message, state: FSMContext):
    phone = mobile_number(message.text)
    if not phone:
        await message.answer("شماره موبایل را با 09 یا +98 وارد کنید.")
        return
    await state.update_data(phone=phone)
    await state.set_state(OfficeVisit.status)
    await message.answer("وضعیت پیگیری را انتخاب کنید.", reply_markup=keyboard(VISIT_STATUSES, (MENU,)))


@dp.message(OfficeVisit.status, F.text, ~F.text.startswith("/"))
async def save_office_visit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text not in VISIT_STATUSES:
        await message.answer("یکی از وضعیت‌های پیگیری را انتخاب کنید.")
        return
    visit = await state.get_data()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO office_visits (kind, source, details, phone, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (visit["kind"], visit["source"], visit["details"], visit["phone"], message.text,
             datetime.now(TZ).isoformat(timespec="minutes")),
        )
        visit_id = cursor.lastrowid
        await db.commit()
    await state.clear()
    await message.answer(
        f"مراجعهٔ شماره {visit_id} ثبت شد و در گزارش امروز می‌آید.",
        reply_markup=main_menu(message.from_user.id),
    )


async def daily_records(today):
    bounds = (today.isoformat(), (today + timedelta(days=1)).isoformat())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN")
        async with db.execute("""
            SELECT 'خریدار' AS kind, 'تلگرام' AS source, id, created_at, phone,
                   request_text AS details, replied_at IS NULL AS pending,
                   CASE WHEN replied_at IS NULL THEN 'در انتظار بررسی' ELSE 'پاسخ ارسال شد' END AS status
            FROM leads WHERE created_at >= ? AND created_at < ?
            UNION ALL
            SELECT kind, source, id, created_at, phone, details, status = 'در انتظار پیگیری', status
            FROM office_visits WHERE created_at >= ? AND created_at < ?
        """, bounds * 2) as cursor:
            records = [dict(row) async for row in cursor]
        async with db.execute(
            "SELECT * FROM properties WHERE created_at >= ? AND created_at < ?", bounds
        ) as cursor:
            async for row in cursor:
                rent = "مبلغ رهن" if row["deal_type"] == "رهن و اجاره" else "قیمت"
                size = f"{row['size_m2']:,} متر" if row["size_m2"] else "ثبت نشده"
                details = (
                    f"{row['deal_type']} {row['property_type']}، {row['area']}، متراژ {size}، "
                    f"{rent}: {format_price(row['price_toman'])}\n{row['details'] or ''}"
                )
                records.append(dict(
                    kind="فروشنده", source="تلگرام", id=row["id"], created_at=row["created_at"],
                    phone=row["phone"], details=details, pending=row["status"] in ("draft", "scheduled"),
                    status=STATUS.get(row["status"], row["status"]),
                ))
    return sorted(records, key=lambda row: (row["created_at"], row["id"], row["source"]))


def pdf_rtl(text):
    text = "".join(char for char in text if char.isprintable() or char in "\u200c\u200d\u200e")
    return get_display(arabic_reshaper.reshape(text), base_dir="R")


def build_daily_report(today, records):
    font_dir = Path("/usr/share/fonts/truetype/dejavu")
    for name, filename in (("Report", "DejaVuSans.ttf"), ("ReportBold", "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(font_dir / filename)))

    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Shahr Amlak - {today.isoformat()}")
    width, height = A4
    right, left = width - 42, 42
    buyers = [row for row in records if row["kind"] == "خریدار"]
    sellers = [row for row in records if row["kind"] == "فروشنده"]
    pending_count = sum(row["pending"] for row in records)
    page = 0

    def draw(text, y, *, size=11, bold=False, color="#183334"):
        pdf.setFont("ReportBold" if bold else "Report", size)
        pdf.setFillColor(HexColor(color))
        pdf.drawRightString(right, y, pdf_rtl(text))

    def new_page():
        nonlocal page
        if page:
            pdf.showPage()
        page += 1
        draw("شهر املاک پناهی", height - 43, bold=True, color="#08786D")
        draw("گزارش روزانهٔ مشتریان", height - 75, size=20, bold=True)
        draw(f"تاریخ گزارش: \u200e{today.isoformat()}\u200e   |   به وقت تهران", height - 98)
        pdf.setStrokeColor(HexColor("#B7D7D2"))
        pdf.line(left, height - 113, right, height - 113)
        draw(f"خریداران: {len(buyers)}   |   فروشندگان: {len(sellers)}   |   منتظر پیگیری: {pending_count}",
             height - 136, bold=True)
        draw(f"گزارش داخلی دفتر   |   صفحه {page}", 34, size=9, color="#536C6D")
        return height - 174

    y = new_page()
    for title, rows in (("خریداران", buyers), ("فروشندگان", sellers)):
        if y < 185:
            y = new_page()
        draw(f"{title}  ({len(rows)})", y, size=15, bold=True, color="#08786D")
        y -= 24
        if not rows:
            draw("امروز موردی ثبت نشده است.", y, color="#536C6D")
            y -= 32
        for row in rows:
            # Break long unspaced input before measuring the displayed text.
            lines = []
            for paragraph in row["details"].splitlines():
                line = ""
                for word in (part for token in paragraph.split() for part in wrap(token, 30)):
                    candidate = f"{line} {word}".strip()
                    if pdfmetrics.stringWidth(pdf_rtl(candidate), "Report", 11) > right - left:
                        lines.append(line)
                        line = word
                    else:
                        line = candidate
                if line:
                    lines.append(line)

            if y - min(len(lines), 3) * 17 < 108:
                y = new_page()
                draw(f"{title} (ادامه)", y, size=15, bold=True, color="#08786D")
                y -= 24
            clock = row["created_at"][11:16]
            draw(f"{clock}   |   {row['source']}   |   ثبت {row['id']}   |   {row['status']}", y, bold=True)
            phone = row["phone"] or "ثبت نشده"
            if phone.startswith("+"):
                # Force the plus sign to stay on the left of international numbers.
                phone = "\u200e" + phone
            draw(f"شماره تماس: {phone}", y - 19)
            y -= 37
            for line in lines:
                if y < 60:
                    y = new_page()
                    draw(f"{title}   |   ادامهٔ ثبت {row['id']}", y, bold=True, color="#08786D")
                    y -= 22
                draw(line, y)
                y -= 17
            pdf.setStrokeColor(HexColor("#DFEAE8"))
            pdf.line(left, y + 3, right, y + 3)
            y -= 19
        y -= 8
    pdf.save()
    return buffer.getvalue()


@dp.message(Command("add"))
@dp.message(F.text.in_({ADD, "🏠 ثبت ملک"}))
async def add_start(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AddProperty.deal_type)
    await message.answer("نوع معامله را انتخاب کنید.", reply_markup=keyboard(DEALS, (MENU,)))


@dp.message(AddProperty.deal_type, ~F.text.startswith("/"))
async def add_deal(message: Message, state: FSMContext):
    if message.text not in DEALS:
        await message.answer("یکی از گزینه‌های معامله را انتخاب کنید.")
        return
    await state.update_data(deal_type=message.text)
    await state.set_state(AddProperty.property_type)
    await message.answer("نوع ملک را انتخاب کنید.", reply_markup=keyboard(TYPES[:3], TYPES[3:], (MENU,)))


@dp.message(AddProperty.property_type, ~F.text.startswith("/"))
async def add_type(message: Message, state: FSMContext):
    if message.text not in TYPES:
        await message.answer("یکی از گزینه‌های نوع ملک را انتخاب کنید.")
        return
    await state.update_data(property_type=message.text)
    await state.set_state(AddProperty.area)
    await ask_region(message)


@dp.message(AddProperty.area, F.text, ~F.text.startswith("/"))
async def add_area(message: Message, state: FSMContext):
    area = await registration_area(message, state)
    if area is None:
        return
    if not area:
        await message.answer("نام محله و شهر را به صورت متن بفرستید.")
        return
    await ask_registration_size(message, state, area[:120])


@dp.message(AddProperty.size, ~F.text.startswith("/"))
async def add_size(message: Message, state: FSMContext):
    value = toman_number(message.text or "")
    if value is None or value > 100000:
        await message.answer("متراژ را به صورت عدد بین صفر و ۱۰۰٬۰۰۰ وارد کنید.")
        return
    await state.update_data(size_m2=value)
    await state.set_state(AddProperty.price)
    data = await state.get_data()
    amount = "مبلغ رهن" if data["deal_type"] == "رهن و اجاره" else "قیمت کل"
    await message.answer(f"{amount} را به تومان وارد کنید. برای مبلغ توافقی، صفر بفرستید.")


@dp.message(AddProperty.price, ~F.text.startswith("/"))
async def add_price(message: Message, state: FSMContext):
    value = toman_number(message.text or "")
    if value is None:
        await message.answer("مبلغ کامل را به تومان وارد کنید. برای قیمت توافقی، صفر بفرستید.")
        return
    await state.update_data(price_toman=value)
    await state.set_state(AddProperty.details)
    data = await state.get_data()
    extra = " مبلغ اجاره ماهانه را هم ذکر کنید." if data["deal_type"] == "رهن و اجاره" else ""
    await message.answer(with_voice_option("ویژگی‌های ملک و شرایط پرداخت را بنویسید. شماره تماس را در توضیحات نگذارید." + extra))


@dp.message(AddProperty.details, F.text, ~F.text.startswith("/"))
async def add_details(message: Message, state: FSMContext):
    if not (message.text or "").strip():
        await message.answer("توضیحات را به صورت متن بفرستید.")
        return
    await state.update_data(details=message.text.strip()[:1500])
    await state.set_state(AddProperty.phone)
    await message.answer("شماره موبایل را با 09 یا +98 وارد کنید یا دکمهٔ ارسال شماره را بزنید.", reply_markup=phone_keyboard())


@dp.message(AddProperty.phone, F.contact)
@dp.message(AddProperty.phone, F.text, ~F.text.startswith("/"))
async def add_phone(message: Message, state: FSMContext):
    phone = lead_phone_number(message)
    if not phone:
        await message.answer("شماره موبایل را با 09 یا +98 وارد کنید.")
        return
    await state.update_data(phone=phone)
    await state.set_state(AddProperty.photo)
    await message.answer("یک عکس از ملک بفرستید یا بدون عکس ادامه دهید.",
                         reply_markup=keyboard((SKIP_PROPERTY_PHOTO,), (MENU,)))


@dp.message(AddProperty.photo, F.photo, (F.caption.is_(None) | ~F.caption.regexp(r"^/photo(?:@[A-Za-z0-9_]+)?\s")))
@dp.message(AddProperty.photo, F.text == SKIP_PROPERTY_PHOTO)
async def add_property_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    phone = data["phone"]
    photo_id = message.photo[-1].file_id if message.photo else None
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            """INSERT INTO properties
            (owner_user_id, deal_type, property_type, area, size_m2, price_toman,
             details, phone, status, created_at, latitude, longitude, photo_file_id,
             province_id,city_id,district_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?)""",
            (
                message.from_user.id, data["deal_type"], data["property_type"],
                data["area"], data["size_m2"] or None, data["price_toman"] or None,
                (("دفتر همکار | " if data.get("agency") else "") + data["details"]), phone,
                datetime.now(TZ).isoformat(timespec="minutes"),
                data.get("latitude"), data.get("longitude"), photo_id, *(data.get("geo_ids") or (None,) * len(GEOGRAPHY_FIELDS)),
            )
        )
        property_id = cur.lastrowid
        await db.execute("INSERT INTO listing_group_posts (property_id) VALUES (?)", (property_id,))
        await db.commit()
    await state.clear()
    await message.answer(
        f"ملک شماره {property_id} ثبت شد و در انتظار بررسی دفتر است.",
        reply_markup=main_menu(message.from_user.id)
    )
    if photo_id:
        try:
            await message.bot.send_photo(int(OWNER_ID), photo_id, caption=f"عکس ملک شمارهٔ {property_id}")
        except TelegramAPIError:
            logging.warning("New property photo notification failed for listing %s", property_id)
    await notify_owner(
        message.bot,
        ("🏢 دفتر همکار\n" if data.get("agency") else "") + f"🏠 ملک جدید شماره {property_id}\n"
        f"{data['deal_type']} | {data['property_type']} | {data['area']}\n"
        f"{map_line(data.get('latitude'), data.get('longitude'))}"
        f"متراژ: {data['size_m2'] or 'ثبت نشده'}\n"
        f"مبلغ: {format_price(data['price_toman'])}\n"
        f"توضیحات: {data['details']}\nشماره فروشنده: {phone}",
        reply_button("seller", property_id),
    )


@dp.message(F.photo, F.caption.regexp(r"^/photo(?:@[A-Za-z0-9_]+)? [0-9]{1,15}$"))
async def replace_property_photo(message: Message):
    if not is_admin(message.from_user.id):
        return
    property_id = int(message.caption.split()[-1])
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "UPDATE properties SET photo_file_id=? WHERE id=? AND status IN ('draft','reviewed','scheduled','published')",
            (message.photo[-1].file_id, property_id),
        )
        await db.commit()
    await message.answer("عکس ملک ثبت شد." if cur.rowcount else "ملک قابل ویرایش پیدا نشد.")


async def extract_search_filters(query: str) -> dict:
    """Optional AI parser. Falls back to keyword search if no API key or parsing fails."""
    if not AI_API_KEY:
        return {"keywords": [w for w in re.split(r"\s+", query) if len(w) >= 2 and not w.isdigit()]}
    try:
        client = AsyncOpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)
        response = await client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {"role": "system", "content": (
                    "You extract real-estate search filters from Persian user requests. "
                    "Return only valid JSON with keys keywords (array of short Persian search terms), "
                    "area (string or empty), property_type (string or empty), deal_type (string or empty), "
                    "max_price_toman (integer or null), min_size_m2 (integer or null). "
                    "Never invent values; use null/empty when not explicit. Convert Persian digits to numbers. "
                    "Amounts such as 8 billion toman mean 8000000000 toman."
                )},
                {"role": "user", "content": query}
            ],
            temperature=0
        )
        raw = response.choices[0].message.content or "{}"
        data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
        return data if isinstance(data, dict) else {"keywords": []}
    except Exception:
        logging.exception("AI search parsing failed; using keyword search")
        return {"keywords": [w for w in re.split(r"\s+", query) if len(w) >= 2 and not w.isdigit()]}


@dp.message(Command("search"))
async def search(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await start_lead(message, state)
        return
    query = (message.text or "").partition(" ")[2].strip()
    if not query:
        await message.answer("عبارت جست‌وجو را بعد از فرمان بنویس.\nمثال: /search آپارتمان در شهرک گلستان تا ۸ میلیارد")
        return

    await state.clear()
    filters = await extract_search_filters(query)
    await show_results(message, filters)


async def show_results(message: Message, filters: dict):
    sql = "SELECT * FROM properties WHERE status='published'"
    sql, params = add_geography_filters(sql, [], filters)
    for key, column in [("area", "area"), ("property_type", "property_type"), ("deal_type", "deal_type")]:
        if key == "area" and structured_filter_only(filters):
            continue
        value = str(filters.get(key) or "").strip()
        if value:
            terms = re.findall(r"[^\s،,]+", value) if key == "area" else [value]
            for term in terms:
                sql += f" AND instr({column}, ?) > 0"
                params.append(term)

    max_price = filters.get("max_price_toman")
    if type(max_price) is int and 0 < max_price <= 999_999_999_999_999:
        sql += " AND price_toman <= ?"
        params.append(int(max_price))
    min_size = filters.get("min_size_m2")
    if type(min_size) is int and 0 < min_size <= 100_000:
        sql += " AND size_m2 >= ?"
        params.append(int(min_size))

    keywords = filters.get("keywords") or []
    words = [str(w).strip() for w in keywords if len(str(w).strip()) >= 2][:6] if isinstance(keywords, list) else []
    if words and not any(filters.get(k) for k in ("area", "property_type", "deal_type", "max_price_toman", "min_size_m2")):
        conditions = []
        for word in words:
            conditions.append("(area LIKE ? OR property_type LIKE ? OR deal_type LIKE ? OR details LIKE ?)")
            params.extend([f"%{word}%"] * 4)
        sql += " AND (" + " OR ".join(conditions) + ")"

    sql += " ORDER BY created_at DESC LIMIT 8"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(sql, params)
        rows = await cur.fetchall()
    advisors = await advisor_inventory(filters)
    if advisors is None:
        await message.answer("فهرست مشاوران سایت موقتاً در دسترس نیست.")
    if not rows and not advisors:
        await message.answer("ملکی با این مشخصات در منابع در دسترس پیدا نشد. می‌توانید درخواست مشاور ثبت کنید.", reply_markup=main_menu(message.from_user.id))
        return
    await message.answer("ملک‌های مطابق جست‌وجو", reply_markup=main_menu(message.from_user.id))
    for row in rows:
        button = InlineKeyboardButton(text="درخواست بازدید", callback_data=f"visit:{row['id']}")
        await answer_property_card(message, row, InlineKeyboardMarkup(inline_keyboard=[[button]]))
    for row in (advisors or [])[:8]:
        await answer_property_card(message, row, InlineKeyboardMarkup(inline_keyboard=[[advisor_button(row)]]))


@dp.message(Command("lead"))
async def lead(message: Message, state: FSMContext):
    request_text = (message.text or "").partition(" ")[2].strip()
    if not request_text:
        await start_lead(message, state)
        return
    await state.clear()
    await ask_buyer_phone(message, state, request_text)


async def ask_buyer_phone(message, state, request_text):
    await state.update_data(request_text=request_text[:1500])
    await state.set_state(BuyerRequest.phone)
    await message.answer(
        "شماره موبایل را با 09 یا +98 وارد کنید یا دکمهٔ ارسال شماره را بزنید.",
        reply_markup=phone_keyboard(),
    )


@dp.message(BuyerRequest.phone, F.contact)
@dp.message(BuyerRequest.phone, F.text, ~F.text.startswith("/"))
async def buyer_phone(message: Message, state: FSMContext):
    phone = lead_phone_number(message)
    if not phone:
        await message.answer("شماره موبایل را با 09 یا +98 وارد کنید.")
        return
    data = await state.get_data()
    request_text = data["request_text"]
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO leads (user_id, username, request_text, phone, created_at,province_id,city_id,district_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                message.from_user.id, message.from_user.username, request_text, phone,
                datetime.now(TZ).isoformat(timespec="minutes"), *(data.get("geo_ids") or (None,) * len(GEOGRAPHY_FIELDS))
            )
        )
        lead_id = cursor.lastrowid
        await db.commit()
    await state.clear()
    await message.answer(
        f"درخواست شماره {lead_id} ثبت شد. پاسخ دفتر در همین چت به شما می‌رسد.",
        reply_markup=main_menu(message.from_user.id),
    )
    await notify_owner(
        message.bot, f"📩 درخواست خریدار #{lead_id}\n{request_text}\nشماره خریدار: {phone}",
        reply_button("buyer", lead_id),
    )
    if data.get("deal"):
        await show_results(message, {
            "deal_type": BUYER_DEAL_TO_LISTING[data["deal"]],
            "property_type": data["property_type"],
            "area": data["area"],
            "geo_ids": data.get("geo_ids"),
            "min_size_m2": data["size"],
            "max_price_toman": data["budget"],
        })


@dp.message(Command("myads"))
async def my_ads(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, property_type, area, status FROM properties WHERE owner_user_id=? ORDER BY id DESC LIMIT 10",
            (message.from_user.id,)
        )
        rows = await cur.fetchall()
    if not rows:
        await message.answer("هنوز آگهی‌ای ثبت نکرده‌ای.")
        return
    lines = ["آگهی‌های شما:"]
    for r in rows:
        lines.append(f"#{r['id']} | {r['property_type']} | {r['area']} | {STATUS.get(r['status'], r['status'])}")
    lines.append("برای بستن آگهی خودتان، شماره را بعد از /close بفرستید.")
    await message.answer("\n".join(lines), reply_markup=main_menu(message.from_user.id))


@dp.message(Command("pending"))
async def pending(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("این فرمان فقط برای مدیر فعال است.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM properties WHERE status IN ('draft','reviewed') "
            "ORDER BY (status='draft') DESC, id DESC LIMIT 20"
        )
        rows = await cur.fetchall()
    if not rows:
        await message.answer("آگهی پیش‌نویس نداریم.")
        return
    for row in rows:
        if row["photo_file_id"]:
            try:
                await message.answer_photo(row["photo_file_id"], caption=f"عکس ملک شمارهٔ {row['id']}")
            except TelegramAPIError:
                logging.warning("Review photo unavailable for listing %s", row["id"])
        await message.answer(
            property_text(row, admin=True) + f"\nوضعیت: {STATUS[row['status']]}",
            parse_mode="HTML", reply_markup=reply_button("seller", row["id"]) if row["owner_user_id"] else web_property_actions(row["id"]),
        )


@dp.callback_query(F.data.regexp(r"^(?:approve|reject):[0-9]{1,15}$"), F.message.chat.type == "private")
async def moderate_property(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("این گزینه فقط برای مدیر فعال است.", show_alert=True)
        return
    action, raw_id = query.data.split(":")
    property_id = int(raw_id)
    if action == "approve":
        changed = await publish_property(query.bot, property_id)
    else:
        changed = await reject_property(property_id)
    await query.answer("وضعیت آگهی به‌روزرسانی شد." if changed else "وضعیت آگهی تغییر نکرد.", show_alert=True)
    if changed:
        row = await get_property(property_id)
        markup = None
        if row and row["owner_user_id"]:
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="ارسال پاسخ", callback_data=f"ownerreply:seller:{property_id}")
            ]])
        await query.message.edit_reply_markup(reply_markup=markup)


@dp.message(Command("publish"))
async def publish_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("این فرمان فقط برای مدیر فعال است.")
        return
    arg = (message.text or "").partition(" ")[2].strip()
    if not (arg.isdecimal() and len(arg) <= 15):
        await message.answer("استفاده: /publish شناسه")
        return
    success = await publish_property(message.bot, int(arg))
    await message.answer("ملک به فهرست خریداران اضافه شد." if success else "آگهی قابل تأیید نیست.")


@dp.message(Command("schedule"))
async def schedule_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("این فرمان فقط برای مدیر فعال است.")
        return
    arg = (message.text or "").partition(" ")[2].strip()
    match = re.match(r"^(\d{1,15})\s+(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})$", arg)
    if not match:
        await message.answer("استفاده:\n/schedule 12 2026-11-01 18:30")
        return
    property_id, date_part, time_part = match.groups()
    try:
        scheduled = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    except ValueError:
        await message.answer("تاریخ یا ساعت معتبر نیست.")
        return
    if scheduled <= datetime.now(TZ):
        await message.answer("زمان انتشار باید در آینده باشد.")
        return
    row = await get_property(int(property_id))
    if not row or row["status"] not in ("draft", "reviewed", "scheduled"):
        await message.answer("آگهی قابل زمان‌بندی نیست.")
        return
    async with publication_lock, aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE properties SET status='scheduled', scheduled_at=? WHERE id=? AND status IN ('draft','reviewed','scheduled')",
            (scheduled.isoformat(timespec="minutes"), int(property_id))
        )
        await db.commit()
    if not cursor.rowcount:
        await message.answer("آگهی قابل زمان‌بندی نیست.")
        return
    await message.answer(f"زمان‌بندی شد: آگهی {property_id} در {scheduled.strftime('%Y-%m-%d %H:%M')} به وقت تهران.")


@dp.message(SearchProperty.deal, ~F.text.startswith("/"))
async def find_deal(message: Message, state: FSMContext):
    if message.text not in (*DEALS, ANY):
        await message.answer("نوع معامله را از دکمه‌ها انتخاب کنید.")
        return
    await state.update_data(deal_type=None if message.text == ANY else message.text)
    await state.set_state(SearchProperty.kind)
    await message.answer("نوع ملک را انتخاب کنید.", reply_markup=keyboard(TYPES[:3], TYPES[3:], (ANY, MENU)))


@dp.message(SearchProperty.kind, ~F.text.startswith("/"))
async def find_kind(message: Message, state: FSMContext):
    if message.text not in (*TYPES, ANY):
        await message.answer("نوع ملک را از دکمه‌ها انتخاب کنید.")
        return
    await state.update_data(property_type=None if message.text == ANY else message.text)
    await state.set_state(SearchProperty.area)
    await message.answer("نام شهر یا محله را بنویسید. مثلاً صدرا، فاز ۲ یا گلستان.", reply_markup=keyboard((GEO_SEARCH,), ("صدرا", "شیراز"), ("سراسر ایران", ANY, MENU)))


@dp.message(SearchProperty.area, ~F.text.startswith("/"))
async def find_area(message: Message, state: FSMContext):
    area = (message.text or "").strip()
    data = await state.get_data()
    if area == GEO_SEARCH or data.get("geo_stage"):
        if area == GEO_CANCEL:
            await state.update_data(geo_stage=None, geo_ids=None, geo_options={})
            await message.answer("نام شهر یا محله را وارد کنید.", reply_markup=keyboard((GEO_SEARCH,), ("سراسر ایران", ANY, MENU)))
            return
        area = await geo_picker(message, state, area, data)
        if area is None:
            return
    if not 0 < len(area) <= 120:
        await message.answer("نام شهر یا محله را بنویسید.")
        return
    await state.update_data(area=None if area in (ANY, "سراسر ایران") else area)
    await state.set_state(SearchProperty.budget)
    data = await state.get_data()
    if data["deal_type"] == "رهن و اجاره":
        prompt = "سقف مبلغ رهن را به تومان وارد کنید."
    elif data["deal_type"]:
        prompt = "سقف بودجه را به تومان وارد کنید."
    else:
        prompt = "برای مشاهده همه معاملات، دکمه «همه موارد» را بزنید. برای جست‌وجو با بودجه ابتدا نوع معامله را مشخص کنید."
    await message.answer(prompt, reply_markup=keyboard((ANY, MENU)))


@dp.message(SearchProperty.budget, ~F.text.startswith("/"))
async def find_budget(message: Message, state: FSMContext):
    filters = await state.get_data()
    if message.text != ANY:
        budget = toman_number(message.text or "")
        if not filters["deal_type"] or not budget:
            await message.answer("سقف بودجه را به تومان وارد کنید یا «همه موارد» را بزنید. بودجه فقط با انتخاب نوع معامله قابل اعمال است.")
            return
        filters["max_price_toman"] = budget
    await state.clear()
    if filters.get("wants_pdf"):
        rows = list(await inventory(filters))
        advisors = await advisor_inventory(filters)
        if advisors is None:
            await message.answer("فهرست مشاوران سایت موقتاً در دسترس نیست؛ فایل فقط شامل نتایج در دسترس است.")
        rows.extend(advisors or [])
        if not rows:
            await message.answer("ملک مطابق این مشخصات موجود نیست. می‌توانید درخواست مشاور ثبت کنید.", reply_markup=main_menu(message.from_user.id))
            return
        document = BufferedInputFile(await asyncio.to_thread(buyer_pdf, rows), filename="matching-properties.pdf")
        await message.answer_document(document, caption="ملک‌های مطابق انتخاب شما؛ برای هماهنگی، کد ملک را به دفتر بفرستید.",
                                      reply_markup=main_menu(message.from_user.id))
    else:
        await show_results(message, filters)


@dp.callback_query(F.data.regexp(r"^visit:[0-9]{1,15}$"), F.message.chat.type == "private")
async def request_visit(query: CallbackQuery, state: FSMContext):
    property_id = int(query.data.split(":")[1])
    row = await get_property(property_id)
    if not row or row["status"] != "published":
        await query.answer("این ملک در دسترس نیست.", show_alert=True)
        return
    await query.answer()
    await state.set_data({"property_id": property_id})
    await state.set_state(BuyerRequest.viewing)
    await query.message.answer(
        with_voice_option("زمان پیشنهادی بازدید را بفرستید. شماره تماس در مرحلهٔ بعد دریافت می‌شود."),
        reply_markup=keyboard((MENU,)),
    )


@dp.message(BuyerRequest.viewing, F.text, ~F.text.startswith("/"))
@dp.message(BuyerRequest.description, F.text, ~F.text.startswith("/"))
async def lead_reply(message: Message, state: FSMContext):
    description = (message.text or "").strip()
    if not 0 < len(description) <= 1400:
        await message.answer("درخواست را در یک پیام متنی حداکثر ۱۴۰۰ نویسه بفرستید.")
        return
    property_id = (await state.get_data()).get("property_id")
    if property_id:
        row = await get_property(property_id)
        if not row or row["status"] != "published":
            await state.clear()
            await message.answer("این ملک در دسترس نیست.", reply_markup=main_menu(message.from_user.id))
            return
        description = f"درخواست بازدید از ملک شماره {property_id}\n{description}"
    category = (await state.get_data()).get("category")
    if category:
        description = f"{category} | {description}"
    await ask_buyer_phone(message, state, description)


@dp.message(Command("leads"))
async def admin_leads(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("این فرمان فقط برای مدیر فعال است.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM leads ORDER BY (replied_at IS NULL) DESC, id DESC LIMIT 10"
        )
        rows = await cursor.fetchall()
    if not rows:
        await message.answer("درخواستی ثبت نشده است.")
        return
    for row in rows:
        status = "پاسخ ارسال شد" if row["replied_at"] else "در انتظار بررسی"
        await message.answer(
            f"درخواست {row['id']} | {status}\n{row['request_text']}\n"
            f"شماره تماس: {row['phone'] or 'در فیلد جداگانه ثبت نشده'}",
            reply_markup=reply_button("buyer", row["id"]) if row["user_id"] else None,
        )


@dp.callback_query(F.data.regexp(r"^ownerreply:(buyer|seller):[0-9]{1,19}$"), F.message.chat.type == "private")
async def prepare_owner_reply(query: CallbackQuery, state: FSMContext):
    if not is_admin(query.from_user.id):
        await query.answer("این گزینه فقط برای مدیر فعال است.", show_alert=True)
        return
    _, kind, raw_id = query.data.split(":")
    await query.answer()
    await state.set_data({"kind": kind, "record_id": int(raw_id)})
    await state.set_state(OwnerReply.text)
    label = "درخواست خریدار" if kind == "buyer" else "ملک فروشنده"
    await query.message.answer(
        f"پاسخ خود را برای {label} شماره {raw_id} بنویسید. "
        "با فرستادن متن، پیام به ثبت‌کننده ارسال می‌شود.",
        reply_markup=keyboard((MENU,)),
    )


@dp.message(OwnerReply.text, F.text, ~F.text.startswith("/"))
async def send_owner_reply(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    answer = message.text.strip()
    if not 0 < len(answer) <= 3500:
        await message.answer("پاسخ را در یک پیام حداکثر ۳۵۰۰ نویسه بنویسید.")
        return
    data = await state.get_data()
    record_id = data["record_id"]
    is_buyer = data["kind"] == "buyer"
    select = "SELECT user_id FROM leads WHERE id=?" if is_buyer else "SELECT owner_user_id FROM properties WHERE id=?"
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(select, (record_id,)) as cursor:
            record = await cursor.fetchone()
        if not record:
            await state.clear()
            await message.answer("این ثبت پیدا نشد.", reply_markup=main_menu(message.from_user.id))
            return
        label = "درخواست" if is_buyer else "ملک"
        try:
            await message.bot.send_message(record[0], f"پیام دفتر دربارهٔ {label} شماره {record_id}\n\n{answer}")
        except TelegramAPIError:
            await message.answer("پیام نرسید. می‌توانید دوباره تلاش کنید یا به منوی اصلی برگردید.")
            return
        if is_buyer:
            await db.execute(
                "UPDATE leads SET replied_at=? WHERE id=?",
                (datetime.now(TZ).isoformat(timespec="minutes"), record_id),
            )
        else:
            await db.execute("UPDATE properties SET status='reviewed' WHERE id=? AND status='draft'", (record_id,))
        await db.commit()
    await state.clear()
    await message.answer("پاسخ ارسال شد.", reply_markup=main_menu(message.from_user.id))


@dp.message(Command("reject", "close"))
async def close_property(message: Message):
    command, _, value = message.text.partition(" ")
    value = value.strip()
    rejecting = command.split("@", 1)[0] == "/reject"
    if rejecting and not is_admin(message.from_user.id):
        await message.answer("این فرمان فقط برای مدیر فعال است.")
        return
    if not (value.isdecimal() and len(value) <= 15):
        await message.answer(f"شماره آگهی را کنار فرمان بفرستید. نمونه {command} 12")
        return
    if rejecting:
        changed = await reject_property(int(value))
    else:
        async with publication_lock, aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute(
                "UPDATE properties SET status='closed', scheduled_at=NULL "
                "WHERE id=? AND owner_user_id=? AND status IN ('draft','reviewed','scheduled','published')",
                (int(value), message.from_user.id),
            )
            await db.commit()
            changed = bool(cursor.rowcount)
    await message.answer("وضعیت آگهی به‌روزرسانی شد." if changed else "آگهی قابل تغییر نیست.")


async def reject_property(property_id: int):
    async with publication_lock, aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE properties SET status='rejected', scheduled_at=NULL "
            "WHERE id=? AND status IN ('draft','reviewed','scheduled')",
            (property_id,),
        )
        await db.commit()
        return bool(cursor.rowcount)


VOICE_STEPS = {
    BuyerRequest.area.state: lead_area,
    BuyerRequest.description.state: lead_reply,
    BuyerRequest.viewing.state: lead_reply,
    AddProperty.area.state: add_area,
    AddProperty.details.state: add_details,
}


@dp.message(F.voice)
async def receive_voice(message: Message, state: FSMContext):
    step = VOICE_STEPS.get(await state.get_state())
    if not AI_API_KEY or step is None:
        await message.answer("در این مرحله از دکمه‌ها یا ورودی متنی استفاده کنید.")
        return
    voice = message.voice
    if voice.duration > VOICE_LIMIT_SECONDS or not voice.file_size or voice.file_size > VOICE_LIMIT_BYTES:
        await message.answer("ویس باید حداکثر یک دقیقه و ۵ مگابایت باشد.")
        return
    try:
        async with asyncio.timeout(30):
            recording = await message.bot.download(voice)
            async with AsyncOpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL, max_retries=0) as client:
                result = await client.audio.transcriptions.create(
                    file=("voice.ogg", recording.getvalue(), "audio/ogg"),
                    model=VOICE_MODEL,
                    language="fa",
                )
    except Exception as exc:
        logging.warning("Voice transcription unavailable: %s", type(exc).__name__)
        await message.answer("تبدیل ویس انجام نشد. دوباره ویس بفرستید یا پاسخ را تایپ کنید.")
        return
    transcript = result.text.strip()
    if not transcript:
        await message.answer("متنی از ویس تشخیص داده نشد. دوباره امتحان کنید یا پاسخ را تایپ کنید.")
        return
    await message.answer("متن تشخیص‌داده‌شده:\n" + transcript[:1500])
    await step(message.model_copy(update={"text": transcript}), state)


@dp.message()
async def unknown_message(message: Message):
    await message.answer("برای ادامه یکی از گزینه‌ها را انتخاب کنید.", reply_markup=main_menu(message.from_user.id))


def web_property_actions(property_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="تأیید آگهی", callback_data=f"approve:{property_id}"),
        InlineKeyboardButton(text="رد", callback_data=f"reject:{property_id}"),
    ]])


def web_application(bot, secret, *, geography=None):
    geography = geography or SITE_GEOGRAPHY
    @web.middleware
    async def authenticate(request, handler):
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), b"Bearer " + secret.encode()):
            raise web.HTTPUnauthorized()
        return await handler(request)

    async def telegram_contact(request):
        return web.json_response({"username": (await bot.me()).username})

    async def catalog(request):
        rows = await inventory({})
        result = []
        for row in rows:
            area = row["area"].strip()
            if not row["city_id"] and area not in PUBLIC_NEIGHBORHOOD_AREAS and area not in REGIONS:
                area = next((region for region in REGIONS if area.startswith(region + "،")), "")
            result.append({
                "id": row["id"], "area": area or "محدوده با هماهنگی دفتر",
                **row_geography(row),
                "deal": row["deal_type"] if row["deal_type"] in DEALS else "",
                "kind": row["property_type"] if row["property_type"] in TYPES else "سایر",
                "size": row["size_m2"], "price": row["price_toman"], "hasPhoto": bool(row["photo_file_id"]),
            })
        return web.json_response({"listings": result})

    async def photo(request):
        row = await get_property(int(request.match_info["id"]))
        if not row or row["status"] != "published" or not row["photo_file_id"]:
            raise web.HTTPNotFound()
        try:
            image = await bot.download(row["photo_file_id"], timeout=10)
        except TelegramAPIError:
            raise web.HTTPNotFound()
        if not image or not image.getvalue().startswith(b"\xff\xd8\xff"):
            raise web.HTTPNotFound()
        return web.Response(body=image.getvalue(), content_type="image/jpeg",
                            headers={"X-Content-Type-Options": "nosniff"})


    # This route is private to the SLD server (the existing bearer middleware
    # applies). Never expose phone, Telegram user ID, or Telegram file ID.
    edit_columns = ("id", "owner_user_id", "deal_type", "property_type", "area",
                    "size_m2", "price_toman", "details", "photo_file_id", "status", *GEOGRAPHY_COLUMNS)

    def listing_revision(row):
        return hmac.digest(secret.encode(), json.dumps(
            [row[k] for k in edit_columns], ensure_ascii=False,
            separators=(",", ":")).encode(), "sha256").hex()

    def editable_listing(row):
        return {"id": row["id"], "deal": row["deal_type"], "kind": row["property_type"],
                "area": row["area"], "size": row["size_m2"], "price": row["price_toman"],
                "details": row["details"] or "", "hasPhoto": bool(row["photo_file_id"]),
                "revision": listing_revision(row), **row_geography(row)}

    async def editable_row(db, listing_id):
        async with db.execute("SELECT " + ", ".join(edit_columns) +
                              " FROM properties WHERE id=? AND status='published'",
                              (listing_id,)) as cur:
            return await cur.fetchone()

    async def admin_listings(request):
        raw_id, offset = request.query.get("id", ""), request.query.get("offset", "0")
        if (not re.fullmatch(r"[0-9]{1,7}", offset)
                or (raw_id and not re.fullmatch(r"[1-9][0-9]{0,14}", raw_id))):
            raise web.HTTPBadRequest()
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT " + ", ".join(edit_columns) +
                                  " FROM properties WHERE status='published' AND (?='' OR id=?)"
                                  " ORDER BY id DESC LIMIT 51 OFFSET ?",
                                  (raw_id, raw_id, int(offset))) as cur:
                rows = await cur.fetchall()
        return web.json_response({"listings": [editable_listing(row) for row in rows[:50]],
                                  "more": len(rows) > 50},
                                 headers={"Cache-Control": "no-store"})

    async def admin_edit_listing(request):
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        area, size, price, details, revision = (body.get(k) for k in
            ("area", "size", "price", "details", "revision"))
        if (not isinstance(area, str) or not area.strip() or len(area) > 160
                or type(size) is not int or not 1 <= size <= 100000
                or type(price) is not int or not 1 <= price <= 999999999999999
                or not isinstance(details, str) or len(details.strip()) > 1500
                or not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision)):
            raise web.HTTPBadRequest()
        listing_id = int(request.match_info["id"])
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            current = await editable_row(db, listing_id)
        if current is None:
            raise web.HTTPNotFound()
        if not hmac.compare_digest(listing_revision(current), revision):
            raise web.HTTPConflict()
        ids = tuple(current[k] for k in GEOGRAPHY_COLUMNS)
        if any(key in body for key in GEOGRAPHY_FIELDS):
            try:
                ids, area = structured_geography(body, await geography.get())
            except RuntimeError as exc:
                raise web.HTTPServiceUnavailable(text="Geography unavailable") from exc
            except (TypeError, ValueError) as exc:
                raise web.HTTPBadRequest(text="Invalid geography") from exc
        elif (area != current["area"] and
              (current["city_id"] or (area not in PUBLIC_NEIGHBORHOOD_AREAS and area not in REGIONS))):
            raise web.HTTPBadRequest()
        if current["property_type"] != "فروش یکجای ساختمان" and len(details.strip()) > 500:
            raise web.HTTPBadRequest()
        photo_id = current["photo_file_id"]
        if "photo" in body:
            encoded = body["photo"]
            if encoded is None:
                photo_id = None
            else:
                if not isinstance(encoded, str) or len(encoded) > 2_000_000:
                    raise web.HTTPBadRequest()
                try:
                    payload = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error):
                    raise web.HTTPBadRequest()
                if len(payload) > MAX_PROPERTY_PHOTO or not payload.startswith(b"\xff\xd8\xff"):
                    raise web.HTTPBadRequest()
                try:
                    uploaded = await bot.send_photo(int(OWNER_ID), BufferedInputFile(payload, "property.jpg"),
                                                    caption="عکس جایگزین آگهی SLD")
                    photo_id = uploaded.photo[-1].file_id
                except TelegramAPIError:
                    raise web.HTTPBadGateway()
        # Recheck revision under the write lock; a concurrent edit must not be lost.
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            latest = await editable_row(db, listing_id)
            if latest is None:
                raise web.HTTPNotFound()
            if not hmac.compare_digest(listing_revision(latest), revision):
                raise web.HTTPConflict()
            await db.execute("UPDATE properties SET area=?,size_m2=?,price_toman=?,details=?,photo_file_id=?,"
                             "province_id=?,city_id=?,district_id=?"
                             " WHERE id=? AND status='published'",
                             (area, size, price, details.strip(), photo_id, *ids, listing_id))
            await db.commit()
        return web.json_response({"id": listing_id}, headers={"Cache-Control": "no-store"})

    async def submit(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest()
        limits = {"mode": 4, "city": 80, "district": 80, "neighborhood": 80,
                  "kind": 20, "size": 10, "price": 16, "details": 500,
                  "phone": 24, "requestId": 36}
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        if data.get("kind") == "فروش یکجای ساختمان":
            limits["details"] = 1500
        fields = {key: data.get(key, "") for key in limits}
        if any(not isinstance(value, str) or len(value) > limits[key] for key, value in fields.items()):
            raise web.HTTPBadRequest()
        phone = fields["phone"].strip().translate(str.maketrans(
            "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
        ))
        mode = fields["mode"]
        if (mode not in {"buy", "sell"} or fields["kind"] not in TYPES
                or not re.fullmatch(r"09[0-9]{9}", phone)
                or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", fields["requestId"])
                or any(not re.fullmatch(r"[1-9][0-9]*", fields[key]) for key in ("size", "price"))):
            raise web.HTTPBadRequest()
        if any(key in data for key in GEOGRAPHY_FIELDS):
            try:
                ids, area = structured_geography(data, await geography.get())
            except RuntimeError as exc:
                raise web.HTTPServiceUnavailable(text="Geography unavailable") from exc
            except (TypeError, ValueError) as exc:
                raise web.HTTPBadRequest(text="Invalid geography") from exc
        else:
            if fields["city"] not in REGIONS:
                raise web.HTTPBadRequest()
            # Preserve the old local-only transport and its previously stored area format.
            ids = (None,) * len(GEOGRAPHY_FIELDS)
            area = "، ".join(fields[key] for key in ("city", "district", "neighborhood") if fields[key])
        if mode == "sell":
            return await submit_listing(data, fields, phone, area, ids)
        label = "درخواست خرید"
        description = (
            f"سایت SLD | {label}\n{fields['kind']} | {area}\n"
            f"متراژ: {fields['size']} متر مربع | مبلغ: {int(fields['price']):,} تومان\n"
            f"{fields['details'].strip()}"
        ).rstrip()
        source_id = "sld:" + fields["requestId"]
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT id FROM leads WHERE user_id=0 AND username=?", (source_id,)) as cur:
                existing = await cur.fetchone()
            if existing:
                return web.json_response({"id": existing[0]}, status=200)
            cur = await db.execute(
                "INSERT INTO leads (user_id,username,request_text,phone,created_at,province_id,city_id,district_id) VALUES (0,?,?,?,?,?,?,?)",
                (source_id, description, phone, datetime.now(TZ).isoformat(timespec="minutes"), *ids),
            )
            lead_id = cur.lastrowid
            await db.commit()
        await notify_owner(bot, f"📩 درخواست سایت #{lead_id}\n{description}\nشماره تماس: {phone}", None)
        logging.info("Website request %s saved in bot inbox", lead_id)
        return web.json_response({"id": lead_id}, status=201)

    async def submit_listing(data, fields, phone, area, ids):
        request_id = fields["requestId"]
        deal = data.get("deal", DEALS[0])
        encoded = data.get("photo", "")
        if (deal not in DEALS or not isinstance(encoded, str) or len(encoded) > 2_000_000
                or int(fields["size"]) > 100_000 or int(fields["price"]) > 999_999_999_999_999):
            raise web.HTTPBadRequest()
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT id FROM properties WHERE web_request_id=?", (request_id,)) as cur:
                existing = await cur.fetchone()
        if existing:
            return web.json_response({"id": existing[0]})
        photo_id = None
        if encoded:
            try:
                payload = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                raise web.HTTPBadRequest()
            if len(payload) > MAX_PROPERTY_PHOTO or not payload.startswith(b"\xff\xd8\xff"):
                raise web.HTTPBadRequest()
            try:
                uploaded = await bot.send_photo(int(OWNER_ID), BufferedInputFile(payload, "property.jpg"),
                                                caption="عکس آگهی ارسالی از سایت SLD")
            except TelegramAPIError:
                raise web.HTTPBadRequest()
            photo_id = uploaded.photo[-1].file_id
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                """INSERT INTO properties
                (owner_user_id, deal_type, property_type, area, size_m2, price_toman, details,
                 phone, status, created_at, photo_file_id, web_request_id, province_id,city_id,district_id)
                VALUES (0, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?)
                ON CONFLICT(web_request_id) DO NOTHING""",
                (deal, fields["kind"], area, int(fields["size"]), int(fields["price"]),
                 fields["details"].strip(), phone, datetime.now(TZ).isoformat(timespec="minutes"),
                 photo_id, request_id, *ids),
            )
            created = cur.rowcount > 0
            async with db.execute("SELECT id FROM properties WHERE web_request_id=?", (request_id,)) as cur:
                listing_id = (await cur.fetchone())[0]
            await db.commit()
        if created:
            reply = {"reply_parameters": ReplyParameters(message_id=uploaded.message_id, allow_sending_without_reply=True)} if photo_id else {}
            try:
                await bot.send_message(
                    int(OWNER_ID), f"🏠 آگهی سایت SLD شمارهٔ {listing_id} | منتظر بررسی\n"
                    f"{deal} | {fields['kind']} | {area}\n"
                    f"متراژ: {fields['size']} متر مربع | مبلغ: {int(fields['price']):,} تومان\n"
                    f"{fields['details']}\nشماره تماس: {phone}",
                    reply_markup=web_property_actions(listing_id), **reply,
                )
            except TelegramAPIError:
                logging.warning("Website listing %s awaits review in the bot", listing_id)
        return web.json_response({"id": listing_id}, status=201 if created else 200)

    async def assistant_status(request):
        return web.json_response({"enabled": bool(os.getenv("OPENAI_API_KEY"))})

    async def assistant(request):
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            return web.json_response({"error": "disabled"}, status=503)
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        raw = bytearray()
        async for chunk in request.content.iter_chunked(4096):
            raw.extend(chunk)
            if len(raw) > 20_000:
                raise web.HTTPRequestEntityTooLarge(max_size=20_000, actual_size=len(raw))
        try:
            messages = json.loads(raw)["messages"]
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(messages, list) or len(messages) not in (1, 3, 5, 7):
            raise web.HTTPBadRequest()
        for index, message in enumerate(messages):
            role = "assistant" if index % 2 else "user"
            if (not isinstance(message, dict) or message.get("role") != role
                    or not isinstance(message.get("content"), str)
                    or not 0 < len(message["content"].strip()) <= (1600 if index % 2 else 700)):
                raise web.HTTPBadRequest()

        schema = {
            "type": "object",
            "properties": {
                "answer": {"type": "string"},
                "search": {"type": "boolean"},
                "deal": {"type": "string", "enum": list(DEALS)},
                "kind": {"type": "string", "enum": ["", *TYPES]},
                "city": {"type": "string", "enum": ["", *REGIONS]},
                "neighborhood": {"type": "string"},
                "budget": {"type": "integer"},
            },
            "required": ["answer", "search", "deal", "kind", "city", "neighborhood", "budget"],
            "additionalProperties": False,
        }
        instructions = (
            "You are SLD's Persian real-estate assistant for Shiraz and Sadra. "
            "Answer concisely in Persian and only about property. Redirect unrelated questions. "
            "Give general practical guidance and ask for missing details. "
            "Do not request phone numbers, identity or deed numbers, or full addresses. "
            "Do not assert current prices, legal conclusions or guarantees. Never invent listings. "
            "Set search=true only when the visitor wants to find a property. Preserve relevant search criteria "
            "from preceding turns and apply corrections. Use a bare neighborhood name with no filler text. "
            "Budget is maximum total price in toman, or maximum deposit for rental. Use zero when unknown "
            "or when the only figure is monthly rent. Default deal to فروش if the visitor doesn't specify. "
            "The app searches the published catalog after your response. Never claim results before that search."
        )
        try:
            async with AsyncOpenAI(api_key=api_key, max_retries=0, timeout=18.0) as client:
                response = await client.responses.create(
                    model="gpt-4.1-mini", instructions=instructions, store=False, max_output_tokens=650,
                    input=[{"role": message["role"], "content": message["content"]} for message in messages],
                    text={"format": {"type": "json_schema", "name": "sld_property_reply", "strict": True, "schema": schema}},
                )
            result = json.loads(response.output_text)
            answer = result["answer"].strip()[:1600]
            if not answer:
                raise ValueError("empty assistant response")
        except Exception as error:
            logging.warning("SLD assistant model request failed (%s)", type(error).__name__)
            return web.json_response({"error": "provider"}, status=502)

        payload = {"answer": answer}
        if result["search"]:
            deal = result["deal"]
            kind = result["kind"]
            city = result["city"]
            neighborhood = result["neighborhood"].strip()[:80]
            budget = min(max(0, result["budget"]), 999_999_999_999_999)
            public_catalog = json.loads((await catalog(request)).body)["listings"]
            def normalized(value):
                return " ".join(value.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").split())
            terms = normalized(neighborhood).split()
            matches = [
                item for item in public_catalog
                if item["deal"] == deal and (not kind or item["kind"] == kind)
                and (not city or item["area"].split("،")[0].strip() == city)
                and all(term in normalized(item["area"]) for term in terms)
                and (not budget or 0 < (item["price"] or 0) <= budget)
            ]
            payload["search"] = {
                "filters": {"deal": dict(zip(DEALS, ("buy", "rent", "project")))[deal],
                            "kind": kind, "city": city, "q": neighborhood, "budget": budget},
                "count": len(matches),
                "listings": matches[:4],
            }
        return web.json_response(payload)

    app = web.Application(middlewares=[authenticate], client_max_size=2_010_000)
    app.router.add_get("/assistant", assistant_status)
    app.router.add_post("/assistant", assistant)
    app.router.add_get("/telegram-contact", telegram_contact)
    app.router.add_get("/catalog", catalog)
    app.router.add_get(r"/photos/{id:[0-9]{1,15}}", photo)
    app.router.add_post("/requests", submit)
    app.router.add_get("/admin/listings", admin_listings)
    app.router.add_post(r"/admin/listings/{id:[1-9][0-9]{0,14}}", admin_edit_listing)
    return app


async def main():
    if not OWNER_ID.isascii() or not OWNER_ID.isdecimal() or int(OWNER_ID) <= 0:
        raise RuntimeError("OWNER_ID یا ADMIN_IDS تک‌نفره را با شناسه عددی مدیر تنظیم کنید.")
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN در فایل .env تنظیم نشده است.")
    web_secret = os.getenv("SLD_WEB_SECRET", "").strip()
    if web_secret and (DB_PATH != "/data/amlak.db" or not Path(DB_PATH).is_file()):
        raise RuntimeError("SLD website requires the existing /data/amlak.db database.")
    await init_db()
    bot = Bot(BOT_TOKEN)
    await bot.set_my_commands([
        BotCommand(command="start", description="منوی اصلی"),
        BotCommand(command="help", description="راهنما"),
        BotCommand(command="id", description="شناسه تلگرام من"),
    ])
    scheduler.add_job(publish_due_jobs, "interval", seconds=30, args=[bot], id="publish_due")
    scheduler.add_job(send_listing_group_posts, "interval", seconds=15, args=[bot],
                      id="sld_group_posts", max_instances=1)
    scheduler.start()
    logging.info("Shahr Amlak bot is running. Commit: %s", os.getenv("RAILWAY_GIT_COMMIT_SHA", "local"))
    runner = None
    try:
        if web_secret:
            runner = web.AppRunner(web_application(bot, web_secret), access_log=None)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 8080).start()
        await dp.start_polling(bot, handle_as_tasks=True)
    finally:
        if runner:
            await runner.cleanup()
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

