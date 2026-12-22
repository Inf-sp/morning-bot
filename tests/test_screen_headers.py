"""Картинка-шапка: на «Главной», в Настройках и на экранах «Настроить …»; остальные сообщения — без превью."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

from telegram.error import BadRequest
from telegram.ext import ExtBot

import cleanup
import config
from telegram_runtime import MenuCleanupBot
from ui import dictionary, food, grammar, headers, leisure, menu, onboarding, settings, vacation, wardrobe, weather


@pytest.mark.parametrize("screen, key", [
    (lambda: menu.welcome("Анна", "Alkmaar", "NL", "🇳🇱"), "home"),
    (lambda: menu.welcome(), "home"),
    (menu.inactivity_reminder, "home"),
    (onboarding.onboard_start, "home"),
    (settings.settings_home, "settings"),
    (settings.settings_trip, "settings"),
    (settings.notifications, "bell"),
    (lambda: settings.notification_kind("Журнал недели"), "bell"),
    (lambda: settings.notif_option("Журнал недели", "Какие выпуски"), "bell"),
    (lambda: settings.flight_filter("Бюджет", "budget"), "bell"),
    (settings.city_input, "city"),
    (lambda: weather.city_choice([("Alkmaar", "NL")]), "city"),
    (settings.myday_settings, "day"),
    (settings.myday_blocks, "day"),
    (settings.pollen_allergy, "pollen"),
    (lambda: leisure.read_themes_screen((("science", "🔭 Наука и космос"),), ("science",), {}), "reads"),
    (leisure.leisure_library_menu, "leisure"),
    (lambda: leisure.favorite_movies_home(12), "movies"),
    (lambda: SimpleNamespace(text=cleanup.COLLECTIONS["music_favorite_artists"]["title"] + " · 5"), "music"),
    (lambda: wardrobe.wardrobe_home_screen(36), "wardrobe"),
    (lambda: food.fridge_home(24), "fridge"),
    (lambda: dictionary.dict_overview(10, 2), "words"),
    (lambda: grammar.home([]), "grammar"),
    (vacation.vacation_screen, "trip"),
    (vacation.ask_city, "trip"),
    (lambda: vacation.trip_offer("Кейптаун"), "trip"),
    (lambda: vacation.extended("27 октября"), "trip"),
    (wardrobe.suitcase_ask, "trip"),
])
def test_quiet_screens_have_their_picture(screen, key):
    assert headers.key(screen().text) == key
    assert headers.picture(screen().text) == f"{config.COVERS_URL}/menu-{key}.png"


@pytest.mark.parametrize("text", [
    "", None, "Отпуск\nСъезди в Кейптаун.", "Настройки", "👔 Гардероб · Каждый день", "🍿 Досуг · Alkmaar, NL",
    "Мой день · Сб, 5 декабря · Alkmaar, NL 🇳🇱", "✅ Город изменён на Alkmaar, NL 🇳🇱", "https://example.com",
])
def test_results_and_plain_text_have_no_picture(text):
    assert headers.picture(text) == ""


def test_every_picture_is_in_the_repo():
    folder = Path(__file__).parents[1] / "assets/articles"
    assert {f"menu-{key}" for key in headers.SCREENS.values()} == {path.stem for path in folder.glob("menu-*.png")}


def _bot(monkeypatch, method, reject=""):
    calls = []

    async def call(_bot, *args, **kwargs):
        calls.append(kwargs)
        if reject and "link_preview_options" in kwargs:
            raise BadRequest(reject)
        return SimpleNamespace(message_id=1, reply_markup=None)

    monkeypatch.setattr(ExtBot, method, call)
    return MenuCleanupBot(token="123:abc"), calls


def test_header_goes_above_the_text_on_send_and_edit(monkeypatch):
    text = settings.settings_home().text
    bot, sent = _bot(monkeypatch, "send_message")
    asyncio.run(bot.send_message("42", text=text, disable_web_page_preview=True))
    bot, edited = _bot(monkeypatch, "edit_message_text")
    asyncio.run(bot.edit_message_text(text, chat_id="42", message_id=7, disable_web_page_preview=True))
    for kwargs in (sent[0], edited[0]):
        preview = kwargs["link_preview_options"]
        assert preview.url.endswith("/menu-settings.png") and preview.show_above_text and preview.prefer_large_media
        assert "disable_web_page_preview" not in kwargs  # вместе Telegram-библиотека их не принимает


def test_next_screen_without_header_removes_it(monkeypatch):
    bot, edited = _bot(monkeypatch, "edit_message_text")
    asyncio.run(bot.edit_message_text(text="Верх · 12 вещей", chat_id="42", message_id=7))
    assert edited == [{"text": "Верх · 12 вещей", "chat_id": "42", "message_id": 7, "disable_web_page_preview": True}]


def test_rejected_picture_does_not_lose_the_screen(monkeypatch):
    bot, sent = _bot(monkeypatch, "send_message", reject="Wrong web page content")
    asyncio.run(bot.send_message("42", text=settings.settings_home().text))
    assert len(sent) == 2 and sent[1]["disable_web_page_preview"] is True and "link_preview_options" not in sent[1]


def test_other_errors_are_not_repeated(monkeypatch):
    bot, edited = _bot(monkeypatch, "edit_message_text", reject="Message is not modified")
    with pytest.raises(BadRequest):
        asyncio.run(bot.edit_message_text(text=settings.settings_home().text, chat_id="42", message_id=7))
    assert len(edited) == 1
