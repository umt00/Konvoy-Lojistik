#!/usr/bin/env bash
# Migration'ları çalıştırır. Kullanım: backend/scripts/migrate.sh [--status] [--no-create-db]
#
# Gerekenler: çalışan SQL Server, `uv`, ODBC Driver 18 (kurulum: database/README.md).
# Argümanlar olduğu gibi migrate.py'ye iletilir.
set -euo pipefail

# Betiğin nerede olduğundan bağımsız çalışsın diye backend/ klasörüne geç.
cd "$(dirname "$0")/.."

# macOS için OpenSSL ayarı (ayrıntı: scripts/_env.sh).
source scripts/_env.sh

# Bağımlılıkları (pyodbc dahil) kilit dosyasına göre kur/güncelle.
uv sync --quiet

# `uv run` kullanılmaz: macOS'ta DYLD_* değişkenlerini siler, sürücü yine OpenSSL'i bulamaz.
# Bu yüzden sanal ortamın Python'unu doğrudan çağırıyoruz.
exec .venv/bin/python scripts/migrate.py "$@"
