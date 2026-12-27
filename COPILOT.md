# Copilot (Codespaces) uchun topshiriq
1. Yangi branch oching.
2. ZIP ichidagi fayllarni shu yo‘llar bilan repozitoriyga ko‘chiring (almashtiring / qo‘shing).
3. delete.txt ichidagi fayllarni `git rm --ignore-unmatch` bilan o‘chiring. Boshqa hech narsani o‘chirmang.
4. `pip install -r requirements.txt && python -m compileall -q . && pytest -q` ni ishga tushiring.
5. Test yiqilsa — sababini ko‘rsating va tuzating; hammasi o‘tmaguncha main’ga push qilmang.
6. O‘tsa — commit: "v5: xavfsizlik, drop, iqtisod, karta va kanal tuzatishlari" va main’ga merge/push.
Ma’lumotlar bazasiga tegmang (migratsiya, drop, reset yo‘q).
