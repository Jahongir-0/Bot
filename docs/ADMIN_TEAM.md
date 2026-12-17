# Adminlar jamoasi, xavfsizlik va xabarlar (v4)

## Jamoa bo'limi
Admin panel → **👥 Jamoa** (bosh admin) yoki **👤 Mening profilim** (oddiy admin).
- Ro'yxat: unvon, daraja, XP, qo'shgan kartalar soni.
- Har bir admin profilidan **🏆 Reyting** tugmasi orqali ko'rinadigan adminlarning o'rni va darajasini ko'rish mumkin.
- Reytingda ko'rinishni faqat bosh admin boshqaradi. Yashirilgan adminlar boshqalarning reytingida chiqmaydi, bosh admin esa ularni alohida ko'radi.
- Profil: kasb, daraja/XP, faoliyat statistikasi, ruxsatlar soni, xavf hodisalari, holat.
- Tarix: har bir amal tushunarli yozuv bilan (filtr: hammasi / kartalar / userlar / guruhlar / xavfli).
- Kasb tayinlash → ruxsatlar avtomatik o'rnatiladi, keyin funksiyalarni bittalab yoqib-o'chirish mumkin.
- To'xtatish / tiklash, adminlikdan olish (tasdiq bilan).

## Kasblar
🎴 Karta Ustasi · 🏰 Guruh Qo'riqchisi · 🛡 Adolat Posboni · 🎯 Drop Me'mori · 🧠 Viktorina Hakami ·
💬 Yordam Elchisi · 💰 Xazinachi · 👑 Qo'mondon. Unvon darajaga qarab o'sadi (1, 3, 6, 10, 15-darajalar).
Kod: `services/admin_staff_logic.py` (PROFESSIONS).

## Xavfsizlik
Har bir admin amali jurnalga yoziladi va `AdminStaffService.record_action` XP beradi hamda xavfni tekshiradi
(`services/admin_staff_logic.py` → RULES). Qoida buzilsa bosh adminga darhol xabar keladi; jiddiy holatda admin
avtomatik **to'xtatiladi** (ruxsatlari o'chadi). Bosh admin (ADMIN_IDS) hech qachon to'xtatilmaydi.
Chegaralarni RULES ichida o'zgartirish mumkin.

## Xabarlar
Barcha adminlarga yuboriladigan xabarlar `AdminNotifier` orqali o'tadi. Har bir admin uchun xabar toifalarini faqat bosh admin
(Jamoa → profil → Xabarlar) yoqadi/o'chiradi; adminlar o'z sozlamalarini o'zgartira olmaydi. Standart holatda drop jadvali,
guruh qo'shildi, mavsum, jonli lenta va tarmoq xabarlari **o'chiq**.

## Kanal viktorinasi
Javoblar kanal postining izohlarida qabul qilinadi. Viktorina boshlashdan oldin kanalga muhokama guruhi ulab,
izohlarni oching va botni shu guruhga administrator qilib qo'shing. Viktorina postida botga o'tish tugmasi bo'lmaydi.
