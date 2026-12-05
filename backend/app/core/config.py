"""Uygulama ayarları (ortam değişkenleri ve .env dosyası).

Ayarlar tek yerden okunur ve açılışta doğrulanır. Hatalı ya da güvensiz bir ayar varsa
(ör. zayıf JWT_SECRET) uygulama HİÇ AÇILMAZ ("fail-fast"); hatayı çalışırken değil,
başlatırken görmek istiyoruz.

Öncelik sırası: ortam değişkeni > repo kökündeki .env dosyası. Prod'da .env dosyası
bulunmaz; değerler ortam değişkeniyle (ya da secret yöneticisiyle) verilir.
"""

from __future__ import annotations

from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Literal, Self

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.logo import MAX_LOGO_BYTES

# backend/app/core/config.py -> repo kökü üç seviye yukarıdadır.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

# JWT imzalama anahtarının en kısa uzunluğu. HS256 için 32 bayt (256 bit) alt sınırdır.
MIN_JWT_SECRET_LENGTH = 32
# .env.example içindeki yer tutucu. Gerçek anahtar yerine yanlışlıkla bu kalmasın diye reddedilir.
PLACEHOLDER_PREFIX = "change-me"
# Erişim token'ı ömrü sınırları (dakika). Üst sınır yönerge SES-01 (15-120 dk); alt sınır 1,
# testlerin süre dolumunu kısa sürede sınayabilmesi için.
MIN_JWT_EXPIRE_MINUTES = 1
MAX_JWT_EXPIRE_MINUTES = 120
# Bir girişin yenilemeyle uzatılabileceği en uzun süre (saat).
MAX_SESSION_HOURS = 24
# İstek gövdesi üst sınırının ayarlanabileceği aralık (bayt). Alt sınır logo yüklemesi sığsın diye.
MAX_REQUEST_BODY_CEILING = 10 * 1024 * 1024
# Veritabanı zaman aşımlarının üst sınırı (saniye).
MAX_DB_TIMEOUT_SECONDS = 300
# TRUSTED_PROXIES için "ters vekil yok, doğrudan bağlanan adres istemcidir" anlamındaki açık değer.
NO_PROXY = "none"

IPNetwork = IPv4Network | IPv6Network


def _parse_networks(value: str) -> tuple[IPNetwork, ...]:
    """`10.0.0.5, 10.1.0.0/24` -> ağ listesi. Herkese güvenen (/0) ya da belirsiz değer hatadır."""
    networks: list[IPNetwork] = []
    for item in (part.strip() for part in value.split(",")):
        if not item:
            continue
        try:
            # strict: "10.0.0.5/24" gibi belirsiz yazım (adres mi ağ mı?) reddedilir.
            network = ip_network(item, strict=True)
        except ValueError:
            message = f"TRUSTED_PROXIES geçersiz öğe: {item!r} (IP ya da ağ olmalı)."
            raise ValueError(message) from None
        if network.prefixlen == 0:
            raise ValueError("TRUSTED_PROXIES herkese güvenemez (0.0.0.0/0, ::/0).")
        networks.append(network)
    return tuple(networks)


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
    # prod'da /docs (Swagger) kapatılır, MFA/HTTPS/vekil ayarı zorunlu olur.
    # VARSAYILANI YOK (yönerge CFG-01): değişken unutulursa sunucu sessizce geliştirme modunda
    # açılmasın, hiç açılmasın.
    app_env: Literal["local", "test", "prod"]

    # mssql+pyodbc://kullanici:sifre@sunucu:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server
    database_url: SecretStr
    # Veritabanı zaman aşımları (saniye, yönerge DB-04). Takılan bir sorgu ya da ulaşılamayan sunucu
    # iş parçacıklarını sonsuza kadar tutmasın: süre dolunca istek hata alır, havuz serbest kalır.
    db_connect_timeout_seconds: int = 10  # bağlantı kurma (giriş) süresi
    db_query_timeout_seconds: int = 30  # tek SQL komutunun en uzun süresi (kilit beklemesi dahil)
    db_pool_timeout_seconds: int = 10  # havuz doluyken boş bağlantı bekleme süresi

    # Token imzalama anahtarı. Sızarsa herkes geçerli token üretebilir; bu yüzden SecretStr
    # (repr/log'da "**********" görünür) ve asla log'a, hataya, yanıta yazılmaz.
    jwt_secret: SecretStr
    # Erişim token'ı ömrü (dakika). Yönerge SES-01: en çok 120. Ekran açıkken token
    # `POST /auth/refresh` ile sessizce yenilenir; kullanıcı gün içinde yeniden kod girmez.
    jwt_expire_minutes: int = 120
    # Bir girişin (parola + kod) en uzun ömrü (saat). Yenileme bu sınırı AŞAMAZ: süre dolunca
    # yeniden giriş gerekir. 10 saat = bir iş günü + pay.
    session_max_hours: int = 10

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

    # --- Davet ve parola sıfırlama bağlantıları ---
    # Bağlantıların kuracağı ekran adresi (ör. https://konvoy.ornek.com ya da http://10.1.2.3:5173).
    # Anahtar adresin # (parça) kısmında taşınır; böylece sunucu günlüklerine ve Referer başlığına
    # düşmez.
    app_public_url: str = "http://localhost:5173"
    invite_ttl_hours: int = 48
    reset_ttl_minutes: int = 30
    # Aynı kullanıcıya aynı amaçla iki bağlantı arası bekleme ve saatlik üst sınır (e-posta
    # yağdırmayı engeller).
    account_token_cooldown_seconds: int = 60
    account_token_max_per_hour: int = 5

    # --- Parola deneme sınırı (OQ-21). E-posta başına ve IP başına, pencere içinde ---
    login_max_failures: int = 5
    login_ip_max_failures: int = 30
    login_window_minutes: int = 15
    login_lock_minutes: int = 15
    # Güvenilir ters vekiller (DOS-03): virgülle ayrılmış IP ya da ağ (ör. "172.29.53.10" veya
    # "10.0.0.0/24"). YALNIZCA bu adreslerden gelen isteklerde `X-Forwarded-For` okunur ve gerçek
    # istemci IP'si oradan alınır (deneme sınırı ve denetim kaydı bunu kullanır). Boş ya da "none":
    # başlık hiç okunmaz, doğrudan bağlanan adres istemcidir. "*" ve 0.0.0.0/0 kabul EDİLMEZ (herkes
    # sahte IP yazabilirdi). Prod'da boş bırakılamaz: vekil yoksa bilinçli olarak "none" yazılır.
    trusted_proxies: str = ""
    # Bir isteğin gövdesi en çok bu kadar olabilir (bayt); aşan istek 413 alır ve gövdesi okunmaz.
    # En büyük meşru istek logo yüklemesidir (512 KB). Caddy de aynı sınırı uygular (Caddyfile).
    max_request_body_bytes: int = 1024 * 1024

    # --- E-posta (SMTP). Gmail: smtp.gmail.com, 587, starttls, uygulama şifresi ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    # Gönderen adresi. Gmail'de kullanıcı adıyla aynı olmalıdır.
    mail_from: str = ""
    # Alıcının gördüğü gönderen adı: "Konvoy <hesap@gmail.com>". İsteğe bağlı yanıt adresi.
    mail_from_name: str = "Konvoy"
    mail_reply_to: str = ""
    # E-posta başlığındaki marka logosu (https adresi). Boşsa metin başlığı görünür.
    mail_logo_url: str = ""

    # --- Log (OBS-01) ---
    # json: her satır tek satırlık JSON (log toplayıcı için). text: geliştirici için düz metin.
    # Boşsa ortama göre seçilir: prod'da json, diğerlerinde text.
    log_format: Literal["text", "json"] | None = None

    # --- Yapay zekâ: "Metinden Doldur" (P6) ---
    # ANA DÜĞME. Kapalıyken (`AI_ENABLED=false`) özellik TAMAMEN yok sayılır: ne yapay zekâ ne de
    # kural tabanlı ayrıştırma çalışır, uç nokta 404 döner. Açıkken `LLM_API_KEY` boşsa yalnızca
    # yerel kural tabanlı ayrıştırma çalışır ve hiçbir veri dışarı çıkmaz.
    ai_enabled: bool = True
    llm_provider: Literal["anthropic"] = "anthropic"
    llm_model: str = "claude-haiku-5-5"
    # GİZLİ. Boşsa yapay zekâ hizmetine hiç bağlanılmaz (kural tabanlı yedek yolu kullanılır).
    llm_api_key: SecretStr = SecretStr("")
    # Hizmet bu sürede yanıt vermezse yedek yola düşülür (BR-AI-02).
    llm_timeout_seconds: float = 10.0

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
        if not MIN_JWT_EXPIRE_MINUTES <= value <= MAX_JWT_EXPIRE_MINUTES:
            raise ValueError(
                f"JWT_EXPIRE_MINUTES {MIN_JWT_EXPIRE_MINUTES} ile {MAX_JWT_EXPIRE_MINUTES} "
                "arasında olmalı (yönerge SES-01; uzun oturum için yenileme kullanılır)."
            )
        return value

    @field_validator("max_request_body_bytes")
    @classmethod
    def body_limit_in_range(cls, value: int) -> int:
        if not MAX_LOGO_BYTES <= value <= MAX_REQUEST_BODY_CEILING:
            raise ValueError(
                f"MAX_REQUEST_BODY_BYTES {MAX_LOGO_BYTES} ile {MAX_REQUEST_BODY_CEILING} arasında "
                "olmalı (alt sınır: logo yüklemesi sığmalı)."
            )
        return value

    @field_validator(
        "db_connect_timeout_seconds", "db_query_timeout_seconds", "db_pool_timeout_seconds"
    )
    @classmethod
    def db_timeouts_in_range(cls, value: int) -> int:
        # 0 pyodbc'de "sınırsız" demektir; bilerek kabul edilmez.
        if not 1 <= value <= MAX_DB_TIMEOUT_SECONDS:
            raise ValueError(
                f"Veritabanı zaman aşımı 1 ile {MAX_DB_TIMEOUT_SECONDS} sn arasında olmalı."
            )
        return value

    @field_validator("session_max_hours")
    @classmethod
    def session_max_hours_in_range(cls, value: int) -> int:
        if not 1 <= value <= MAX_SESSION_HOURS:
            raise ValueError(f"SESSION_MAX_HOURS 1 ile {MAX_SESSION_HOURS} arasında olmalı.")
        return value

    @field_validator(
        "mfa_code_ttl_minutes",
        "mfa_max_attempts",
        "mfa_resend_cooldown_seconds",
        "mfa_max_codes_per_hour",
        "invite_ttl_hours",
        "reset_ttl_minutes",
        "account_token_cooldown_seconds",
        "account_token_max_per_hour",
        "login_max_failures",
        "login_ip_max_failures",
        "login_window_minutes",
        "login_lock_minutes",
        "smtp_port",
    )
    @classmethod
    def must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Bu ayar en az 1 olmalı.")
        return value

    @field_validator("llm_timeout_seconds")
    @classmethod
    def llm_timeout_must_be_positive(cls, value: float) -> float:
        if not 0 < value <= 60:
            raise ValueError("LLM_TIMEOUT_SECONDS 0 ile 60 arasında olmalı.")
        return value

    @field_validator("mail_from_name")
    @classmethod
    def from_name_must_be_plain_text(cls, value: str) -> str:
        """Başlığa yazılacağı için satır sonu/kontrol karakteri taşımamalı (başlık enjeksiyonu)."""
        cleaned = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in cleaned) or len(cleaned) > 80:
            raise ValueError("MAIL_FROM_NAME kontrol karakteri içeremez, en çok 80 karakter olur.")
        return cleaned

    @field_validator("mail_reply_to")
    @classmethod
    def reply_to_must_be_an_address(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned and ("@" not in cleaned or any(c in cleaned for c in "\r\n<>,; ")):
            raise ValueError("MAIL_REPLY_TO geçerli tek bir e-posta adresi olmalı.")
        return cleaned

    @field_validator("mail_logo_url")
    @classmethod
    def logo_url_must_be_https(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned and (
            not cleaned.startswith("https://") or any(c in cleaned for c in ' \r\n"<>')
        ):
            raise ValueError("MAIL_LOGO_URL https:// ile başlayan tek bir adres olmalı.")
        return cleaned

    @field_validator("app_public_url")
    @classmethod
    def public_url_must_be_a_plain_http_address(cls, value: str) -> str:
        """Sonundaki / atılır; yol/sorgu/parça içermeyen düz bir http(s) adresi olmalı."""
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")) or any(c in cleaned for c in "?#"):
            raise ValueError(
                "APP_PUBLIC_URL http:// veya https:// ile başlayan düz bir adres olmalı."
            )
        return cleaned

    @field_validator("trusted_proxies")
    @classmethod
    def trusted_proxies_must_be_networks(cls, value: str) -> str:
        """Her öğe geçerli bir IP/ağ olmalı; herkese güvenen değerler reddedilir."""
        cleaned = value.strip()
        if cleaned.lower() == NO_PROXY:
            return NO_PROXY
        _parse_networks(cleaned)  # geçersizse ValueError
        return cleaned

    @model_validator(mode="after")
    def check_trusted_proxies_in_prod(self) -> Self:
        """Canlıda vekil ayarı unutulursa herkes tek IP görünür, deneme sınırı herkesi kilitler."""
        if self.app_env == "prod" and not self.trusted_proxies:
            raise ValueError(
                "Prod ortamında TRUSTED_PROXIES tanımlı olmalı (ters vekilin IP'si ya da vekil "
                f'yoksa "{NO_PROXY}").'
            )
        return self

    @model_validator(mode="after")
    def check_public_url_in_prod(self) -> Self:
        """Canlıda bağlantılar (içlerinde parola belirleme anahtarı var) yalnızca HTTPS olabilir."""
        if self.app_env == "prod" and not self.app_public_url.startswith("https://"):
            raise ValueError("Prod ortamında APP_PUBLIC_URL https:// ile başlamalı.")
        return self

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
    def trusted_proxy_networks(self) -> tuple[IPNetwork, ...]:
        """TRUSTED_PROXIES'in ağ listesi ("none" ya da boşsa boş: başlık okunmaz)."""
        if self.trusted_proxies in ("", NO_PROXY):
            return ()
        return _parse_networks(self.trusted_proxies)

    @property
    def effective_log_format(self) -> Literal["text", "json"]:
        if self.log_format is not None:
            return self.log_format
        return "json" if self.app_env == "prod" else "text"

    @property
    def docs_enabled(self) -> bool:
        """Swagger/OpenAPI sayfaları prod'da kapalıdır (gereksiz saldırı yüzeyi)."""
        return self.app_env != "prod"


@lru_cache
def get_settings() -> Settings:
    """Ayarları bir kez okur, önbellekte tutar. Testte `get_settings.cache_clear()` kullan."""
    return Settings()  # zorunlu alanlar (DATABASE_URL, JWT_SECRET) ortamdan gelir
