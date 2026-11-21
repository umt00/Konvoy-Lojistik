# Demo akışı (≈ 12 dakika)

Hazırlık: boş veritabanı → `scripts/migrate.sh` → `demo_seed.sql` → `demo_users.py` (bkz. `database/seeds/README.md`).
Giriş: `demo.operator@anadolu.example` (irsaliye), `demo.finance@anadolu.example` (fatura/cari), `demo.admin@anadolu.example` (pano).
Yapay zekâ gösterilecekse `.env` içinde `AI_ENABLED=true` ve `LLM_API_KEY`; yoksa kural tabanlı yedek yine çalışır.

| # | Ne gösterilir | Nerede / hangi veri | Vurgu |
|---|---|---|---|
| 1 | Pano | Admin: açık sefer sayıları, koçanda 4 numara kalması | Roller kendi kartını görür; yetkisiz kart hiç sorgulanmaz |
| 2 | Serbest metinden taslak | Operatör: "41ABC101 ile Trakya'dan Adana'ya 26 ton çimento" | Eşleşmeyen kayıt uydurulmaz; kişisel veri maskelenir |
| 3 | Taslak → irsaliye | S-<yıl>-000020 (hazır taslak) → irsaliye kes | Sıradaki numara A-001222, boşluk yok |
| 4 | Bozulan form | S-<yıl>-000016 | İptal numarası listede kalır, yeni kesim yeni numara alır |
| 5 | Yanlış veri → yeniden kes | S-<yıl>-000018 (27,460 ton) | Belirsiz miktar onayı: 27,5 ton mu 27.460 ton mu? |
| 6 | Yeniden baskı | 2. sefer irsaliyesi (`print_count` 2) | Numara değişmez |
| 7 | Teslim | S-<yıl>-000017'yi teslim et | Sevk tarihinden önce teslim yazılamaz |
| 8 | Faturaya hazır liste | Finans: hazır kalemler | Fiyatsız S-<yıl>-000014 fiyat girilmeden faturaya alınamaz (sessiz 0 TL yok, toplu fiyatlama ile girilir); S-<yıl>-000013 26 t basılı, 28 t faturalanır |
| 9 | Taslak fatura çakışması | S-<yıl>-000010/000011 zaten F-<yıl>-0005 taslağında | İkinci faturaya eklenemez |
| 10 | Fatura düzenle + iptal | Yeni fatura düzenle, iptal et | Cariye ters kayıt, seferler yeniden faturalanabilir; F-<yıl>-0002 → 0003 örneği |
| 11 | Cari ekstre | Kuzey Hazır Beton (avans, tevkifatsız), Marmara (çek + elden) | Yürüyen bakiye; açılış bakiyesi (Akdeniz) |
| 12 | Gider | Araç giderleri, iptal edilen gider | Gider müşteri bakiyesini etkilemez |
| 13 | İzolasyon | `demo.admin@ege.example` ile giriş | Ege şirketi Anadolu verisini göremez; iki aktif koçan |

Beklenmedik durumlar (sunumda sorulursa): çift tıklama (aynı `Idempotency-Key` → tek irsaliye), koçan bitişi (`SERIES_EXHAUSTED`), 5 yanlış parola (429), AI kapalıyken (`AI_ENABLED=false`) uçların davranışı.
