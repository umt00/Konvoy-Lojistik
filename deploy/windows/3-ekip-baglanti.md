# Konvoy ortak ortamına bağlanma (ekip arkadaşları için)

Sizin bilgisayarınıza **hiçbir şey kurmanız gerekmez** (Docker, kod yok). Yalnızca ZeroTier ve bir tarayıcı.

## Bir kez
1. **ZeroTier**'ı kurun: <https://www.zerotier.com/download/> (Windows / Mac / telefon).
2. ZeroTier simgesi → **Join Network** → Umut'un size verdiği **ağ numarasını** yazın.
3. Ağı kuran kişiye bildirin; sizi **onaylayınca** bağlantı kurulur (simge "ONLINE").

## Her gün
| Ne | Adres (ev sahibinin ZeroTier IP'si ile) |
|---|---|
| Giriş ekranı | `http://IP:5173` |
| API denemesi (Swagger) | `http://IP:8000/docs` |

## İlk giriş
1. Yöneticiniz size **davet e-postası** gönderir (gönderen: *Konvoy*). E-postadaki **Parolamı belirle** düğmesine tıklayın.
2. En az 10 karakterlik **kendi parolanızı** belirleyin (e-postanızı içermesin, "123456" gibi yaygın olmasın).
3. Giriş ekranında e-posta + parola → e-postanıza gelen **6 haneli kodu** yazın.
4. Parolayı unutursanız giriş ekranında **Parolamı unuttum**.

**Güvenlik:** 5 yanlış parola denemesinden sonra hesap 15 dakika kilitlenir (doğru parola da kabul edilmez). Kodu ve bağlantıyı kimseyle paylaşmayın.

Bu ortam ortaktır: girdiğiniz veriyi herkes görür ve **kim ne yaptı** kayıt altındadır.
