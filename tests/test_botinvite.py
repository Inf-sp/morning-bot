"""Приглашение из контактов (t.me/botinvite/<bot>, Bot API 10.5): владелец — доступ и знакомство, чужой — ничего."""
import asyncio
from contextlib import suppress
from types import SimpleNamespace

from telegram import Update
from telegram.ext import ApplicationHandlerStop

import access
import admin
import bot
import onboard
import tracking


def _update(inviter_id):
    data = {"update_id": 1, "message": {
        "message_id": 5, "date": 1765000000, "chat": {"id": 77, "type": "private", "first_name": "Anna"},
        "from": {"id": 77, "is_bot": False, "first_name": "Anna"},
        "write_access_allowed": {"inviter": {"id": inviter_id, "is_bot": False, "first_name": "Dmitry"}}}}
    return Update.de_json(data, None)


def _run(monkeypatch, inviter_id, allowed=False):
    granted, started = [], []
    monkeypatch.setattr(access, "is_owner", lambda cid: str(cid) == "1")
    monkeypatch.setattr(access, "is_allowed", lambda cid: allowed)
    monkeypatch.setattr(access, "allow_user", granted.append)
    monkeypatch.setattr(tracking, "touch", lambda cid: None)

    async def start(_bot, cid, inviter=""):
        started.append((cid, inviter))
    monkeypatch.setattr(onboard, "start", start)
    with suppress(ApplicationHandlerStop):
        asyncio.run(bot.access_gate(_update(inviter_id), SimpleNamespace(bot=object())))
    return granted, started


def test_owner_invite_grants_access_and_starts_onboarding(monkeypatch):
    assert _run(monkeypatch, 1) == (["77"], [("77", "Dmitry")])


def test_foreign_or_repeated_invite_does_nothing(monkeypatch):
    assert _run(monkeypatch, 2) == ([], [])
    assert _run(monkeypatch, 1, allowed=True) == ([], [])


def test_onboarding_names_the_inviter():
    from ui.onboarding import onboard_start
    assert "\n\nПриглашение от Dmitry.\n\n" in onboard_start("Dmitry").text
    assert "Приглашение" not in onboard_start().text


def test_admin_users_has_contacts_invite_link(monkeypatch):
    shown = []

    class Bot:
        async def get_me(self):
            return SimpleNamespace(username="morning_test_bot")

    async def show(_bot, _cid, _msg, markup, _q):
        shown.append(markup)
    monkeypatch.setattr(admin, "_show", show)
    monkeypatch.setattr(access, "pending_invites", lambda: {})
    monkeypatch.setattr(admin, "_users_list", lambda cid: [])
    monkeypatch.setattr(admin, "_removable_users", lambda: [])
    monkeypatch.setattr(admin, "_user_stats", lambda: {})
    monkeypatch.setattr(admin, "activity_line", lambda: "")
    monkeypatch.setattr(admin.ui, "users", lambda *args, **kwargs: None)
    asyncio.run(admin.send_users(Bot(), "1"))
    (invite,) = [button for row in shown[0].inline_keyboard for button in row if button.url]
    assert invite.url == "https://t.me/botinvite/morning_test_bot"
    assert invite.api_kwargs == {"style": "success"}  # зелёная, как «Создать инвайт»
