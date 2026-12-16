# Bosh admin: guruhdagi tezkor buyruqlar

Foydalanuvchi xabariga REPLY qilib (faqat bosh admin):

| Yozing | Natija |
|---|---|
| `+500`, `1000 coin`, `+2k`, `+1m` | coin berish |
| `-200`, `500 coin ol` | coin ayirish |
| `30 kun ban`, `2 soat ban`, `ban` (umrbod), `7 kun ban: spam` | ban |
| `bandan ol`, `unban` | bandan chiqarish |
| `karta berish` / `karta gojo` / `karta epic` / `karta CRD-0001` | karta tanlash → daraja → berish |
| `vip` | VIP tarif va muddat tanlash |
| `info` | to'liq panel (barcha amallar tugmalarda) |

Yordam: `/gadmin`. Faqat qat'iy shakldagi gaplar buyruq hisoblanadi ("ban qilaman" buyruq emas).
Kod: `handlers/group_admin.py`, tahlil: `utils/admin_cmd_parser.py` (testlar: `tests/test_admin_cmd_parser.py`).
