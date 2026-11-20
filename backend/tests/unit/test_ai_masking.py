"""Kişisel veri maskeleme (BR-AI-04, KVKK): TC kimlik, telefon, IBAN, e-posta YZ'ya gitmez."""

from __future__ import annotations

import pytest

from app.ai.masking import mask_personal_data


def masked(text: str) -> str:
    return mask_personal_data(text).text


class TestTckn:
    def test_eleven_digit_id_is_masked_and_never_survives(self) -> None:
        result = mask_personal_data("Şoför Ali, TC: 12345678901. Gidecek.")
        assert result.text == "Şoför Ali, TC: [TCKN]. Gidecek." and result.tckn == 1
        assert "12345678901" not in result.text

    @pytest.mark.parametrize("text", ["10000000000", "99999999999", "a12345678901b"])
    def test_boundaries(self, text: str) -> None:
        assert "[TCKN]" in masked(text)

    @pytest.mark.parametrize(
        "text",
        [
            "01234567890",  # 0 ile başlayan 11 hane kimlik değildir
            "123456789012",  # 12 hane
            "1234567890123456",  # 16 hane (kart no vb.): TCKN diye parçalanmaz
            "12.345.678.901",  # binlik ayraçlı miktar
        ],
    )
    def test_not_an_id(self, text: str) -> None:
        assert "[TCKN]" not in masked(text)

    def test_every_id_in_a_text_is_masked(self) -> None:
        result = mask_personal_data("11111111110 ve 22222222220, 33333333330")
        assert (
            result.tckn == 3
            and "[TCKN]" in result.text
            and not any(c.isdigit() for c in result.text)
        )


class TestPhone:
    @pytest.mark.parametrize(
        "phone",
        [
            "0532 123 45 67",
            "05321234567",
            "5321234567",
            "+90 532 123 45 67",
            "+90 (532) 123-45-67",
            "0090 532 123 45 67",
            "0212 555 00 11",
            "(0212) 555 00 11",
            "0 532 123 45 67",
            "532.123.45.67",
            "90 532 123 45 67",
        ],
    )
    def test_turkish_formats_are_masked(self, phone: str) -> None:
        result = mask_personal_data(f"Ara: {phone} acil")
        assert result.text == "Ara: [TEL] acil" and result.phone == 1

    def test_two_numbers_are_both_masked(self) -> None:
        assert mask_personal_data("0532 123 45 67 / 0212 555 00 11").phone == 2

    def test_digits_of_the_number_never_survive(self) -> None:
        assert not any(c.isdigit() for c in masked("tel 0532 123 45 67"))


class TestDispatchDataIsLeftAlone:
    @pytest.mark.parametrize(
        "text",
        [
            "34 ABC 123 plakalı araç",
            "34ABC123",
            "06 AB 1234",
            "26 ton çimento",
            "27.460 kg",
            "27,46 ton",
            "12.500,50 TL",
            "20.11.2026 tarihinde",
            "yarın sabah 08:30",
            "dorse 06 XY 456",
        ],
    )
    def test_plates_quantities_and_dates_are_not_masked(self, text: str) -> None:
        result = mask_personal_data(text)
        assert result.text == text and result.total == 0


class TestOther:
    def test_iban_with_and_without_spaces(self) -> None:
        assert masked("IBAN TR33 0006 1005 1978 6457 8413 26 yatır") == "IBAN [IBAN] yatır"
        assert masked("TR330006100519786457841326") == "[IBAN]"

    def test_email(self) -> None:
        result = mask_personal_data("yaz: ali.yilmaz+is@firma.com.tr lütfen")
        assert result.text == "yaz: [EPOSTA] lütfen" and result.email == 1

    def test_counts_never_contain_values_and_total_adds_up(self) -> None:
        result = mask_personal_data(
            "TC 12345678901 tel 0532 123 45 67 a@b.com TR330006100519786457841326"
        )
        assert (result.tckn, result.phone, result.email, result.iban) == (1, 1, 1, 1)
        assert result.total == 4

    def test_masking_is_idempotent(self) -> None:
        once = masked("TC 12345678901 tel 0532 123 45 67")
        assert masked(once) == once

    def test_an_id_is_not_mistaken_for_a_phone_number(self) -> None:
        result = mask_personal_data("12345678901")
        assert (result.tckn, result.phone) == (1, 0)

    def test_empty_text(self) -> None:
        assert mask_personal_data("").total == 0
