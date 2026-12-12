import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")


def test_short_results_say_what_was_done_with_a_check():
    from ui import dictionary as dictionary_ui
    from ui import food as food_ui
    text = dictionary_ui.dict_deleted({"term": "kater", "article": "de", "translation": "похмелье"}).text
    assert text.startswith("✅ Удалено из словаря\n\n")
    fridge = food_ui.fridge_updated({}, [], [], [], [], {}, {}).text
    assert fridge.startswith("✅ «Мои продукты» обновлены")
