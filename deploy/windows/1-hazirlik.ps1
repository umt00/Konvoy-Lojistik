# Konvoy ortak ortam: Windows hazırlığı (YÖNETİCİ PowerShell ile çalıştırın).
#
#   Başlat menüsünde "PowerShell" yazın > sağ tık > "Yönetici olarak çalıştır", sonra:
#       Set-ExecutionPolicy -Scope Process Bypass -Force
#       .\1-hazirlik.ps1
#
# Ne yapar? (hepsi güvenle tekrar çalıştırılabilir; yapılmış adımı atlar)
#   1) Windows sürümünü ve sanallaştırma desteğini denetler
#   2) WSL2 + Ubuntu kurar            (ilk seferde YENİDEN BAŞLATMA gerekir; sonra betiği tekrar çalıştırın)
#   3) Docker Desktop ve ZeroTier kurar (winget ile)
#   4) Bilgisayarın uyumasını kapatır, Windows Update'in gündüz yeniden başlatmasını engeller
#   5) ZeroTier ağından gelen bağlantılara izin veren güvenlik duvarı kuralını ekler
# Hiçbir şifre sormaz, hiçbir ayar dosyası düzenletmez.

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Adim($no, $metin) { Write-Host ""; Write-Host "[$no] $metin" -ForegroundColor Cyan }
function Tamam($metin) { Write-Host "    OK  $metin" -ForegroundColor Green }
function Uyari($metin) { Write-Host "    !!  $metin" -ForegroundColor Yellow }

# --- 0) Yönetici mi? ------------------------------------------------------------------------
$kimlik = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $kimlik.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Bu betik YÖNETİCİ olarak çalıştırılmalı. PowerShell'i sağ tık > Yönetici olarak çalıştır ile açın." -ForegroundColor Red
    exit 1
}

# --- 1) Sürüm ve sanallaştırma --------------------------------------------------------------
Adim "1/5" "Windows sürümü ve sanallaştırma denetleniyor"
$surum = [Environment]::OSVersion.Version
if ($surum.Build -lt 19045) {
    Write-Host "Windows 10 22H2 (sürüm 19045) ya da Windows 11 gerekli. Önce Windows Update ile güncelleyin." -ForegroundColor Red
    exit 1
}
Tamam "Windows yapı numarası $($surum.Build)"
$islemci = Get-CimInstance Win32_Processor | Select-Object -First 1
if ($islemci.VirtualizationFirmwareEnabled -eq $false) {
    Write-Host "Sanallaştırma BIOS'ta kapalı. Bilgisayarı açarken BIOS'a girip 'Intel VT-x' / 'AMD SVM' (Virtualization) ayarını açın." -ForegroundColor Red
    exit 1
}
Tamam "Sanallaştırma açık (ya da denetlenemedi; sorun çıkarsa BIOS'tan açın)"

# --- 2) WSL2 + Ubuntu -----------------------------------------------------------------------
Adim "2/5" "WSL2 ve Ubuntu"
$wslKurulu = $false
try {
    $liste = (wsl.exe --list --quiet 2>$null) -join " "
    if ($liste -match "Ubuntu") { $wslKurulu = $true }
} catch { $wslKurulu = $false }

if (-not $wslKurulu) {
    Write-Host "    Ubuntu kuruluyor (birkaç dakika sürebilir)..."
    wsl.exe --install -d Ubuntu --no-launch
    Uyari "Kurulum bitti. BİLGİSAYARI YENİDEN BAŞLATIN, sonra bu betiği TEKRAR çalıştırın."
    Uyari "Yeniden başlatmadan sonra Başlat menüsünden 'Ubuntu'yu bir kez açıp kullanıcı adı/parola belirleyin."
    exit 0
}
Tamam "Ubuntu kurulu"
wsl.exe --set-default-version 2 | Out-Null

# --- 3) Docker Desktop ve ZeroTier ----------------------------------------------------------
Adim "3/5" "Docker Desktop ve ZeroTier"
if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-Host "winget bulunamadı. Microsoft Store'dan 'Uygulama Yükleyicisi' (App Installer) güncelleyin." -ForegroundColor Red
    exit 1
}
function Winget-Kur($kimlik, $ad) {
    $var = winget list --id $kimlik --exact 2>$null | Select-String $kimlik
    if ($var) { Tamam "$ad zaten kurulu"; return }
    Write-Host "    $ad kuruluyor..."
    winget install --id $kimlik --exact --silent --accept-package-agreements --accept-source-agreements
    Tamam "$ad kuruldu"
}
Winget-Kur "Docker.DockerDesktop" "Docker Desktop"
Winget-Kur "ZeroTier.ZeroTierOne" "ZeroTier"

# --- 4) Güç ve güncelleme ayarları ----------------------------------------------------------
Adim "4/5" "Uyku kapatılıyor, Windows Update yeniden başlatma saatleri ayarlanıyor"
powercfg /change standby-timeout-ac 0     # prize takılıyken asla uyuma
powercfg /change hibernate-timeout-ac 0   # asla hazırda bekletme
powercfg /change monitor-timeout-ac 15    # ekran 15 dk sonra kapanabilir (bilgisayar çalışmaya devam eder)
Tamam "Prizdeyken uyku ve hazırda bekletme kapalı"
try {
    $yol = "HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"
    New-Item -Path $yol -Force | Out-Null
    # Etkin saatler 06:00-00:00 (en çok 18 saat): Windows Update yeniden başlatmayı gece 00:00-06:00 arasına bırakır.
    Set-ItemProperty -Path $yol -Name "ActiveHoursStart" -Value 6 -Type DWord
    Set-ItemProperty -Path $yol -Name "ActiveHoursEnd" -Value 0 -Type DWord
    Tamam "Windows Update etkin saatleri 06:00-00:00"
} catch {
    Uyari "Etkin saatler ayarlanamadı. Elle: Ayarlar > Windows Update > Gelişmiş seçenekler > Etkin saatler."
}

# --- 5) Güvenlik duvarı: yalnızca ZeroTier ağından -----------------------------------------
Adim "5/5" "Güvenlik duvarı kuralı (5173 ve 8000 portları, yalnızca ZeroTier ağından)"
$bagdastirici = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceDescription -like "*ZeroTier*" } | Select-Object -First 1
if ($null -eq $bagdastirici) {
    Uyari "ZeroTier ağ bağdaştırıcısı henüz yok (ZeroTier'a bir ağ ekleyince oluşur). Ağa katıldıktan sonra bu betiği TEKRAR çalıştırın."
} else {
    $kural = "Konvoy (yalnızca ZeroTier)"
    Get-NetFirewallRule -DisplayName $kural -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $kural -Direction Inbound -Action Allow -Protocol TCP `
        -LocalPort 5173, 8000 -InterfaceAlias $bagdastirici.Name | Out-Null
    Tamam "Kural eklendi (bağdaştırıcı: $($bagdastirici.Name))"
}

Write-Host ""
Write-Host "Hazırlık bitti. ELLE yapılacak 3 şey kaldı (KURULUM.md, 3. bölüm):" -ForegroundColor Cyan
Write-Host "  - Docker Desktop'ı açın > Settings > General: 'Start Docker Desktop when you sign in' AÇIK; Resources > WSL integration: Ubuntu AÇIK"
Write-Host "  - ZeroTier'a ağ numarasıyla katılın ve ev sahibine onaylatın"
Write-Host "  - Windows'u otomatik oturum açacak şekilde ayarlayın (KURULUM.md, 'Elektrik kesilirse')"
