# Konvoy ortak ortam: Windows kurulum rehberi

Bu bilgisayar ekibin **ortak sunucusu** olacak: veritabanı, API ve giriş ekranı burada çalışır; ekip tarayıcıdan bağlanır.
**Kod ya da ayar dosyası düzenlemeniz gerekmez**, yalnızca aşağıdaki komutları sırayla çalıştırın. Süre: ~30-45 dk (1-2 yeniden başlatma).

> Not: Bu rehber Windows'ta henüz **denenmedi** (hazırlayan Mac kullanıyor). Bir adım beklenmedik hata verirse ekran görüntüsünü
> gönderin; birlikte çözüp rehberi güncelleriz.

**Gerekenler:** Windows 10 (22H2) ya da Windows 11 · en az **8 GB RAM** (16 önerilir) · 30 GB boş disk · bilgisayarın **sürekli
açık ve internete bağlı** kalabilmesi · bir **Gmail hesabı** (Konvoy adına e-posta gönderecek) · size gelen **ZeroTier ağ numarası**.

---

## 1. Hazırlık betiği (yönetici PowerShell)

1. Bu klasördeki **`1-hazirlik.ps1`** dosyasını masaüstüne kopyalayın.
2. Başlat menüsüne `PowerShell` yazın → **sağ tık → Yönetici olarak çalıştır**.
3. Şunları yapıştırıp Enter'a basın (dosyanın bulunduğu klasöre göre yolu düzeltin):
   ```powershell
   cd $HOME\Desktop
   Set-ExecutionPolicy -Scope Process Bypass -Force
   .\1-hazirlik.ps1
   ```
4. Betik **WSL2 + Ubuntu** kurup "bilgisayarı yeniden başlatın" derse yeniden başlatın. Sonra Başlat menüsünden **Ubuntu**'yu açın,
   bir **kullanıcı adı ve parola** belirleyin (aklınızda kalsın). Ardından PowerShell'de **yukarıdaki 3. adımdaki üç komutu bir kez daha** çalıştırın (betik kaldığı yerden devam eder).
5. Betik ayrıca **Docker Desktop** ve **ZeroTier** kurar, uykuyu kapatır, güvenlik duvarına yalnızca ZeroTier ağından gelen bağlantıya izin verir.

## 2. ZeroTier ağına katılın

1. Sağ alttaki (gizli simgeler) **ZeroTier** simgesi → **Join Network...** → size verilen **ağ numarasını** (16 karakter) yazın.
2. Ağı kuran kişi ZeroTier sayfasında bilgisayarınızı **onaylayana** (Auth ✓) kadar bekleyin. Birkaç saniye sonra bir IP adresi
   (örn. `10.147.17.5`) görünür. Bu adresi not edin.
3. Güvenlik duvarı kuralı için `1-hazirlik.ps1` betiğini **bir kez daha** çalıştırın (artık ZeroTier bağdaştırıcısı var).

## 3. Docker Desktop ayarları (elle, 1 dakika)

Docker Desktop'ı açın (ilk açılışta şartları kabul edin, hesap açmanız gerekmez, "Skip" deyin):
- **Settings → General →** *Start Docker Desktop when you sign in* **AÇIK**.
- **Settings → Resources → WSL integration →** *Ubuntu* **AÇIK** → *Apply & restart*.
- Sol altta **Engine running** (yeşil) görünene kadar bekleyin.

## 4. Konvoy'u indirin (Ubuntu penceresi)

Başlat menüsünden **Ubuntu**'yu açın ve yapıştırın:
```bash
sudo apt-get update && sudo apt-get install -y git openssl python3 curl
cd ~
git clone https://github.com/umt00/Konvoy.git
cd Konvoy
```
Depo özelse GitHub sizden kullanıcı adı ve **kişisel erişim jetonu** (parola yerine; GitHub → Settings → Developer settings → Personal access
tokens) ister. Önce Umut sizi depoya **Collaborator** olarak eklemeli.

> Klasörü `C:` diskinde **değil**, Ubuntu içinde (`~`, yani `/home/...`) tutun; aksi halde çok yavaş çalışır ve betik uyarı verir.

## 5. Kurulum betiği

Aynı Ubuntu penceresinde:
```bash
deploy/windows/2-kur.sh
```
Betik sırayla şunları yapar ve gerektiğinde sorar:
1. Docker'ı denetler.
2. Gizli parolaları **kendisi** üretir (siz bilmezsiniz, bilmeniz gerekmez).
3. ZeroTier adresinizi bulur ve ayar dosyasına yazar (bulamazsa 2. adımda not ettiğiniz IP'yi sorar).
4. **Gmail adresini** ve **uygulama şifresini** sorar (Umut'tan alın; ekranda görünmez) ve bir test e-postası gönderir.
5. Sistemi başlatır (ilk seferde 5-10 dk; internetten imaj indirir).
6. **Şirket kodu, unvanı ve ilk yönetici e-postasını** sorar; yöneticiye davet e-postası gider.

Bitince ekranda giriş adresleri çıkar. **Bu adresleri Umut'a iletin.**

## 6. Çalıştığını kontrol edin

```bash
deploy/windows/durum.sh
```
`API ve veritabanı ÇALIŞIYOR` yazmalı. Tarayıcıda (bu bilgisayarda) `http://ZEROTIER-IP:5173` açılmalı.

---

## Elektrik kesilirse / bilgisayar yeniden başlarsa (önemli)

Sistemin kendiliğinden geri gelmesi için **bir kez** şunları yapın:
1. **Otomatik oturum açma:** `Win + R` → `netplwiz` → *Kullanıcıların bu bilgisayarı kullanması için..* kutusunu **kaldırın** → Tamam →
   parolanızı yazın. (Windows 11'de kutu görünmüyorsa: Ayarlar → Hesaplar → Oturum açma seçenekleri → *"Microsoft hesabıyla.. Windows Hello
   oturum açmayı gerektir"* seçeneğini **Kapalı** yapın, sonra tekrar `netplwiz`.)
2. **Elektrik gelince açılsın:** bilgisayar BIOS'unda *"Restore on AC Power Loss" / "AC Power Recovery"* → **Power On** (bilgisayara göre
   değişir; yoksa atlayın).
3. **Deneyin:** bilgisayarı yeniden başlatın, birkaç dakika sonra `deploy/windows/durum.sh` ile (Ubuntu'yu açıp) kontrol edin. Docker Desktop
   oturum açılınca kendiliğinden başlar, konteynerler (`restart: unless-stopped`) arkasından kalkar.
4. Windows Update yeniden başlatmaları **gece 00:00-06:00** arasına bırakılmıştır (betik ayarlar). Ayda bir bilgisayarın hâlâ yeni
   güncellemeleri aldığını Ayarlar → Windows Update'ten kontrol edin.

## Günlük işler

| İş | Komut (Ubuntu, `~/Konvoy` içinde) |
|---|---|
| Durum | `deploy/windows/durum.sh` |
| Yeni kod geldi (güncelleme) | `git pull && deploy/dc.sh up -d --build` |
| Yedek al (haftada en az bir) | `deploy/backup.sh` → çıkan `.bak` dosyasını **başka bir yere** de kopyalayın |
| Günlükleri izle | `deploy/dc.sh logs -f api` |
| Durdur / başlat | `deploy/dc.sh stop` / `deploy/dc.sh up -d` |
| Yeni kişi ekle (davet) | `deploy/dc.sh run --rm --no-deps api python scripts/provision_tenant.py --code KOD --title "Unvan" --tax-office VD --tax-number 1234567890 --address Adres --invite eposta@x.com:ROL:"Ad Soyad"` (roller: ADMIN, OPERATOR, FINANCE, DISPATCHER, VIEWER) |

**Veriyi silen komut:** `deploy/dc.sh down -v` (yalnızca sıfırdan başlamak istiyorsanız!).

## Sorun giderme

| Belirti | Çözüm |
|---|---|
| `2-kur.sh`: "Docker çalışmıyor" | Docker Desktop açık mı, *Engine running* mi, WSL integration'da Ubuntu açık mı? |
| `bad interpreter: /usr/bin/env bash\r` | Dosyalar Windows satır sonuyla inmiş. Depoyu **Ubuntu içinde** `git clone` ile alın (zip indirmeyin); gerekirse `sudo apt-get install dos2unix && dos2unix deploy/*.sh deploy/windows/*.sh` |
| Ekip bağlanamıyor | ZeroTier'da hepsi onaylı mı? Firewall kuralı için `1-hazirlik.ps1`'i tekrar çalıştırdınız mı? Bu bilgisayarın ZeroTier IP'si değişti mi (`API_BIND`)? |
| `api` sürekli yeniden başlıyor | `deploy/dc.sh logs api` (e-posta ayarı eksik olabilir: `deploy/setup-mail.sh`) |
| Bilgisayar yeniden başladı, sistem gelmedi | Docker Desktop'ın açık olduğunu ve otomatik oturum açmayı kontrol edin; `deploy/dc.sh up -d` |
