#!/usr/bin/env bash
# E-posta (2FA kodları) ayarını kurar; soruları sorar. Ayrıntı: scripts/setup_mail.py
#   backend/scripts/setup_mail.sh                  # Gmail (gerçek e-posta)
#   backend/scripts/setup_mail.sh --preset mailpit # yerel sahte posta kutusu
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/_env.sh
exec .venv/bin/python scripts/setup_mail.py "$@"
