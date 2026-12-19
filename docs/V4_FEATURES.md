# v4 yangiliklari (qisqacha)

## Event turlari va event kartalari
- **Eventlar → 🏷 Event turlari**: nom + qiymat bilan tur yaratish, tahrirlash, faolsizlantirish, o'chirish. «New Year» tayyor turadi.
- **Karta qo'shish → Rank tanlash → 🎯 EVENT**: karta oddiy rankda emas, shu event turiga biriktiriladi (guruhga tushmaydi).
- **Kartalar ro'yxati → Filtr → 🎯 Event turi**: event kartalari rank o'rniga o'z bo'limida chiqadi.
- **Eventlar → 🚀 EVENT BOSHLASH**: oddiy rankdagi, event turi kartalari yoki (bosh admin) maxsus/Eternal kartalar tanlanadi.

## Bosh admin: karta holati
Karta oynasida «🔁 Holatni o'zgartirish» (faqat bosh admin): Mavjud / Maxsus sovrin / Hali chiqmagan / Yopiq / Event-auksion ruxsati.
Eternal'dan boshqa rankka o'tkazilgan kartaning «sovrin» holati avtomatik qaytariladi.

## Puzzle (karta bo'laklari)
Eventlar → 🧩 Puzzle: karta, bo'laklar soni (2–6), qiyinlik, muddat. Foydalanuvchi: O'yinlar → 🧩 Puzzle.
Topshiriqlar (kunlik bonus, guruhda karta topish, viktorina, jang, mini o'yin, savdo, taklif) puzzle boshlangandan keyingi faoliyat bo'yicha hisoblanadi.

## Karta kanali (faqat bosh admin)
Admin panel → 📣 Karta kanali: kanal qo'shish → «hammasini tashlaymi?» → chiroyli postlar. Yangi kartalar avto yuboriladi,
o'chirilsa kanaldan ham o'chadi, tahrirlansa post ham yangilanadi.

## Mavsum reytingi
Ball jadvali `services/season_points.py` da. Kunlik limitlar, Stars bilan xarid va VIP uchun bonus, reytingga faqat kamida 1 ta kartasi bor o'yinchilar kiradi.

## Jamoa
Admin profilida «🎴 Qo'shgan kartalari» (tahrirlash/o'chirish uchun ochiladi); tarix yozuvlarida karta nomlari ko'rinadi.
