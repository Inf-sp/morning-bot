from datetime import date, datetime

import energy_prices
import myday
import settings
import util
from ui import myday as myday_ui

DAY = date(2026, 12, 12)
# Час 13–14 местного времени — 12:00–13:59 UTC зимой; дальше дорого.
DATA = {"Prices": [{"readingDate": f"2026-12-{11 + (h + 23) // 24:02d}T{(h + 23) % 24:02d}:00:00Z",
                    "price": 0.05 if h in (13, 14) else 0.30} for h in range(24)]}


def test_prices_are_cached_per_day_and_read_without_network(monkeypatch):
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    assert energy_prices.fetch(DAY, network=False) is None
    monkeypatch.setattr(energy_prices, "_download", lambda _day: DATA)
    prices = energy_prices.fetch(DAY)
    assert prices[13] == 0.05 and prices[20] == 0.30 and len(prices) == 24
    assert energy_prices.fetch(DAY, network=False) == prices


def test_quarter_hour_prices_average_into_the_hour():
    data = {"Prices": [{"readingDate": f"2026-12-12T12:{m:02d}:00Z", "price": p}
                       for m, p in ((0, 0.10), (15, 0.20), (30, 0.30), (45, 0.40))]}
    assert energy_prices._hourly(data) == {13: 0.25}


def test_cheapest_two_hours_in_the_rest_of_the_day():
    prices = {hour: 0.30 for hour in range(24)} | {3: 0.01, 4: 0.01, 13: 0.05, 14: 0.05}
    assert energy_prices.cheapest_window(prices, 9) == {"from": "13:00", "to": "15:00", "price": 0.05}
    assert energy_prices.cheapest_window(prices, 0)["from"] == "03:00"
    assert energy_prices.cheapest_window(prices, 23) is None  # до конца суток меньше двух часов
    assert energy_prices.cheapest_window({}, 9) is None


def test_my_day_power_line_only_in_netherlands(monkeypatch):
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(energy_prices, "_download", lambda _day: DATA)
    energy_prices.fetch(DAY)
    now = datetime(2026, 12, 12, 9, 10)
    assert myday._power_today({"cc": "NL"}, now) == {"from": "13:00", "to": "15:00", "price": 0.05}
    assert myday._power_today({"cc": "DE"}, now) is None
    text = myday_ui.day_summary("Сб, 12 декабря", "Alkmaar", power={"from": "13:00", "to": "15:00",
                                                                   "price": -0.012}).text
    assert "🔌 Дешевле всего 13:00–15:00 · −0,01 €/кВт·ч на бирже" in text


def test_power_block_is_home_only():
    assert ("power", "Дешёвое электричество") in settings.MYDAY_BLOCKS
    assert "power" in settings._MYDAY_HOME_ONLY
