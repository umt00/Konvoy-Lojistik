# Referans verisi

## `tr_provinces_districts.csv` — Türkiye il ve ilçeleri

| Kolon | Anlamı |
|---|---|
| `province_code` | İl plaka kodu (1–81) |
| `province_name` | İl adı (Türkçe yazım: Iğdır, İzmir) |
| `district_code` | İlçe kodu (NVİ/MAKS ilçe kodu, ör. Gebze = 1338) |
| `district_name` | İlçe adı (merkez ilçesi olan illerde "Merkez") |

81 il, 973 ilçe (Aralık 2026). Kaynak, birbirinden bağımsız iki açık veri seti olup il ve ilçe
adları birebir karşılaştırılmıştır (fark: 0):

- https://github.com/snrylmz/il-ilce-json (`js/il-ilce.json`; plaka ve ilçe kodları buradan)
- https://github.com/hsndmr/turkiye-city-county-district-neighborhood (`data.json`)

Kaynaktaki BÜYÜK HARF adlar Türkçe kurallarla (I/ı, İ/i) baş harfi büyük yazıma çevrildi.

**Bu dosya tek kaynaktır.** Veritabanına `database/migrations/024_tr_locations.sql` ile girer; o dosya
elle yazılmaz, `backend/scripts/build_location_migration.py` üretir (CI `--check` ile denetler).
İdari bölünme değişirse (yeni ilçe): CSV güncellenir ve değişiklik YENİ bir migration ile uygulanır
(uygulanmış migration değiştirilmez).
