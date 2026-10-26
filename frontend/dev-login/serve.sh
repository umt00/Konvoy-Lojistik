#!/usr/bin/env bash
# Geçici giriş ekranını yerelde sunar: http://localhost:5173
# Backend'in CORS_ORIGINS ayarı (.env) tam olarak bu adrese izin verir; farklı bir adresten
# (ör. 127.0.0.1:5173) açarsan tarayıcı istekleri engeller. Her zaman "localhost" yaz.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-5173}"
if lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT zaten kullanımda. Sayfa büyük ihtimalle açık: http://localhost:$PORT" >&2
  exit 1
fi
echo "Giriş ekranı: http://localhost:$PORT   (durdurmak için Ctrl+C)"
echo "Backend (başka terminalde): backend/scripts/dev.sh  ->  http://localhost:8000"
# Yalnızca bu bilgisayardan erişilir.
exec python3 -m http.server "$PORT" --bind 127.0.0.1
