import os
import time

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import access
import tracking
from ui import admin as ui


def test_users_screen_is_short_with_invite_link_and_summary_line():
    msg = ui.users({"total": 4, "active_7d": 2, "new_7d": 0, "with_notifications": 4},
                   [("🟢", "Ты", "сейчас"), ("🟢", "Vladimir", "2 дн назад")], 4,
                   [("https://t.me/bot?start=ab12cd34", "ещё 5 дн")])
    assert msg.text == ("👨🏻‍💻 Пользователи · 4\n\n🟢 Ты · сейчас\n🟢 Vladimir · 2 дн назад\n…и ещё 2\n\n"
                        "Инвайт · ещё 5 дн\nhttps://t.me/bot?start=ab12cd34\n\n"
                        "2 активны за неделю · 0 новых · уведомления у всех")
    assert "Админов" not in msg.text and "Обновлено" not in msg.text and "Инвайт · ещё 5 дн" in msg.text
    plain = ui.users({"total": 4, "active_7d": 2, "new_7d": 0, "with_notifications": 3}, [], 4)
    assert "Инвайт" not in plain.text and "уведомления у 3 из 4" in plain.text


def test_invite_lives_seven_days_and_says_how_long_is_left():
    now = time.time()
    assert access._INVITE_TTL == 7 * 24 * 3600
    assert access.invite_left(now - 2 * 86400, now) == "ещё 5 дн"
    assert access.invite_left(now - access._INVITE_TTL + 3 * 3600 + 5, now) == "ещё 3 ч"


def test_last_seen_short_is_one_style(monkeypatch):
    now = time.time()
    for ago, text in ((60, "сейчас"), (12 * 60, "12 мин назад"), (3 * 3600, "3 ч назад"), (2 * 86400, "2 дн назад")):
        monkeypatch.setattr(tracking, "get_activity", lambda _cid, ago=ago: {"last_ts": now - ago})
        assert tracking.last_seen_short("42", now) == text
    monkeypatch.setattr(tracking, "get_activity", lambda _cid: {})
    assert tracking.last_seen_short("42", now) == "не заходил"


def test_users_screen_shows_todays_activity_and_spend():
    msg = ui.users({"total": 4, "active_7d": 2, "new_7d": 0, "with_notifications": 4},
                   [("🟢", "Vladimir", "сегодня")], 1, today="1 из 4 · ИИ 31 запрос · 34 тыс. токенов")
    assert "Пользователи · 4\n\nСегодня: 1 из 4 · ИИ 31 запрос · 34 тыс. токенов\n\n🟢 Vladimir" in msg.text
