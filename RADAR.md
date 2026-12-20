# رادار ملک صدرا

مدیر در گفت‌وگوی خصوصی ربات با /radar یا دکمهٔ «رادار ملک صدرا» به آگهی‌ها دسترسی دارد.
مشاور با /id شناسه‌اش را می‌گیرد. مدیر پس از احراز هویت مشاور، با دستور زیر دسترسی می‌دهد یا آن را لغو می‌کند.
شناسهٔ نمونه را با شناسهٔ مشاور جایگزین کنید.

    /radar_add 123456789
    /radar_remove 123456789

مشاور پس از تأیید، /start را می‌زند. دکمهٔ «دریافت اعلان‌های تازه» برای همین گفت‌وگو است.
این گزینه به گروه آگهی‌ها یا فهرست عمومی ارتباطی ندارد. دسترسی مشاوران تلگرام مستقل از حساب‌های سایت است.
عنوان شخصی به نوع حساب در منبع اشاره دارد و مالکیت حقوقی را تأیید نمی‌کند.
عبارت‌هایی مانند فروش فوری صرفاً به نقل از آگهی است.

## Integration

Set SADRA_FEED_DIR to a private, read-only snapshot directory to enable the menu and scheduled delivery.
The external collector must write sheypoor.json and divar.json atomically. Each object has source,
checked (Unix seconds), status (ok, disabled, error), and rows. Rows require city=sadra, seen (Unix
seconds), token (source listing ID), plus seller (personal/possible), signal (urgent/special/below/deal)
or a measured discount with at least five samples. Optional fields are district, published, size, kind,
rent, toman. The bot constructs URLs only from validated IDs. Do not mount any provider secrets in the bot.
Snapshot freshness is ten minutes and individual rows expire after thirty minutes.
The bot stores subscriptions and seven days of per-user delivery hashes in separate SQLite tables.
Use a single polling instance. Run python -m unittest -v before deployment.
