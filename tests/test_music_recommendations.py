import os
import asyncio

import pytest
from datetime import date, timedelta

from telegram import MessageEntity

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import leisure_music
from ui import leisure as leisure_ui
from fakes import RecordingBot


def test_music_module_has_no_learning_language_priority():
    assert not hasattr(leisure_music, "_language_music_context")
    assert not hasattr(leisure_music, "_learning_language_code")


def test_music_premieres_link_to_youtube_music():
    album = {"title": "Blue Rev", "artist": "Alvvays", "url": "https://music.apple.com/nl/album/1"}

    for message in (leisure_ui.premiere_card([("music", album)]),):
        links = [entity.url for entity in message.entities if entity.type == MessageEntity.TEXT_LINK]
        assert links == ["https://music.youtube.com/search?q=Alvvays+Blue+Rev"]  # не Apple Music


def test_artist_card_photo_is_a_normal_photo_with_caption_not_a_link_preview():
    import asyncio
    import leisure_music
    import telegram_runtime
    from ui.builder import MessageSpec
    sent = []

    class Bot:
        async def send_photo(self, **kwargs):
            sent.append(("photo", kwargs))

        async def send_message(self, **kwargs):
            sent.append(("text", kwargs))

    photo = "https://e-cdns-images.dzcdn.net/images/artist/abc/1000x1000.jpg"
    asyncio.run(leisure_music._deliver_artist_card(Bot(), "42", MessageSpec("Placebo"), None, photo=photo))
    assert sent == [("photo", {"chat_id": "42", "photo": photo, "caption": "Placebo", "caption_entities": None,
                               "reply_markup": None})]
    sent.clear()  # подпись длиннее лимита Telegram — фото, под ним текст карточки с кнопками
    asyncio.run(leisure_music._deliver_artist_card(Bot(), "42", MessageSpec("x" * 1100), None, photo=photo))
    assert [kind for kind, _ in sent] == ["photo", "text"] and "caption" not in sent[0][1]
    sent.clear()  # без фото — текстом, без превью ссылок
    asyncio.run(leisure_music._deliver_artist_card(Bot(), "42", MessageSpec("Placebo"), None, photo=""))
    assert sent[0][0] == "text" and sent[0][1]["disable_web_page_preview"] is True
    assert telegram_runtime.MenuCleanupBot._without_link_preview({"link_preview_options": object()}) == {
        "disable_web_page_preview": True}  # превью ссылок не прикрепляются никогда
