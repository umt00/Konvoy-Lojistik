"""Parola kuralları (davet kabulü ve parola sıfırlama).

Amaç, "123456" gibi tahmini kolay parolaları engellemek ve parolanın kullanıcının kendi
e-postasından türetilmesini önlemektir. Kurallar bilerek SADE tutuldu (karmaşık "büyük harf + sembol
zorunlu" kuralları kullanıcıyı zayıf, tahmin edilebilir parolalara iter; uzunluk daha etkilidir).

Fonksiyon bir hata mesajı (Türkçe, kullanıcıya gösterilebilir) ya da None döndürür. Mesaj parolayı
İÇERMEZ.
"""

from __future__ import annotations

MIN_LENGTH = 10
# Üst sınır: çok uzun bir parola Argon2'yi gereksiz yavaşlatıp sunucuyu yormasın (DoS).
MAX_LENGTH = 128
# E-postanın yerel kısmı (@ öncesi) bu uzunluktan kısaysa "parola onu içermesin" kuralı uygulanmaz
# (çok kısa parçalar tesadüfen her parolada geçer).
MIN_LOCAL_PART_FOR_CONTAINS_CHECK = 4

# Çok bilinen parolalar (küçük harfe çevrilmiş). Kapsamlı bir sözlük değil, en bariz olanları
# engeller.
COMMON_PASSWORDS = frozenset(
    {
        "password12",
        "password123",
        "password1234",
        "1234567890",
        "12345678910",
        "0123456789",
        "qwertyuiop",
        "qwerty12345",
        "1q2w3e4r5t",
        "1qaz2wsx3e",
        "iloveyou12",
        "abc1234567",
        "parola1234",
        "parola12345",
        "sifre12345",
        "sifre123456",
        "admin12345",
        "welcome123",
        "letmein123",
        "konvoy1234",
    }
)


def check_password_policy(password: str, *, email: str) -> str | None:
    """Parola kurallara uyuyorsa None, uymuyorsa nedenini (Türkçe) döndürür."""
    if len(password) < MIN_LENGTH:
        return f"Parola en az {MIN_LENGTH} karakter olmalı."
    if len(password) > MAX_LENGTH:
        return f"Parola en fazla {MAX_LENGTH} karakter olabilir."
    lowered = password.lower()
    address = email.strip().lower()
    local = address.partition("@")[0]
    if lowered in (address, local):
        return "Parola e-posta adresinizle aynı olamaz."
    if len(local) >= MIN_LOCAL_PART_FOR_CONTAINS_CHECK and local in lowered:
        return "Parola e-posta adresinizi içermemeli."
    if len(set(password)) == 1:
        return "Parola tek bir karakterin tekrarından oluşamaz."
    if lowered in COMMON_PASSWORDS:
        return "Bu parola çok yaygın ve kolay tahmin edilir. Başka bir parola seçin."
    return None
