"""Türetilmiş alanların kaynağından sapıp sapmadığını denetler (gece mutabakat raporu).

Neden: iki kolon aslında başka tablolardan hesaplanabilen bilgiyi hız için saklar:
  * transport_jobs.invoicing_status : seferin kesilmiş bir faturada aktif kalemi var mı?
    Fatura tarafı değişince migration 022 trigger'ı günceller; ama kolonun kendisi doğrudan
    elle güncellenirse sapabilir.
  * transport_notes.print_count     : PRINTED + REPRINTED olay sayısı. Servis ikisini aynı
    transaction'da yazar; elle SQL ya da veri aktarımı ikisini ayırabilir.
Sapma sessizdir (ör. "faturalandı" görünen ama faturası olmayan sefer hiç faturalanmaz). Bu betik
hiçbir şeyi DEĞİŞTİRMEZ; yalnızca sayar ve raporlar. Düzeltme bilinçli bir insan kararıdır.

Kullanım (backend/ klasöründen; sunucuda `deploy/dc.sh run --rm --no-deps api python scripts/...`):
    .venv/bin/python scripts/check_derived_drift.py      # sapma yoksa çıkış kodu 0, varsa 1

Tüm şirketlerde çalışır: şirket duvarı (RLS) sistem kapsamında açılır. Yalnızca okur.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text
from sqlalchemy.orm import Session

# Sefer INVOICED <=> kesilmiş (ISSUED) bir faturada aktif kalemi var (fn_job_invoicing_status).
JOB_DRIFT = text(
    """
    SELECT j.tenant_id, COUNT(*) AS n
      FROM dbo.transport_jobs AS j
     CROSS APPLY dbo.fn_job_invoicing_status(j.id) AS s
     WHERE j.invoicing_status <> s.invoicing_status
     GROUP BY j.tenant_id
    """
)
# print_count = PRINTED + REPRINTED olay sayısı.
PRINT_DRIFT = text(
    """
    SELECT n.tenant_id, COUNT(*) AS n
      FROM dbo.transport_notes AS n
     WHERE n.print_count <> (SELECT COUNT(*) FROM dbo.transport_note_events AS e
                              WHERE e.note_id = n.id AND e.event_type IN ('PRINTED', 'REPRINTED'))
     GROUP BY n.tenant_id
    """
)


def find_drift(session: Session) -> dict[str, dict[int, int]]:
    """{kontrol adı: {tenant_id: sapan kayıt sayısı}}. Boş sözlükler = sapma yok."""
    return {
        "invoicing_status": {int(t): int(n) for t, n in session.execute(JOB_DRIFT).all()},
        "print_count": {int(t): int(n) for t, n in session.execute(PRINT_DRIFT).all()},
    }


def main(argv: Sequence[str] | None = None) -> int:
    from app.core.db import get_engine
    from app.core.tenant_scope import system_scope

    with Session(get_engine()) as session, session.begin(), system_scope(session):
        drift = find_drift(session)
    problems = {name: rows for name, rows in drift.items() if rows}
    if not problems:
        print("Sapma yok: invoicing_status ve print_count kaynaklarıyla tutarlı.")
        return 0
    for name, rows in problems.items():
        detail = ", ".join(f"şirket {t}: {n}" for t, n in sorted(rows.items()))
        print(f"SAPMA {name}: {sum(rows.values())} kayıt ({detail})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
