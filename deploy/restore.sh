#!/usr/bin/env bash
# Bir yedekten veritabanını (ftl) geri yükler. MEVCUT VERİNİN ÜZERİNE YAZAR.
#   deploy/restore.sh deploy/backups/ftl-20261101-120000.bak
#
# Taşıma için de budur: yeni sunucuda `init.sh` (ya da eski .env.shared'i kopyala) + `dc.sh up -d`
# + bu betik (ayrıntı: README.md).
#
# Güvenlik sırası (bir adım başarısız olursa veri korunur):
#   1) Dosya konteynere kopyalanır ve sahipliği SQL Server'a verilir.
#   2) Yıkıcı bir şey yapılmadan ÖNCE yedeğin sağlam olduğu doğrulanır (bozuk dosya veriyi silmesin).
#   3) API durdurulur, veritabanı tek kullanıcıya alınır, geri yüklenir.
#   4) Ne olursa olsun veritabanı tekrar çok kullanıcılı kipe alınır ve API yeniden başlatılır.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="${1:-}"
[[ -n "$SRC" && -f "$SRC" ]] || { echo "Kullanım: deploy/restore.sh <yedek-dosyası.bak>" >&2; exit 1; }
FILE="restore-$(date +%Y%m%d-%H%M%S).bak"
REMOTE="/var/opt/mssql/backup/$FILE"

echo "Bu işlem veritabanındaki MEVCUT TÜM VERİYİ siler ve yedekle değiştirir."
read -r -p "Devam etmek için EVET yazın: " answer
[[ "$answer" == "EVET" ]] || { echo "Vazgeçildi."; exit 1; }

"$DIR/dc.sh" up -d db
"$DIR/dc.sh" exec -T db mkdir -p /var/opt/mssql/backup
"$DIR/dc.sh" cp "$SRC" "db:$REMOTE"
# `docker cp` dosyayı root sahipliğinde bırakır; SQL Server kendi kullanıcısıyla okuyabilmeli.
"$DIR/dc.sh" exec -T -u root db chown mssql:root "$REMOTE"

# --- 2) Yıkıcı adımdan önce yedeği doğrula --------------------------------------------------------
if ! "$DIR/dc.sh" exec -T -e FILE="$FILE" db bash -s <<'EOS'
set -e
/opt/mssql-tools18/bin/sqlcmd -C -b -S localhost -U sa -P "$MSSQL_SA_PASSWORD" \
  -Q "RESTORE VERIFYONLY FROM DISK = N'/var/opt/mssql/backup/$FILE' WITH CHECKSUM"
EOS
then
  "$DIR/dc.sh" exec -T db rm -f "$REMOTE" || true
  echo "Yedek dosyası geçersiz ya da bozuk; hiçbir şey değiştirilmedi." >&2
  exit 1
fi

# --- 3) ve 4) Geri yükle; ne olursa olsun düzen geri kurulur --------------------------------------
# API her durumda (başarı ya da hata) yeniden başlatılır.
trap 'rc=$?; "$DIR/dc.sh" up -d >/dev/null 2>&1 || true; exit $rc' EXIT
"$DIR/dc.sh" stop api >/dev/null 2>&1 || true

"$DIR/dc.sh" exec -T -e FILE="$FILE" db bash -s <<'EOS'
set -e
SQLCMD=(/opt/mssql-tools18/bin/sqlcmd -C -b -S localhost -U sa -P "$MSSQL_SA_PASSWORD")
# Hata olsa bile: veritabanını çok kullanıcılı kipe geri al ve geçici dosyayı sil.
cleanup() {
  "${SQLCMD[@]}" -Q "IF DB_ID(N'ftl') IS NOT NULL AND CAST(DATABASEPROPERTYEX(N'ftl', N'UserAccess') AS NVARCHAR(30)) <> N'MULTI_USER' ALTER DATABASE [ftl] SET MULTI_USER" || true
  rm -f "/var/opt/mssql/backup/$FILE"
}
trap cleanup EXIT
# Veritabanı varsa açık bağlantıları keserek tek kullanıcıya al; yoksa (yeni sunucu) atla.
"${SQLCMD[@]}" -Q "IF DB_ID(N'ftl') IS NOT NULL ALTER DATABASE [ftl] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
"${SQLCMD[@]}" -Q "RESTORE DATABASE [ftl] FROM DISK = N'/var/opt/mssql/backup/$FILE' WITH REPLACE, CHECKSUM"
EOS

# migrate: yedek eskiyse eksik migration'ları uygular ve kısıtlı hesabı veritabanı kullanıcısına geri
# bağlar (yedekten dönen "yetim kullanıcı"). Sonra trap API'yi başlatır.
"$DIR/dc.sh" run --rm --no-deps -T migrate
echo "Geri yükleme tamam. Sağlık kontrolü: curl http://localhost:${API_PORT:-8000}/health"
