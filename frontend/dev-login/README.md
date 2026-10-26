# Geçici giriş ekranı (geliştirme şablonu)

2 adımlı doğrulamayı (e-posta + parola, sonra e-postaya gelen kod) **tarayıcıda** denemek için ilkel bir ekran.
Derleme gerektirmez: düz HTML + JavaScript. **Gerçek ön yüz (React + Vite, ADR-11) bunun yerini alacak**;
bu klasör yalnızca "akış şöyle görünür" şablonudur.

## Çalıştırma
```bash
backend/scripts/dev.sh                 # 1. terminal: API   -> http://localhost:8000
frontend/dev-login/serve.sh            # 2. terminal: ekran -> http://localhost:5173
```
Adresi **`localhost`** ile aç (`127.0.0.1` değil): backend'in CORS izni (`CORS_ORIGINS` in `.env`) tam olarak
`http://localhost:5173` içindir. Farklı backend adresi için `?api=http://localhost:8001` (yalnızca yerel adresler).

## Akış
1. E-posta + parola → **Devam**. Parola doğruysa kod e-postana gider.
2. 6 haneli kodu gir → **Doğrula ve gir**. Kod gelmezse **Tekrar gönder** (60 sn bekleme).
3. Giriş tamamlanınca ad/rol görünür; **Sunucuya sor** `/auth/me`'yi çağırır, **Token'ı kopyala** Swagger için.

## Dosyalar
| Dosya | Görev |
|---|---|
| `index.html` | Sayfa ve stil (açık/koyu tema) |
| `api.js` | API istemcisi. Ekrandan bağımsız, React'e olduğu gibi taşınabilir |
| `app.js` | Ekranın davranışı (adımlar, geri sayım, hata mesajları) |
| `test/` | `cd frontend/dev-login && node --test` (tarayıcı ve backend gerekmez) |

## Bilinen sınırlar (şablon olduğu için)
* Oturum yalnızca **bellekte**: sayfayı yenileyince çıkış olur. Token saklama yöntemi gerçek ön yüzde tasarlanmalı.
* **Tekrar gönder** doğrulama biletinin süresini (10 dk) uzatmaz; süre dolunca yeniden giriş gerekir.
* Parola sıfırlama, "beni hatırla", çok dilli metin yok. Hata mesajları sunucudan Türkçe gelir.
