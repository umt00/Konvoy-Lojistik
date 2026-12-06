# API imajı: FastAPI + Microsoft ODBC Driver 18 (ADR-01).
#
# YAPI BAĞLAMI REPO KÖKÜDÜR (backend/ değil):
#     docker build -f backend/Dockerfile -t konvoy-api .
# Sebep: migration dosyaları `database/migrations` altındadır, yani `backend/` klasörünün dışında.
# İmajın içindeki `migrate.py` onları bulabilsin diye imaja da kopyalıyoruz. docker compose
# dosyaları (docker-compose.yml, deploy/compose.yml) bunu zaten doğru ayarlar.
#
# Aynı imaj üç iş için kullanılır (komut değişir): API sunucusu (varsayılan), migration
# (`python scripts/migrate.py`) ve yönetim betikleri (`python scripts/create_admin.py` ...).
FROM python:3.12-slim-bookworm

# Microsoft ODBC Driver 18 for SQL Server (amd64 ve arm64 destekler).
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
    && curl -fsSL https://packages.microsoft.com/config/debian/12/packages-microsoft-prod.deb -o /tmp/msprod.deb \
    && dpkg -i /tmp/msprod.deb && rm /tmp/msprod.deb \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && apt-get purge -y gnupg && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Önce yalnızca bağımlılık dosyaları: kod değişince bağımlılık katmanı yeniden kurulmaz (önbellek).
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/app ./app
COPY backend/scripts ./scripts
# migrate.py migration'ları REPO_ROOT/database/migrations altında arar; imajda REPO_ROOT "/" olur.
COPY database/migrations /database/migrations

# Root OLMAYAN kullanıcı: uygulamada bir açık çıksa bile konteynerde yetkisi sınırlı kalır.
RUN useradd --system --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8000

# Orkestratörün ve `docker ps`'in "sağlıklı mı?" diyebilmesi için. /health veritabanına da bakar.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# --no-proxy-headers: X-Forwarded-For'u uvicorn DEĞİL uygulama okur (TRUSTED_PROXIES, sınanmış tek yer).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
