from .builder import MessageBuilder, MessageSpec
from .constants import PREFERENCES_LABEL, ui_label


def notifications(next_line=""):
    b = MessageBuilder()
    b.title(ui_label("broadcasts", "Уведомления"))
    b.line("На кнопке — что придёт и когда.")
    b.line("Зелёные — включены, без цвета — выключены. Нажми, чтобы выбрать время или выключить.")
    if next_line:
        b.spacer()
        b.line(next_line)
    return b.build_stripped()


def myday_settings(location="", shown=0, total=0, evening=""):
    """«Настроить день»: по строке на кнопку — что она настраивает: «Локация:» (и что от неё зависит), «План на
    завтра:» (evening — во сколько приходит сам; "" — рассылка выключена), «Темы статей:», «Предпочтения:» — блоки сводки и пыльца."""
    b = MessageBuilder()
    b.title("☀️ Настроить день")
    b.labeled_line("Локация", f"{location or 'не выбрана'} — по ней погода, поезда, праздники и события дня",
                   lowercase=False)
    if evening:  # кнопки нет — только вечерняя рассылка
        b.labeled_line("План на завтра", f"приходит сам в {evening} — погода и всё, что ждёт завтра")
    b.labeled_line("Темы статей", "о чём дайджест «Статьи» — наука, дизайн, книги и другое")
    b.labeled_line("Предпочтения", f"что показывать в сводке (сейчас {shown} из {total} блоков) и аллергия на пыльцу")
    return b.build_stripped()


def myday_blocks():
    b = MessageBuilder()
    b.title("☀️ Предпочтения дня")
    b.line("Выбери, что показывать в сводке. Зелёные — показываются, без цвета — скрыты.")
    return b.build_stripped()


def pollen_allergy():
    b = MessageBuilder()
    b.title("🌿 Аллергия на пыльцу")
    b.line("Отметь, на что аллергия: при средней и высокой концентрации пыльцы скажу в «Моём дне», при высокой — "
           "в утреннем погодном предупреждении.")
    b.spacer()
    b.italic("Данные о пыльце — для Европы, CAMS через Open-Meteo.")
    b.newline()
    return b.build_stripped()


def notif_option(notif_label, title, hint="", *, multi=False):
    b = MessageBuilder()
    b.title(f"🔔 {notif_label} · {title}")
    b.line(hint or ("Отметь, что присылать — можно несколько." if multi else "Выбери, что присылать."))
    return b.build_stripped()


_FLIGHT_FILTER_HINTS = {
    "budget": "Присылаю билеты не дороже выбранной цены — как в публикации, в евро.",
    "hours": "Сколько лететь до места — примерно, по расстоянию. До 4 часов — почти вся Европа.",
    "trip": "Какие билеты присылать: туда-обратно, в одну сторону или любые.",
}


def flight_filter(title, name):
    b = MessageBuilder()
    b.title(f"✈️ Дешёвые билеты · {title}")
    b.line(_FLIGHT_FILTER_HINTS.get(name, ""))
    return b.build_stripped()


def notification_kind(label, *, has_time=True, details=""):
    """Экран одной рассылки: что приходит и когда."""
    b = MessageBuilder()
    b.title(f"🔔 {label}")
    if details:
        b.line(details)
        b.spacer()
    b.line("Выбери, присылать ли и в какое время." if has_time else "Приходит сразу, когда есть повод.")
    return b.build_stripped()


def personalization():
    b = MessageBuilder()
    b.title(ui_label("personalization", "Персонализация"))
    b.line("Постоянные предпочтения — влияют на подбор образа, рецептов, кино и музыки.")
    return b.build_stripped()


def cuisines():
    b = MessageBuilder()
    b.title(PREFERENCES_LABEL)
    b.line("Выбери кухни, которые нравятся — подберу рецепт дня и блюда из твоих продуктов с их учётом.")
    b.line("Ниже — какие приёмы пищи готовишь и ограничения в еде.")
    return b.build_stripped()


def city_input(recent=(), back: str = "m_settings"):
    """«📍 Напиши город — переключу.»; ниже — последние города кнопками «Alkmaar, NL 🇳🇱» (set_city_r_<n>, самый
    свежий первым) и «Назад | Главная» — назад к экрану, откуда пришёл («Настроить день» или «Настройки»)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from .navigation import nav_row
    rows = [[InlineKeyboardButton(label, callback_data=f"set_city_r_{index}")] for index, label in enumerate(recent)]
    return MessageSpec(text="📍 Напиши город — переключу.", reply_markup=InlineKeyboardMarkup([*rows, nav_row(back)]))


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
    b.title("Стиль")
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


def settings_home(city="", summary="", hint=True, site=False):
    """Главный экран Настроек — по строке на каждую кнопку, в том же порядке: что выбрано и что кнопка делает.
    «Локация:», «Уведомления:», «Отпуск:», «Сайт:» (когда он подключён), «Экспорт данных:»; hint — пояснение курсивом (только при первом
    открытии). Предпочтения — внутри разделов, не здесь."""
    b = MessageBuilder()
    b.title(ui_label("settings", "Настройки"))
    b.spacer()
    b.labeled_line("Локация", f"{city or 'не выбрана'} — по ней погода, поезда и афиша", lowercase=False)
    b.labeled_line("Уведомления", summary or "все выключены")
    b.labeled_line("Отпуск", "погода, Мой день, кухня и язык переключаются на страну поездки")
    if site:
        b.labeled_line("Сайт", "твой день на одном экране — в браузере")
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
    b.title(f"{ui_label('settings', 'Настройки')} в отпуске")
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
    b.title(PREFERENCES_LABEL)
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
    return MessageSpec(text="🔒 Только для администратора.")


def my_data():
    b = MessageBuilder()
    b.title("🗂 Мои данные")
    b.spacer()
    b.italic("Шкаф, продукты, словарь и библиотека — поправь, не выходя из отпуска.")
    return b.build_stripped()
