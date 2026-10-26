#!/usr/bin/env bash
# Ortak ortamın e-posta ayarını (Gmail) sorarak kurar ve deploy/.env.shared'a yazar.
# Düz python3 yeterli; ek paket gerekmez. Ayrıntı: backend/scripts/setup_mail.py
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
[[ -f "$DIR/.env.shared" ]] || { echo "Önce çalıştırın: deploy/init.sh" >&2; exit 1; }
exec python3 "$DIR/../backend/scripts/setup_mail.py" --env-file "$DIR/.env.shared" "$@"
