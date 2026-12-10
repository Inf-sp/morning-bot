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
    assert data["42"]["prev"] == {"lat": 52.6, "lon": 4.7, "city": "Alkmaar", "country": "Netherlands", "cc": "nl"}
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
    assert (button.text, button.callback_data) == ("Вернуть Alkmaar 🇳🇱", "set_city_prev")
    assert store.pending_input.get("42") == "setcity"

    async def save(bot, cid, city, *args):
        saved.append(city)
        return True
    monkeypatch.setattr(weather_location, "_save_city", save)
    assert asyncio.run(weather_location.return_previous(Bot(), "42"))
    assert saved == [{"name": "Alkmaar", "latitude": 52.6, "longitude": 4.7, "country": "Netherlands",
                      "country_code": "nl"}]
    assert "42" not in store.pending_input


def test_no_previous_city_no_button(monkeypatch):
    _settings_store(monkeypatch)
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(settings.send_city_input(Bot(), "42"))
    assert sent[0]["reply_markup"] is None
