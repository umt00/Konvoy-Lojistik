#!/usr/bin/env bash
# Konvoy ortak ortamını kurar. WSL'in içinde (Ubuntu penceresinde), repo klasöründe çalıştırın:
#     cd ~/Konvoy && deploy/windows/2-kur.sh
#
# Sorular sorar, ayar dosyasını KENDİSİ yazar; kod ya da dosya düzenlemeniz gerekmez.
# Güvenle tekrar çalıştırılabilir (yapılmış adımı atlar, veriye dokunmaz).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DEPLOY="$ROOT/deploy"
ENV_FILE="$DEPLOY/.env.shared"

adim() { printf '\n\033[36m[%s] %s\033[0m\n' "$1" "$2"; }
tamam() { printf '    \033[32mOK\033[0m  %s\n' "$1"; }
hata() { printf '\033[31mHATA: %s\033[0m\n' "$1" >&2; exit 1; }

# Windows klasöründe (/mnt/c/...) çalışmak çok yavaş ve satır sonu sorunlu; WSL içinde olmalı.
case "$ROOT" in /mnt/*) hata "Repo Windows diskinde ($ROOT). Ubuntu içinde klonlayın: cd ~ && git clone ... (KURULUM.md, adım 4)";; esac

# --- 1) Docker erişimi ------------------------------------------------------------------------
adim "1/6" "Docker denetleniyor"
command -v docker >/dev/null || hata "Docker bulunamadı. Docker Desktop açık mı ve Settings > Resources > WSL integration'da Ubuntu AÇIK mı?"
docker info >/dev/null 2>&1 || hata "Docker çalışmıyor. Docker Desktop'ı açın, 'Engine running' görünene kadar bekleyin, tekrar deneyin."
for gerekli in openssl python3 curl; do
  command -v "$gerekli" >/dev/null || hata "$gerekli yok. Kurun: sudo apt-get update && sudo apt-get install -y $gerekli"
done
tamam "Docker çalışıyor"

# --- 2) Gizli ayarlar -------------------------------------------------------------------------
adim "2/6" "Gizli ayarlar (rastgele parolalar)"
"$DEPLOY/init.sh"

# --- 3) Adres (ZeroTier) ----------------------------------------------------------------------
adim "3/6" "Ekibin bağlanacağı adres (ZeroTier)"
IP=""
if command -v powershell.exe >/dev/null 2>&1; then
  IP="$(powershell.exe -NoProfile -Command \
    "(Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias 'ZeroTier*' -ErrorAction SilentlyContinue | Select-Object -First 1).IPAddress" \
    2>/dev/null | tr -d '\r' | head -n1 || true)"
fi
if [[ ! "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "    ZeroTier adresi kendiliğinden bulunamadı (ağa katıldınız ve onaylandınız mı?)."
  read -r -p "    ZeroTier IP adresini yazın (örn. 10.147.17.5): " IP
fi
[[ "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || hata "Geçerli bir IP adresi değil: $IP"
tamam "Adres: $IP"

python3 - "$ENV_FILE" "$IP" <<'PY'
import sys, pathlib
path, ip = pathlib.Path(sys.argv[1]), sys.argv[2]
updates = {
    "API_BIND": ip,
    "WEB_BIND": ip,
    "CORS_ORIGINS": f"http://{ip}:5173",
    "APP_PUBLIC_URL": f"http://{ip}:5173",
}
lines = path.read_text(encoding="utf-8").splitlines()
seen = set()
for i, line in enumerate(lines):
    key = line.split("=", 1)[0].strip()
    if "=" in line and not line.lstrip().startswith("#") and key in updates:
        lines[i] = f"{key}={updates[key]}"
        seen.add(key)
lines += [f"{k}={v}" for k, v in updates.items() if k not in seen]
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
chmod 600 "$ENV_FILE"
tamam "Ayar dosyası güncellendi (API_BIND, WEB_BIND, CORS_ORIGINS, APP_PUBLIC_URL)"

# --- 4) E-posta -------------------------------------------------------------------------------
adim "4/6" "E-posta (giriş kodları ve davetler için)"
if grep -q '^SMTP_HOST=.\+' "$ENV_FILE"; then
  tamam "E-posta zaten ayarlı; atlandı (değiştirmek için: deploy/setup-mail.sh)"
else
  echo "    Konvoy'un e-posta göndereceği Gmail adresini ve UYGULAMA ŞİFRESİNİ soracak."
  "$DEPLOY/setup-mail.sh"
fi

# --- 5) Başlat --------------------------------------------------------------------------------
adim "5/6" "Sistem başlatılıyor (ilk seferde 5-10 dakika sürebilir)"
"$DEPLOY/dc.sh" up -d --build
echo "    Sağlık kontrolü bekleniyor..."
for _ in $(seq 1 60); do
  if curl -fsS "http://$IP:8000/health" 2>/dev/null | grep -q '"database":"ok"'; then SAGLIKLI=1; break; fi
  sleep 5
done
[[ "${SAGLIKLI:-0}" == "1" ]] || { "$DEPLOY/dc.sh" ps -a; hata "Sistem hazır olmadı. Ayrıntı: deploy/dc.sh logs api"; }
tamam "API sağlıklı, veritabanı bağlı"

# --- 6) İlk yönetici --------------------------------------------------------------------------
adim "6/6" "İlk şirket ve yönetici hesabı"
# Şirket duvarı (RLS, migration 019): etiketsiz sorgu hiç satır görmez; sayım sistem kapsamında.
if "$DEPLOY/dc.sh" exec -T db bash -c '/opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -d ftl -h -1 -W -Q "SET NOCOUNT ON; EXEC sys.sp_set_session_context N'\''konvoy_scope'\'', N'\''system'\''; SELECT COUNT(*) FROM users"' 2>/dev/null | grep -qx '[1-9][0-9]*'; then
  tamam "Kullanıcı zaten var; atlandı (yeni kişi eklemek için KURULUM.md)"
else
  read -r -p "    Şirket kodu (kısa, örn. DEMO): " KOD
  read -r -p "    Şirket unvanı: " UNVAN
  read -r -p "    Yönetici e-posta adresi (davet buraya gider): " EPOSTA
  read -r -p "    Yönetici adı soyadı: " AD
  "$DEPLOY/dc.sh" run --rm --no-deps api python scripts/provision_tenant.py \
    --code "${KOD^^}" --title "$UNVAN" --tax-office "Demo Vergi Dairesi" --tax-number 1234567890 \
    --address "Demo Adres" --invite "$EPOSTA:ADMIN:$AD"
fi

cat <<BITTI

Kurulum tamam.

  Giriş ekranı : http://$IP:5173
  Swagger      : http://$IP:8000/docs

Ekip arkadaşlarınız ZeroTier ağına katılınca bu adresleri tarayıcıdan açar (deploy/windows/3-ekip-baglanti.md).
Durum kontrolü: deploy/windows/durum.sh
BITTI
