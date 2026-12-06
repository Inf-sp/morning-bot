from datetime import date, timedelta

import city_stats
import myday


def test_eurostat_price_level_and_city_rank(monkeypatch):
    def request(_service, url, params=None):
        if url.endswith("prc_ppp_ind"):
            return {"value": {"0": 117.3}, "dimension": {"time": {"category": {"index": {"2024": 0}}}}}
        return {  # urb_cpop1: freq × indic_ur × cities × time
            "id": ["freq", "indic_ur", "cities", "time"], "size": [1, 1, 4, 2],
            "dimension": {"cities": {"category": {
                "index": {"NL": 0, "NL001C": 1, "NL002C": 2, "DE001C": 3},
                "label": {"NL": "Nederland", "NL001C": "'s-Gravenhage", "NL002C": "Amsterdam (greater city)",
                          "DE001C": "Berlin"}}},
                "time": {"category": {"index": {"2023": 0, "2024": 1}}}},
            "value": {"0": 18000000, "2": 560000, "4": 918000, "5": None, "7": 3800000},
        }

    monkeypatch.setattr(city_stats, "_request", request)
    assert city_stats._cost("NL")[0]["text"] == "Цены в Нидерландах на 17% выше среднего по ЕС — Eurostat, 2024."
    # Amsterdam: 2024 пусто — берётся 2023; страна (NL) в рейтинг не входит.
    assert city_stats._europe("Amsterdam")[0]["text"] == "Amsterdam — 2-й по населению из 3 городов Европы — Eurostat."
    assert city_stats._europe("Alkmaar") == []


def test_world_bank_and_air_month(monkeypatch):
    def request(service, url, params=None):
        if service == "worldbank":
            value = 67312.4 if "GDP" in url else 3.66
            return [{"page": 1}, [{"value": value, "date": "2024"}]]
        today = date(2026, 12, 6)
        times, values = [], []
        for back in range(30, 0, -1):
            day = today - timedelta(days=back)
            for hour in (6, 15):
                times.append(f"{day.isoformat()}T{hour:02d}:00")
                values.append(55 if back <= 6 and hour == 15 else 25)  # 6 плохих дней
        times.append(f"{today.isoformat()}T10:00")
        values.append(99)  # сегодня не считается
        return {"hourly": {"time": times, "european_aqi": values}}

    monkeypatch.setattr(city_stats, "_request", request)
    assert city_stats._economy("NL")[0]["text"] == \
        "ВВП Нидерландов на человека — 67 000 $, безработица 3,7% — World Bank, 2024."
    text = city_stats._air("Amsterdam", 52.37, 4.9, today=date(2026, 12, 6))[0]["text"]
    assert text == "В Amsterdam за последний месяц воздух был хорошим 24 дня из 30."


def test_failed_source_keeps_its_previous_facts(monkeypatch):
    monkeypatch.setattr(city_stats, "_cost", lambda _cc: None)
    monkeypatch.setattr(city_stats, "_europe", lambda _city: [])
    monkeypatch.setattr(city_stats, "_economy", lambda _cc: [{"topic": "economy", "text": "Новое."}])
    monkeypatch.setattr(city_stats, "_air", lambda *_a: None)
    previous = [{"topic": "cost", "text": "Старое."}, {"topic": "economy", "text": "Старое э."}]
    assert city_stats.build("Amsterdam", "NL", previous=previous) == [
        {"topic": "cost", "text": "Старое."}, {"topic": "economy", "text": "Новое."}]


def test_city_fact_changes_topic_every_day(monkeypatch):
    import cbs
    monkeypatch.setattr(cbs, "topic_facts", lambda _city, fetch=False: [
        {"topic": "people", "text": "Люди 1."}, {"topic": "people", "text": "Люди 2."},
        {"topic": "safety", "text": "Безопасность."}])
    monkeypatch.setattr(city_stats, "facts", lambda *_a, **_k: [{"topic": "air", "text": "Воздух."}])
    place = {"cc": "NL", "city": "Amsterdam"}
    day = date(2026, 12, 6)
    seen = [myday._city_fact(place, day + timedelta(days=n)) for n in range(6)]
    assert all(seen[n] != seen[n + 1] for n in range(5))
    assert {"Люди 1.", "Люди 2.", "Безопасность.", "Воздух."} == set(seen)
    assert myday._city_fact({"cc": "BE", "city": "Gent"}, day) == ""
