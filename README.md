# KinoZoneQR
Telegram: @kinozoneqrbot · Instagram: @kinozoneqr

Python 3.11+ va SQLite. Startup: `python main.py`.
Hostingda `BOT_TOKEN` va `ADMIN_IDS` (Telegram raqamli IDlar) kerak. Tokenni kodga yozmang. SQLite diskini saqlang.

## Menyular
- Yagona komanda: /start. Bosh menyuda hamma uchun 1. Kino kodi orqali izlash, 2. Instagram, 3. Yordam. Faqat adminlarga pastida Admin ofis tugmasi ko‘rinadi; barcha boshqaruv funksiyalari uning ichida.
- Admin: kino/video/havola qo‘shish, kino arxivi, kino o‘chirish (tasdiq), statistika, majburiy kanal, ommaviy xabar (tasdiq), post yuklash va murojaatga javob.
- Majburiy kanal: @kanal, https://t.me/kanal yoki -100... | https://t.me/+... ; off — o‘chirish. Bot kanalda administrator bo‘lishi kerak.
- Arxiv: -1005973142233. Film, Instagram post loyihasi va yordam xabarlariga alohida belgilar qo‘yiladi.
- Yordam xabari arxivga raqam va Javob yozish tugmasi bilan tushadi. Faqat admin javob bera oladi; tugma botning shaxsiy chatini ochadi. Javob foydalanuvchiga va arxivga yuboriladi.
- Post yuklash: kino kodi, so‘ng rasm yoki video yuboring; tayyor matn bilan arxivga loyiha saqlanadi. Instagramga avtomatik joylanmaydi.
- Faqat tarqatishga ruxsatli film va media qo‘shing.

Test: `python -m unittest -v`.

## Fayllar va treyler
- Telegramdagi video/file_id yoki ruxsatli kanal posti havolasi orqali kino qayta yuklanmasdan nusxalanadi.
- Havola qo‘shish: Kino nomi | https://t.me/c/.../123 yoki https://t.me/kanal/123. Bot manba postiga kirish huquqiga ega bo‘lishi kerak. Himoyalangan kontent nusxalanmaydi.
- Bevosita HTTPS MP4 havolalar Telegramning URL yuklash limitiga bo‘ysunadi; boshqa havolalar tugma sifatida beriladi.
- Treyler yasash: admin ofis → kino kodi → tarqatishga ruxsatli 20 MB gacha video parcha. Boshlanish sekundini izohga yozish mumkin. FFmpeg 20 soniyagacha, 720×1280 MP4 tayyorlaydi; manba audio saqlanadi. Instagramga avtomatik e’lon qilinmaydi, arxivga loyiha sifatida saqlanadi.
