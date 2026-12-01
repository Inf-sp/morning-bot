"""«Теплее / Прохладнее» под образом дня: один слой за нажатие."""
import asyncio

import wardrobe
import wardrobe_outfit

TEE = {"id": "t", "name": "Бежевая футболка", "zone": "Верх", "warmth": "лёгкие"}
HOODIE = {"id": "h", "name": "Серая худи с капюшоном", "zone": "Кофты", "warmth": "обычные"}
SWEATER = {"id": "s", "name": "Шерстяной свитер", "zone": "Кофты", "warmth": "тёплые"}
PANTS = {"id": "p", "name": "Чёрные брюки от дождя", "zone": "Низ"}
SHOES = {"id": "b", "name": "Чёрные Timberland кроссовки", "zone": "Обувь"}
JACKET = {"id": "j", "name": "Зелёная куртка", "zone": "Верхняя одежда", "warmth": "обычные", "rain_ok": True}
SCARF = {"id": "sc", "name": "Серый шарф", "zone": "Аксессуары"}
HAT = {"id": "ht", "name": "Чёрная шапка", "zone": "Аксессуары"}
CTX = {"tmax": 9, "tmin": 6, "has_rain": True, "strong_wind": True}


def _closet(*items):
    zones = {}
    for item in items:
        zones.setdefault(item["zone"], {}).setdefault("all", []).append({k: v for k, v in item.items() if k != "zone"})
    return {"zones": zones}


def _ids(result):
    items, accessories = result
    return [item["id"] for item in items], [item["id"] for item in accessories]


def test_cooler_takes_off_the_hoodie_first_and_keeps_the_jacket_in_rain():
    w = _closet(TEE, HOODIE, PANTS, SHOES, JACKET)
    look = [TEE, HOODIE, PANTS, SHOES, JACKET]
    items, _acc = _ids(wardrobe_outfit.cooler(w, look, [], CTX))
    assert "h" not in items and "j" in items
    assert wardrobe_outfit.cooler(w, [TEE, PANTS, SHOES, JACKET], [], CTX) is None  # в дождь куртку не снять


def test_cooler_removes_accessories_then_jacket_in_dry_calm_weather():
    w = _closet(TEE, PANTS, SHOES, JACKET, SCARF, HAT)
    dry = {"tmax": 12, "tmin": 8}
    assert _ids(wardrobe_outfit.cooler(w, [TEE, PANTS, SHOES, JACKET], [SCARF, HAT], dry))[1] == ["sc"]  # шапка
    assert "j" not in _ids(wardrobe_outfit.cooler(w, [TEE, PANTS, SHOES, JACKET], [], dry))[0]


def test_warmer_adds_layer_then_scarf_then_warmer_sweater():
    w = _closet(TEE, HOODIE, SWEATER, PANTS, SHOES, JACKET, SCARF)
    items, _acc = _ids(wardrobe_outfit.warmer(w, [TEE, PANTS, SHOES, JACKET], [], CTX))
    assert {"h", "s"} & set(items)  # кофта добавлена
    full = [TEE, HOODIE, PANTS, SHOES, JACKET]
    assert _ids(wardrobe_outfit.warmer(w, full, [], CTX)) == (["t", "h", "p", "b", "j"], ["sc"])  # шарф, вещи те же
    items, acc = _ids(wardrobe_outfit.warmer(w, full, [SCARF], CTX))  # шарф уже есть — свитер вместо худи
    assert "s" in items and "h" not in items and acc == ["sc"]
    assert wardrobe_outfit.warmer(w, [TEE, SWEATER, PANTS, SHOES, JACKET], [SCARF], CTX) is None


def test_removed_accessory_does_not_come_back(monkeypatch):
    monkeypatch.setattr(wardrobe, "_with_trip_flag", lambda _cid, data: data)
    w = _closet(TEE, PANTS, SHOES, JACKET, SCARF)
    cold = {"tmax": 3, "tmin": 1, "feels_min": 2, "strong_wind": True}
    auto = wardrobe._look_data("1", w, [TEE, PANTS, SHOES, JACKET], cold, None, [])
    assert auto["acc_ids"] == ["sc"]  # по погоде шарф сам
    fixed = wardrobe._look_data("1", w, [TEE, PANTS, SHOES, JACKET], cold, None, [], accessories=[])
    assert fixed["acc_ids"] == [] and "шарф" not in " ".join(str(i) for i in fixed["items"]).casefold()


def test_nothing_to_change_answers_on_the_button(monkeypatch):
    w = _closet(TEE, PANTS, SHOES, JACKET)
    answers = []

    class Q:
        async def answer(self, text, show_alert=False):
            answers.append(text)

    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {"item_ids": ["t", "p", "b", "j"], "look_data": {"acc_ids": []}})
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: w)
    monkeypatch.setattr(wardrobe.store, "get_settings", lambda _cid: {})
    monkeypatch.setattr(wardrobe.store, "get_wardrobe_history", lambda _cid: [])
    monkeypatch.setattr(wardrobe, "_wear_weather", lambda _s, _cid: (CTX, None))
    asyncio.run(wardrobe.adjust_warmth(None, "1", -1, q=Q()))
    assert answers == ["Легче уже некуда"]


def test_warmth_buttons_are_inside_create_look():
    labels = [[button.text for button in row] for row in wardrobe.occasion_kb().inline_keyboard]
    assert labels[:2] == [["Теплее"], ["Прохладнее"]] and labels[-1] == ["⬅️ Назад", "#️⃣ Главная"]
    home = [button.text for row in wardrobe.build_wardrobe_keyboard().inline_keyboard for button in row]
    assert "Теплее" not in home


def test_vacation_keyboard_has_no_warmth_buttons(monkeypatch):
    import vacation
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    labels = [button.text for row in wardrobe.build_wardrobe_keyboard("1").inline_keyboard for button in row]
    assert "Теплее" not in labels
