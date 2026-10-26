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
