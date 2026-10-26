#!/usr/bin/env bash
# Run database migrations. Usage: backend/scripts/migrate.sh
# Needs: Docker db container running, `uv`, ODBC Driver 18 (see database/README.md).
set -euo pipefail

cd "$(dirname "$0")/.."

uv sync --quiet

# macOS + Homebrew: ODBC Driver 18 cannot load OpenSSL 4 (the default "openssl" link).
# Point it to OpenSSL 3. `uv run` drops DYLD_* variables, so call the venv Python directly.
if [[ "$(uname)" == "Darwin" && -d /opt/homebrew/opt/openssl@3/lib ]]; then
  export DYLD_LIBRARY_PATH="/opt/homebrew/opt/openssl@3/lib${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi

exec .venv/bin/python scripts/migrate.py "$@"
