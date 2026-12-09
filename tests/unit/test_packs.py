"""Pack sizes as retailers say them (live A0, 2026-12-09: "half liter" was not recognised as 500 ml)."""

import pytest

from salesagent.domain.catalog import pack_key, pack_mentions

HALF_LITRE = (500.0, "ml")


@pytest.mark.parametrize("said", ["500 ml", "half liter", "half litre", "half a litre", "0.5 L", "0.5 litre", ".5 ltr",
                                  "1/2 litre", "½ litre", "आधा लीटर", "आधे लीटर", "aadha litre", "adha liter",
                                  "అర లీటర్", "ara litre"])
def test_every_way_of_saying_half_a_litre_is_the_500_ml_pack(said):
    assert pack_mentions(said) == {HALF_LITRE} == {pack_key("500 ml")}


@pytest.mark.parametrize("said, size", [("1 litre", (1000.0, "ml")), ("1000 ml", (1000.0, "ml")),
                                        ("पाँच लीटर", (5000.0, "ml")), ("5 ltr", (5000.0, "ml")),
                                        ("पाव किलो", (250.0, "g")), ("quarter kg", (250.0, "g")),
                                        ("डेढ़ लीटर", (1500.0, "ml")), ("100 g", (100.0, "g"))])
def test_sizes_compare_on_one_scale(said, size):
    assert pack_mentions(said) == {size}


def test_written_fractions_are_never_read_as_whole_litres():
    # Before: "1/2 litre" read as 2 litres and ".5 ltr" as 5 litres (the Saffola Gold 5 litre pack).
    assert (2000.0, "ml") not in pack_mentions("1/2 litre") and (5000.0, "ml") not in pack_mentions(".5 ltr")


@pytest.mark.parametrize("said", ["2 पीस", "half", "आधा", "3 कावाలి", "small bottle"])
def test_a_count_or_a_bare_fraction_is_not_a_pack(said):
    assert pack_mentions(said) == set()
