import os
import asyncio

import pytest
from datetime import date, timedelta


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

    _name, url, *_rest = leisure_ui._premiere_summary("music", album)
    assert url == "https://music.youtube.com/search?q=Alvvays+Blue+Rev"  # не Apple Music


def test_link_previews_are_never_attached():
    import telegram_runtime
    assert telegram_runtime.MenuCleanupBot._without_link_preview({"link_preview_options": object()}) == {
        "disable_web_page_preview": True}  # превью ссылок не прикрепляются никогда
    from telegram import LinkPreviewOptions
    article = {"link_preview_options": LinkPreviewOptions(url="https://telegra.ph/R", prefer_large_media=True)}
    assert telegram_runtime.MenuCleanupBot._without_link_preview(article) == {
        "disable_web_page_preview": True}  # и у статей: ссылка — в кнопке «Открыть статью»
