#!/usr/bin/env bash
# deploy/.env.shared dosyasını RASTGELE gizli değerlerle üretir (zaten varsa dokunmaz).
# Veritabanı parolaları SQL Server karmaşıklık kuralına uyar (büyük+küçük harf, rakam, sembol)
# ve yalnızca adres/komut içinde sorunsuz taşınan karakterler içerir.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="$DIR/.env.shared"

if [[ -f "$TARGET" ]]; then
  echo "deploy/.env.shared zaten var; dokunmadım. (Sıfırdan başlamak için önce silin.)"
  exit 0
fi
command -v openssl >/dev/null || { echo "openssl gerekli." >&2; exit 1; }

password() { echo "K$(openssl rand -hex 20)!9A"; }

cp "$DIR/.env.shared.example" "$TARGET"
# macOS ve Linux sed farkını aşmak için -i.bak ile uyumlu kullanım.
sed -i.bak \
  -e "s|__DB_OWNER_PASSWORD__|$(password)|" \
  -e "s|__APP_DB_PASSWORD__|$(password)|" \
  -e "s|__JWT_SECRET__|$(openssl rand -hex 32)|" \
  "$TARGET"
rm -f "$TARGET.bak"
chmod 600 "$TARGET"

echo "deploy/.env.shared üretildi (gizli değerler rastgele, izin 600)."
echo "Sonraki adımlar:"
echo "  1) deploy/setup-mail.sh        # 2 adımlı doğrulama e-postası (Gmail)"
echo "  2) deploy/dc.sh up -d --build  # ayağa kaldır"
echo "  3) deploy/README.md            # ekibi bağlama, ilk yönetici, yedek"
