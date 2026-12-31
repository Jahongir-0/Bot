# AniCollect 5.0 — ish holati

Yangi suhbatda davom ettirish uchun: repozitoriyning yangi ZIP nusxasini yuklang va «DAVOM.md bo‘yicha davom et» deb yozing.

## 1-bosqich (bajarildi)
Usul: butun kod bo‘yicha statik tekshiruv (import, nom, argument, model maydoni, tugma ↔ handler) + xavfli joylarni o‘qish.
Bot va testlar ISHGA TUSHIRILMAGAN (muhitda kutubxonalar yo‘q edi).

1. Karta «turi»ni almashtirish tugmasi xato berardi (`func` import qilinmagan) — admin/v2/cards.py
2. Har qanday tugma 5 soniya ichida qayta bosilsa rad etilardi — middlewares/callback_guard.py
   (endi: bajarilayotganda qulf; keyin 0.8s, coin/karta amallarida 3s)
3. Huquqi yo‘q admin ba’zi sozlama/guruh/event/stars amallarini bajara olardi — admin/permissions.py
4. Murojaatdagi «Yopish» tugmasi ishlamasdi — handlers/support.py
5. Sahifa raqami tugmasi osilib qolardi — handlers/hub.py
6. Fon vazifalari havolasiz qolardi — utils/background.py
7. ZIP import botni qotirardi — services/card_zip_import.py
8. WebApp’dan yuklangan rasmlar deployda yo‘qolishi mumkin edi — services/card_image_service.py

## 2-bosqich (bajarildi)
1. WebApp’da karta tanlanmagan «hozir tashlash» doim qulardi — webapp/admin_api.py
2. Yuborilmagan drop karta nusxasini yeb ketardi — services/drop_service.py (discard_failed_drop)
3. Barcha drop yuborish bitta joyga yig‘ildi (file_id bilan) — services/drop_delivery.py
4. Jadvaldagi bitta vazifa xatosi qolganlarini to‘xtatardi — app/scheduler.py
5. Ommaviy xabar/quiz yuborilayotganda droplar to‘xtab qolardi (endi fonda, status «sending»)
6. Event kartasini berishdagi rollback butun tranzaksiyani bekor qilardi — services/event_service.py

Tekshirilmagan qoldi: services/gameplay_service.py (rank/sezon/quiz qismi) — 4-bosqichda.

## 3-bosqich (bajarildi)
- Auksion stavka/yakunlash/bekor qilish, trade, taklif qabul qilishdagi poyga holatlari yopildi (qator qulfi, atomik UPDATE)
- Karta-evaziga-karta taklifi bor kartani sovg‘a qilish / o‘chirish / olib qo‘yish qulardi
## Karta bo‘limi (bajarildi)
- Karta oynasida «Sovg‘a qilish» tugmasi; pullik taklif xaridorga yuboriladi
- WebApp ishlari XP/tarix/xavf nazoratida hisoblanadi (eski yozuvlar bir marta qayta hisoblanadi)
- Kanal posti tahrirdan keyin yangilanadi, tahrirlovchi ko‘rinadi, «avto» o‘chirilgan kanalga post ketmaydi
- Inglizcha tavsif saqlanmaydi; admin yozgan o‘zbekcha matn ustidan yozilmaydi
- Startupda takror/ma’lumotsiz/aliassiz kartalar ro‘yxati adminga chiqadi
## Ochiq
- Egasi «yo‘qolgan» deb aytgan boshqa funksiyalar: ro‘yxat kutilmoqda
- Qo‘lda/JSON/ZIP/WebApp qo‘shishni real botda sinash

## 4-bosqich (qisman)
- Stars: VIP ikki marta berilishi va daraja uchun ortiqcha to‘lov qaytarilmasligi tuzatildi
- Passiv daromad, vazifa, obuna bonusi, kunlik, paket limiti, daraja oshirish, coin yuborish: foydalanuvchi qatori qulflanadi

## 5-bosqich
- Turnirni qo‘lda qayta bosish sovrinni ikki marta to‘lardi; quiz javobi faqat shu botning e’loniga qabul qilinadi
- Tekshirildi, o‘zgarish kerak bo‘lmadi: admin ruxsatlari faqat bosh admin qo‘lida; admin.js DOM builder ishlatadi (innerHTML yo‘q); WebApp so‘rov yo‘llari serverdagi 105 manzilga mos
## 6-bosqich
- O‘z o‘zgarishlari qayta ko‘rildi; qator qulfi FOR NO KEY UPDATE ga o‘tkazildi
- Kutubxonasiz bajarilgan sof mantiq (ruxsat, debounce, XP nomi, o‘zbekcha aniqlash) o‘tdi; pytest hali ishga tushirilmagan
## KEYINGI QADAM
Copilot testlarni ishga tushirsin; xato matnlarini shu yerga tashlang. Shundan keyin dizayn va 5.0.

## Keyingi bosqichlar
- [x] 2: drop, scheduler, event (quyida)
- [x] 3: iqtisod (Stars to‘lovi va paketlar hali to‘liq ko‘rilmagan)
- [~] 4: o‘yin limitlari, bonuslar, Stars (bajarildi); quiz, reyting, referal fermasi, turnir (qoldi)
- [ ] 5: admin panel, admin kasblari, ruxsatlar, nazorat jurnali
- [ ] 6: WebApp (server.py, admin_api.py, admin.js, index.html)
- [ ] 7: matnlar va tugmalar dizayni (uz/en/ru), tezlik, katta fayllarni bo‘lish
- [ ] 8: yakuniy tekshiruv, BOT_VERSION = "5.0" (utils/constants.py)

## Admin panel kasblar bo‘yicha
- keyboards/panel.py: bo‘lim = kasb; huquqsiz tugma middlewares/admin_buttons_mw.py da yashiriladi
