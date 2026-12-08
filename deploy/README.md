# Ortak ortam (herkes aynı veritabanı ve API)

Ekibin hepsinin **aynı verilerle** çalışması için tek bir sunucu (veritabanı + API + ekran) kurulur. Şimdilik bir
takım arkadaşının bilgisayarında, ileride kiralık bir sunucuda; **aynı dosyalar, aynı komutlar**.

```mermaid
flowchart LR
  subgraph Ev["Ev sahibi bilgisayar (ileride VPS)  ·  docker compose"]
    WEB[web<br/>ekran] --- API[api<br/>FastAPI]
    API -->|ftl_app: KISITLI hesap| DB[(db<br/>SQL Server<br/>portu dışarı KAPALI)]
    MIG[migrate<br/>açılışta bir kez] -->|sa| DB
  end
  E[Ekip: tarayıcı / Swagger] -->|VPN içinden| WEB
  E -->|VPN içinden| API
```

**Güvenlik ilkeleri:** veritabanı ağa açılmaz · uygulama `sa` ile değil kısıtlı hesapla bağlanır (tablo silemez,
şemayı değiştiremez) · API ve ekran varsayılan olarak yalnızca o bilgisayardan erişilir; ekibe **VPN adresiyle**
açılır, `0.0.0.0` ile değil.

---

> **Windows ev sahibi mi?** Hazır kurulum paketi: [windows/KURULUM.md](windows/KURULUM.md) (komutları çalıştırmak yeter, kod/ayar
> düzenlemek gerekmez). Ekibin bağlanma rehberi: [windows/3-ekip-baglanti.md](windows/3-ekip-baglanti.md).

## 1. Ev sahibi bilgisayarı kurma (bir kez, ~10 dk)

Gerekenler: **Docker Desktop** (açık ve oturum açılışında başlayacak şekilde), `git`, `python3`, `openssl`.

```bash
git clone https://github.com/umt00/Konvoy.git && cd Konvoy
deploy/init.sh              # gizli ayarları RASTGELE üretir -> deploy/.env.shared (repoya girmez)
deploy/setup-mail.sh        # 2 adımlı doğrulama e-postası (Gmail adresi + uygulama şifresi sorar)
deploy/dc.sh up -d --build  # veritabanı + migration + API + ekran
deploy/dc.sh ps -a          # beklenen: api "healthy", migrate "Exited (0)", db "healthy", web "Up"
```

İlk yönetici hesabı (soruları sorar; parolayı sen belirlersin):
```bash
deploy/dc.sh run --rm --no-deps api python scripts/create_admin.py
```

Sağlık: `curl http://localhost:8000/health` → `{"success":true,...,"database":"ok"}` (hazırlık: veritabanı dahil).
`/health/live` yalnızca sürecin ayakta olduğunu söyler, veritabanına gitmez (yeniden başlatma kararı için).
Bilgisayar uyumasın: macOS'ta `caffeinate -s` (ya da Enerji ayarlarından uykuyu kapat), Windows'ta güç planı "uyumasın".

> **Apple Silicon (M1/M2/M3) Mac ev sahibi olursa:** SQL Server Rosetta ile taklit edilir; çalışır ama eşzamanlılık
> testleri (AT-03/04) resmi sonuç sayılmaz (OQ-10). Mümkünse Intel/Windows/Linux bir bilgisayar tercih edin.

## 2. Ekibi bağlama (VPN)

Ev ağındaki bilgisayara internetten doğrudan erişilmez; bu iyi bir şey. Ekip bir **VPN** ile aynı sanal ağa girer.
Ücretsiz seçenekler: **ZeroTier** (~25 cihaza kadar) ya da **Tailscale** (ücretsiz planda kullanıcı sınırı olabilir:
kurmadan önce güncel sınırı kontrol edin). Herkes uygulamayı kurup aynı ağa katılır; ev sahibi bilgisayarın **VPN adresini**
(örn. `10.147.17.5`) not alır.

`deploy/.env.shared` içinde şunları değiştirin (örnek adres yerine kendi VPN adresiniz):
```
API_BIND=10.147.17.5
WEB_BIND=10.147.17.5
CORS_ORIGINS=http://10.147.17.5:5173
APP_PUBLIC_URL=http://10.147.17.5:5173
```
Sonra `deploy/dc.sh up -d`. Ekip şu adreslerden girer:

| Ne | Adres |
|---|---|
| Giriş ekranı | `http://10.147.17.5:5173` |
| Swagger (API denemesi) | `http://10.147.17.5:8000/docs` |

**Hesap açma:** ilk yönetici için yukarıdaki `create_admin.py` komutu ("parolayı kim belirlesin?" sorusuna *davet* de
seçilebilir). Sonrasında yönetici diğer çalışanları **davetle** açar (`POST /users`, Swagger'dan): kişiye e-postayla
bağlantı gider, kendi parolasını belirler. Bağlantı `APP_PUBLIC_URL` adresiyle kurulur: `.env.shared` içinde **ekibin
ekranı açtığı adresle birebir aynı** olmalı (örn. `APP_PUBLIC_URL=http://10.147.17.5:5173`; canlıda `https://...`).

> **Canlıda (APP_ENV=prod) onay:** `create_admin.py`, `provision_tenant.py` ve `set_tenant_limits.py` yazmadan önce hedef veritabanını
> gösterip onay ister: terminalde `evet` yazın ya da komuta `--yes` ekleyin (otomasyonda `--yes` şart). `demo_users.py` canlıda hiç çalışmaz.

## 3. Günlük işler

| İş | Komut |
|---|---|
| Güncelleme (yeni kod geldi) | `git pull && deploy/dc.sh up -d --build` (migration'lar kendiliğinden uygulanır) |
| Günlükleri izle | `deploy/dc.sh logs -f api` |
| Durdur (veri KALIR) | `deploy/dc.sh down` |
| Her şeyi sil (**VERİYİ SİLER**) | `deploy/dc.sh down -v` |
| Veritabanına bak | `deploy/dc.sh exec db bash -c '/opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -d ftl'` |

Veritabanı portu dışarı kapalıdır. Uzaktan bir arayüzle (DBeaver vb.) bakmak gerekirse veritabanını ağa açmak yerine
ev sahibine SSH tüneli/VPN üzerinden `exec` ile bağlanın ya da geçici olarak kendi bilgisayarınızda yerel ortamı kullanın.

## 4. Yedek ve geri yükleme

```bash
deploy/backup.sh                                   # deploy/backups/ftl-TARİH.bak (doğrulanmış, izin 600)
deploy/restore.sh deploy/backups/ftl-TARİH.bak     # MEVCUT VERİNİN ÜZERİNE YAZAR, "EVET" ister
```
* **Yedeği BAŞKA bir yere de kopyalayın** (bulut sürücü, harici disk, başka bilgisayar). Aynı diskte tek kopya yedek sayılmaz.
* `restore.sh` güvenlidir: yedeği **önce doğrular** (bozuksa hiçbir şeye dokunmaz); hata olsa da veritabanını çok
  kullanıcılı kipe geri alır ve API'yi yeniden başlatır.
* Günlük otomatik yedek (macOS/Linux `crontab -e`, her gece 03:30): `30 3 * * * cd /yol/Konvoy && deploy/backup.sh >> deploy/backups/cron.log 2>&1`
* Günlük temizlik (KVKK saklama süresi; her gece 04:00): 30 günden eski, işi bitmiş giriş kodlarını ve
  davet/sıfırlama bağlantılarını siler (kabul edilmemiş davetlere dokunmaz):
  `0 4 * * * cd /yol/Konvoy && deploy/dc.sh run --rm --no-deps api python scripts/purge_expired_tokens.py --yes >> deploy/backups/cron.log 2>&1`
  Önce ne gideceğini görmek için: `... scripts/purge_expired_tokens.py --dry-run`.
* Gece mutabakat kontrolü (her gece 04:15): hız için saklanan iki bilginin (seferin "faturalandı mı"
  durumu, irsaliyenin baskı sayısı) kaynağıyla tutarlı olduğunu denetler. Hiçbir şeyi değiştirmez;
  sapma varsa log'a `SAPMA` yazar ve 1 ile çıkar (log'u izleyin):
  `15 4 * * * cd /yol/Konvoy && deploy/dc.sh run --rm --no-deps api python scripts/check_derived_drift.py >> deploy/backups/cron.log 2>&1`

## 5. Kiralık sunucuya (VPS) taşıma: 6 adım

1. **Sunucu:** Ubuntu 24.04, en az **4 GB RAM**, x86_64 tercih. Alan adınızın DNS **A kaydı** sunucunun IP'sini göstersin.
2. **Docker kur ve güvenlik duvarını kapat:** `curl -fsSL https://get.docker.com | sh`; yalnızca 22, 80, 443 açık (`ufw allow 22,80,443/tcp && ufw enable`).
3. **Kodu getir:** `git clone ... && cd Konvoy`.
4. **Ayarı taşı:** eski bilgisayardaki `deploy/.env.shared` dosyasını `scp` ile `deploy/.env.shared` olarak kopyalayın (aynı gizli
   değerler) ve şunları değiştirin:
   ```
   APP_ENV=prod              # Swagger kapanır, 2 adımlı doğrulama zorunlu olur
   MSSQL_PID=Express         # Developer sürümü canlıda KULLANILMAZ (lisans); Express ücretsiz, 10 GB sınırı
   SITE_ADDRESS=konvoy.ornek.com
   API_BIND=127.0.0.1        # api ve ekran dışarı AÇILMAZ, her şey Caddy'den geçer
   WEB_BIND=127.0.0.1
   CORS_ORIGINS=https://konvoy.ornek.com
   APP_PUBLIC_URL=https://konvoy.ornek.com   # davet/sıfırlama bağlantıları bununla kurulur
   ```
5. **Veriyi taşı:** sunucuda `deploy/dc.sh up -d --build`. Eski bilgisayarda `deploy/backup.sh`, dosyayı sunucuya `scp`, sunucuda
   `deploy/restore.sh yedek.bak`.
6. **HTTPS'i aç:** `deploy/dc.sh --profile proxy up -d`. Caddy sertifikayı kendisi alır. `https://konvoy.ornek.com/docs` ve `/health` ile dene;
   sonra eski bilgisayardaki ortamı durdur (`deploy/dc.sh down`).

> **Parola deneme sınırı vardır (OQ-21):** bir e-posta için 5, bir IP için 30 hatalı parola / 15 dk → 15 dk kilit (doğru parola da
> reddedilir). IP, Caddy'nin yazdığı gerçek istemci adresidir (Caddy sabit IP'de çalışır, API yalnızca ona güvenir; ayar gerekmez). Parola sıfırlama kilidi kaldırır. Ayarlar: `LOGIN_MAX_FAILURES`, `LOGIN_IP_MAX_FAILURES`, `LOGIN_WINDOW_MINUTES`,
> `LOGIN_LOCK_MINUTES`. Canlıda kodlar için kişisel Gmail yerine kendi alan adınla bir e-posta hizmeti kullanın
> (yalnızca `setup-mail.sh`/`.env.shared` değişir).

## 6. Testler ortak veride çalışmaz

Otomatik testler gerçek veritabanına şirket/kullanıcı yazar. Bu yüzden **ayrı bir test veritabanı** kullanılır:
`TEST_DATABASE_URL` (`.../ftl_test`). Sunucu bu bilgisayar değilse ve veritabanı adı `_test` ile bitmiyorsa testler
**reddedilir** (ortak veri korunur). Ayrıntı: `backend/README.md`.

## 7. Sorun giderme

| Belirti | Neden / çözüm |
|---|---|
| `dc.sh`: "deploy/.env.shared yok" | Önce `deploy/init.sh` |
| `db` sürekli yeniden başlıyor | SQL Server parola kuralı ya da bellek: `deploy/dc.sh logs db`; `DB_OWNER_PASSWORD` büyük+küçük harf, rakam, sembol içermeli (init.sh böyle üretir); Docker'a en az 4 GB bellek verin |
| `migrate` hata verip çıkıyor | `deploy/dc.sh logs migrate`; genelde veritabanı henüz hazır değildi ya da migration dosyası değişmiş (checksum) |
| `api` "unhealthy" | `deploy/dc.sh logs api`; `.env.shared`'da `MFA_ENABLED=true` iken SMTP boşsa uygulama açılmaz → `deploy/setup-mail.sh` |
| Ekip ekrana giriyor ama "Sunucuya ulaşılamadı" | `CORS_ORIGINS` ekibin girdiği adresle birebir aynı olmalı; `API_BIND` VPN adresi olmalı |
| Giriş "kod gelmedi" | Gmail'in spam klasörü; `deploy/setup-mail.sh` ile ayarı yeniden dene |
| Port zaten kullanımda | `API_PORT` / `WEB_PORT` değiştirin (`.env.shared`) |
| Aynı bilgisayarda yerel geliştirme + ortak ortam | Birbirine karışmaz: yerel ortam `konvoy`, bu ortam `konvoy-shared` proje adıyla çalışır; yalnızca portlar çakışırsa `API_PORT/WEB_PORT` değiştirin |
