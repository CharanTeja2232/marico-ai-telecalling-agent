import datetime as dt
from decimal import Decimal

import pytest

from salesagent.db.ingest import WorkbookError, parse_brands, parse_pack_size, parse_window, parse_yes_no


@pytest.mark.parametrize("label, expected", [
    ("500 ml", (Decimal("500"), "ml")),
    ("1 litre", (Decimal("1"), "l")),
    ("5 litre", (Decimal("5"), "l")),
    ("340 g", (Decimal("340"), "g")),
    ("1 kg", (Decimal("1"), "kg")),
    ("40 g", (Decimal("40"), "g")),
    ("1.5 L", (Decimal("1.5"), "l")),
])
def test_pack_size(label, expected):
    assert parse_pack_size(label) == expected


@pytest.mark.parametrize("bad", ["", "large", "500", "2 boxes", "ml 500"])
def test_pack_size_rejects_unknown(bad):
    with pytest.raises(WorkbookError):
        parse_pack_size(bad)


def test_window():
    assert parse_window("15:00-17:00") == (dt.time(15), dt.time(17))
    assert parse_window(" 9:30 - 12:00 ") == (dt.time(9, 30), dt.time(12))


@pytest.mark.parametrize("bad", ["17:00-15:00", "noon", "15-17"])
def test_window_rejects_bad(bad):
    with pytest.raises(WorkbookError):
        parse_window(bad)


def test_brands():
    assert parse_brands("Set Wet, Nihar, Saffola") == ["Set Wet", "Nihar", "Saffola"]
    assert parse_brands("Parachute") == ["Parachute"]
    assert parse_brands(" Livon ,, Parachute ") == ["Livon", "Parachute"]


def test_yes_no_is_strict():
    assert parse_yes_no("Yes") is True
    assert parse_yes_no(" no ") is False
    with pytest.raises(WorkbookError):
        parse_yes_no("Y")  # a typo must not silently become "callable"
