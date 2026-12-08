"""Recommendation rules, including the build-plan §9 edge cases. Pure: no database."""

from decimal import Decimal

import pytest

from salesagent.recommend.rules import History, ProductInfo, cross_sell, due_reason, suggest_quantity, trade_up


def h(sku="P001", last=12, prev=10, avg=14, days=32):
    return History(sku, last, prev, avg, days)


def prod(sku, name, pack, base, category="Coconut oil", price=100, moq=1):
    """`base` is the pack size in ml or g."""
    return ProductInfo(sku, name, pack, Decimal(base), category, Decimal(price), moq)


# --------------------------------------------------------------------------- due


def test_due_when_the_last_order_has_run_out(rules):
    # 12 units at 14 a month last about 26 days; 32 days have passed
    assert "lasts about 26 days" in due_reason(h(), 31, rules)
    assert due_reason(h(days=20), 31, rules) is None


def test_zero_average_falls_back_to_purchase_frequency(rules):
    """Edge case: no division by zero; due only after the retailer's usual gap."""
    assert due_reason(h(avg=0, days=10), 31, rules) is None
    assert "usually order every 31 days" in due_reason(h(avg=0, days=40), 31, rules)


# --------------------------------------------------------------------------- quantity


def test_suggestion_covers_until_next_order_and_is_capped(rules):
    # 14 a month over 31 days = 15, under the cap of 1.5 x 12 = 18
    assert suggest_quantity(h(), purchase_frequency_days=31, moq=1, available_units=100, rules=rules).quantity == 15
    # 30 a month would be 31, capped at 1.5 x max(12, 10) = 18
    assert suggest_quantity(h(avg=30), purchase_frequency_days=31, moq=1, available_units=100,
                            rules=rules).quantity == 18


def test_suggestion_never_exceeds_live_stock(rules):
    s = suggest_quantity(h(), purchase_frequency_days=31, moq=1, available_units=11, rules=rules)
    assert (s.quantity, s.status) == (11, "suggest") and "11 in stock" in s.note


def test_moq_above_one_raises_small_suggestions(rules):
    s = suggest_quantity(h(last=2, prev=2, avg=2), purchase_frequency_days=15, moq=6, available_units=50, rules=rules)
    assert s.quantity == 6  # need is 1, but the minimum order is 6


def test_stock_below_moq_means_unavailable(rules):
    s = suggest_quantity(h(), purchase_frequency_days=31, moq=6, available_units=4, rules=rules)
    assert (s.quantity, s.status) == (0, "unavailable")


def test_reported_shelf_stock_reduces_or_cancels_the_suggestion(rules):
    s = suggest_quantity(h(), purchase_frequency_days=31, moq=1, available_units=100, rules=rules,
                         reported_shelf_stock=5)
    assert s.quantity == 10 and "5 still on the shelf" in s.note
    s = suggest_quantity(h(), purchase_frequency_days=31, moq=1, available_units=100, rules=rules,
                         reported_shelf_stock=40)
    assert (s.quantity, s.status) == (0, "not_needed")  # more on the shelf than they need: don't pitch


def test_zero_average_suggests_last_quantity(rules):
    s = suggest_quantity(h(avg=0, last=4), purchase_frequency_days=31, moq=1, available_units=100, rules=rules)
    assert s.quantity == 4


def test_negative_shelf_stock_is_a_bug(rules):
    with pytest.raises(ValueError):
        suggest_quantity(h(), purchase_frequency_days=31, moq=1, available_units=9, rules=rules,
                         reported_shelf_stock=-1)


# --------------------------------------------------------------------------- upsell and cross-sell

CATALOGUE = {p.sku_id: p for p in [
    prod("P001", "Parachute Coconut Oil", "500 ml", 500, price=176),
    prod("P002", "Parachute Coconut Oil", "200 ml", 200, price=84),
    prod("P016", "Parachute Hair Cream", "100 g", 100, category="Personal care", price=76),
    prod("P013", "Livon Serum", "50 ml", 50, category="Personal care", price=84),
    prod("P009", "Saffola Oats", "500 g", 500, category="Foods", price=152),
    prod("P010", "Saffola Oats", "1 kg", 1000, category="Foods", price=280),
    prod("P006", "Saffola Gold", "1 litre", 1000, category="Edible oil", price=168),
    prod("P003", "Parachute Coconut Oil", "1 litre", 1000, price=328),
]}
ALL_IN_STOCK = dict.fromkeys(CATALOGUE, 50)


def test_trade_up_only_for_heavy_buyers_with_bigger_pack_in_stock(rules):
    heavy = [h("P002", avg=14)]
    assert trade_up(heavy, CATALOGUE, ALL_IN_STOCK, rules)["sku_id"] == "P001"  # the next size up
    assert trade_up([h("P002", avg=4)], CATALOGUE, ALL_IN_STOCK, rules) is None  # below the volume threshold
    # 500 ml out of stock or already bought: the next size up is the 1 litre
    assert trade_up(heavy, CATALOGUE, {**ALL_IN_STOCK, "P001": 0}, rules)["sku_id"] == "P003"
    assert trade_up(heavy + [h("P001", avg=2)], CATALOGUE, ALL_IN_STOCK, rules)["sku_id"] == "P003"
    # every bigger pack out of stock: no trade-up
    assert trade_up(heavy, CATALOGUE, {**ALL_IN_STOCK, "P001": 0, "P003": 0}, rules) is None


def test_cross_sell_trusts_the_flag_only_when_history_agrees(rules):
    never_oats = [h("P002"), h("P006")]
    pick = cross_sell(workbook_flag="Saffola Oats cross-sell", history=never_oats, products=CATALOGUE,
                      stock=ALL_IN_STOCK, rules=rules)
    assert (pick["sku_id"], pick["source"]) == ("P009", "workbook_flag")
    buys_oats = [h("P002"), h("P010")]  # the flag contradicts history: fall back to adjacency
    pick = cross_sell(workbook_flag="Saffola Oats cross-sell", history=buys_oats, products=CATALOGUE,
                      stock=ALL_IN_STOCK, rules=rules)
    assert pick["source"] == "category_adjacency" and pick["name"] != "Saffola Oats"


def test_cross_sell_skips_already_bought_and_out_of_stock(rules):
    history = [h("P002"), h("P016")]  # coconut oil + already buys hair cream
    # coconut-oil adjacency is [hair cream, Livon 50 ml, ...]: hair cream is already bought -> Livon
    pick = cross_sell(workbook_flag="No clear opportunity", history=history, products=CATALOGUE,
                      stock=ALL_IN_STOCK, rules=rules)
    assert pick["sku_id"] == "P013" and pick["suggested_qty"] == rules.cross_sell.starter_qty
    # Livon out of stock, and nothing else adjacent in this small catalogue: no cross-sell at all
    assert cross_sell(workbook_flag="No clear opportunity", history=history, products=CATALOGUE,
                      stock={**ALL_IN_STOCK, "P013": 0}, rules=rules) is None


def test_trade_up_compares_packs_in_base_units(rules):
    """Review T1: '1 litre' is stored as 1 l and '500 ml' as 500 ml; the bigger pack must win."""
    from salesagent.recommend.rules import pack_base
    assert pack_base(Decimal(1), "l") > pack_base(Decimal(500), "ml")
    assert pack_base(Decimal(1), "kg") > pack_base(Decimal(500), "g")
    # heavy 500 ml buyer -> the 1 litre (500 ml was compared as 500 > 1 and never offered)
    assert trade_up([h("P001", avg=14)], CATALOGUE, ALL_IN_STOCK, rules)["sku_id"] == "P003"
    # heavy 1 litre buyer: nothing bigger exists; must not "trade up" to 200 ml
    assert trade_up([h("P003", avg=14)], CATALOGUE, ALL_IN_STOCK, rules) is None
    # heavy 1 kg oats buyer: must not be offered the 500 g
    assert trade_up([h("P010", avg=14)], CATALOGUE, ALL_IN_STOCK, rules) is None
    assert trade_up([h("P009", avg=14)], CATALOGUE, ALL_IN_STOCK, rules)["sku_id"] == "P010"
