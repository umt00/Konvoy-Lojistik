#!/usr/bin/env bash
# Yeni müşteri şirketini ve ekibini davetle kurar. Kullanım örneği: scripts/provision_tenant.py
#   backend/scripts/provision_tenant.sh --code ACME --title "Acme A.Ş." --tax-office "VD" \
#     --tax-number 1234567890 --address "Adres" --invite a@acme.com:DISPATCHER --invite b@acme.com:ADMIN
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/_env.sh
exec .venv/bin/python scripts/provision_tenant.py "$@"
