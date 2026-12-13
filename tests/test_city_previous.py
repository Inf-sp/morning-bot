"""«Вернуть прежний город» на экране смены локации."""
import asyncio

import config
import settings
import store
import weather_location


def _settings_store(monkeypatch):
    data = {}
    monkeypatch.setattr(store, "pending_input", {})  # ожидание ввода — своё у каждого теста

    def mutate_kv(key, change):
        assert key == config.SETTINGS_FILE
        new, _ = change(dict(data))
        data.clear()
        data.update(new)
    monkeypatch.setattr(store, "mutate_kv", mutate_kv)
    monkeypatch.setattr(store, "get_settings", lambda cid: data.get(str(cid)) or {})
    return data


def test_own_city_change_remembers_previous_but_vacation_moves_do_not(monkeypatch):
    data = _settings_store(monkeypatch)
    store.set_settings("42", 52.6, 4.7, "Alkmaar", "Netherlands", "nl", remember_previous=True)
    store.set_settings("42", 50.8, 5.7, "Maastricht", "Netherlands", "nl", remember_previous=True)
    assert data["42"]["prev"] == {"lat": 52.6, "lon": 4.7, "city": "Alkmaar", "country": "Netherlands", "cc": "NL"}  # код — заглавными
    store.set_settings("42", -33.9, 18.4, "Cape Town", "South Africa", "za")  # переезд отпуска
    assert data["42"]["prev"]["city"] == "Alkmaar"


def test_city_input_offers_return_and_button_switches_back(monkeypatch):
    data = _settings_store(monkeypatch)
    store.set_settings("42", 52.6, 4.7, "Alkmaar", "Netherlands", "nl", remember_previous=True)
    store.set_settings("42", 50.8, 5.7, "Maastricht", "Netherlands", "nl", remember_previous=True)
    sent, saved = [], []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(settings.send_city_input(Bot(), "42"))
    button = sent[0]["reply_markup"].inline_keyboard[0][0]
    assert (button.text, button.callback_data) == ("Alkmaar, NL 🇳🇱", "set_city_r_0")
    assert store.pending_input.get("42") == "setcity"

    async def save(bot, cid, city, *args):
        saved.append(city)
        return True
    monkeypatch.setattr(weather_location, "_save_city", save)
    assert asyncio.run(weather_location.return_previous(Bot(), "42"))
    assert saved == [{"name": "Alkmaar", "latitude": 52.6, "longitude": 4.7, "country": "Netherlands",
                      "country_code": "NL"}]
    assert "42" not in store.pending_input


def test_no_previous_city_no_button(monkeypatch):
    _settings_store(monkeypatch)
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(settings.send_city_input(Bot(), "42"))
    rows = sent[0]["reply_markup"].inline_keyboard
    assert [[b.callback_data for b in row] for row in rows] == [["m_settings", "m_menu"]]  # только «Назад | Главная»


def test_city_change_lands_in_place_of_the_prompt_with_buttons(monkeypatch):
    from types import SimpleNamespace
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    import myday
    _settings_store(monkeypatch)
    monkeypatch.setattr(weather_location, "_city_prompt", {})
    monkeypatch.setattr(myday, "reset_day_cache", lambda _cid: None)
    built, sent, edited = [], [], []
    monkeypatch.setattr(weather_location, "_build_day_later", lambda *args: built.append(args[1:]))

    async def no_brief(*_a, **_k):
        raise AssertionError("«Мой день» не присылается сам — собирается фоном")
    monkeypatch.setattr(myday, "send_plany", no_brief)

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
            return SimpleNamespace(message_id=77)

        async def edit_message_text(self, **kwargs):
            edited.append(kwargs)

    screen = SimpleNamespace(message=SimpleNamespace(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("📍 Сменить локацию", callback_data="set_city")],
        [InlineKeyboardButton("📝 Выбрать предпочтения", callback_data="set_mydayprefs")]])))
    asyncio.run(settings.handle_callback(Bot(), "42", "set_city", screen))
    assert [b.callback_data for b in sent[0]["reply_markup"].inline_keyboard[-1]] == ["set_myday", "m_menu"]

    city = {"name": "Alkmaar", "latitude": 52.6, "longitude": 4.7, "country": "Netherlands", "country_code": "NL"}
    assert asyncio.run(weather_location._save_city(Bot(), "42", city))
    assert len(sent) == 1 and edited[0]["message_id"] == 77
    assert edited[0]["text"] == "✅ Город изменён на Alkmaar, NL 🇳🇱"  # код страны, не название
    rows = [[b.callback_data for b in row] for row in edited[0]["reply_markup"].inline_keyboard]
    assert rows == [["noop"]]  # пока собирается «Мой день» — только плашка, без «Назад | Главная»
    assert edited[0]["reply_markup"].inline_keyboard[0][0].text == "🏙️ Узнаю, чем интересен Alkmaar..."
    assert built == [("42", 77, "Alkmaar")]


def test_city_change_without_prompt_is_a_new_message_with_buttons(monkeypatch):
    import myday
    _settings_store(monkeypatch)
    monkeypatch.setattr(weather_location, "_city_prompt", {})
    monkeypatch.setattr(myday, "reset_day_cache", lambda _cid: None)
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    city = {"name": "Alkmaar", "latitude": 52.6, "longitude": 4.7, "country": "NL", "country_code": "NL"}
    asyncio.run(weather_location._save_city(Bot(), "42", city))
    assert sent[0]["text"] == "✅ Город изменён на Alkmaar, NL 🇳🇱"
    assert [[b.callback_data for b in row] for row in sent[0]["reply_markup"].inline_keyboard] == [["noop"]]


def _day_bot(markups, sent):
    class Bot:
        async def edit_message_reply_markup(self, **kwargs):
            markups.append([[b.callback_data for b in row] for row in kwargs["reply_markup"].inline_keyboard])
    return Bot()


def test_after_city_change_waiting_phrases_then_card_and_no_my_day(monkeypatch):
    import time as _time
    import myday
    markups, plany, warmed = [], [], []
    monkeypatch.setattr(weather_location, "_STAGE_SECONDS", 0.01)
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "NL"})

    def slow_intro(_cid):
        _time.sleep(0.05)
        return {"about": "Самый южный город Нидерландов", "sights": [], "taste": "", "fact": ""}
    monkeypatch.setattr(weather_location, "_city_intro", slow_intro)

    async def warm(cid):
        warmed.append(cid)

    async def send_plany(_bot, cid):
        plany.append(cid)
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    monkeypatch.setattr(myday, "send_plany", send_plany)
    bot = _day_bot(markups, [])

    async def send_message(**_k):
        pass
    bot.send_message = send_message
    asyncio.run(weather_location._card_after_city(bot, "42", 77, "Maastricht"))
    assert ["noop"] in markups[0]  # фразы меняются, пока собирается карточка
    assert markups[-1] == [] and plany == []  # карточка пришла — кнопок под подтверждением нет, «Мой день» не сам
    assert warmed == ["42"]  # «Мой день» собран заранее — кнопка откроется сразу


def test_slow_card_leaves_my_day_button(monkeypatch):
    import time as _time
    import myday
    markups = []
    monkeypatch.setattr(weather_location, "_STAGE_SECONDS", 0.01)
    monkeypatch.setattr(weather_location, "_CARD_LIMIT", 0.03)
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: _time.sleep(0.3) or {})

    async def warm(_cid):
        pass
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    asyncio.run(weather_location._card_after_city(_day_bot(markups, []), "42", 77, "Maastricht"))
    assert markups[-1] == [["m_myday"]]


def test_last_three_cities_are_buttons_newest_first(monkeypatch):
    data = _settings_store(monkeypatch)
    for lat, city in enumerate(("Alkmaar", "Maastricht", "Aachen", "Utrecht", "Alkmaar", "Leiden")):
        store.set_settings("42", lat, 4.7, city, "", "NL" if city != "Aachen" else "DE", remember_previous=True)
    assert [place["city"] for place in data["42"]["recent"]] == ["Alkmaar", "Utrecht", "Aachen"]  # без повторов
    assert data["42"]["prev"]["city"] == "Alkmaar"
    store.set_settings("42", -33.9, 18.4, "Cape Town", "", "ZA")  # переезд отпуска недавние не трогает
    assert [place["city"] for place in data["42"]["recent"]] == ["Alkmaar", "Utrecht", "Aachen"]
    sent, saved = [], []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(settings.send_city_input(Bot(), "42"))
    rows = [[(b.text, b.callback_data) for b in row] for row in sent[0]["reply_markup"].inline_keyboard]
    assert rows == [[("Alkmaar, NL 🇳🇱", "set_city_r_0")], [("Utrecht, NL 🇳🇱", "set_city_r_1")],
                    [("Aachen, DE 🇩🇪", "set_city_r_2")], [("⬅️ Назад", "m_settings"), ("#️⃣ Главная", "m_menu")]]

    async def save(bot, cid, city, *args):
        saved.append(city["name"])
        return True
    monkeypatch.setattr(weather_location, "_save_city", save)
    asyncio.run(settings.handle_callback(Bot(), "42", "set_city_r_2"))
    asyncio.run(settings.handle_callback(Bot(), "42", "set_city_prev"))  # старая кнопка — последний город
    assert saved == ["Aachen", "Alkmaar"]


def test_old_profile_with_prev_only_still_offers_it(monkeypatch):
    data = _settings_store(monkeypatch)
    data["42"] = {"city": "Leiden", "lat": 1, "lon": 2,
                  "prev": {"city": "Alkmaar", "lat": 52.6, "lon": 4.7, "country": "", "cc": "NL"}}
    assert [place["city"] for place in weather_location.recent_cities("42")] == ["Alkmaar"]


def test_old_lowercase_country_code_is_read_in_capitals(monkeypatch):
    monkeypatch.setattr(store, "_load", lambda _key: {"42": {"city": "Alkmaar", "cc": "nl", "lat": 52.6, "lon": 4.7}})
    assert store.get_settings("42")["cc"] == "NL"  # старая запись геопозиции: «Alkmaar, NL», не «nl»
