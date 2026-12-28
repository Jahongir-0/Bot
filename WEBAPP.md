# AniCollect — Web ilova (Telegram Mini App)

Web ilova botning **o‘zi bilan bitta jarayonda** ishlaydi (aiohttp, aiogram bilan birga keladi), baza ham bitta.
Alohida server yoki alohida bot kerak emas.

## Papka tuzilishi
| Fayl | Vazifasi |
|---|---|
| `webapp/server.py` | API yo‘llari (`/api/...`), xavfsizlik, rasm/avatar proksisi |
| `webapp/auth.py` | Telegram `initData` imzosini tekshirish, imzolangan havolalar, so‘rovlar chastotasi |
| `webapp/index.html` | Butun interfeys (bitta fayl: HTML + CSS + JS) |
| `webapp/static/eternal-frame.webp` | Eternal karta ramkasi |

Biznes qoidalari (narx, limit, kuch, VIP va hokazo) **botdagi servislardan** olinadi, web ilovada takrorlanmaydi.

## Ishga tushirish
1. Railway’da servisga domen oching (`Settings → Networking → Generate Domain`).
2. O‘zgaruvchilar: `WEBAPP_URL=https://<domen>` (bo‘sh bo‘lsa `RAILWAY_PUBLIC_DOMAIN` ishlatiladi), `PORT` Railway beradi.
3. Deploy qiling. Bot ishga tushganda menyu tugmasi (**AniCollect**) avtomatik qo‘yiladi.
4. Tekshiruv: `https://<domen>/health` → `{"ok": true}`.

`WEBAPP_URL` bo‘lmasa ham server `/health` uchun yonadi, faqat menyu tugmasi qo‘yilmaydi.

## Xavfsizlik
- Har bir so‘rov `X-Init-Data` bilan keladi, server uni bot tokeni bilan tekshiradi (24 soatgacha amal qiladi).
- Bloklangan, muzlatilgan foydalanuvchi, texnik ish rejimi va majburiy obuna botdagidek ishlaydi.
- POST so‘rovlar orasida kamida 0,7 soniya (antiflood). Tanga/karta o‘zgartiradigan joylar botdagi qulflardan foydalanadi.
- O‘yin natijalari (slot, g‘ildirak, sandiq) **faqat serverda** tasodifiy tanlanadi.
- Karta rasmlari va avatarlar imzolangan havola bilan beriladi.

## Admin panel
Karta sozlamalari → **💪 Kuch sozlamalari**: maksimal kuch, event kartalar kuchi (%), asosiy kuch, daraja o‘sishi.
Har bir kartaning kuchi: Kartalar → tahrirlash → **💪 Kuch (shu karta)**.
Bosh admin doim kira oladi, boshqa adminlarga «💪 Kuchni o‘zgartirish» ruxsatini Adminlar bo‘limida berasiz.

### Limitli eventlar
- Kartalar ro‘yxatida bir yoki bir nechta kartani tanlab, **Event qilish** tugmasi orqali bir xil nusxa, narx va muddat bilan bir vaqtda event yaratish mumkin.
- Rank filtrida **Event kartalari** alohida tanlanadi.
- Event e’loni manzili: asosiy kanal + guruhlar, asosiy kanal + userlar, uchtasi, faqat asosiy kanal, asosiy kanal + rasmiy guruh yoki e’lonsiz.
- Rank filtrida **Event kartalari** bitta marta ko‘rinadi; uning ostida mavjud event turlari (masalan, Yangi yil) alohida nomi bilan tanlanadi.
- Web app va botdagi admin event oqimi bir xil validatsiya va e’lon dispatchidan foydalanadi.

## ⚡ Tezkor karta qo‘shish (admin)
Bot: Admin panel → Kartalar → ➕ Karta qo‘shish → **⚡ Tezkor qo‘shish** (Mini App ochiladi). Web: Bosh → 🛠 Admin → Karta qo‘shish.
1. **Bir marta** tur, asar nomi va rank tanlanadi (keyingi safar eslab qolinadi).
2. **Rasmlarni birdan tanlang** (yoki tashlang / joylashtiring). Ular avtomatik kichraytiriladi va fonda yuklanadi.
3. Personaj ismini yozing → **Enter**. Karta darhol saqlanadi, keyingi rasm ochiladi. Fayl nomi ism bo‘lsa (`Giyu_Tomioka.jpg`) ism tayyor turadi.
4. Qo‘shimcha: 📋 ismlar ro‘yxati (hammasini birdan), ↩️ bekor qilish (o‘zi 60 daqiqa ichida qo‘shgan karta), kunlik maqsad halqasi.

Huquq: «Kartalar» bo‘limi huquqi bor admin. Rasm Telegram’da adminning o‘z chatiga yuborilib (file_id olish uchun) darhol o‘chiriladi, shuning uchun admin botga `/start` bosgan bo‘lishi kerak.
Boshqa usullar (botda qo‘lda va JSON) «Boshqa usullar» ostida qoldi.

## Birinchi marta sinash ro‘yxati (test botda)
- [ ] Ilova ochiladi, rasm va avatar ko‘rinadi
- [ ] Kunlik sovg‘a, paket, vazifa mukofoti
- [ ] Bozor: sotuvga qo‘yish → boshqa akkauntdan sotib olish → qaytarib olish
- [ ] Auksion stavkasi, band tanga qaytishi
- [ ] Taklif (coin va karta almashish) yuborish va qabul qilish
- [ ] Sovg‘a va coin yuborish
- [ ] Kuchaytirish (ketma-ket), botga sotish
- [ ] Slot, g‘ildirak, sandiq, omadli karta, tanga tashlash (arzon garov bilan)
- [ ] VIP va event: coin bilan, keyin **Stars bilan eng arzonini**
- [ ] Til almashtirish (uz / en / ru)
- [ ] Murojaat yuborish va admin javobi
- [ ] **Admin:** 5–10 rasm tanlab, ism yozib Enter; kartalar bazada va botdagi qidiruvda ko‘rinishi; ↩️ bekor qilish

## Ma’lum cheklovlar
Web’da hali yo‘q: jang, viktorina/puzzle, auksion yaratish, alohida trade bo‘limi. Ular botda ishlaydi.
