"""Оформление статей Telegraph — одна система на все разделы: обложка темы, полоса с брусками логотипа перед каждым
заголовком, подпись под фото вместо строки метаданных, цитата для совета, крупная строка по центру — для главного.

Telegraph не даёт ни цвета, ни шрифтов, поэтому характер держат картинки (`tools/covers.py`, assets/articles): белая иконка
темы на розовом, нарисованная по правилам логотипа «dm». Адрес — config.COVERS_URL."""
import config


def p(*children) -> dict:
    return {"tag": "p", "children": [child for child in children if child]}


def em(text) -> dict:
    return {"tag": "em", "children": [text]}


def strong(text) -> dict:
    return {"tag": "strong", "children": [text]}


def link(url, *children):
    """Ссылка; адреса нет — просто содержимое."""
    return {"tag": "a", "attrs": {"href": url}, "children": list(children)} if str(url or "").startswith("http") else children[0]


def h4(*children) -> dict:
    return {"tag": "h4", "children": list(children)}


def quote(*children) -> dict:
    """Совет или пример — с чертой слева: видно, что это можно сделать прямо сейчас."""
    return {"tag": "blockquote", "children": [child for child in children if child]}


def pull(text) -> dict:
    """Крупная строка по центру — одна мысль раздела."""
    return {"tag": "aside", "children": [text]}


def bullets(items, ordered=False) -> dict:
    """Список; пункт — строка или список частей."""
    return {"tag": "ol" if ordered else "ul", "children": [
        {"tag": "li", "children": list(item) if isinstance(item, (list, tuple)) else [item]} for item in items]}


def figure(src, *caption) -> list:
    """Картинка с подписью; без https-картинки — подпись строкой курсива, чтобы данные не пропали."""
    caption = [part for part in caption if part]
    if not str(src or "").startswith("https://"):
        return [p({"tag": "em", "children": caption})] if caption else []
    image = {"tag": "img", "attrs": {"src": src}}
    return [{"tag": "figure", "children": [image, {"tag": "figcaption", "children": caption}] if caption else [image]}]


def cover(kind, key) -> list:
    """Обложка темы: («food», «italian»)."""
    return figure(f"{config.COVERS_URL}/{kind}-{key}.png")


def strip() -> list:
    """Полоса между разделами — одна на все статьи."""
    return figure(f"{config.COVERS_URL}/strip.png")


def section(title) -> list:
    """Полоса и заголовок раздела."""
    return [*strip(), {"tag": "h3", "children": [title]}]


def opening(kind, key, lead, sections) -> list:
    """Начало статьи и её разделы: обложка темы, вступление курсивом; первый раздел — без полосы, его открывает обложка."""
    return [*cover(kind, key), p(em(lead)), *(sections[1:] if sections[:1] == strip() else sections)]


def divided(blocks) -> list:
    """Блоки раздела через линию."""
    nodes = []
    for index, block in enumerate(blocks):
        nodes += ([{"tag": "hr"}] if index else []) + list(block)
    return nodes


def card(image, title, url="", meta="", about="", *extra) -> list:
    """Карточка: фото с подписью (метаданные или ссылка на источник), имя ссылкой, описание, дальше — extra. Без фото
    подпись — под именем."""
    head = h4(link(url, title))
    caption = [meta] if meta else []
    top = [*figure(image, *caption), head] if str(image or "").startswith("https://") else [head, *figure("", *caption)]
    return [*top, *([p(about)] if about else []), *extra]


def coming(title) -> list:
    """Последняя строка статьи — о чём следующий выпуск."""
    return [pull(f"Через неделю — «{title}»")] if title else []


def turn(number, count=4) -> str:
    """Обложка раздела без темы (премьеры, чтение) — по кругу: number — номер недели или дня."""
    return str(number % count + 1)
