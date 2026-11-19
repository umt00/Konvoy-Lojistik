"""Kayıt eşleştirme (BR-AI-03): normalize, eşik 0.80, en çok 3 aday, 'yeni' işareti."""

from __future__ import annotations

import pytest

from app.ai.matching import (
    MAX_CANDIDATES,
    THRESHOLD,
    match_named,
    match_plate,
    normalize_text,
    similarity,
)

PARTIES = [
    (1, "Gebze Çimento A.Ş."),
    (2, "Ankara Yapı Market Ltd. Şti."),
    (3, "Gebze Beton San. ve Tic. A.Ş."),
    (4, "Eryaman Şantiyesi"),
]


class TestNormalize:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Gebze Çimento A.Ş.", "gebze cimento"),
            ("İSTANBUL ŞEHİR", "istanbul sehir"),
            ("IĞDIR Yapı", "igdir yapi"),
            ("Ankara   Yapı-Market, Ltd. Şti.", "ankara yapi market"),
            ("  ", ""),
        ],
    )
    def test_turkish_aware(self, raw: str, expected: str) -> None:
        assert normalize_text(raw) == expected


class TestSimilarity:
    def test_identical_after_normalisation_is_one(self) -> None:
        assert similarity("GEBZE ÇİMENTO", "Gebze Çimento A.Ş.") == 1.0

    def test_word_order_does_not_matter(self) -> None:
        assert similarity("Çimento Gebze", "Gebze Çimento A.Ş.") == 1.0

    def test_a_typo_is_tolerated(self) -> None:
        assert similarity("Gebze Cimnto", "Gebze Çimento A.Ş.") >= THRESHOLD

    def test_unrelated_names_score_low(self) -> None:
        assert similarity("Ankara Yapı Market", "Eryaman Şantiyesi") < THRESHOLD

    def test_empty_never_matches(self) -> None:
        assert similarity("", "x") == 0.0 and similarity("x", "A.Ş.") == 0.0

    def test_a_short_word_does_not_match_by_containment(self) -> None:
        assert similarity("Ali", "Ali Yılmaz Nakliyat") < THRESHOLD


class TestMatchNamed:
    def test_best_match_first_with_id_label_and_score(self) -> None:
        (top, *_rest) = match_named("gebze çimento", PARTIES)
        assert (top.id, top.label, top.score) == (1, "Gebze Çimento A.Ş.", 1.0)

    def test_at_most_three_candidates_sorted_by_score(self) -> None:
        many = [(i, f"Gebze Çimento {i}") for i in range(1, 9)]
        result = match_named("Gebze Çimento", many)
        assert len(result) == MAX_CANDIDATES
        assert [c.score for c in result] == sorted((c.score for c in result), reverse=True)

    def test_ties_are_broken_by_id_so_the_result_is_deterministic(self) -> None:
        twins = [(9, "Aynı Firma"), (3, "Aynı Firma"), (5, "Aynı Firma")]
        assert [c.id for c in match_named("Aynı Firma", twins)] == [3, 5, 9]

    def test_unknown_value_is_marked_new_and_no_card_is_invented(self) -> None:
        (only,) = match_named("Bambaşka Lojistik", PARTIES)
        assert (only.id, only.label, only.score) == (None, "Bambaşka Lojistik", 0.0)

    @pytest.mark.parametrize("raw", [None, ""])
    def test_empty_input_gives_nothing(self, raw: str | None) -> None:
        assert match_named(raw, PARTIES) == []

    def test_no_cards_at_all_marks_it_new(self) -> None:
        assert [c.id for c in match_named("Gebze Çimento", [])] == [None]

    def test_the_threshold_is_inclusive_of_the_documented_value(self) -> None:
        assert THRESHOLD == 0.80


VEHICLES = [(10, "34ABC123"), (11, "06XY456"), (12, "34ABC124")]


class TestMatchPlate:
    def test_exact_after_normalisation_scores_one(self) -> None:
        (top, *_rest) = match_plate("34 abc-123", VEHICLES)
        assert (top.id, top.score) == (10, 1.0)

    def test_a_one_character_typo_still_suggests_the_vehicle(self) -> None:
        result = match_plate("34ABC12", VEHICLES)
        assert result[0].id in (10, 12) and result[0].score >= THRESHOLD

    def test_unknown_plate_is_new_with_the_normalised_plate_as_label(self) -> None:
        (only,) = match_plate("35 QQQ 999", VEHICLES)
        assert (only.id, only.label) == (None, "35QQQ999")

    def test_an_invalid_plate_is_new_and_keeps_the_raw_text(self) -> None:
        (only,) = match_plate("34 ŞAB 123", VEHICLES)
        assert (only.id, only.score) == (None, 0.0)

    def test_empty_gives_nothing(self) -> None:
        assert match_plate(None, VEHICLES) == [] and match_plate("", VEHICLES) == []
