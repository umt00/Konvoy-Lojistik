#!/usr/bin/env bash
# docker compose için sarmalayıcı: doğru dosyaları ve ayarı kendisi verir, nereden çalıştırılırsa
# çalıştırılsın aynı sonucu verir.   Örnek:  deploy/dc.sh up -d --build   |   deploy/dc.sh logs -f api
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -f "$DIR/.env.shared" ]]; then
  echo "deploy/.env.shared yok. Önce çalıştırın: deploy/init.sh" >&2
  exit 1
fi
exec docker compose --env-file "$DIR/.env.shared" -f "$DIR/compose.yml" "$@"
