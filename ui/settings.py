from .builder import MessageBuilder, MessageSpec
from .constants import PREFERENCES_LABEL, ui_label


def notifications(next_line=""):
    b = MessageBuilder()
    b.section(ui_label("broadcasts", "Уведомления"))
    b.line("На кнопке — что придёт и когда.")
    b.line("Зелёные — включены, без цвета — выключены. Нажми, чтобы выбрать время или выключить.")
    if next_line:
        b.spacer()
        b.line(next_line)
    return b.build_stripped()


def myday_settings(location="", shown=0, total=0, evening=""):
    """«Настроить день»: по строке на кнопку — что она настраивает: «Локация:» (и что от неё зависит), «План на
    завтра:» (evening — во сколько приходит сам; "" — рассылка выключена), «Предпочтения:» — блоки сводки и пыльца."""
    b = MessageBuilder()
    b.section("☀️ Настроить день")
    b.spacer()
    b.labeled_line("Локация", f"{location or 'не выбрана'} — по ней погода, поезда, праздники и события дня",
                   lowercase=False)
    b.labeled_line("План на завтра", "погода и всё, что ждёт завтра" + (f" — сам приходит в {evening}" if evening else ""))
    b.labeled_line("Предпочтения", f"что показывать в сводке (сейчас {shown} из {total} блоков) и аллергия на пыльцу")
    return b.build_stripped()


def myday_blocks():
    b = MessageBuilder()
    b.section("☀️ Мой день")
    b.line("Выбери, что показывать в сводке. Зелёные — показываются, без цвета — скрыты.")
    return b.build_stripped()


def pollen_allergy():
    b = MessageBuilder()
    b.section("🌿 Аллергия на пыльцу")
    b.line("Отметь, на что аллергия: при средней и высокой концентрации пыльцы скажу в «Моём дне», при высокой — "
           "в утреннем погодном предупреждении.")
    b.spacer()
    b.italic("Данные о пыльце — для Европы, CAMS через Open-Meteo.")
    b.newline()
    return b.build_stripped()


def notif_option(notif_label, title, hint="", *, multi=False):
    b = MessageBuilder()
    b.section(f"🔔 {notif_label} · {title}")
    b.line(hint or ("Отметь, что присылать — можно несколько." if multi else "Выбери, что присылать."))
    return b.build_stripped()


_FLIGHT_FILTER_HINTS = {
    "budget": "Присылаю билеты не дороже выбранной цены — как в публикации, в евро.",
    "hours": "Сколько лететь до места — примерно, по расстоянию. До 4 часов — почти вся Европа.",
    "trip": "Какие билеты присылать: туда-обратно, в одну сторону или любые.",
}


def flight_filter(title, name):
    b = MessageBuilder()
    b.section(f"✈️ Дешёвые билеты · {title}")
    b.line(_FLIGHT_FILTER_HINTS.get(name, ""))
    return b.build_stripped()


def waste_address_prompt():
    b = MessageBuilder()
    b.section("♻️ Вывоз мусора")
    b.line("Напиши индекс и номер дома — например, 1811 AB 12.")
    b.spacer()
    b.italic("Адрес нужен только для календаря вывоза HVC: в «Плане на завтра» появится, что выставить с вечера.")
    b.newline()
    return b.build_stripped()


def waste_address_error(looks_like_address):
    b = MessageBuilder()
    if looks_like_address:
        b.line("HVC не нашёл этот адрес или сейчас не отвечает — проверь индекс и номер дома и пришли ещё раз.")
    else:
        b.line("Не похоже на адрес.")
        b.spacer()
        b.labeled_line("Пример", "1811 AB 12", lowercase=False)
    return b.build_stripped()


def waste_address_saved(label):
    b = MessageBuilder()
    b.line(f"Готово: вывоз мусора по адресу {label} — в «Плане на завтра».")
    return b.build_stripped()


def notification_kind(label, *, has_time=True):
    """Экран одной рассылки: что приходит и когда."""
    b = MessageBuilder()
    b.section(f"🔔 {label}")
    b.line("Выбери, присылать ли и в какое время." if has_time else "Приходит сразу, когда есть повод.")
    return b.build_stripped()


def personalization():
    b = MessageBuilder()
    b.section(ui_label("personalization", "Персонализация"))
    b.line("Постоянные предпочтения — влияют на подбор образа, рецептов, кино и музыки.")
    return b.build_stripped()


def cuisines():
    b = MessageBuilder()
    b.section(PREFERENCES_LABEL)
    b.line("Выбери кухни, которые нравятся — подберу рецепт дня и блюда из твоих продуктов с их учётом.")
    b.line("Ниже — какие приёмы пищи готовишь и ограничения в еде.")
    return b.build_stripped()


def city_input():
    return MessageSpec(text="📍 Напиши город — переключу.")


def wardrobe_item_input():
    b = MessageBuilder()
    b.text_line("Напиши вещь: тип + цвет + детали/бренд.\n")
    b.italic("Напр.: «Футболка белая Uniqlo» или «Шорты серые тонкие». Можно списком.")
    return b.build()


def wardrobe_style(groups):
    """Экран «Стиль»: две группы с описанием; выбор — переключателями под экраном.

    groups — [(название, описание)].
    """
    b = MessageBuilder()
    b.section("Стиль")
    for label, about in groups:
        b.spacer()
        b.bold(label)
        b.newline()
        b.line(about)
    b.spacer()
    b.bold("По температуре")
    b.newline()
    b.line("Мёрзну — одеваю как на 3° холоднее, жарко — как на 3° теплее.")
    b.spacer()
    b.italic("Нажатие сразу меняет подбор образа.")
    b.newline()
    return b.build_stripped()


def settings_home(city="", summary="", hint=True):
    """Главный экран Настроек — по строке на каждую кнопку, в том же порядке: что выбрано и что кнопка делает.
    «Локация:», «Уведомления:», «Отпуск:», «Экспорт данных:»; hint — пояснение курсивом (только при первом
    открытии). Предпочтения — внутри разделов, не здесь."""
    b = MessageBuilder()
    b.section(ui_label("settings", "Настройки"))
    b.spacer()
    b.labeled_line("Локация", f"{city or 'не выбрана'} — по ней погода, поезда и афиша", lowercase=False)
    b.labeled_line("Уведомления", summary or "все выключены")
    b.labeled_line("Отпуск", "погода, Мой день, кухня и язык переключаются на страну поездки")
    b.labeled_line("Экспорт данных", "шкаф, продукты, словарь и любимое — в файл")
    if hint:
        b.spacer()
        b.italic("Здесь общие параметры бота. Свои данные разделов (шкаф, продукты, словарь, "
                 "библиотека) — кнопкой «Настроить» внутри раздела.")
        b.newline()
    return b.build_stripped()


def settings_trip(trip="", home="", language="", summary="", hint=True):
    """Настройки в отпуске — только то, что верно в поездке: «Отпуск:», «Дома:», «Язык в поездке:» (если
    «Обучение» на языке страны), «Уведомления:» без рассылок на паузе."""
    b = MessageBuilder()
    b.section(f"{ui_label('settings', 'Настройки')} в отпуске")
    b.spacer()
    b.labeled_line("Отпуск", trip or "—", lowercase=False)
    if home:
        b.labeled_line("Дома", home, lowercase=False)
    if language:
        b.labeled_line("Язык в поездке", language, lowercase=False)
    if summary:
        b.labeled_line("Уведомления", summary)
    if hint:
        b.spacer()
        b.italic("В отпуске здесь только то, что нужно в поездке. Предпочтения, город и данные разделов вернутся "
                 "после отпуска.")
        b.newline()
    return b.build_stripped()


def preferences_home(summary=()):
    """Все предпочтения из разделов: «Кухни: Итальянская, Японская»; ниже кнопки для изменения."""
    b = MessageBuilder()
    b.section(PREFERENCES_LABEL)
    b.spacer()
    for label, value in summary:
        b.labeled_line(label, value, lowercase=False)
    if not summary:
        b.line("Выбери, что учитывать в рекомендациях.")
    return b.build_stripped()


def mydata_section(title, hint=""):
    b = MessageBuilder().section(title)
    if hint:
        b.line(hint)
    return b.build_stripped()


def admin_only():
    return MessageSpec(text="❌ Только для администратора.")


def my_data():
    b = MessageBuilder()
    b.section("🗂 Мои данные")
    b.spacer()
    b.italic("Шкаф, продукты, словарь и библиотека — поправь, не выходя из отпуска.")
    return b.build_stripped()
