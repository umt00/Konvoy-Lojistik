#!/usr/bin/env bash
# Migration'ları çalıştırır. Kullanım: backend/scripts/migrate.sh [--status] [--no-create-db]
#
# Gerekenler: çalışan SQL Server, `uv`, ODBC Driver 18 (kurulum: database/README.md).
# Argümanlar olduğu gibi migrate.py'ye iletilir.
set -euo pipefail

# Betiğin nerede olduğundan bağımsız çalışsın diye backend/ klasörüne geç.
cd "$(dirname "$0")/.."

# Bağımlılıkları (pyodbc dahil) kilit dosyasına göre kur/güncelle.
uv sync --quiet

# macOS + Homebrew: Microsoft ODBC sürücüsü OpenSSL 4'ü yükleyemiyor, ama Homebrew'un
# varsayılan "openssl" kısayolu artık OpenSSL 4'e gidiyor. Sürücüye OpenSSL 3'ü gösteriyoruz.
# Linux/sunucuda bu blok çalışmaz (uname Darwin değildir), yani prod'u etkilemez.
if [[ "$(uname)" == "Darwin" && -d /opt/homebrew/opt/openssl@3/lib ]]; then
  export DYLD_LIBRARY_PATH="/opt/homebrew/opt/openssl@3/lib${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi

# `uv run` kullanılmaz: macOS'ta DYLD_* değişkenlerini siler, sürücü yine OpenSSL'i bulamaz.
# Bu yüzden sanal ortamın Python'unu doğrudan çağırıyoruz.
exec .venv/bin/python scripts/migrate.py "$@"
