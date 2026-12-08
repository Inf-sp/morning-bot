import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import store
import wardrobe
import wardrobe_management
import wardrobe_router
from fakes import RecordingBot


def test_edit_button_asks_new_description_and_replaces_item(monkeypatch):
    data = {"zones": {"Верх": {"Футболки": [{"id": "t1", "name": "Синяя футболка", "color": "синий",
                                               "zone": "Верх", "subcategory": "Футболки"}]}}}
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: data)
    monkeypatch.setattr(store, "mutate_wardrobe", lambda _cid, fn: fn(data))
    sent = []
    bot = RecordingBot(sent)

    asyncio.run(wardrobe_router.handle_callback(bot, "42", None, "w_etx_t1"))  # «Описать заново»

    assert store.pending_input["42"] == "wardrobe_edit" and store.wardrobe_edit_item["42"] == "t1"
    assert sent[-1]["text"].startswith("✏️ Изменить вещь\n\nСейчас: Синяя футболка\n\nЦвет: синий")

    async def parse(_text):
        return [{"name": "Голубая футболка", "color": "голубой", "zone": "Верх", "subcategory": "Футболки"}]

    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    shown = []

    async def card(_bot, _cid, item_id, q=None):
        shown.append(item_id)

    monkeypatch.setattr(wardrobe_management._wardrobe, "send_item_card", card)
    asyncio.run(wardrobe_management.edit_item_text(bot, "42", "голубая футболка"))

    item = data["zones"]["Верх"]["Футболки"][0]
    assert (item["id"], item["name"], item["color"]) == ("t1", "Голубая футболка", "голубой") and shown == ["t1"]
    store.pending_input.pop("42", None)



def test_edit_screen_toggles_temperature_rain_and_style_with_buttons(monkeypatch):
    import wardrobe
    item = {"id": "j1", "name": "Тёмно-синяя ветровка", "zone": "Верхняя одежда", "subcategory": "Ветровки",
            "warmth": "лёгкие", "temp_range": [5, 30], "style": "Casual", "rain_ok": False}
    data = {"zones": {"Верхняя одежда": {"Ветровки": [item]}}}
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: data)
    monkeypatch.setattr(store, "mutate_wardrobe", lambda _cid, fn: fn(data))
    monkeypatch.setattr(wardrobe, "item_rating", lambda _cid, it: {
        "weather": "", "temperature": wardrobe.wardrobe_rules.temperature_mode(it), "shown": 0, "last_days": None,
        "worn": 0})
    shown = []

    async def show(_bot, _cid, msg, reply_markup=None, query=None):
        shown.append((msg.text, [[b.text for b in row] for row in reply_markup.inline_keyboard]))

    monkeypatch.setattr(wardrobe.rich_delivery, "show", show)
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_edit_j1"))
    text, rows = shown[-1]
    assert rows[0] == ["□ Холод", "✅ Прохладно", "✅ Тепло"] and rows[1] == ["□ От дождя", "□ От ветра"]
    assert "✅ Повседневный" in rows[2] and rows[-2] == ["Описать заново"] and "сохраняется сразу" in text
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_et_cool_j1"))  # только тепло
    assert item["temp_range"] == [15, 30] and item["warmth"] == "лёгкие"
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_et_warm_j1"))  # пусто нельзя — без изменений
    assert item["temp_range"] == [15, 30]
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_er_j1"))
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_es_street_j1"))
    asyncio.run(wardrobe_router.handle_callback(None, "42", None, "w_es_casual_j1"))
    assert item["rain_ok"] is True and item["style"] == "Streetwear"
    assert shown[-1][1][1] == ["✅ От дождя", "□ От ветра"]
