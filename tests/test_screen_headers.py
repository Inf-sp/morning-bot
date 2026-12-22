"""Картинка-шапка: на «Главной», в Настройках и на экранах «Настроить …»; остальные сообщения — без превью."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ExtBot

import bot_callbacks
import cleanup
import config
import telegram_runtime
import util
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
    assert len(screen().text.encode("utf-16-le")) // 2 <= telegram_runtime._CAPTION_MAX  # длиннее — Telegram не примет подпись


@pytest.mark.parametrize("text", [
    "", None, "Отпуск\nСъезди в Кейптаун.", "Настройки", "👔 Гардероб · Каждый день", "🍿 Досуг · Alkmaar, NL",
    "Мой день · Сб, 5 декабря · Alkmaar, NL 🇳🇱", "✅ Город изменён на Alkmaar, NL 🇳🇱", "https://example.com",
])
def test_results_and_plain_text_have_no_picture(text):
    assert headers.key(text) == ""


def test_every_picture_is_in_the_repo():
    folder = Path(__file__).parents[1] / "assets/articles"
    assert {f"menu-{key}" for key in headers.SCREENS.values()} == {path.stem for path in folder.glob("menu-*.png")}


KB = InlineKeyboardMarkup([[InlineKeyboardButton("Назад", callback_data="m_settings")]])


@pytest.fixture
def chat(monkeypatch):
    """Бот и журнал вызовов Telegram [(метод, аргументы)]; reject — {метод: ошибка}. Фото текстом не правится."""
    calls, reject = [], {}
    monkeypatch.setattr(telegram_runtime, "_headers", {})
    monkeypatch.setattr(telegram_runtime, "_header_files", {})

    def method(name):
        async def call(_bot, *args, **kwargs):
            calls.append((name, {**({"chat_id": args[0]} if args and name.startswith("send") else {}), **kwargs}))
            if name in reject:
                raise BadRequest(reject[name])
            photo = (SimpleNamespace(file_id="FILE"),) if name in ("send_photo", "edit_message_media") else None
            return SimpleNamespace(message_id=kwargs.get("message_id") or 100 + len(calls), photo=photo, reply_markup=KB)
        return call

    for name in ("send_message", "send_photo", "edit_message_text", "edit_message_caption", "edit_message_media",
                 "delete_message"):
        monkeypatch.setattr(ExtBot, name, method(name))
    return MenuCleanupBot(token="123:abc"), calls, reject


def _edit(bot, text, message_id=7):
    return asyncio.run(bot.edit_message_text(text=text, chat_id="42", message_id=message_id, reply_markup=KB,
                                             disable_web_page_preview=True))


def _names(calls):
    return [name for name, _kwargs in calls]


def test_header_is_a_real_photo_with_caption_not_a_link_preview(chat):
    bot, calls, _reject = chat
    msg = settings.settings_home()
    asyncio.run(bot.send_message("42", text=msg.text, entities=msg.entities, reply_markup=KB, disable_web_page_preview=True))
    assert _names(calls) == ["send_photo"]
    sent = calls[0][1]
    assert sent["photo"] == f"{config.COVERS_URL}/menu-settings.png" and sent["reply_markup"] is KB
    assert sent["caption"] == msg.text and sent["caption_entities"] == msg.entities
    assert not {"text", "entities", "link_preview_options", "disable_web_page_preview"} & set(sent)
    asyncio.run(bot.send_message("42", text=msg.text))
    assert calls[1][1]["photo"] == "FILE"  # второй раз картинку заново не качаем


def test_text_screen_becomes_a_photo_in_place(chat):
    bot, calls, _reject = chat
    _edit(bot, settings.settings_home().text)
    assert _names(calls) == ["edit_message_media"]
    media = calls[0][1]["media"]
    assert media.media.endswith("/menu-settings.png") and media.caption == settings.settings_home().text
    assert calls[0][1]["message_id"] == 7 and calls[0][1]["reply_markup"] is KB


def test_toggle_changes_only_the_caption_and_next_header_changes_the_picture(chat):
    bot, calls, _reject = chat
    _edit(bot, settings.notifications().text)
    _edit(bot, "🔔 Журнал недели")  # та же картинка — без мигания фото
    _edit(bot, settings.settings_home().text)
    assert _names(calls) == ["edit_message_media", "edit_message_caption", "edit_message_media"]


def test_screen_without_header_replaces_the_photo(chat):
    bot, calls, _reject = chat
    _edit(bot, wardrobe.wardrobe_home_screen(36).text)
    calls.clear()
    sent = _edit(bot, "Верх · 12 вещей")
    assert _names(calls) == ["send_message", "delete_message"]  # фото текстом не станет: новое сообщение вместо прежнего
    assert calls[0][1]["text"] == "Верх · 12 вещей" and calls[0][1]["reply_markup"] is KB
    assert calls[1][1]["message_id"] == 7 and sent.message_id != 7


def test_rejected_picture_does_not_lose_the_screen(chat):
    bot, calls, reject = chat
    reject.update(send_photo="Failed to get http url content", edit_message_media="Wrong type of the web page content")
    asyncio.run(bot.send_message("42", text=settings.settings_home().text))
    _edit(bot, settings.settings_home().text)
    assert _names(calls) == ["send_photo", "send_message", "edit_message_media", "edit_message_text"]


def test_the_same_screen_is_not_sent_twice(chat):
    bot, calls, reject = chat
    reject["edit_message_media"] = "Message is not modified"
    with pytest.raises(BadRequest):
        _edit(bot, settings.settings_home().text)
    assert _names(calls) == ["edit_message_media"]


def test_long_screen_stays_a_text(chat):
    bot, calls, _reject = chat
    asyncio.run(bot.send_message("42", text="🎚️ Моя музыка · 90\n" + "а" * 1100))
    assert _names(calls) == ["send_message"]


def _photo(caption):
    return SimpleNamespace(chat_id="42", message_id=7, text=None, caption=caption, photo=(1,), reply_markup=KB)


def test_buttons_under_the_header_work_in_place_after_a_restart(chat):
    bot, calls, _reject = chat  # бот перезапущен: экран узнаётся по подписи
    screen = bot_callbacks._InPlaceBot(bot, _photo(settings.settings_home().text))
    asyncio.run(screen.send_message(chat_id="42", text=settings.notifications().text, reply_markup=KB))
    asyncio.run(screen.send_message(chat_id="42", text="второй", reply_markup=KB))
    assert _names(calls) == ["edit_message_media", "send_message"]


def test_film_card_is_not_a_header(chat):
    bot, calls, _reject = chat
    card = _photo("Hamnet\n2026 · драма")
    assert not telegram_runtime.is_header(card)
    asyncio.run(bot_callbacks._InPlaceBot(bot, card).send_message(chat_id="42", text="Экран", reply_markup=KB))
    assert _names(calls) == ["send_message"]


def test_section_opened_from_a_header_screen_replaces_it(chat):
    bot, calls, _reject = chat
    message = _photo(wardrobe.wardrobe_home_screen(36).text)

    async def edit_text(text, **kwargs):
        return await bot.edit_message_text(text=text, chat_id="42", message_id=7, **kwargs)

    message.edit_text = edit_text
    status = util.StatusManager(bot, cid="42", message=message, mode="inline")
    assert asyncio.run(status.replace("👔 Гардероб · Каждый день", reply_markup=KB))
    assert _names(calls) == ["send_message", "delete_message"]
