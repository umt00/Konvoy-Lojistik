#!/usr/bin/env bash
# Geliştirme sunucusunu başlatır (kod değişince kendiliğinden yeniden yüklenir).
# Kullanım: backend/scripts/dev.sh      ->  http://localhost:8000/docs  (Swagger)
# Port değiştirmek için: PORT=8001 backend/scripts/dev.sh
set -euo pipefail

# Betiğin nerede olduğundan bağımsız çalışsın diye backend/ klasörüne geç.
cd "$(dirname "$0")/.."
source scripts/_env.sh

uv sync --quiet

# 127.0.0.1: yalnızca bu bilgisayardan erişilir (ağdaki başkaları göremez).
# Docker/sunucuda Dockerfile'daki komut kullanılır, bu betik değil.
exec .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port "${PORT:-8000}" --no-proxy-headers
