# Olay Müdahale Planı (yönerge PROC-04)

> Kimin için: sistemi işleten kişi (ilk sürümde biz). Panik anında baştan sona okunacak kadar kısa tutuldu.
> Komutlar sunucuda, repo kökünden çalıştırılır. `deploy/dc.sh ...` = Docker ortamı.
> Canlıda (APP_ENV=prod) yazan betikler onay ister: `evet` yazın ya da `--yes` ekleyin.

## 0. Her olayda ilk 15 dakika

1. **Sakin ol, kaydet.** Ne gördün, saat kaçta, kim haber verdi? Bir dosyaya yaz (sonra rapor olacak).
2. **Kanıtı koru.** Logları kaydet, silme: `deploy/dc.sh logs --no-color api > olay-$(date +%F-%H%M).log`
3. **Yayılmayı durdur** (aşağıdaki senaryoya göre: oturum düşür, hesabı kapat, anahtar değiştir).
4. **Etkiyi bul.** Denetim kaydı kim, ne zaman, neyi değiştirdi gösterir (yönetici: `GET /api/v1/audit-log`;
   filtreler: `actor_user_id`, `entity_type`, `action`, `since`, `until`). Her satırda `ip` ve `request_id` var;
   `request_id` ile aynı isteğin log satırları bulunur.
5. **Kişisel veri etkilendiyse** saat işlemeye başlar: bkz. §7 (KVKK 72 saat).

## 1. Bir kullanıcı hesabı ele geçirildi (parolası çalındı, cihazı kayboldu)

| Adım | Komut / işlem |
|---|---|
| Açık oturumlarını hemen düşür | `deploy/dc.sh run --rm --no-deps api python scripts/revoke_sessions.py --email kisi@firma.com` |
| Hesabı kapat (yönetici, ekrandan ya da API) | `POST /api/v1/users/{id}/deactivate` (oturumlar da düşer) |
| Ne yaptığını incele | denetim kaydı: `actor_user_id={id}`, olaydan önceki/sonraki saatler |
| Geri aç | kişi güvendeyse `POST /api/v1/users/{id}/activate`, sonra "şifremi unuttum" ile yeni parola |

Not: 2 adımlı giriş açıksa saldırganın kişinin e-postasına da erişimi olmalı. E-posta hesabı da ele geçirildiyse
önce o kurtarılmalı.

## 2. Bir şirketin tüm hesapları şüpheli / şirketle sözleşme bitti

```
deploy/dc.sh run --rm --no-deps api python scripts/set_tenant_limits.py --code ACME --deactivate
deploy/dc.sh run --rm --no-deps api python scripts/set_tenant_limits.py --code ACME --show
```
`--deactivate` şirketi kapatır: kimse giriş yapamaz ve **açık oturumların hepsi hemen düşer**. Diğer
şirketler etkilenmez; işlem denetim kaydına yazılır (`TENANT_DEACTIVATED`). Yeniden açmak:
`--activate` (kullanıcılar yeniden giriş yapar; eski oturumlar geri gelmez). Veri silinmez.

## 3. JWT_SECRET (token imzalama anahtarı) sızdı

Sızan anahtarla herkes istediği kişi adına token üretebilir: **en acil olay**.
1. Yeni anahtar üret: `openssl rand -hex 32`
2. `deploy/.env.shared` içinde `JWT_SECRET=` satırını değiştir.
3. API'yi yeniden başlat: `deploy/dc.sh up -d api`. Eski anahtarla imzalı bütün token'lar geçersiz olur.
4. Ek güvence: `revoke_sessions.py --all-tenants --yes` (herkes yeniden giriş yapar).
5. Anahtarın nereden sızdığını bul (paylaşılan dosya, ekran görüntüsü, sohbet, yedek).

## 4. Veritabanı parolası ya da SMTP (Gmail uygulama şifresi) sızdı

- **Veritabanı (`APP_DB_PASSWORD` / `MSSQL_SA_PASSWORD`):** veritabanı portu dışarı kapalıdır (yalnız Docker iç ağı),
  yine de değiştir: parolayı SQL Server'da değiştir, `.env.shared`'a yaz, `deploy/dc.sh up -d`.
- **SMTP:** Google hesabında o uygulama şifresini sil (Hesap → Güvenlik → Uygulama şifreleri), yenisini üret,
  `deploy/setup-mail.sh` ile kaydet, `deploy/dc.sh up -d api`. Gönderilmiş e-postaları Gmail "Gönderilmiş"te incele.

## 5. Veri silindi ya da bozuldu (hata, yanlış komut, kötü niyet)

1. Önce **durdur**: kimse yazmasın (gerekirse `deploy/dc.sh stop api`).
2. Ne kayboldu? Denetim kaydı + son yedeğin tarihi.
3. **Şimdiki hâlin de yedeğini al** (geri dönüş yolu kalsın): `deploy/backup.sh`
4. Geri yükle: `deploy/restore.sh <yedek.bak>` (yedekten sonraki her şey kaybolur: kullanıcılara söyle).
5. Sağlık: `curl http://localhost:8000/health` → `"database":"ok"`.

## 6. Bir şirket başka şirketin verisini gördü (en ağır olay)

1. Kanıtı al: ekran görüntüsü, saat, kullanıcı, adres. İlgili `request_id`'yi bul.
2. Gerekirse API'yi durdur (`deploy/dc.sh stop api`): gizlilik sürekliliğinden önemlidir.
3. Loglardan ve denetim kaydından o isteği izle; hangi uç, hangi sorgu?
4. Düzeltme + **o durumu yeniden üreten test** yazılmadan API tekrar açılmaz.
5. Bu her zaman kişisel veri ihlalidir: §7.

Not: veritabanında ikinci bir duvar var (RLS, §9). Böyle bir olay iki duvarın birden aşıldığını
gösterir; en olası yerler sistem kapsamı açan iki arama (`LoginLookupRepository`,
`AccountTokenLookupRepository`) ve betiklerdir.

## 7. Kişisel veri ihlali: KVKK bildirimi

- Kişisel Verileri Koruma Kurulu'na ihlalin öğrenilmesinden itibaren **en geç 72 saat** içinde bildirim
  yapılır (Kurul'un 2019/10 sayılı kararı); etkilenen kişilere de makul en kısa sürede bilgi verilir.
- Bildirime girecekler: ne oldu, ne zaman, hangi veri ve kaç kişi, alınan önlemler, irtibat kişisi.
- Kaynak bilgi: `docs/kvkk-veri-envanteri.md` (hangi veri nerede). Hukukçuyla birlikte yürütülür.

## 8. Olaydan sonra (en geç 1 hafta)

Kısa rapor: ne oldu, nasıl fark edildi, ne kadar sürdü, neyi düzelttik, **tekrarını engelleyen değişiklik**
(test, ayar, süreç). Bu plan eksik çıktıysa güncellenir.

## 9. Veritabanı şirket duvarı (RLS) sorun çıkarırsa

Her bağlantı "hangi şirket adına" etiketiyle çalışır; etiketsiz bağlantı şirket tablolarında **hiçbir
satır görmez**. Belirti: uygulama ya da bir betik beklenmedik biçimde boş liste, "bulunamadı" ya da
`33504` (block predicate) hatası veriyor.

- **Elle sorgu (SSMS / sqlcmd)** önce kapsam açmalı, yoksa her tablo boş görünür:
  `EXEC sys.sp_set_session_context N'konvoy_scope', N'system';` (tüm şirketler) ya da
  `EXEC sys.sp_set_session_context N'tenant_id', 7;` (yalnız 7 numaralı şirket).
- **Acil kapatma** (uygulama çalışmıyor, sebep RLS):
  `ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = OFF);`
  Uygulamanın kendi şirket filtresi çalışmaya devam eder; yalnız ikinci duvar kalkar. Sebep
  düzeltilip test yazılınca `STATE = ON` ile yeniden açılır. Kapalı kaldığı süre olay raporuna yazılır.

## Tatbikat

Yılda en az bir kez, test ortamında: §1 (oturum düşür) ve §5 (yedekten geri yükle) baştan sona denenir, süre
ölçülür. Geri yükleme provası sunucu kurulumunda (adım I) ilk kez yapılacak.
