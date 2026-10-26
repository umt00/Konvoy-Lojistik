# Backend (FastAPI)

Python 3.12 · FastAPI · SQLAlchemy 2.0 (senkron) · pyodbc · PyJWT · Argon2.
Kurallar: [docs/PROJECT_SOURCE.md](../docs/PROJECT_SOURCE.md). Veritabanı kurulumu: [database/README.md](../database/README.md).

## Yerelde çalıştırma ve Swagger

Önce veritabanı ayakta ve migration'lar uygulanmış olmalı ([database/README.md](../database/README.md)).

```bash
cd backend

# 1) .env dosyanda (repo kökü) şunlar olmalı. .env.example'a bak; JWT_SECRET'ı kendin üret:
#      DATABASE_URL=...   APP_ENV=local   JWT_SECRET=$(openssl rand -hex 32)

# 2) İlk kullanıcıyı oluştur (parolayı sorar, ekranda görünmez, en az 10 karakter):
source scripts/_env.sh && .venv/bin/python scripts/create_admin.py --email siz@sirketiniz.com

# 3) Sunucuyu başlat:
scripts/dev.sh                 # http://localhost:8000/docs
```

### Swagger'da giriş yapma (adım adım)
1. Tarayıcıda **http://localhost:8000/docs** adresini aç.
2. **`POST /api/v1/auth/login`** satırına tıkla, **Try it out** de.
3. Gövdeye e-postanı ve parolanı yaz, **Execute** de. Yanıtta `data.access_token` değeri gelir.
4. O uzun `access_token` metnini (tırnaksız) kopyala.
5. Sayfanın sağ üstündeki **Authorize** düğmesine tıkla, kutuya yapıştır, **Authorize** de, kapat.
6. **`GET /api/v1/auth/me`** → **Try it out** → **Execute**. Kendi bilgin dönüyorsa giriş çalışıyor.

Token 8 saat geçerlidir. Sayfayı yenilesen de Swagger token'ı hatırlar. Süresi dolunca 3. adımdan tekrar al.

## Testler

```bash
scripts/test.sh tests/unit         # veritabanı gerekmez
scripts/test.sh                    # hepsi; entegrasyon testleri gerçek SQL Server ister, ulaşılamazsa ATLANIR
```

Kalite kapısı (PR'dan önce): `uv run ruff check`, `uv run mypy`, `scripts/test.sh`.
macOS'ta `uv` komutu `.python-version` (3.12) pyenv'de kurulu değilse hata verir: `pyenv install 3.12`.

## Mimari (ADR-06)

```
api/  ->  services/  ->  repositories/  ->  models/        core/ ve schemas/ yan katmanlar
```

| Klasör | Görev |
|---|---|
| `app/api` | İnce uç noktalar; iş kuralı yok. `deps.py`: kimlik doğrulama bağımlılıkları |
| `app/services` | İş kuralları ve transaction sınırı (`with session.begin():`) |
| `app/repositories` | Veri erişimi; `TenantRepository` her sorguya `tenant_id` ekler |
| `app/models` | Veritabanı şemasına ELLE eşli ORM (`relationship` yok, OQ-13) |
| `app/schemas` | İstek/yanıt şemaları (Swagger bunlardan üretilir) |
| `app/core` | Ayarlar, güvenlik (JWT/parola), hata yönetimi, yanıt zarfı, veritabanı bağlantısı |

Her yanıt aynı zarfı kullanır: `{ success, data, error, meta{request_id} }`. Hata kodları sabittir
(`app/core/errors.py`, PROJECT_SOURCE §9.3).

## Giriş sistemi nasıl çalışır

```
POST /auth/login  ->  parolayı doğrula  ->  JWT üret (kim, hangi şirket, rol, süre)
her istek         ->  JWT'yi doğrula  ->  kullanıcıyı veritabanıyla TEKRAR doğrula  ->  RequestContext
```

* Token yalnızca HS256, 8 saat. İçinde: `sub` (kullanıcı), `tid` (şirket), `role`, `amr` (giriş yöntemi), `iat`, `exp`.
* Her istekte kullanıcı veritabanından okunur: pasife alınan kullanıcı/şirket ya da değişen rol token'ı geçersiz kılar.
* Başarısız girişte (e-posta yok, parola yanlış, hesap pasif) hep aynı `401` ve aynı mesaj döner; yanıt süresi de eşitlenir.
* Başka şirketin kaydı için `404` döner (varlığı sızdırılmaz). `tenant_id` yalnızca token'dan gelir.
* Yeni korumalı router: `APIRouter(dependencies=[Depends(get_current_context)])`. Rol sınırı: `Depends(require_roles(Role.ADMIN))`.

### `JWT_SECRET` güvenliği
* Rastgele ve en az 32 karakter; yer tutucuyla uygulama **açılmaz**. Üretmek için: `openssl rand -hex 32`.
* Yalnızca `.env` (gitignore'da) ya da prod'da ortam değişkeni/secret yöneticisi. Repoya, log'a, sohbete, ekran görüntüsüne girmez.
* Kodda `SecretStr`: yazdırılsa bile `**********` görünür. Testler her çalışmada rastgele geçici anahtar kullanır.
* Sızdığından şüphelenirsen değiştir; mevcut tüm token'lar anında geçersiz olur (herkes yeniden giriş yapar).

## E-posta koduyla (OTP) giriş nasıl eklenir

Altyapı HAZIR; yalnızca yeni parçalar eklenir, mevcut kod değişmez (OQ-22):

1. **Migration** (`007_...`): kod özeti (hash), son kullanma, deneme sayısı, kullanıldı mı. Kodu düz saklama.
2. **`AuthMethod.OTP = "otp"`** ekle (`app/services/auth_service.py`).
3. **`AuthService.login_with_otp(email, code)`**: kodu doğrula, sayacı artır, süresi/denemeyi kontrol et, başarılıysa `AuthenticatedUser` üret ve **aynı `issue_token(user, AuthMethod.OTP)`** fonksiyonunu çağır. Token'a `amr: ["otp"]` yazılır.
4. **Uç noktalar**: `POST /auth/otp/request` (kod üret + e-posta gönder), `POST /auth/otp/verify` (kod → token). Yanıt biçimi `/auth/login` ile aynı (`LoginData`).
5. **Mail servisi** ekle (SMTP/sağlayıcı ayarı `.env`'den) ve **deneme sınırı** (OQ-21) olmadan canlıya çıkma.

Swagger'da bu da aynı şekilde çalışır: token alınır, **Authorize**'a yapıştırılır.

## Bilinen eksikler (unutulmasın)

* **Giriş deneme sınırı yok (OQ-21):** brute-force koruması canlıya/ortak sunucuya çıkmadan önce eklenecek.
* **OTP girişi henüz yok (OQ-22):** altyapı hazır, özellik ayrı kararla eklenecek.
* Yenileme token'ı yok (ADR-09, MVP): token bitince yeniden giriş.
* Uygulama veritabanına `sa` ile bağlanıyor; canlıdan önce kısıtlı hesap (`007`).
