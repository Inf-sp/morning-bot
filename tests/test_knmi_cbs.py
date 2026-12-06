from datetime import date, datetime, timedelta

import cbs
import config
import meteoalarm

NOW = datetime(2026, 11, 24, 9, 0, tzinfo=config.TZ)
ALKMAAR = (52.63, 4.75)
SQUARE = "52.0,4.0 53.0,4.0 53.0,5.5 52.0,5.5"  # Северная Голландия
EAST = "52.0,6.0 53.0,6.0 53.0,7.0 52.0,7.0"


def _warning(polygon, level="3; orange; Severe", kind="1; Wind", hours=(2, 10), now=NOW):
    return {"alert": {"info": [
        {"language": "nl-NL", "parameter": [], "area": []},
        {"language": "en-GB", "onset": (now + timedelta(hours=hours[0])).isoformat(),
         "expires": (now + timedelta(hours=hours[1])).isoformat(),
         "parameter": [{"valueName": "awareness_level", "value": level},
                       {"valueName": "awareness_type", "value": kind}],
         "area": [{"areaDesc": "Noord-Holland", "polygon": [polygon]}]}]}}


def test_official_knmi_warning_only_for_the_users_area(monkeypatch):
    monkeypatch.setattr(meteoalarm, "_feed", lambda _cc: [_warning(SQUARE), _warning(EAST, "2; yellow; Moderate")])
    found = meteoalarm.warnings_for(*ALKMAAR, now=NOW)
    assert [(item["level_ru"], item["type_ru"]) for item in found] == [("оранжевый", "ветер")]  # восток — не наш
    assert meteoalarm.line(found[0], now=NOW) == "Код оранжевый KNMI — ветер, с 11:00 до 19:00"
    monkeypatch.setattr(meteoalarm, "_feed", lambda _cc: None)
    assert meteoalarm.warnings_for(*ALKMAAR, now=NOW) is None  # сервис не ответил


def test_weather_warning_starts_with_the_official_knmi_line(monkeypatch):
    import weather_warn
    monkeypatch.setattr(weather_warn.store, "get_settings",
                        lambda _cid: {"city": "Alkmaar", "cc": "NL", "lat": ALKMAAR[0], "lon": ALKMAAR[1]})
    # Отсчёт — от текущего времени: предупреждение сверяется с сегодняшней датой.
    monkeypatch.setattr(meteoalarm, "_feed", lambda _cc: [_warning(SQUARE, hours=(-1, 3), now=datetime.now(config.TZ))])
    monkeypatch.setattr(weather_warn, "collect_context", lambda *_a: {})
    monkeypatch.setattr(weather_warn, "evaluate", lambda _ctx: [])  # свой расчёт ничего не нашёл
    msg = weather_warn.build_warning({}, "42")
    assert msg is not None and msg.text.startswith("💨 Погодное предупреждение\n\nГород: Alkmaar\n")
    assert "\n\nКод оранжевый KNMI — ветер, до" in msg.text and "Причина" not in msg.text
    utf16 = msg.text.encode("utf-16-le")
    assert "ветер" in [utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le") for e in msg.entities]


def test_knmi_line_names_the_day_once():
    now = datetime(2026, 12, 5, 19, 0, tzinfo=config.TZ)
    item = {"level_ru": "жёлтый", "type_ru": "туман", "onset": datetime(2026, 12, 6, 0, 0, tzinfo=config.TZ),
            "expires": datetime(2026, 12, 6, 10, 0, tzinfo=config.TZ)}
    assert meteoalarm.line(item, now) == "Код жёлтый KNMI — туман, завтра с 00:00 до 10:00"
    # Накануне «Завтра» уже в заголовке — время без слова дня.
    assert meteoalarm.line_parts(item, now, day=now.date() + timedelta(days=1)) == (
        "Код жёлтый KNMI — ", "туман", ", с 00:00 до 10:00")
    late = {**item, "onset": datetime(2026, 12, 6, 22, 0, tzinfo=config.TZ),
            "expires": datetime(2026, 12, 7, 10, 0, tzinfo=config.TZ)}
    assert meteoalarm.line(late, now, day=now.date() + timedelta(days=1)) == (
        "Код жёлтый KNMI — туман, с 22:00 до послезавтра 10:00")  # не «до завтра» в сообщении про завтра


def test_cbs_city_facts_take_the_latest_filled_year_by_title(monkeypatch):
    saved = {}
    monkeypatch.setattr(cbs.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(cbs.store, "mutate_kv", lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))

    def get(path, table=cbs._KERN):
        if table != cbs._KERN:
            return None  # безопасность и инфляция недоступны — остальные факты есть
        if path.startswith("/RegioS"):
            return [{"Key": "GM0361  ", "Title": "Alkmaar"}]
        if path.startswith("/DataProperties"):
            return [{"Key": "TotaleBevolking_1", "Title": "Totale bevolking"},
                    {"Key": "k_65Tot80Jaar_8", "Title": "65 tot 80 jaar"},
                    {"Key": "k_80JaarOfOuder_9", "Title": "80 jaar of ouder"},
                    {"Key": "Bevolkingsdichtheid_27", "Title": "Bevolkingsdichtheid"}]
        return [{"Perioden": "1995JJ00", "TotaleBevolking_1": 93011.0, "k_65Tot80Jaar_8": 8770.0,
                 "k_80JaarOfOuder_9": 2535.0, "Bevolkingsdichtheid_27": 3526.0},
                {"Perioden": "2025JJ00", "TotaleBevolking_1": 111000.0, "k_65Tot80Jaar_8": 15000.0,
                 "k_80JaarOfOuder_9": 5000.0, "Bevolkingsdichtheid_27": None}]

    monkeypatch.setattr(cbs, "_get", get)
    found = cbs.facts("Alkmaar")
    assert found[0] == "В Alkmaar живёт 111 000 человек — данные CBS за 2025 год."
    assert "Плотность населения Alkmaar — 3 526 человек на км²." in found  # 2025 пусто — последний заполненный
    assert "18% жителей Alkmaar старше 65 лет." in found
    assert cbs.fact_of_day("Alkmaar", date(2026, 11, 24)) in found  # без сети, из кэша


def test_cbs_adds_rent_income_crime_and_inflation_with_topics(monkeypatch):
    saved = {}
    monkeypatch.setattr(cbs.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(cbs.store, "mutate_kv", lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))

    def get(path, table=cbs._KERN):
        if table == cbs._CRIME:
            if path.startswith("/SoortMisdrijf"):
                return [{"Key": "0.0.0 ", "Title": "Totaal misdrijven"}, {"Key": "1.1.1 ", "Title": "Diefstal"}]
            if path.startswith("/DataProperties"):
                return [{"Key": "Totaal_1", "Title": "Totaal geregistreerde misdrijven"},
                        {"Key": "Per1000_3", "Title": "Geregistreerde misdrijven per 1000 inwoners"}]
            return [{"SoortMisdrijf": "0.0.0 ", "Perioden": "2023JJ00", "Per1000_3": 70.2},
                    {"SoortMisdrijf": "0.0.0 ", "Perioden": "2024JJ00", "Per1000_3": 68.4},
                    {"SoortMisdrijf": "1.1.1 ", "Perioden": "2024JJ00", "Per1000_3": 20.0}]
        if table == cbs._CPI:
            if path.startswith("/Bestedingscategorieen"):
                return [{"Key": "T001112 ", "Title": "000000 Alle bestedingen"}]
            if path.startswith("/DataProperties"):
                return [{"Key": "JaarmutatieCPI_1", "Title": "Jaarmutatie CPI"}]
            return [{"Perioden": "2026MM09", "JaarmutatieCPI_1": 3.3}, {"Perioden": "2026MM10", "JaarmutatieCPI_1": 3.1},
                    {"Perioden": "2025JJ00", "JaarmutatieCPI_1": 3.2}]
        if path.startswith("/RegioS"):
            return [{"Key": "GM0363", "Title": "Amsterdam"}]
        if path.startswith("/DataProperties"):
            return [{"Key": "Huur_1", "Title": "Huurwoningen totaal"},
                    {"Key": "Ink_2", "Title": "Gemiddeld besteedbaar inkomen per huishouden"}]
        return [{"Perioden": "2024JJ00", "Huur_1": 52.4, "Ink_2": 41.3}]

    monkeypatch.setattr(cbs, "_get", get)
    found = {item["topic"]: item["text"] for item in cbs.topic_facts("Amsterdam")}
    assert found["housing"] == "В Amsterdam 52% домов и квартир сдаются в аренду — CBS, 2024."
    assert found["income"] == "Средний доход домохозяйства в Amsterdam — 41 300 € в год, данные CBS за 2024 год."
    assert found["safety"] == "В Amsterdam 68 преступлений на 1000 жителей за год — CBS, 2024."
    assert found["prices"] == "Инфляция в Нидерландах — 3,1% в октябре, данные CBS."


def test_old_cbs_cache_with_plain_strings_still_works(monkeypatch):
    import config as cfg
    monkeypatch.setattr(cbs.store, "_load", lambda key: {"alkmaar": {"v": 1, "ts": 0, "facts": ["Факт."]}}
                        if key == cfg.CBS_FACTS_KEY else None)
    assert cbs.topic_facts("Alkmaar", fetch=False) == [{"topic": "people", "text": "Факт."}]
