"""Pure business rules: no database."""

import datetime as dt
from decimal import Decimal

import pytest

from salesagent.db import models as m
from salesagent.domain.cart import reconfirm_threshold, validate_quantity
from salesagent.domain.catalog import check_unit, no_conversion_unit_in
from salesagent.domain.clock import IST, next_calling_slot, within_calling_hours
from salesagent.domain.errors import DomainError


def product(moq=1, unit="piece", name="Parachute Coconut Oil", pack="500 ml"):
    return m.Product(sku_id="PX", brand="Parachute", product_name=name, pack_size_label=pack, pack_qty=Decimal(500),
                     pack_uom="ml", category="Coconut oil", mrp_inr=Decimal(220), billing_price_inr=Decimal(176),
                     selling_unit=unit, moq_units=moq)


def code(fn):
    with pytest.raises(DomainError) as e:
        fn()
    return e.value.code


# --------------------------------------------------------------------------- quantities


def test_valid_quantity_and_removal():
    assert validate_quantity(product(), 5, available_units=11) == 5
    assert validate_quantity(product(), 5.0, available_units=11) == 5  # integral float is fine
    assert validate_quantity(product(), 0, available_units=0) == 0  # removing needs no stock


@pytest.mark.parametrize("qty", [2.5, -1, True, "5", None, float("inf"), float("nan"), Decimal("NaN")])
def test_fractional_negative_or_non_numeric_refused_never_rounded(qty):
    assert code(lambda: validate_quantity(product(), qty, available_units=11)) == "INVALID_QUANTITY"


def test_below_moq_refused_with_minimum():
    with pytest.raises(DomainError) as e:
        validate_quantity(product(moq=6), 4, available_units=50)
    assert e.value.code == "INVALID_QUANTITY" and e.value.hints["moq_units"] == 6


def test_stock_limits():
    assert code(lambda: validate_quantity(product(), 3, available_units=0)) == "OUT_OF_STOCK"
    with pytest.raises(DomainError) as e:
        validate_quantity(product(), 20, available_units=11)
    assert e.value.code == "EXCEEDS_STOCK" and e.value.hints["available_units"] == 11


def test_reconfirm_threshold(rules):
    assert reconfirm_threshold(2, rules) == 6.0
    assert reconfirm_threshold(0, rules) == rules.quantity.reconfirm_default_qty  # zero average: no division
    assert reconfirm_threshold(None, rules) == rules.quantity.reconfirm_default_qty


# --------------------------------------------------------------------------- units


@pytest.mark.parametrize("unit", ["box", "peti", "Carton", "case"])
def test_container_units_refused(unit):
    assert code(lambda: check_unit(product(), unit)) == "UNIT_CONVERSION_UNKNOWN"


@pytest.mark.parametrize("words", ["पैराशूट 500 ml के 2 बॉक्स", "2 box Parachute", "రెండు పెట్టె పంపండి"])
def test_retailer_words_override_llm_unit(words):
    """The LLM said 'piece', but the retailer said box: refuse (Phase 0, 9/9 runs)."""
    assert code(lambda: check_unit(product(), "piece", retailer_words=words)) == "UNIT_CONVERSION_UNKNOWN"


def test_count_words_fit_any_pack():
    check_unit(product(), "पीस")
    check_unit(product(), "bottles")
    check_unit(product(unit="1-litre pack", name="Saffola Gold", pack="1 litre"), "piece")  # "Saffola के 10 पीस"
    check_unit(product(unit="5-litre pack", name="Saffola Gold", pack="5 litre"), "पैक")


@pytest.mark.parametrize("unit", ["5-litre pack", "5 litre pack", "5-Litre  Pack", "packs"])
def test_unit_spelling_variants_are_the_same_unit(unit):
    """The real LLM sent '5 litre pack' for the '5-litre pack' selling unit and was refused."""
    check_unit(product(unit="5-litre pack", name="Saffola Gold", pack="5 litre"), unit)


@pytest.mark.parametrize("unit", ["500 ml", "500ml", "500 ML"])
def test_pack_size_in_the_unit_field_means_units(unit):
    """A real-LLM run sent unit='500 ml' for '3 pieces of Parachute 500 ml' and the line was refused."""
    check_unit(product(), unit)


def test_pack_size_is_not_a_back_door_for_other_measures():
    gold_5l = product(unit="5-litre pack", name="Saffola Gold", pack="5 litre")
    check_unit(gold_5l, "5 litre")  # "2 of the 5 litre" = 2 packs
    assert code(lambda: check_unit(gold_5l, "litre")) == "UNIT_MISMATCH"  # "10 litre": ask, don't divide
    assert code(lambda: check_unit(product(), "200 ml")) == "UNIT_MISMATCH"  # a different pack size


def test_measure_words_only_where_they_map_one_to_one():
    check_unit(product(unit="1-litre pack", name="Saffola Gold", pack="1 litre"), "litre")  # 10 L = 10 packs
    gold_5l = product(unit="5-litre pack", name="Saffola Gold", pack="5 litre")
    assert code(lambda: check_unit(gold_5l, "litre")) == "UNIT_MISMATCH"  # 10 L of 5 L packs: ask, don't divide
    assert code(lambda: check_unit(product(), "litre")) == "UNIT_MISMATCH"


def test_box_detection_is_word_bounded():
    assert no_conversion_unit_in("Set Wet deodorant 150 ml") is None
    assert no_conversion_unit_in("boxer shorts") is None
    assert no_conversion_unit_in("ek box dena") == "box"


# --------------------------------------------------------------------------- calling hours


def test_calling_hours(rules):
    assert within_calling_hours(dt.datetime(2026, 11, 20, 17, 0, tzinfo=IST), rules)
    assert not within_calling_hours(dt.datetime(2026, 11, 20, 20, 0, tzinfo=IST), rules)
    late = dt.datetime(2026, 11, 20, 19, 50, tzinfo=IST)
    assert next_calling_slot(late, rules) == dt.datetime(2026, 11, 21, 9, 0, tzinfo=IST)
    early = dt.datetime(2026, 11, 20, 6, 0, tzinfo=IST)
    assert next_calling_slot(early, rules) == dt.datetime(2026, 11, 20, 9, 0, tzinfo=IST)
