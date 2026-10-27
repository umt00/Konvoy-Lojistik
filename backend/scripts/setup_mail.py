"""E-posta (2 adımlı doğrulama kodları) ayarını tek komutla kurar. Soruları sorar, dener, kaydeder.

Kullanım (backend/ klasöründen) ya da `scripts/setup_mail.sh`:

    source scripts/_env.sh
    .venv/bin/python scripts/setup_mail.py                    # Gmail (gerçek e-posta)
    .venv/bin/python scripts/setup_mail.py --preset mailpit   # yerel sahte kutu

Gmail akışı:
  1. Gmail adresini sorar.
  2. UYGULAMA ŞİFRESİNİ sorar (yazarken ekranda görünmez; boşluklu yapıştırabilirsin).
  3. O adrese bir test postası gönderir. Başarısız olursa nedenini Türkçe söyler ve .env'e DOKUNMAZ.
  4. Başarılıysa .env dosyasını günceller (izin 600), MFA_ENABLED=true yapar.

Şifre neden bu betikte girilir (sohbette ya da dosyaya elle değil)? Şifre hiçbir yere yazdırılmaz,
komut satırı argümanı olmaz (kabuk geçmişinde/süreç listesinde görünmezdi), yalnızca gizli girilir
ve doğrudan .env'e yazılır. Bu betik yalnızca BİR KEZ gerekir; müşteri başına tekrar edilmez.

Uygulama şifresi nasıl alınır: myaccount.google.com/apppasswords (Google hesabında 2 Adımlı
Doğrulama açık olmalı). Ayrıntı: backend/README.md.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

# `app` ve `scripts` paketleri backend/ klasöründedir; betik scripts/ içinden çalıştığı için
# yolu ekliyoruz.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.send_test_mail import explain

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
APP_PASSWORD_LENGTH = 16  # Google uygulama şifreleri 16 harftir
DEFAULT_FROM_NAME = "Konvoy"

GMAIL = {"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587", "SMTP_SECURITY": "starttls"}
MAILPIT = {
    "MFA_ENABLED": "true",
    "SMTP_HOST": "localhost",
    "SMTP_PORT": "1025",
    "SMTP_SECURITY": "none",
    "SMTP_USERNAME": "",
    "SMTP_PASSWORD": "",
    "MAIL_FROM": "noreply@konvoy.local",
    "MAIL_FROM_NAME": "Konvoy",
}


def normalize_app_password(raw: str) -> str:
    """Google'ın "abcd efgh ijkl mnop" biçimindeki şifresinden boşlukları atar."""
    return "".join(raw.split())


def check_app_password(password: str) -> str | None:
    """Şifre biçimi uygun değilse nedenini döndürür (uygunsa None). Şifreyi içermez."""
    if len(password) != APP_PASSWORD_LENGTH or not password.isalpha():
        return (
            f"Uygulama şifresi {APP_PASSWORD_LENGTH} harften oluşur (ör. 'abcd efgh ijkl mnop'). "
            "Girdiğiniz değer buna benzemiyor; Gmail'in NORMAL şifresi çalışmaz. "
            "myaccount.google.com/apppasswords adresinden üretin."
        )
    return None


def update_env(path: Path, updates: dict[str, str]) -> None:
    """`.env` dosyasında yalnızca verilen anahtarları günceller; yorumlar ve diğer satırlar korunur.

    Anahtar yoksa dosyanın sonuna eklenir. Yazma atomiktir (önce geçici dosya, sonra yer
    değiştirme) ve izin 600 yapılır; yarım kalan bir yazma .env'i bozmaz.
    """
    for key, value in updates.items():
        if "\n" in value or "\r" in value or "=" in key:
            raise ValueError(f"{key} değeri geçersiz karakter içeriyor")

    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(updates)
    result: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and key in remaining:
            result.append(f"{key}={remaining.pop(key)}")
        else:
            result.append(line)
    result.extend(f"{key}={value}" for key, value in remaining.items())

    descriptor, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write("\n".join(result) + "\n")
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def send_test(email: str, password: str) -> None:
    """Gmail'e bağlanıp aynı adrese test postası yollar. Hata olursa istisna fırlatır."""
    from app.core.mail import OutgoingMail, SmtpEmailSender

    SmtpEmailSender(
        host=GMAIL["SMTP_HOST"],
        port=int(GMAIL["SMTP_PORT"]),
        security="starttls",
        username=email,
        password=password,
        mail_from=email,
        from_name=DEFAULT_FROM_NAME,
    ).send(
        OutgoingMail(
            to=email,
            subject="Konvoy e-posta kurulumu",
            body="Bu bir test postasıdır. Bunu aldıysanız e-posta ayarlarınız doğru çalışıyor.\n",
        )
    )


def setup_gmail(
    email: str | None,
    *,
    env_path: Path = ENV_FILE,
    ask: Callable[[str], str] = input,
    ask_secret: Callable[[str], str] = getpass.getpass,
    tester: Callable[[str, str], None] = send_test,
    from_name: str | None = None,
) -> int:
    """Gmail kurulumunu yürütür. Girdi/gönderim fonksiyonları test için dışarıdan verilebilir."""
    address = (email or ask("Mail gönderecek Gmail adresiniz: ")).strip()
    if "@" not in address:
        print("Geçerli bir e-posta adresi girin.", file=sys.stderr)
        return 1
    password = normalize_app_password(ask_secret("Uygulama şifresi (ekranda görünmez): "))
    problem = check_app_password(password)
    if problem:
        print(problem, file=sys.stderr)
        return 1

    if from_name is None:
        from_name = ask(f"Alıcının göreceği gönderen adı [{DEFAULT_FROM_NAME}]: ").strip()
    from_name = from_name or DEFAULT_FROM_NAME
    if any(ord(char) < 32 for char in from_name) or len(from_name) > 80:
        print("Gönderen adı kontrol karakteri içeremez, en çok 80 karakter olur.", file=sys.stderr)
        return 1

    print(f"Test postası gönderiliyor: {address} ...")
    try:
        tester(address, password)
    except Exception as exc:  # her tür bağlantı/kimlik hatasını açıklamak bu betiğin işi
        print(f"BAŞARISIZ: {type(exc).__name__}", file=sys.stderr)
        print(explain(exc), file=sys.stderr)
        print(".env değiştirilmedi.", file=sys.stderr)
        return 1

    update_env(
        env_path,
        {
            **GMAIL,
            "SMTP_USERNAME": address,
            "SMTP_PASSWORD": password,
            "MAIL_FROM": address,
            "MAIL_FROM_NAME": from_name,
            "MFA_ENABLED": "true",
        },
    )
    print(f"Tamam. Test postası {address} kutusuna gitti (spam klasörüne de bakın).")
    print(".env güncellendi. Sunucuyu yeniden başlatın (scripts/dev.sh).")
    return 0


def setup_mailpit(env_path: Path = ENV_FILE) -> int:
    update_env(env_path, MAILPIT)
    print("Yerel sahte posta kutusu (Mailpit) ayarlandı.")
    print("Kodlar http://localhost:8025 adresinde görünür.")
    print("Kutuyu açmak için: docker compose up -d mail. Sunucuyu yeniden başlatın.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E-posta (2FA kodları) ayarını kurar.")
    parser.add_argument("--preset", choices=["gmail", "mailpit"], default="gmail")
    parser.add_argument("--email", help="Gmail adresi (verilmezse sorulur).")
    parser.add_argument("--name", help="Alıcının göreceği gönderen adı (varsayılan: Konvoy).")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=ENV_FILE,
        help="Yazılacak ayar dosyası (varsayılan: repo kökündeki .env; ortak ortamda "
        "deploy/.env.shared).",
    )
    args = parser.parse_args(argv)
    if args.preset == "mailpit":
        return setup_mailpit(args.env_file)
    return setup_gmail(args.email, env_path=args.env_file, from_name=args.name)


if __name__ == "__main__":
    sys.exit(main())
