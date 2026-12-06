import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import settings
from fakes import RecordingBot


def _labels(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


def test_settings_home_has_no_manual_refresh_button(monkeypatch):
    sent = []
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Алкмар"})
    monkeypatch.setattr(settings.store, "learning_is_enabled", lambda _cid: False)

    asyncio.run(settings.send_home(RecordingBot(sent), "42"))

    rows = [[b.text for b in row] for row in sent[0]["reply_markup"].inline_keyboard]
    assert "🔄 Обновить" not in [label for row in rows for label in row]
    assert rows == [
        ["📍 Сменить локацию"], ["🔔 Все уведомления"], ["✈️ Начать отпуск"],
        ["📤 Экспорт данных"],
        ["#️⃣ Главная"],
    ]


def test_old_refresh_button_returns_to_current_settings(monkeypatch):
    edits = []
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Алкмар"})
    monkeypatch.setattr(settings.store, "learning_is_enabled", lambda _cid: False)

    class Message:
        async def edit_text(self, text, **kwargs):
            edits.append((text, kwargs))

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("legacy callback must edit the existing message")

    query = type("Query", (), {"message": Message()})()
    asyncio.run(settings.handle_callback(Bot(), "42", "set_refresh_data", query))

    assert edits
    assert "Обновляю данные" not in edits[0][0]
    assert "🔄 Обновить" not in _labels(edits[0][1]["reply_markup"])


def test_settings_home_shows_city_language_and_summary(monkeypatch):
    sent = []
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Алкмар", "country": "Нидерланды"})
    monkeypatch.setattr(settings, "preferences_count_line", lambda _cid: "Нидерландский B1+ · 1 кухня")
    monkeypatch.setattr(settings, "next_notification", lambda _cid: "Следующая: План на завтра сегодня в 20:00")
    monkeypatch.setattr(settings, "notif_on", lambda _cid, kind: kind == "evening_weather")
    monkeypatch.setattr(settings, "cuisines", lambda _cid: ["italian"])
    monkeypatch.setattr(settings.store, "load_wardrobe", lambda _cid: {"zones": {}})
    profile = {}
    monkeypatch.setattr(settings.store, "get_profile", lambda _cid: dict(profile))
    monkeypatch.setattr(settings.store, "mutate_profile",
                        lambda _cid, change: profile.update(change(dict(profile))[0]))

    asyncio.run(settings.send_home(RecordingBot(sent), "42"))

    text = sent[0]["text"]
    assert text == (
        "🎚️ Настройки\n\nЛокация: Алкмар, Нидерланды — по ней погода, поезда и афиша\n\n"
        "Уведомления: 1 включено · следующая — План на завтра сегодня в 20:00\n\n"
        "Отпуск: погода, Мой день, кухня и язык переключаются на страну поездки\n\n"
        "Экспорт данных: шкаф, продукты, словарь и любимое — в файл\n\n"
        "Здесь общие параметры бота. Свои данные разделов (шкаф, продукты, словарь, библиотека) — "
        "кнопкой «Настроить» внутри раздела."
    )
    bold = [text.encode("utf-16-le")[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")
            for e in sent[0]["entities"] if e.type == "bold"]
    assert bold[-4:] == ["Локация:", "Уведомления:", "Отпуск:", "Экспорт данных:"]
    callbacks = [b.callback_data for row in sent[0]["reply_markup"].inline_keyboard for b in row]
    assert "set_preferences" not in callbacks
    assert "set_notif" in callbacks
    asyncio.run(settings.send_home(RecordingBot(sent), "42"))  # пояснение — только при первом открытии
    assert sent[1]["text"].endswith("словарь и любимое — в файл")
