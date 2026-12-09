"""Плашки ожидания и правка на месте: новый экран не получает чужих кнопок, плашка не застревает, карточка не
пропадает и не дублируется."""
import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

import bot_callbacks
import telegram_runtime
import util

KB = InlineKeyboardMarkup([[InlineKeyboardButton("Назад", callback_data="m_food")]])
OLD = InlineKeyboardMarkup([[InlineKeyboardButton("Старое", callback_data="old")]])


class Msg:
    def __init__(self, chat_id="91", message_id=5, text="Экран", markup=OLD, photo=None):
        self.chat_id, self.message_id, self.text, self.reply_markup, self.photo = (
            chat_id, message_id, text, markup, photo)
        self.markups, self.texts, self.deleted = [], [], False

    async def edit_reply_markup(self, reply_markup=None):
        telegram_runtime._count_edit("editMessageReplyMarkup", {"chat_id": self.chat_id,
                                                                "message_id": self.message_id})
        self.markups.append(reply_markup)

    async def edit_text(self, text, **kwargs):
        telegram_runtime._count_edit("editMessageText", {"chat_id": self.chat_id, "message_id": self.message_id})
        self.texts.append(text)

    async def delete(self):
        telegram_runtime._count_edit("deleteMessage", {"chat_id": self.chat_id, "message_id": self.message_id})
        self.deleted = True


class Bot:
    def __init__(self, edit_error=None):
        self.sent, self.edits, self.edit_error = [], [], edit_error

    async def edit_message_text(self, **kwargs):
        if self.edit_error:
            raise self.edit_error
        telegram_runtime._count_edit("editMessageText", kwargs)
        self.edits.append(kwargs)
        return Msg(kwargs["chat_id"], kwargs["message_id"])

    async def send_message(self, **kwargs):
        telegram_runtime._count_edit("sendMessage", kwargs)
        self.sent.append(kwargs)
        return Msg(kwargs["chat_id"], 100 + len(self.sent))


def test_preserved_result_shown_in_place_keeps_its_own_buttons():
    """Свап вещи / «Назад» из продуктов: бот раздела поставил результат на место — старые кнопки не возвращаются."""
    message, bot = Msg(message_id=6), Bot()

    async def run():
        status = await util.StatusManager.start_inline(
            type("Q", (), {"message": message})(), bot=bot_callbacks._InPlaceBot(bot, message), cid="91",
            preserve_message=True)
        await status.replace("Новый экран", reply_markup=KB)
        await status.stop()
    asyncio.run(run())
    assert len(bot.edits) == 1 and not bot.sent
    assert OLD not in message.markups  # под новым экраном не появились кнопки прежнего


def test_message_status_that_became_the_result_is_not_deleted():
    """Первое добавление продуктов: статус-сообщение стало меню — stop() его не удаляет."""
    message = Msg(message_id=7)

    async def run():
        status = await util.StatusManager.start(Bot(), "91", message=message)
        await status.replace("Мои продукты", reply_markup=KB)
        await status.stop(delete=True)
    asyncio.run(run())
    assert message.texts[-1] == "Мои продукты" and not message.deleted


def test_no_waiting_plaque_when_handler_changed_the_screen_before_it(monkeypatch):
    message = Msg(message_id=8)
    monkeypatch.setattr(bot_callbacks, "_WAITING_AFTER", 0.01)

    async def handler():
        await message.edit_text("Новый экран")  # правка до 0,7 с
        await asyncio.sleep(0.04)

    async def run():
        base = bot_callbacks._edits_of(type("Q", (), {"message": message})())
        await bot_callbacks._run_with_waiting(type("Q", (), {"message": message})(), "m_leisure",
                                              asyncio.ensure_future(handler()), lambda: False, base)
    asyncio.run(run())
    assert message.markups == []  # ни плашки, ни возврата старых кнопок под новый экран


def test_status_stage_does_not_overwrite_a_new_screen():
    message = Msg(message_id=9)

    async def run():
        status = await util.StatusManager.start_inline(
            type("Q", (), {"message": message})(), bot=Bot(), cid="91", stages=((0, "Раз..."), (0.02, "Два...")))
        await message.edit_text("Результат тренажёра")
        await asyncio.sleep(0.05)
        await status.stop()
    asyncio.run(run())
    labels = [m.inline_keyboard[0][0].text for m in message.markups if m is not None and m is not OLD]
    assert labels == ["Раз..."]  # «Два...» не легла на кнопки результата


def test_not_modified_is_success_not_a_duplicate_screen():
    message = Msg(message_id=10)

    async def same(*_a, **_k):
        raise BadRequest("Message is not modified: specified new message content and reply markup are the same")
    message.edit_text = same
    bot = Bot(edit_error=BadRequest("Message is not modified"))

    async def run():
        direct = bot_callbacks._DirectStatus(bot, "91", type("Q", (), {"message": message})(), False)
        assert await direct.replace("Кухня", reply_markup=KB)
        in_place = bot_callbacks._InPlaceBot(bot, message)
        assert await in_place.send_message(chat_id="91", text="Кухня", reply_markup=KB) is message
    asyncio.run(run())
    assert bot.sent == []  # двойное «Назад» — без второго экрана


def test_failed_edit_is_not_counted_as_a_new_screen(monkeypatch):
    runtime = telegram_runtime.MenuCleanupBot.__new__(telegram_runtime.MenuCleanupBot)

    async def fail(*_a, **_k):
        raise BadRequest("There is no text in the message to edit")

    async def same(*_a, **_k):
        raise BadRequest("Message is not modified")
    monkeypatch.setattr(telegram_runtime.MenuCleanupBot, "_deliver", fail)
    before = telegram_runtime.message_content_edits("92", 3)

    async def run(*_a):
        try:
            await runtime._post("editMessageText", {"chat_id": "92", "message_id": 3, "text": "x"})
        except BadRequest:
            pass
    asyncio.run(run())
    assert telegram_runtime.message_content_edits("92", 3) == before  # фото не правится — это не новый экран
    monkeypatch.setattr(telegram_runtime.MenuCleanupBot, "_deliver", same)
    asyncio.run(run())
    assert telegram_runtime.message_content_edits("92", 3) == before + 1  # экран уже такой — он на месте


def test_second_section_press_waiting_in_queue_is_still_a_repeat():
    import bot

    async def run():
        assert bot._claim_home_opening("93", 4, "m_food")
        bot._RECENT_HOME_OPENINGS[("93", "4", "m_food")] -= 10  # первое нажатие шло дольше окна
        bot._home_opening_done("93", 4, "m_food")
        return bot._claim_home_opening("93", 4, "m_food")
    assert asyncio.run(run()) is False


def test_long_artist_card_shown_in_place_is_not_deleted():
    import leisure_music
    from ui.builder import MessageSpec
    message = Msg(message_id=11)
    bot = Bot()

    async def send_photo(**_k):
        return Msg(message_id=50)
    in_place = bot_callbacks._InPlaceBot(bot, message)
    bot.send_photo = send_photo
    msg = MessageSpec("Артист " * 300, [])

    async def run():
        return await leisure_music.send_photo_card(in_place, "91", msg, KB, "https://img/x.jpg",
                                                   q=type("Q", (), {"message": message})())
    assert asyncio.run(run()) is True
    assert bot.edits and not message.deleted  # текст встал на место нажатого — его не удаляем


def test_acked_loader_does_not_stay_when_handler_changed_nothing():
    message = Msg(message_id=12)
    q = type("Q", (), {"message": message})()
    q.edit_message_reply_markup = message.edit_reply_markup

    async def nothing(_c):
        return None

    async def run():
        await bot_callbacks._acked(nothing)(bot_callbacks.Ctx(Bot(), "91", q, "lz_prem", None))
    asyncio.run(run())
    assert message.markups[-1] is OLD  # «⏳ Готовлю ответ…» снят, прежние кнопки на месте


def test_error_and_ephemeral_notice_do_not_replace_the_card():
    import verify
    message, bot = Msg(message_id=13), Bot()
    in_place = bot_callbacks._InPlaceBot(bot, message)

    async def run():
        await verify.safe_error(in_place, "91", RuntimeError("boom"))
        await in_place.send_message(chat_id="91", text="Задание устарело", reply_markup=KB,
                                    api_kwargs={"ephemeral_message_parameters": {"callback_query_id": "1"}})
    asyncio.run(run())
    assert bot.edits == [] and len(bot.sent) == 2  # карточка цела, ошибка и подсказка — отдельно


def test_own_status_of_handler_suppresses_router_plaque(monkeypatch):
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks, "_WAITING_AFTER", 0.01)
    message = Msg(message_id=14)
    plaques = []

    async def handler(c):
        await util.StatusManager.start(c.bot, c.cid)  # свой статус отдельным сообщением (концерты, админка)
        await asyncio.sleep(0.04)

    monkeypatch.setattr(bot_callbacks, "ROUTES", (bot_callbacks.R("lz_concerts", handler),))
    original = message.edit_reply_markup

    async def edit(reply_markup=None):
        plaques.append(reply_markup)
        await original(reply_markup)
    message.edit_reply_markup = edit

    class Update:
        callback_query = type("Q", (), {"message": message, "data": "lz_concerts"})()

    class Context:
        bot = Bot()
    asyncio.run(bot_callbacks.handle(Update(), Context(), None))
    assert plaques == []  # один индикатор, без зелёной плашки поверх


def test_replaced_card_does_not_flash_old_buttons_before_delete(monkeypatch):
    import store
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    message = Msg(message_id=15)
    message.edit_text = None
    q = type("Q", (), {"message": message, "data": "food_go_1"})()
    q.edit_message_reply_markup = message.edit_reply_markup

    async def handler(c):
        status = await util.StatusManager.start_inline(c.q, bot=c.bot, cid=c.cid)
        await c.bot.send_message(chat_id="91", text="Рецепт", reply_markup=KB)  # новая карточка
        store.last_inline_message["91"] = 777
        await status.stop()
    store.last_inline_message.pop("91", None)

    async def run():
        await bot_callbacks._replaced(handler, screens_only=True)(bot_callbacks.Ctx(Bot(), "91", q, "food_go_1",
                                                                                   None))
    asyncio.run(run())
    assert message.deleted and OLD not in message.markups  # удалили сразу, без мигания старых кнопок
