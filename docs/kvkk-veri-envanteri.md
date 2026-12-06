# Kişisel Veri Envanteri (KVKK) — Konvoy backend

> Durum: **taslak, canlıya geçmeden gözden geçirilecek** (karar: 2026-12-05). Hukuki görüş değildir;
> teknik envanterdir. Aydınlatma metni ve VERBİS kaydı bu belge esas alınarak hukukçuyla hazırlanır.
> Yönerge maddeleri: PRIV-01 (envanter), PRIV-02 (yurt dışı aktarım), PRIV-03 (log ve denetim maskeleme).

## 1. Kimin verisi, nerede

| Veri sahibi | Veri | Tablo / alan | Amaç | Koruma |
|---|---|---|---|---|
| Sistem kullanıcısı (çalışan) | Ad soyad, e-posta, rol | `users.full_name`, `email`, `role` | Giriş, yetki, denetim izi | Şirkete kilitli sorgu; parola Argon2 özeti (`password_hash`), düz parola hiçbir yerde yok |
| Sistem kullanıcısı | Son giriş zamanı | `users.last_login_at` | Güvenlik izleme | — |
| Sistem kullanıcısı | Giriş kodu, davet/sıfırlama anahtarı | `login_codes.code_hash`, `account_tokens.token_hash` | 2 adımlı giriş, hesap açma | Yalnız özet (HMAC) saklanır; anahtar adreste `#` sonrasında, sunucu loguna gitmez |
| Sistem kullanıcısı | IP adresi, işlem kaydı | `audit_log.ip`, `actor_email`, `actor_name` | Denetim izi (kim, ne zaman, ne yaptı) | Yalnız ekleme (append-only, trigger ile korunur); değişiklik alanlarında kimlik no maskeli |
| Sistem kullanıcısı | Hatalı giriş sayacı | `login_throttle.key_hash` | Parola deneme sınırı | E-posta/IP yalnız özet olarak; kayıtsız e-postalar hiç saklanmaz |
| Şoför | Ad soyad, telefon | `drivers.full_name`, `phone` | Sefer ataması, sevk irsaliyesi | Şirkete kilitli |
| Şoför | **T.C. kimlik no (özel dikkat)** | `drivers.identity_number` | Yasal kayıt (OQ-05) | **Yalnız yazılır**: API ham hâlini döndürmez, irsaliyeye basılmaz, loga ve yapay zekâya gitmez, denetim kaydında maskeli (`core/privacy.py`) |
| Müşteri / tedarikçi yetkilisi | Unvan, vergi no, adres, telefon, e-posta | `parties.*` | Fatura, irsaliye, cari hesap | Şirkete kilitli. Gerçek kişi (şahıs şirketi) olabilir: TCKN vergi no yerine geçebilir |
| Araç sahibi | Unvan, plaka | `vehicles.owner_title`, `plate_number` | Kiralık araç kaydı | Şirkete kilitli |
| Sevk / fatura belgeleri | Yukarıdakilerin belge anındaki kopyası | `transport_notes` (snapshot), `invoice_items` | Yasal belge (değiştirilemez) | Belge kesilince donar (trigger); şoför kimlik no snapshot'a hiç yazılmaz |
| Serbest metin | Adres, yük açıklaması, not | `transport_jobs.*`, `expenses.description`, `ledger_entries.description` | Operasyon | Kullanıcı kişisel veri yazabilir; uzunluk sınırlı |

## 2. Veri nereye gidiyor (aktarım)

| Alıcı | Ne gider | Ne zaman | Yurt dışı mı? | Durum |
|---|---|---|---|---|
| **Google (Gmail SMTP)** | Alıcının e-postası, adı, 6 haneli kod ya da davet/sıfırlama bağlantısı | Giriş, davet, parola sıfırlama | **Evet** | **Karar: şimdilik Gmail ile devam; canlıdan önce gözden geçirilecek.** Seçenek: şirket alan adlı, yurt içi/AB e-posta hizmeti (yalnız SMTP ayarı değişir) |
| Yapay zekâ hizmeti (Anthropic) | "Metinden doldur"a yapıştırılan sevk metni | Yalnız `LLM_API_KEY` tanımlıysa | **Evet** | **Şu an kapalı** (anahtar boş: yalnız yerel kural tabanlı ayrıştırma, veri dışarı çıkmaz). Açılmadan önce aynı değerlendirme yapılmalı |
| Yedek dosyası | Tüm veritabanı | `deploy/backup.sh` | Sunucunun yerine bağlı | Sunucu kurulumunda (adım I) yedeğin nerede, şifreli mi saklanacağı belirlenecek |

## 3. Saklama süresi

| Veri | Bugün | Öneri (canlıdan önce karar) |
|---|---|---|
| Belgeler, cari, fatura | Silinmez (yasal saklama: VUK 5 yıl + TTK 10 yıl) | Aynı |
| Denetim kaydı | Silinmez (append-only) | Süre belirlenmeli (ör. 2 yıl), arşivleme betiği |
| Kullanılmış/süresi dolmuş giriş kodu ve bağlantı anahtarları | **30 gün sonra silinir** (`scripts/purge_expired_tokens.py`, sunucuda günlük; `deploy/README.md` §4). Kabul edilmemiş davet, kullanıcının durumunu belirlediği için kalır | Aynı (sunucu kurulumunda zamanlanacak) |
| Hatalı giriş sayaçları | Süresi dolan otomatik temizlenir | Aynı |
| Pasif kullanıcı / şoför | Silinmez (belgelerde adı geçer) | Belgeye bağlı olmayan alanların anonimleştirilmesi değerlendirilmeli |

## 4. Canlıya geçmeden gözden geçirilecekler

1. Gmail (yurt dışı aktarım) mı, yurt içi/AB e-posta hizmeti mi? Gmail kalırsa aydınlatma metninde ve açık rıza/aktarım dayanağında belirtilmeli.
2. Yapay zekâ özelliği açılacak mı? Açılacaksa aynı aktarım değerlendirmesi.
3. Saklama süreleri (bölüm 3). Kod/anahtar temizliği yazıldı; sunucuda zamanlanması adım I'da.
4. Çalışanlar ve şoförler için aydınlatma metni; VERBİS kaydı gerekip gerekmediği.
5. Yedeklerin saklandığı yer ve şifrelenmesi (adım I).
