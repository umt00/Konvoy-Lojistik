#!/usr/bin/env bash
# Testleri çalıştırır. Argümanlar pytest'e iletilir.
#   backend/scripts/test.sh                  # hepsi (entegrasyon testleri gerçek SQL Server ister)
#   backend/scripts/test.sh tests/unit       # yalnızca birim testleri (veritabanı gerekmez)
#   backend/scripts/test.sh -m integration   # yalnızca entegrasyon testleri
set -euo pipefail

cd "$(dirname "$0")/.."
source scripts/_env.sh

uv sync --quiet
exec .venv/bin/pytest "$@"
