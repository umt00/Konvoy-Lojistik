"""Uygulama ayarları (ortam değişkenleri ve .env dosyası).

Ayarlar tek yerden okunur ve açılışta doğrulanır. Hatalı ya da güvensiz bir ayar varsa
(ör. zayıf JWT_SECRET) uygulama HİÇ AÇILMAZ ("fail-fast"); hatayı çalışırken değil,
başlatırken görmek istiyoruz.

Öncelik sırası: ortam değişkeni > repo kökündeki .env dosyası. Prod'da .env dosyası
bulunmaz; değerler ortam değişkeniyle (ya da secret yöneticisiyle) verilir.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repo kökü üç seviye yukarıdadır.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

# JWT imzalama anahtarının en kısa uzunluğu. HS256 için 32 bayt (256 bit) alt sınırdır.
MIN_JWT_SECRET_LENGTH = 32
# .env.example içindeki yer tutucu. Gerçek anahtar yerine yanlışlıkla bu kalmasın diye reddedilir.
PLACEHOLDER_PREFIX = "change-me"


class Settings(BaseSettings):
    """Uygulama ayarları. Alan adları ortam değişkeni adlarının küçük harfli hâlidir."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",  # .env içinde MSSQL_* gibi bu sınıfın bilmediği anahtarlar olabilir
        # Doğrulama hatasında girilen değer (secret dahil) mesaja yazılmasın.
        hide_input_in_errors=True,
    )

    # local = geliştirici makinesi, test = otomatik testler, prod = canlı.
    # prod'da /docs (Swagger) kapatılır.
    app_env: Literal["local", "test", "prod"] = "local"

    # mssql+pyodbc://kullanici:sifre@sunucu:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server
    database_url: SecretStr

    # Token imzalama anahtarı. Sızarsa herkes geçerli token üretebilir; bu yüzden SecretStr
    # (repr/log'da "**********" görünür) ve asla log'a, hataya, yanıta yazılmaz.
    jwt_secret: SecretStr
    # Token ömrü (dakika). Rapor ADR-09: 8 saat = bir iş günü.
    jwt_expire_minutes: int = 480

    # Virgülle ayrılmış izinli tarayıcı kökenleri (frontend adresi). Boşsa CORS kapalıdır.
    cors_origins: str = ""

    # --- 2 adımlı doğrulama (MFA): e-posta + parola, sonra e-postaya gelen 6 haneli kod ---
    # Açıkken giriş iki adımlıdır. Güvenli varsayılan: AÇIK. Geliştirmede SMTP hazır değilken
    # geçici olarak MFA_ENABLED=false yapılabilir; prod'da kapatılamaz (aşağıdaki doğrulayıcı).
    mfa_enabled: bool = True
    # Kodun ve doğrulama biletinin ömrü (dakika).
    mfa_code_ttl_minutes: int = 10
    # Bir kodda izin verilen yanlış deneme; dolunca kod yanar, yeniden parola girilmelidir.
    mfa_max_attempts: int = 5
    # Aynı kullanıcıya iki kod arasında beklenmesi gereken süre (saniye).
    mfa_resend_cooldown_seconds: int = 60
    # Bir kullanıcıya son 1 saatte gönderilebilecek en fazla kod (e-posta yağdırmayı engeller).
    mfa_max_codes_per_hour: int = 5

    # --- E-posta (SMTP). Gmail: smtp.gmail.com, 587, starttls, uygulama şifresi ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    # Gönderen adresi. Gmail'de kullanıcı adıyla aynı olmalıdır.
    mail_from: str = ""

    @field_validator("jwt_secret")
    @classmethod
    def jwt_secret_must_be_strong(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if len(secret) < MIN_JWT_SECRET_LENGTH or secret.startswith(PLACEHOLDER_PREFIX):
            # Değerin kendisini mesaja KOYMAYIZ.
            raise ValueError(
                f"JWT_SECRET en az {MIN_JWT_SECRET_LENGTH} karakter olmalı ve yer tutucu "
                "olmamalı. Üretmek için: openssl rand -hex 32"
            )
        return value

    @field_validator("jwt_expire_minutes")
    @classmethod
    def expire_minutes_must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("JWT_EXPIRE_MINUTES en az 1 olmalı.")
        return value

    @field_validator(
        "mfa_code_ttl_minutes",
        "mfa_max_attempts",
        "mfa_resend_cooldown_seconds",
        "mfa_max_codes_per_hour",
        "smtp_port",
    )
    @classmethod
    def must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Bu ayar en az 1 olmalı.")
        return value

    @model_validator(mode="after")
    def check_mfa_requirements(self) -> Self:
        """MFA ayarlarının tutarlılığı. Hata mesajları değer içermez (şifre sızmasın)."""
        if self.app_env == "prod" and not self.mfa_enabled:
            raise ValueError("Prod ortamında MFA_ENABLED kapatılamaz.")
        if not self.mfa_enabled:
            return self
        if not self.smtp_host or not self.mail_from:
            raise ValueError(
                "MFA_ENABLED açıkken SMTP_HOST ve MAIL_FROM tanımlı olmalı "
                "(geliştirmede geçici olarak MFA_ENABLED=false yapabilirsin)."
            )
        if "@" not in self.mail_from:
            raise ValueError("MAIL_FROM geçerli bir e-posta adresi olmalı.")
        has_user = bool(self.smtp_username)
        has_password = bool(self.smtp_password.get_secret_value())
        if has_user != has_password:
            raise ValueError("SMTP_USERNAME ve SMTP_PASSWORD birlikte tanımlanmalı.")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS_ORIGINS metnini listeye çevirir (boşlukları ve boş öğeleri atar)."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def docs_enabled(self) -> bool:
        """Swagger/OpenAPI sayfaları prod'da kapalıdır (gereksiz saldırı yüzeyi)."""
        return self.app_env != "prod"


@lru_cache
def get_settings() -> Settings:
    """Ayarları bir kez okur, önbellekte tutar. Testte `get_settings.cache_clear()` kullan."""
    return Settings()  # zorunlu alanlar (DATABASE_URL, JWT_SECRET) ortamdan gelir
