# KinoZoneQR
Telegram: @kinozoneqrbot · Instagram: @kinozoneqr

Yengil Telegram bot. Python 3.11+ va SQLite, qo‘shimcha kutubxona shart emas.

## Hosting
1. GitHub repozitoriydan main branch import qiling.
2. Environment variables: `BOT_TOKEN` (BotFather tokeni), `ADMIN_IDS` (Telegram raqamli ID, bir nechta bo‘lsa vergul bilan), ixtiyoriy `DB_PATH` (doimiy diskdagi SQLite fayli yo‘li).
3. Startup command: `python main.py`.
4. Faqat bitta bot nusxasini ishga tushiring; doimiy diskni saqlang. Tokenni kodga yozmang.

## Foydalanish
- /start — asosiy menyu, kino nomi yoki kodi bilan qidirish.
- /admin — boshqaruv. Video faylni nomi yozilgan izoh bilan yuboring.
- /addlink Kino nomi | https://... — ruxsatli tomosha havolasi.
- /post KOD — Instagram uchun tayyor matn va bot havolasi.
- /stats — statistika; /delete KOD — o‘chirish.
- Faqat o‘zingizga tegishli yoki tarqatishga ruxsat berilgan kontentni qo‘shing.

Instagram post matni avtomatik generatsiya qilinadi, lekin sahifaga avtomatik joylanmaydi. Instagram hisobini alohida ulash va tasdiqlash kerak.
Telegram file_id ishlatiladi, serverda kino fayli saqlanmaydi.

## Test
`python -m unittest -v` — 5 ta lokal test, real Telegram token talab qilinmaydi.

## Qo‘shimcha admin imkoniyatlari
- /admin — tugmali boshqaruv paneli.
- /channel @kanal — majburiy obuna; yopiq kanal uchun /channel -100... | https://t.me/+...
- /archive -100... — kino nusxalarini arxiv kanaliga yuborish.
- Har ikkala kanalda bot administrator bo‘lishi kerak, arxivda post yuborish huquqi talab qilinadi.
- /channel off va /archive off — tegishli sozlamani o‘chiradi.
- /broadcast matn — oldindan ko‘rish; /confirm — yuborish, /cancel — bekor qilish.
- /post KOD — Instagram uchun matn va bot deep-link. Instagramga post o‘z-o‘zidan joylanmaydi.
