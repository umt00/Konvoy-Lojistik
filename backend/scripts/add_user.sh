#!/usr/bin/env bash
# Yeni kullanıcı (müşteri hesabı) ekler; soruları sorar (e-posta, ad, rol, şirket, parola).
#   backend/scripts/add_user.sh
# Argüman verirsen soru sormaz: bkz. scripts/create_admin.py
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/_env.sh
exec .venv/bin/python scripts/create_admin.py "$@"
