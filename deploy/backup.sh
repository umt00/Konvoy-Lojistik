#!/usr/bin/env bash
# Veritabanının (ftl) tam yedeğini alır ve bu bilgisayardaki deploy/backups/ klasörüne kopyalar.
#   deploy/backup.sh            # deploy/backups/ftl-YYYYMMDD-HHMMSS.bak
#   BACKUP_DIR=/baska/yer deploy/backup.sh
#
# ÖNEMLİ: Yedek, veritabanıyla AYNI bilgisayarda kalırsa disk bozulduğunda ikisi birden gider.
# Dosyayı başka bir yere de kopyalayın (bulut sürücü, harici disk, başka bilgisayar).
# Otomatik günlük yedek için cron örneği: deploy/README.md
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="ftl-$STAMP.bak"
OUT="${BACKUP_DIR:-$DIR/backups}"
mkdir -p "$OUT"

# Yedek önce konteynerin içinde alınır (SQL Server kendi dosya sistemine yazar), sonra kopyalanır.
# COMPRESSION: küçük dosya. CHECKSUM + VERIFYONLY: dosyanın okunabilir ve sağlam olduğunu doğrular.
"$DIR/dc.sh" exec -T -e FILE="$FILE" db bash -s <<'EOS'
set -e
mkdir -p /var/opt/mssql/backup
SQLCMD=(/opt/mssql-tools18/bin/sqlcmd -C -b -S localhost -U sa -P "$MSSQL_SA_PASSWORD")
"${SQLCMD[@]}" -Q "BACKUP DATABASE [ftl] TO DISK = N'/var/opt/mssql/backup/$FILE' WITH INIT, COMPRESSION, CHECKSUM"
"${SQLCMD[@]}" -Q "RESTORE VERIFYONLY FROM DISK = N'/var/opt/mssql/backup/$FILE' WITH CHECKSUM"
EOS
"$DIR/dc.sh" cp "db:/var/opt/mssql/backup/$FILE" "$OUT/$FILE"
chmod 600 "$OUT/$FILE"

echo "Yedek alındı ve doğrulandı: $OUT/$FILE ($(du -h "$OUT/$FILE" | cut -f1))"
echo "UYARI: Bu dosyayı BAŞKA bir yere de kopyalayın (aynı bilgisayarda tek kopya yedek sayılmaz)."
