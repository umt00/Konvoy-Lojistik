# Demo verisi (`demo_seed.sql`)

İki **kurgusal** şirket; gerçek kişi/firma adı yoktur, e-postalar `.example` uzantılıdır.
Dosya `backend/scripts/build_demo_seed.py` ile üretilir (tutarlar `pricing.py`, irsaliye alanları
`note_snapshot.py` ile hesaplanır). **Elle düzenleme**; değiştirmek için betiği değiştirip yeniden üret.

## Yükleme

```bash
cd backend && source scripts/_env.sh
scripts/migrate.sh                                   # boş veritabanı + tüm tablolar
# seed'i yükle (sqlcmd ya da DBeaver'da dosyayı çalıştır):
docker exec -i konvoy-mssql /opt/mssql-tools18/bin/sqlcmd -C -I -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -d ftl -i /dev/stdin < ../database/seeds/demo_seed.sql
DEMO_PASSWORD='...' .venv/bin/python scripts/demo_users.py   # girişi aç (parola repoda yok)
```

* **Yalnızca boş veritabanına** yüklenir (dolu veritabanında `DEMO_SEED_REQUIRES_EMPTY_DATABASE` ile durur, hiçbir şey yazmaz). Tek transaction'dır: hata olursa yarım veri kalmaz.
* Tarihler **yükleme gününe göredir**; demo her zaman "taze" görünür. Sefer/fatura numaralarındaki `<yıl>` da yükleme yılıdır (uygulama yeni numarayı bu yılla üretir, ikisi tutarlı kalır).
* Kullanıcılar **pasif** ve kullanılamaz parolayla gelir; `scripts/demo_users.py` yalnızca `demo.*@*.example` hesaplarını açar.

## Hesaplar (parolayı `demo_users.py` çalıştırırken sen belirlersin)

| Şirket | Hesaplar |
|---|---|
| ANADOLU (Anadolu Çimento Nakliyat A.Ş.) | `demo.admin@`, `demo.operator@`, `demo.finance@`, `demo.dispatcher@`, `demo.viewer@anadolu.example` |
| EGE (Ege Lojistik Taşımacılık Ltd. Şti.) | `demo.admin@`, `demo.operator@ege.example` |

## Paket sınırları (demo)

ANADOLU: en çok 10 kullanıcı, 2 yönetici, AI açık. EGE: en çok 3 kullanıcı, 1 yönetici, **AI kapalı** (firma bazlı anahtarın gösterimi). Değiştirmek için `scripts/set_tenant_limits.py`.

## İçerdiği gerçek hayat durumları (ANADOLU)

| Durum | Nerede görülür |
|---|---|
| Koçanın bitmesine 4 numara kaldı; bitmiş eski koçan pasif | Koçan sayfası / pano uyarısı |
| Bozulan form (`SPOILED_FORM`) → yeni numarayla yeniden kesim | S-<yıl>-000016 |
| Yanlış veriyle iptal (`WRONG_DATA`) → yeniden kesim | S-<yıl>-000018 (27,460 ton) |
| Sefer iptal → irsaliye `JOB_CANCELLED` | S-<yıl>-000021 |
| "Kâğıt boş kaldı", aynı numara tekrar basıldı (`print_count` 2) | 2. ve 17. sefer |
| Fiyatsız teslim edilmiş sefer (faturaya girmez) | S-<yıl>-000014 |
| Asgari tonaj: 26 t basılı, 28 t faturalanır | S-<yıl>-000013 |
| Sefer başı sabit bedel (kiralık araç, taşeron şoförü) | S-<yıl>-000006, 000015 |
| Faturası iptal edilip yeniden kesilmiş (ters kayıt) | F-<yıl>-0002 → F-<yıl>-0003 |
| Taslak fatura irsaliyeleri tutuyor | F-<yıl>-0005 |
| Tevkifatsız müşteri (Kuzey Hazır Beton) | F-<yıl>-0004 |
| Avans, kısmi ödeme (çek), elden tahsilat, açılış bakiyesi | Cari ekstre |
| İptal edilen gider, farklı araca girilmiş yakıt, pasif araç/şoför/müşteri | Gider ve kart listeleri |

EGE küçüktür: iki aktif koçan (`E` kullanımda, `T` hiç kullanılmamış), 1 fatura, tenant izolasyonu gösterimi için.
