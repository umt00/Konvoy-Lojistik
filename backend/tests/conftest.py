"""Tüm testlerin ortak ayarı.

JWT_SECRET: testler HER OTURUMDA rastgele üretilen geçici bir anahtar kullanır. Böylece
gerçek (.env içindeki) anahtar test sırasında hiç okunmaz, hiçbir yere sızmaz ve testler
imzalı token'ları kendi anahtarıyla üretip doğrulayabilir. Ortam değişkeni, .env dosyasının
önüne geçtiği için bu satır yeterlidir.

Bu dosya testler toplanmadan ÖNCE yüklenir; uygulama ayarları ise tembel okunduğu için
(`get_settings()` ilk çağrıda) sıralama sorunu olmaz.
"""

from __future__ import annotations

import os
import secrets

os.environ["JWT_SECRET"] = secrets.token_hex(32)
# 2 adımlı doğrulama (MFA) varsayılan olarak AÇIKTIR (güvenli varsayılan). Testlerin çoğu tek
# adımlı girişi sınar ve gerçek SMTP'ye ihtiyaç duymamalı; bu yüzden ortamda kapatılır.
# MFA'yı sınayan testler kendi ayarlarını (mfa_enabled=True + sahte gönderici) açıkça kurar.
os.environ["MFA_ENABLED"] = "false"
# APP_ENV'in varsayılanı yoktur (CFG-01); testler kendi ortamlarını açıkça söyler.
os.environ["APP_ENV"] = "test"

# Otomatik testler, geliştirme/ortak verinin yanında değil AYRI bir test veritabanında çalışsın diye
# TEST_DATABASE_URL (ortam değişkeni ya da .env) verilmişse DATABASE_URL'in yerine geçer. Ayarlar
# tembel okunduğu için (ilk `get_settings()` çağrısında) bu atama zamanında yapılmış olur.
# Ortak sunucuda `_test` ile bitmeyen veritabanını entegrasyon testleri reddeder
# (tests/db_guard.py).
from scripts.migrate import ENV_FILE, read_env_file

_test_url = os.environ.get("TEST_DATABASE_URL") or read_env_file(ENV_FILE).get("TEST_DATABASE_URL")
if _test_url:
    os.environ["DATABASE_URL"] = _test_url
elif not (os.environ.get("DATABASE_URL") or read_env_file(ENV_FILE).get("DATABASE_URL")):
    # .env'siz makine (temiz klon, CI'ın hızlı aşaması): birim testleri uygulamayı kurabilsin diye
    # ulaşılamayan bir yer tutucu. Entegrasyon testleri buna bağlanamaz ve atlanır.
    os.environ["DATABASE_URL"] = (
        "mssql+pyodbc://unset:unset@127.0.0.1:1/konvoy_unset_test"
        "?driver=ODBC+Driver+18+for+SQL+Server"
    )
