"""Справочник «Грамматика» (нидерландский): главы как в учебнике, карточки из data/grammar_nl.json, без сети и ИИ.

Callback-и: ``gr_home`` — оглавление, ``gr_c_<глава>`` — глава, ``gr_i_<глава>_<тема>`` — карточка.
Неизвестный id (старая кнопка после правки базы) ведёт на ближайший живой экран: главу или оглавление."""
import functools
import json
import os

from ui import grammar as grammar_ui

_PATH = os.path.join(os.path.dirname(__file__), "data", "grammar_nl.json")


@functools.lru_cache(maxsize=1)
def chapters():
    with open(_PATH, encoding="utf-8") as file:
        return tuple(json.load(file)["chapters"])


def chapter(chapter_id):
    return next((ch for ch in chapters() if ch["id"] == chapter_id), None)


def item(chapter_id, item_id):
    ch = chapter(chapter_id)
    return next((it for it in (ch or {}).get("items", ()) if it["id"] == item_id), None)


def screen(data):
    """Экран по callback_data: карточка, глава или оглавление."""
    if data.startswith("gr_i_"):
        chapter_id, _, item_id = data[len("gr_i_"):].partition("_")
        found = item(chapter_id, item_id)
        if found:
            return grammar_ui.card(chapter_id, found)
        data = f"gr_c_{chapter_id}"
    if data.startswith("gr_c_"):
        ch = chapter(data[len("gr_c_"):])
        if ch:
            return grammar_ui.chapter(ch)
    return grammar_ui.home(chapters())


async def send(bot, cid, data):
    """Экран справочника; роутер ставит его на место нажатого сообщения."""
    msg = screen(data)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
