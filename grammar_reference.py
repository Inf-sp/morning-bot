"""Справочник «Грамматика» (нидерландский): главы как в учебнике, карточки из data/grammar_nl.json, без сети и ИИ.

Callback-и: ``gr_home`` — оглавление, ``gr_c_<глава>`` — глава, ``gr_i_<глава>_<тема>`` — карточка,
``gr_a_<глава>_<тема>`` — слово темы в словарь и тренировку.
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
        chapter_id, item_id = _parse(data, "gr_i_")
        found = item(chapter_id, item_id)
        if found:
            return grammar_ui.card(chapter_id, found)
        data = f"gr_c_{chapter_id}"
    if data.startswith("gr_c_"):
        ch = chapter(data[len("gr_c_"):])
        if ch:
            return grammar_ui.chapter(ch)
    return grammar_ui.home(chapters())


def _parse(data, prefix):
    chapter_id, _, item_id = data[len(prefix):].partition("_")
    return chapter_id, item_id


async def add_to_training(bot, cid, data):
    """«Добавить в тренировку»: слово темы (word) — в нидерландский словарь обычным добавлением слова (карточка,
    уточнение значения, «уже в словаре»). Из словаря слово попадает в тренировку и рассылку слов. Пример темы —
    контекст для разбора значения. Темы нет (старая кнопка) — новым сообщением ближайший живой экран справочника."""
    chapter_id, item_id = _parse(data, "gr_a_")
    found = item(chapter_id, item_id)
    if not found or not found.get("word"):
        await send(bot, cid, f"gr_i_{chapter_id}_{item_id}")
        return
    import dictionary_import
    word = found["word"].casefold()  # контекст — пример с самим словом («We wonen aan zee.»), иначе только слово
    example = next((section["example"][0] for section in found["sections"]
                    if word in section.get("example", [""])[0].casefold().replace(".", " ").split()), "")
    await dictionary_import.add_dict_entry_from_chat(bot, cid, found["word"], "nl", source_text=example)


async def send(bot, cid, data):
    """Экран справочника; роутер ставит его на место нажатого сообщения."""
    msg = screen(data)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
