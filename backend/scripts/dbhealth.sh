#!/usr/bin/env bash
# Test veritabanı sağlık kontrolü: Docker + SQL Server + DİSK YAZMA HIZI. Yavaşsa nedenini ve çözümünü söyler.
#
#   backend/scripts/dbhealth.sh          # kontrol et (hiçbir şeyi değiştirmez)
#   backend/scripts/dbhealth.sh --fix    # yavaş/bozuksa Docker Desktop'ı TAMAMEN yeniden başlatır
#
# Neden gerekli? Docker'ın sanal makinesi günlerce açık kalınca disk yazma gecikmesi bozulabiliyor;
# testler 5-10 kat yavaşlıyor ve "takılmış" gibi görünüyor (kod hatası değil). `docker restart`
# yetmez, Docker Desktop'ın kendisi kapatılıp açılmalıdır. Ölçüt: 300 küçük işlem (her biri diske
# yazar) kaç saniye sürüyor? Sağlıklıda 1-2 sn; 8 sn üstü "çok yavaş".
#
# macOS'ta Docker Desktop içindir (osascript/open). Linux sunucuda --fix kullanılmaz.
set -uo pipefail

CONTAINER="${MSSQL_CONTAINER:-konvoy-mssql}"
OK_SECONDS=3       # bunun altı sağlıklı
SLOW_SECONDS=8     # bunun üstü çok yavaş
FIX=0
[[ "${1:-}" == "--fix" ]] && FIX=1

say() { printf '%s\n' "$*"; }

# macOS'ta `timeout` yoktur: komutu arka planda çalıştırıp süre dolunca öldürürüz.
with_timeout() {
  local seconds="$1"; shift
  "$@" & local pid=$!
  ( sleep "$seconds"; kill "$pid" 2>/dev/null ) & local guard=$!
  wait "$pid" 2>/dev/null; local code=$?
  kill "$guard" 2>/dev/null; wait "$guard" 2>/dev/null
  return "$code"
}

sqlcmd_in_container() {
  docker exec "$CONTAINER" bash -c \
    '/opt/mssql-tools18/bin/sqlcmd -C -h -1 -W -b -S localhost -U sa -P "$MSSQL_SA_PASSWORD" "$@"' _ "$@"
}

check_docker() {
  with_timeout 15 docker info >/dev/null 2>&1
}

check_sql() {
  with_timeout 20 sqlcmd_in_container -Q "SELECT 1" >/dev/null 2>&1
}

# 300 ayrı küçük işlem (her biri günlük dosyasına yazılıp diske boşaltılır). Süre (sn) yazdırır.
disk_seconds() {
  local db="${1:-ftl_test}"
  local start end
  start=$(date +%s)
  with_timeout 120 sqlcmd_in_container -d "$db" -Q "
    SET NOCOUNT ON;
    IF OBJECT_ID('dbo.zz_dbhealth') IS NOT NULL DROP TABLE dbo.zz_dbhealth;
    CREATE TABLE dbo.zz_dbhealth (i INT);
    DECLARE @i INT = 0;
    WHILE @i < 300 BEGIN INSERT dbo.zz_dbhealth VALUES (@i); SET @i += 1; END
    DROP TABLE dbo.zz_dbhealth;" >/dev/null 2>&1 || { echo -1; return; }
  end=$(date +%s)
  echo $((end - start))
}

restart_docker() {
  say "Docker Desktop kapatılıyor ve yeniden açılıyor (1-3 dk sürebilir)..."
  osascript -e 'quit app "Docker"' >/dev/null 2>&1 || true
  sleep 15
  pkill -f "Docker Desktop" 2>/dev/null || true
  pkill -f "com.docker.backend" 2>/dev/null || true   # bazı süreçler kapanmayıp "unable to start" der
  sleep 5
  open -a Docker
  for _ in $(seq 1 60); do
    if check_docker && check_sql; then say "Docker ve SQL Server hazır."; return 0; fi
    sleep 5
  done
  say "HATA: 5 dakikada hazır olmadı. Docker Desktop'ı elle açıp tekrar deneyin."
  return 1
}

say "== Test ortamı sağlık kontrolü =="
if ! check_docker; then
  say "[SORUN] Docker yanıt vermiyor."
  [[ $FIX -eq 1 ]] && { restart_docker || exit 1; } || { say "Çözüm: scripts/dbhealth.sh --fix"; exit 1; }
fi
if ! check_sql; then
  say "[SORUN] SQL Server ($CONTAINER) yanıt vermiyor."
  [[ $FIX -eq 1 ]] && { restart_docker || exit 1; } || { say "Çözüm: scripts/dbhealth.sh --fix (ya da: docker start $CONTAINER)"; exit 1; }
fi
say "[OK] Docker ve SQL Server yanıt veriyor."

DB="ftl_test"
if ! sqlcmd_in_container -Q "SELECT DB_ID('$DB')" 2>/dev/null | grep -qE '^[0-9]+'; then
  say "[UYARI] $DB veritabanı yok; disk ölçümü master üzerinde yapılıyor (yalnızca geçici tablo)."
  DB="master"
fi

secs=$(disk_seconds "$DB")
if [[ "$secs" == "-1" ]]; then
  say "[SORUN] Disk ölçümü çalışmadı (SQL Server yavaş ya da kilitli)."
  verdict="slow"
elif (( secs <= OK_SECONDS )); then
  say "[OK] Disk yazma hızı sağlıklı: 300 işlem ${secs} sn (sınır ${OK_SECONDS} sn)."
  exit 0
elif (( secs <= SLOW_SECONDS )); then
  say "[UYARI] Disk yazma hızı yavaş: 300 işlem ${secs} sn. Testler normalden uzun sürebilir."
  verdict="slow"
else
  say "[SORUN] Disk yazma hızı ÇOK yavaş: 300 işlem ${secs} sn. Testler takılmış gibi görünür."
  verdict="very_slow"
fi

if [[ $FIX -eq 1 ]]; then
  restart_docker || exit 1
  secs=$(disk_seconds "$DB")
  say "Yeniden başlatma sonrası: 300 işlem ${secs} sn."
  (( secs >= 0 && secs <= OK_SECONDS )) && exit 0 || exit 2
fi
say "Çözüm: scripts/dbhealth.sh --fix   (Docker Desktop'ı tamamen yeniden başlatır)"
[[ "$verdict" == "very_slow" ]] && exit 2 || exit 0
