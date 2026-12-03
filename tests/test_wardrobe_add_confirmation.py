import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import ai
import wardrobe
import wardrobe_management
from ui import wardrobe as wardrobe_ui


class _Bot:
    def __init__(self):
        self.messages = []

    async def send_message(self, **kwargs):
        self.messages.append(kwargs)


def test_success_confirmation_shows_category_and_style():
    message = wardrobe_ui.add_success({
        "name": "светло-серая рубашка",
        "brand": "GU",
        "zone": "Верх",
        "subcategory": "Рубашки",
        "style": "Скандинавский",
        "color": "светло-серый",
        "length": "короткий рукав",
        "warmth": "лёгкие",
    })

    assert message.text == (
        "✅ Вещь добавлена в «Мой шкаф»\n\n"
        "Светло-серая рубашка GU · короткий рукав · лёгкая ткань\n"
        "Категория: Футболки и рубашки\n"
        "Стиль: Скандинавский"
    )
    assert "Светло-серая рубашка GU" in [
        message.text.encode("utf-16-le")[entity.offset * 2:(entity.offset + entity.length) * 2].decode("utf-16-le")
        for entity in message.entities
    ]


def test_success_confirmation_keeps_known_details_without_empty_values():
    message = wardrobe_ui.add_success({
        "name": "чёрные широкие брюки",
        "brand": "",
        "zone": "Низ",
        "style": "Повседневный",
        "color": "чёрный",
        "warmth": "лёгкие",
        "material": None,
        "length": "",
        "fit": None,
    })

    assert message.text == (
        "✅ Вещь добавлена в «Мой шкаф»\n\n"
        "Чёрные широкие брюки · лёгкие\n"
        "Категория: Брюки и шорты\n"
        "Стиль: Повседневный"
    )
    assert "None" not in message.text


def test_success_confirmation_is_sent_only_after_store_returns_saved_item(monkeypatch):
    item = {"id": "shirt-1", "name": "Белая футболка", "zone": "Верх", "warmth": "обычные"}

    async def parse(_text):
        return [item]

    monkeypatch.setattr(wardrobe, "_parse_items", parse)
    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    monkeypatch.setattr(wardrobe.store, "add_wardrobe_items", lambda _cid, _items: [item])
    bot = _Bot()

    asyncio.run(wardrobe.add_item(bot, "wardrobe-save", "Белая футболка"))

    assert bot.messages[0]["text"].startswith("✅ Вещь добавлена в «Мой шкаф»")


def test_no_success_confirmation_when_store_did_not_save_item(monkeypatch):
    item = {"name": "Белая футболка", "zone": "Верх", "warmth": "обычные"}

    async def parse(_text):
        return [item]

    monkeypatch.setattr(wardrobe, "_parse_items", parse)
    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    monkeypatch.setattr(wardrobe.store, "add_wardrobe_items", lambda _cid, _items: [])
    bot = _Bot()

    asyncio.run(wardrobe.add_item(bot, "wardrobe-duplicate", "Белая футболка"))

    assert bot.messages[0]["text"] == "Такая вещь уже есть в шкафу."
    assert "✅ Вещь добавлена" not in bot.messages[0]["text"]


def test_accessory_is_not_added_to_the_wardrobe(monkeypatch):
    stored_items = []

    async def unavailable(*_args, **_kwargs):
        raise Exception("⚠️ ИИ временно недоступен — попробуй снова через пару минут.")

    monkeypatch.setattr(ai, "allm_json", unavailable)
    monkeypatch.setattr(wardrobe.store, "add_wardrobe_items", lambda _cid, items: stored_items.extend(items) or [])
    bot = _Bot()

    asyncio.run(wardrobe.add_item(bot, "wardrobe-chain", "Цепочка со значком сторон света"))

    assert stored_items == []
    assert bot.messages[0]["text"].startswith("В шкаф добавляю только одежду и обувь.")


def test_added_items_offer_a_look_with_each_new_item(monkeypatch):
    import asyncio
    import wardrobe_management

    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    items = [{"id": "it_1", "name": "Коричневая вельветовая рубашка", "zone": "Верх", "subcategory": "Рубашки"},
             {"id": "it_2", "name": "Синие джинсы", "zone": "Низ", "subcategory": "Джинсы"}]
    asyncio.run(wardrobe_management._show_added_items(Bot(), "42", items[:1]))
    asyncio.run(wardrobe_management._show_added_items(Bot(), "42", items))

    one, many = ([button.callback_data for row in message["reply_markup"].inline_keyboard for button in row]
                 for message in sent)
    assert one[:2] == ["w_delete_it_1", "w_wear_it_1"]  # «Хочу надеть» — сразу под «Удалить»
    assert many[:4] == ["w_delete_it_1", "w_delete_it_2", "w_wear_it_1", "w_wear_it_2"]


def test_photo_of_a_new_item_shows_fit_check_and_adds_only_on_request(monkeypatch):
    import asyncio
    import wardrobe_management
    sent, saved = [], []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    closet = {"zones": {"Верх": {"Футболки": [{"id": "t", "name": "Белая футболка", "color": "белый",
                                               "temp_range": [5, 30]}]},
                        "Низ": {"Джинсы": [{"id": "j", "name": "Синие джинсы", "color": "синий",
                                            "temp_range": [5, 30]}]},
                        "Обувь": {"Кеды": [{"id": "k", "name": "Белые кеды", "color": "белый",
                                            "temp_range": [5, 30]}]}}}

    async def vision(*_a, **_k):
        return {"items": [{"zone": "Кофты", "subcategory": "Худи", "name": "Оливковое худи с капюшоном",
                           "color": "оливковый", "warmth": "обычные"}]}

    monkeypatch.setattr(wardrobe_management.ai, "allm_image_json", vision)
    import wardrobe_stylist
    monkeypatch.setattr(wardrobe_stylist, "fit_verdict", lambda *_a, **_k: None)  # AI молчит — вердикт кода
    monkeypatch.setattr(wardrobe_management.store, "load_wardrobe", lambda _cid: closet)
    monkeypatch.setattr(wardrobe_management.store, "add_wardrobe_items",
                        lambda _cid, items: saved.extend(items) or [{**items[0], "id": "new"}])
    asyncio.run(wardrobe_management.add_item_photo(Bot(), "42", b"jpg"))
    text = sent[0]["text"]
    assert text.startswith("🛍️ Надо ли оно мне? · Оливковое худи с капюшоном\n\n✅ Подходит\nОтлично зайдёт к ")
    assert "Отлично сочетается с:\n• Белая футболка" in text and "Синие джинсы" in text and not saved  # пока не в шкафу
    buttons = [b.callback_data for row in sent[0]["reply_markup"].inline_keyboard for b in row]
    assert buttons[:2] == ["w_fit_add", "w_fit_skip"]
    asyncio.run(wardrobe_management.fit_decision(Bot(), "42", True))
    assert saved and saved[0]["name"] == "Оливковое худи с капюшоном"  # в шкаф — только по кнопке


def test_fit_check_warns_about_a_similar_item_and_empty_matches():
    import wardrobe
    closet = {"zones": {"Низ": {"Джинсы": [{"id": "j", "name": "Синие джинсы", "color": "синий"}]}}}
    check = wardrobe.fit_check(closet, {"zone": "Низ", "subcategory": "Джинсы", "name": "Синие прямые джинсы",
                                        "color": "синий"})
    assert check["kind"] == "duplicate" and check["similar"] == ["Синие джинсы"]
    assert check["reason"] == "У тебя уже есть похожая: синие джинсы — можно не брать."
    lone = wardrobe.fit_check(closet, {"zone": "Верх", "subcategory": "Футболки", "name": "Белая футболка",
                                       "color": "белый"})
    assert lone["kind"] == "conflict" and lone["reason"] == "Не подходит ни к одной твоей паре обуви."  # обуви нет


def test_ai_fit_verdict_is_used_only_when_honest():
    import wardrobe
    closet = {"zones": {"Низ": {"Брюки": [{"id": "p", "name": "Оливковые брюки"}]},
                        "Верх": {"Рубашки": [{"id": "s", "name": "Бежевая рубашка"}]}}}
    item = {"zone": "Верх", "subcategory": "Лонгсливы", "name": "Чёрный лонгслив"}
    facts = {"kind": "match", "reason": "код", "matches": [], "combos": 6, "similar": []}
    good = wardrobe.checked_fit_verdict({"kind": "match", "reason": "Отлично зайдёт к оливковым брюкам — 6 сочетаний"},
                                        facts, closet, item)
    assert good["kind"] == "match" and good["reason"].startswith("Отлично зайдёт")
    fake = wardrobe.checked_fit_verdict({"kind": "match", "reason": "Отлично зайдёт к синим джинсам"}, facts, closet, item)
    assert fake["reason"] == "код"  # джинсов в шкафу нет — выдумка, вердикт кода
    no_combos = wardrobe.checked_fit_verdict({"kind": "match", "reason": "Подойдёт ко всему"},
                                             {**facts, "kind": "conflict", "combos": 0}, closet, item)
    assert no_combos["kind"] == "conflict"  # AI не может назвать «подходит», если сочетаний нет


def test_fit_by_link_or_description(monkeypatch):
    import asyncio
    import wardrobe_management
    seen = []
    monkeypatch.setattr(wardrobe_management, "_public_host", lambda url: "169.254" not in url)
    assert wardrobe_management._fetch("http://169.254.169.254/latest/meta-data") is None  # метаданные облака — нельзя

    async def parse(text):
        seen.append(text)
        return [{"zone": "Верх", "subcategory": "Лонгсливы", "name": "Чёрный лонгслив"}]

    async def fit(_bot, _cid, items):
        seen.append(items[0]["name"])

    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    monkeypatch.setattr(wardrobe_management, "send_fit_check", fit)
    asyncio.run(wardrobe_management.fit_from_text(None, "42", "Чёрный лонгслив из хлопка"))
    assert seen == ["Чёрный лонгслив из хлопка", "Чёрный лонгслив"]
    html = '<meta property="og:title" content="Black longsleeve &amp; tee">'
    assert wardrobe_management._meta(html, "og:title") == "Black longsleeve & tee"
