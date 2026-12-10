"""Не ушедшее уведомление: понятная причина в админке; блокировка бота и ошибка подготовки — не сбой Telegram."""
import asyncio

from telegram import error as tg

import service_monitor
import settings


def test_failure_reasons_are_human():
    cases = [
        (tg.Forbidden("Forbidden: bot was blocked by the user"), ("пользователь заблокировал бота", False)),
        (tg.BadRequest("Chat not found"), ("чат удалён", False)),
        (tg.TimedOut(), ("Telegram не ответил", True)),
        (tg.NetworkError("connection reset"), ("Telegram не ответил", True)),
        (tg.RetryAfter(30), ("лимит Telegram", True)),
        (tg.BadRequest("Message is too long"), ("слишком длинное сообщение", True)),
        (tg.BadRequest("Can't parse entities: unsupported start tag"), ("ошибка разметки", True)),
        (tg.BadRequest("Wrong file identifier"), ("Telegram отклонил сообщение", True)),
        (KeyError("tmax"), ("ошибка при подготовке", False)),
    ]
    for error, expected in cases:
        assert settings.send_failure_reason(error) == expected, error


def test_blocked_user_does_not_paint_telegram_red(monkeypatch):
    import api_usage
    import tracking
    recorded = []
    monkeypatch.setattr(api_usage, "record_request", lambda service, **kw: recorded.append((service, kw)))
    monkeypatch.setattr(tracking, "log_error", lambda *_a, **_k: None)

    class Bot:
        async def send_message(self, **_kw):
            raise tg.Forbidden("Forbidden: bot was blocked by the user")

    tracked = settings._NotificationTrackingBot(Bot(), "evening_weather")
    try:
        asyncio.run(tracked.send_message(chat_id=1, text="x"))
    except tg.Forbidden:
        pass
    service, kw = recorded[0]
    assert kw["error"] == "пользователь заблокировал бота · План на завтра" and kw["monitor_result"] is False


def _usage(monkeypatch, reason, at, success=0):
    monkeypatch.setattr(service_monitor.api_usage, "service_usage", lambda _s: {
        "last_error_reason": reason, "last_error_at": at, "last_success_at": success})


def test_admin_row_names_notification_time_and_reason(monkeypatch):
    now = service_monitor.time.time()
    _usage(monkeypatch, "Telegram не ответил · План на завтра", now - 60)
    row = service_monitor.telegram_row({"status": service_monitor.DOWN})
    assert row.startswith("🔴 Telegram · не отправлено «План на завтра» · ") and row.endswith(" · Telegram не ответил")
    _usage(monkeypatch, "Telegram не ответил · План на завтра", now - 60, success=now)
    assert service_monitor.telegram_row({"status": service_monitor.DOWN}) == ""  # после сбоя всё уходит
    _usage(monkeypatch, "пользователь заблокировал бота · Обучение языку", now - 60, success=now)
    assert service_monitor.telegram_row({"status": service_monitor.OK}).startswith(
        "⚪ Уведомления · не отправлено «Обучение языку»")
    _usage(monkeypatch, "Forbidden", now - 60)  # запись старого вида — по-русски
    assert service_monitor.telegram_row({"status": service_monitor.DOWN}).endswith("пользователь заблокировал бота")
    _usage(monkeypatch, "Telegram не ответил · Погода", now - 2 * 86400)
    assert service_monitor.telegram_row({"status": service_monitor.OK}) == ""
    # Старый сбой при красном статусе и красный без записи — не голое «ошибка отправки» навсегда.
    assert service_monitor.telegram_row({"status": service_monitor.DOWN}) == ""
    _usage(monkeypatch, "", 0)
    assert service_monitor.telegram_row({"status": service_monitor.DOWN}) == ""


def test_admin_header_counts_telegram_failure(monkeypatch):
    monkeypatch.setattr(service_monitor, "_configured", lambda _s: False)
    monkeypatch.setattr(service_monitor, "telegram_row", lambda _state: "🔴 Telegram · не отправлено «Погода» · 07:01 · "
                                                                          "Telegram не ответил")
    assert "Telegram — не отправлено «Погода» · 07:01 · Telegram не ответил" in service_monitor.attention()
    assert not any("Telegram" in row for row in service_monitor.attention(critical_only=True))
