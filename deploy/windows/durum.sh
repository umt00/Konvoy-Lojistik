#!/usr/bin/env bash
# Ortak ortamın durumunu tek bakışta gösterir. WSL'de: deploy/windows/durum.sh
set -uo pipefail
DEPLOY="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$DEPLOY/.env.shared"
[[ -f "$ENV_FILE" ]] || { echo "Henüz kurulmamış (önce deploy/windows/2-kur.sh)."; exit 1; }
IP="$(grep -E '^API_BIND=' "$ENV_FILE" | cut -d= -f2-)"
IP="${IP:-127.0.0.1}"

echo "== Konteynerler =="
"$DEPLOY/dc.sh" ps -a 2>&1 | sed 's/^/  /'
echo
echo "== Sağlık =="
if curl -fsS "http://$IP:8000/health" 2>/dev/null | grep -q '"database":"ok"'; then
  echo "  API ve veritabanı ÇALIŞIYOR  ->  http://$IP:5173"
else
  echo "  API YANIT VERMİYOR. Ayrıntı: deploy/dc.sh logs api"
fi
echo
echo "== Son yedek =="
LAST="$(ls -t "$DEPLOY"/backups/*.bak 2>/dev/null | head -n1 || true)"
if [[ -n "$LAST" ]]; then echo "  $LAST ($(date -r "$LAST" '+%d.%m.%Y %H:%M'))"; else echo "  YEDEK YOK. Alın: deploy/backup.sh"; fi
echo
echo "== Disk =="
df -h "$DEPLOY" | tail -n1 | awk '{print "  kullanılan "$3" / "$2" ("$5")"}'
