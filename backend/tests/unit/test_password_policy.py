"""core/password_policy.py birim testleri."""

from __future__ import annotations

import pytest

from app.core.password_policy import MAX_LENGTH, MIN_LENGTH, check_password_policy

EMAIL = "ayse.yilmaz@sirket.com"


@pytest.mark.parametrize(
    "password",
    [
        "dogru-at-pil-kalem-77",  # uzun cümle tarzı
        "Xk9#mPq2vL",  # tam 10 karakter
        "a" * (MAX_LENGTH - 1) + "b",  # üst sınırda, tek karakter tekrarı değil
        "parola-ucuncu-sayfa",  # "parola" kelimesi tek başına sorun değil
    ],
)
def test_good_passwords_are_accepted(password: str) -> None:
    assert check_password_policy(password, email=EMAIL) is None


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("kisa", "en az"),
        ("a" * (MIN_LENGTH - 1), "en az"),
        ("x" * (MAX_LENGTH + 1), "en fazla"),
        ("ayse.yilmaz@sirket.com", "aynı olamaz"),
        ("AYSE.YILMAZ@SIRKET.COM", "aynı olamaz"),
        ("ayse.yilmaz", "aynı olamaz"),
        ("benim-ayse.yilmaz-parolam", "içermemeli"),
        ("aaaaaaaaaaaa", "tekrarından"),
        ("1234567890", "yaygın"),
        ("Password123", "yaygın"),
        ("QWERTYUIOP", "yaygın"),
    ],
)
def test_bad_passwords_are_refused_with_a_clear_reason(password: str, fragment: str) -> None:
    message = check_password_policy(password, email=EMAIL)
    assert message is not None
    assert fragment in message
    assert password not in message  # parola mesaja sızmaz


def test_short_local_part_is_not_searched_inside_the_password() -> None:
    # "ab" gibi çok kısa yerel parçalar tesadüfen her parolada geçer; bu yüzden aranmaz.
    assert check_password_policy("tabanca-kalemlik-9", email="ab@sirket.com") is None
