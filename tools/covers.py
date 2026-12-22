"""Обложки статей и шапки экранов в стиле логотипа: розовый фон, одна белая иконка на тему.

Правила иконки — из самого логотипа «dm»: только сплошные белые блоки и вертикальные бруски, детали — прорези одной
ширины, углы прямые, скруглён один-два и крупно; контуров, теней и второго цвета нет. Сетка — брусок 98, прорезь 28, пять
брусков в ширину (602). Запуск: python tools/covers.py [куда], иконки сайта — python tools/covers.py site; рисует Chromium (CHROMIUM или /opt/pw-browsers/chromium).
Готовые файлы — assets/articles, бот отдаёт на них ссылки (config.COVERS_URL, ui/article.cover, ui/headers.picture); новая картинка — новое имя:
Telegram помнит старую по ссылке."""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

W, H = 1600, 1000
LINE = 120  # высота полосы: ниже — прорези «d» на телефоне слипаются
PINK, WHITE = "#F05E92", "#FFFFFF"
BAR, GAP, SIZE = 98, 28, 602
ROUND = 86  # скругление «d» логотипа: чуть меньше толщины бруска


def block(x, y, w, h, tl=0, tr=0, br=0, bl=0, fill=WHITE) -> str:
    """Прямоугольник со своим скруглением каждого угла."""
    return (f'<path fill="{fill}" d="M{x + tl} {y}H{x + w - tr}a{tr} {tr} 0 0 1 {tr} {tr}V{y + h - br}'
            f'a{br} {br} 0 0 1 {-br} {br}H{x + bl}a{bl} {bl} 0 0 1 {-bl} {-bl}V{y + tl}a{tl} {tl} 0 0 1 {tl} {-tl}z"/>')


def cut(x, y, w, h, tl=0, tr=0, br=0, bl=0) -> str:
    """Прорезь — тот же блок цветом фона."""
    return block(x, y, w, h, tl, tr, br, bl, PINK)


def shape(d, fill=WHITE) -> str:
    return f'<path fill="{fill}" d="{d}"/>'


def slit(d, width=GAP) -> str:
    """Прорезь по линии — где нужна диагональ."""
    return f'<path fill="none" stroke="{PINK}" stroke-width="{width}" d="{d}"/>'


_D = ("M926.85 1754.95H840.09V2238.39H1321.87V1055.19H1628.28V2544.81H802.47C654.02 2544.81 533.68 2424.47 533.68 2276.02"
      "V1449.08H1233.27V2149.59H926.85z")
_M = ("M2684.22 1055.19H2728.35C2862.29 1055.19 2952.11 1079.48 2997.79 1128.02 3043.48 1176.55 3066.32 1272.86 3066.32 1416.93"
      "V2044.58H2684.22zM2575.32 2044.58H2193.22V1055.19H2575.32zM2088.01 2044.58H1704.07V1055.19H2088.01z")


def logo(height, d=_D + _M, fill=WHITE) -> str:
    """Знак «dm» — контуры из файла логотипа; без «m» — одна буква «d»."""
    return f'<path fill="{fill}" transform="scale({height / 1489.62:.5f}) translate(-533.68 -1055.19)" d="{d}"/>'


def col(n) -> int:
    """Левый край n-го бруска сетки."""
    return n * (BAR + GAP)


def turned(body, angle, x, y) -> str:
    return f'<g transform="rotate({angle} {x} {y})">{body}</g>'


# ---------- мода ----------
def shop():
    awning = "".join(block(col(n), 0, BAR, 210, br=49, bl=49) for n in range(5))
    return awning + block(GAP, 238, 546, 364) + cut(340, 322, 140, 280, tr=70) + cut(112, 322, 144, 144)


def jacket():
    fronts = block(126, 0, 161, 602) + block(315, 0, 161, 602, br=ROUND)
    return (block(0, 40, BAR, 460, tl=BAR) + fronts + block(504, 40, BAR, 460, tr=BAR)
            + shape("M196 0H406L301 230z", PINK) + cut(154, 400, 84, GAP) + cut(364, 400, 84, GAP))


def sneaker():
    upper = shape("M0 60H216L350 236H462a140 140 0 0 1 140 140V400H0z")
    return upper + slit("M236 176L312 118M290 246L366 188") + cut(0, 290, 120, GAP) + block(0, 428, 602, BAR, br=ROUND)


def spool():
    threads = "".join(block(42, col(n), 294, BAR, tr=49, br=49) for n in (1, 2, 3))
    needle = shape("M462 70a70 70 0 0 1 140 0V400L532 602 462 400z") + cut(518, 84, GAP, 154)
    return block(0, 0, 378, BAR) + threads + block(0, 504, 378, BAR) + needle


def lamp():
    shade = shape("M154 0H448L602 294H0z") + slit("M232 0L188 294M370 0L414 294")
    return shade + block(252, 322, BAR, 154) + block(126, 504, 350, BAR, tl=ROUND, tr=ROUND)


def bag():
    handle = block(140, 0, 322, 230, tl=161, tr=161) + cut(224, 84, 154, 150, tl=77, tr=77)
    body = block(0, 210, 602, 392, br=ROUND, bl=ROUND) + cut(0, 378, 602, GAP) + block(238, 330, 126, 140)
    return handle + body + cut(210, 330, GAP, 168) + cut(364, 330, GAP, 168) + cut(210, 470, 182, GAP)


def umbrella():
    dome = shape("M0 301a301 301 0 0 1 602 0z") + cut(168, 0, GAP, 301) + cut(406, 0, GAP, 301)
    return dome + shape("M259 329h84V518a84 84 0 0 1-84 84H217a84 84 0 0 1-84-84V462h84V518H259z")


def watch():
    straps = block(182, 0, 238, BAR) + block(182, 504, 238, BAR)
    return straps + block(126, 126, 350, 350, tr=ROUND, bl=ROUND) + cut(287, 196, GAP, 133) + cut(287, 301, 119, GAP) \
        + block(504, 252, 56, BAR)


# ---------- еда ----------
def cutlery():
    fork = "".join(block(n * 98, 0, 70, 240) for n in range(3)) + block(0, 212, 266, 112, br=ROUND, bl=ROUND)
    return fork + block(84, 300, BAR, 302) + block(378, 0, 168, 350, tr=168) + block(378, 378, BAR, 224)


def cup():
    steam = block(77, 40, 70, 128) + block(175, 0, 70, 168) + block(273, 40, 70, 128, tr=70)
    handle = block(392, 224, 210, 210, tr=ROUND, br=ROUND) + cut(420, 294, 112, 70)
    return steam + handle + block(0, 196, 420, 308, br=154, bl=154) + block(0, 532, 420, 70)


def ramen():
    sticks = block(0, 0, 602, 56) + block(0, 84, 602, 56)
    noodles = "".join(block(168 + n * 98, 168, 70, 154) for n in range(3))
    return sticks + noodles + block(0, 350, 602, 196, br=196, bl=196) + block(182, 560, 238, 42)


def toaster():
    slices = block(98, 0, 189, 168, tl=56, tr=56) + block(315, 0, 189, 168, tl=56, tr=56)
    return slices + block(0, 196, 602, 322, tl=ROUND, tr=ROUND) + cut(476, 280, GAP, 154) + block(446, 330, 88, 42) \
        + block(56, 546, BAR, 56) + block(448, 546, BAR, 56)


def pizza():
    topping = "".join(cut(x, y, 98, 98, tl=49, tr=49, br=49, bl=49) for x, y in ((154, 182), (336, 196), (238, 336)))
    return block(0, 0, 602, BAR, tl=ROUND, tr=ROUND) + shape("M22 126H580L301 602z") + topping


def citrus():
    half = shape("M0 0H602a301 301 0 0 1-602 0z")
    return half + slit("M70 0a231 231 0 0 0 462 0") + slit("M301 0V231M301 0L138 163M301 0L464 163") + cut(56, -1, 490, 1)


def burger():
    seeds = "".join(cut(x, y, 56, 28, tl=14, tr=14, br=14, bl=14) for x, y in ((168, 98), (273, 56), (378, 98)))
    salad = "".join(block(col(n), 224, BAR, 84, br=42, bl=42) for n in range(5))
    return (block(0, 0, 602, 196, tl=196, tr=196) + seeds + salad + block(0, 336, 602, BAR, tl=49, tr=49, br=49, bl=49)
            + block(0, 462, 602, 140, br=ROUND, bl=ROUND))


def fish():
    body = block(0, 0, 182, 378, tl=182, bl=182) + block(210, 0, BAR, 378) + block(336, 0, 112, 378, tr=112, br=112)
    return body + shape("M434 189L602 28V350z") + cut(84, 126, 56, 56, tl=28, bl=28, tr=28, br=28)


def leaf():
    stem = f'<path fill="none" stroke="{WHITE}" stroke-width="56" d="M64 538L20 582"/>'
    return (block(84, 0, 518, 518, tl=259, br=259) + slit("M74 528L440 162") + slit("M236 366V210M236 366H392M342 260V140M342 260H462")
            + stem)


# ---------- премьеры ----------
def seat():
    arms = block(0, 224, BAR, 378, tl=ROUND) + block(504, 224, BAR, 378, tr=ROUND)
    return arms + block(126, 0, 350, 322, tl=ROUND, tr=ROUND) + block(126, 350, 350, 112) + block(126, 490, 350, 112)


def ticket():
    notch = "".join(cut(364, y, 84, 84, tl=42, tr=42, br=42, bl=42) for y in (-42, 308))
    holes = "".join(cut(392, y, GAP, 42) for y in (84, 154, 224))
    return block(0, 0, 602, 350, tr=ROUND, bl=ROUND) + notch + holes + "".join(cut(98 + n * 70, 98, GAP, 154) for n in range(3))


def clapper():
    def stick(y):
        return block(0, y, 602, BAR) + slit(f"M126 {y + 108}L196 {y - 10}M280 {y + 108}L350 {y - 10}M434 {y + 108}L504 {y - 10}")
    return turned(stick(98), -10, 0, 196) + stick(224) + block(0, 350, 602, 252, br=ROUND) + cut(84, 434, 238, GAP) \
        + cut(84, 504, 126, GAP)


def screen():
    return block(0, 0, 602, 406, tr=ROUND, bl=ROUND) + shape("M224 98L406 203 224 308z", PINK) \
        + block(252, 434, BAR, 70) + block(126, 504, 350, 70)


# ---------- язык ----------
def letter_d(x, y, height):
    return f'<g transform="translate({x} {y})">{logo(height, _D)}</g>'


def letter_e(x, y):
    return block(x, y, 213, 213, bl=52) + cut(x + 60, y + 58, 93, 17) + cut(x + 60, y + 134, 153, 17)


def words():
    a = block(0, 238, 182, 364, tr=ROUND) + cut(0, 322, 98, GAP) + cut(70, 448, GAP, 84)
    b = block(210, 0, 182, 602, br=ROUND) + cut(280, 0, 112, 238) + cut(280, 336, GAP, 168)
    c = block(420, 238, 182, 364, bl=ROUND) + cut(490, 336, 112, 168)
    return a + b + c


def bubble():
    sign = f'<g transform="translate(97 97)">{logo(240, fill=PINK)}</g>'
    return block(0, 0, 602, 434, tr=ROUND, br=ROUND) + shape("M0 420H252L70 602H0z") + sign


def closed_book():
    return (block(56, 0, 490, 602, tl=ROUND) + cut(154, 0, GAP, 462) + cut(56, 462, 490, GAP) + cut(126, 532, 420, GAP)
            + shape("M364 0H462V238L413 196 364 238z", PINK))


def headphones():
    arch = block(GAP, 0, 546, 322, tl=273, tr=273) + cut(126, 98, 350, 224, tl=175, tr=175)
    return arch + block(0, 350, 168, 252, bl=ROUND) + block(434, 350, 168, 252, br=ROUND)


def question():
    return (block(0, 0, 420, 112, tr=112) + block(0, 0, 112, 196) + block(308, 100, 112, 236, br=ROUND) + block(154, 224, 180, 112)
            + block(154, 224, 112, 238) + block(154, 490, 112, 112, br=56))


def de_het():
    y = 326
    h = block(0, y, 60, 290) + block(0, y + 77, 213, 213, tr=60) + cut(98, y + 154, 17, 136)
    t = block(466, y, 60, 231) + block(466, y + 77, 136, 60) + block(466, y + 230, 136, 60, bl=52)
    return letter_d(0, 0, 290) + letter_e(233, 77) + h + letter_e(233, y + 77) + t


def calendar():
    days = "".join(cut(70 + (n % 4) * 126, 280 + (n // 4) * 112, 84, 84, tr=42) for n in range(9))
    return (block(0, 56, 602, 140, tl=ROUND, tr=ROUND) + "".join(cut(x, 0, 126, 126) + block(x + GAP, 0, 70, BAR) for x in (112, 364))
            + block(0, 224, 602, 420, br=ROUND) + days)


def waves():
    return "".join(block(col(n), (SIZE - h) / 2, BAR, h, tr=BAR) for n, h in enumerate((210, 420, 602, 350, 168)))


# ---------- чтение ----------
def spines():
    leaning = turned(block(466, 102, 112, 500, tr=ROUND), -10, 466, 602) + turned(cut(466, 462, 112, GAP), -10, 466, 602)
    return (block(0, 98, BAR, 504) + cut(0, 182, BAR, GAP) + block(126, 0, 112, 602, tr=ROUND) + cut(126, 462, 112, GAP)
            + block(266, 182, BAR, 420) + cut(266, 266, BAR, GAP) + leaning)


def newspaper():
    lines = "".join(cut(266, 224 + n * 70, 140, GAP) for n in range(3)) + "".join(cut(70, 434 + n * 70, 336, GAP) for n in range(2))
    return block(0, 0, 476, 602, bl=ROUND) + cut(70, 84, 336, 70) + cut(70, 224, 140, 168) + lines + block(504, 126, BAR, 476, br=ROUND)


def glasses():
    lens = "".join(block(x, 126, 266, 266, bl=133, br=133) for x in (0, 336))
    return block(0, 0, 70, 154) + block(532, 0, 70, 154, tr=70) + lens + block(238, 126, 126, 70) + slit("M84 294L182 196M420 294L518 196")


def open_book():
    left = shape("M0 0L287 84V560L0 476z") + slit("M70 126L217 169M70 224L217 267M70 322L147 345")
    return left + f'<g transform="translate({SIZE} 0) scale(-1 1)">{left}</g>'


# ---------- шапки экранов ----------
def sliders():
    knobs = "".join(cut(x - 42, y - GAP, 182, 154) + block(x - 42, y, 182, BAR, tr=49 if n == 2 else 0)
                    for n, (x, y) in enumerate(((42, 112), (252, 378), (462, 196))))
    return "".join(block(x, 0, BAR, SIZE, tr=ROUND if x == 462 else 0) for x in (42, 252, 462)) + knobs


def bell():
    return (block(252, 0, BAR, 56, tl=28, tr=28) + block(84, 84, 434, 294, tl=217, tr=217) + block(0, 406, 602, BAR, tr=ROUND)
            + block(203, 532, 196, 70, br=70, bl=70))


def sun():
    return block(175, 175, 252, 252, 126, 126, 126, 126) + "".join(turned(block(252, 0, BAR, 126), k * 45, 301, 301) for k in range(8))


def fridge():
    return (block(98, 0, 406, 196, tl=ROUND, tr=ROUND) + cut(168, 84, GAP, 70) + block(98, 224, 406, 322) + cut(168, 280, GAP, 154)
            + block(140, 560, BAR, 42) + block(364, 560, BAR, 42))


def suitcase():
    handle = block(182, 0, 238, 126, tl=56, tr=56) + cut(252, 56, BAR, 70)
    return (handle + block(0, 126, 602, 420, tr=ROUND, bl=ROUND) + cut(BAR, 126, GAP, 420) + cut(476, 126, GAP, 420)
            + block(126, 560, BAR, 42) + block(378, 560, BAR, 42))


def pin():
    drop = turned(block(52, 0, 498, 498, tl=249, tr=249, bl=249), 45, 301, 249)
    return drop + cut(217, 165, 168, 168, 84, 84, 84, 84)


def cloud(y=0, fill=WHITE):
    return block(0, y + 168, 602, 238, 119, 119, 119, 119, fill) + block(126, y, 322, 406, 161, 161, 0, 0, fill)


def rain():
    return cloud(0) + "".join(block(x, 434, BAR, 168, br=49, bl=49) for x in (84, 252, 420))


def snow():
    return cloud(0) + "".join(turned(block(x, y, 92, 92), 45, x + 46, y + 46) for x, y in ((74, 460), (255, 490), (436, 460)))


def storm():
    return cloud(0) + shape("M252 434H392L336 490H420L224 602L266 532H182z")


def fog():
    return cloud(0) + block(0, 434, 420, 70, tr=35, br=35) + block(182, 532, 420, 70, tl=35, bl=35)


def wind():
    return block(0, 84, 420, BAR, tr=49, br=49) + block(0, 252, 602, BAR, tr=49, br=49) + block(0, 420, 294, BAR, tr=49, br=49)


def moon():
    return shape("M208 15A301 301 0 1 0 587 394 262 262 0 0 1 208 15z")


# ключ → (рисунок, высота): по ней иконка встаёт по центру обложки
COVERS = {
    "fashion": {"boutiques": (shop, 602), "vintage": (jacket, 602), "shoes": (sneaker, 526), "repair": (spool, 602),
                "design": (lamp, 602), "accessories": (bag, 602), "outdoor": (umbrella, 602), "jewelry": (watch, 602)},
    "food": {"best": (cutlery, 602), "cafes": (cup, 602), "asian": (ramen, 602), "breakfast": (toaster, 602),
             "italian": (pizza, 602), "mediterranean": (citrus, 301), "burgers": (burger, 602), "seafood": (fish, 378),
             "vegetarian": (leaf, 602)},
    "premieres": {"1": (seat, 602), "2": (ticket, 350), "3": (clapper, 602), "4": (screen, 574)},
    "language": {"words": (words, 602), "speaking": (bubble, 602), "reading": (closed_book, 602), "listening": (headphones, 602),
                 "grammar": (question, 602), "articles": (de_het, 616), "habit": (calendar, 644), "sounds": (waves, 602)},
    "reads": {"1": (spines, 602), "2": (newspaper, 602), "3": (glasses, 392), "4": (open_book, 560)},
}
WIDTHS = {cutlery: 546, question: 420, watch: 602}


MENU = {
    "settings": (sliders, 602), "bell": (bell, 602), "day": (sun, 602), "fridge": (fridge, 602), "trip": (suitcase, 602), "city": (pin, 602),
    "pollen": COVERS["food"]["vegetarian"], "reads": COVERS["reads"]["2"], "wardrobe": COVERS["fashion"]["vintage"],
    "words": COVERS["language"]["words"], "grammar": COVERS["language"]["reading"], "leisure": COVERS["premieres"]["4"],
    "movies": COVERS["premieres"]["3"], "music": COVERS["language"]["listening"],
}
MENU_H = 600  # шапка экрана ниже обложки: под ней сразу текст и кнопки


def header(draw, height) -> str:
    """Шапка экрана: та же иконка поменьше и знак «dm» слева внизу."""
    k = .62
    x, y = (W - WIDTHS.get(draw, SIZE) * k) / 2, (MENU_H - height * k) / 2
    edge = f'<style>path[fill="{PINK}"]{{stroke:{PINK};stroke-width:2}}</style>'  # вырез чуть шире: по краю не остаётся белый волосок
    return svg(W, MENU_H, f'{edge}<g transform="translate({x} {y}) scale({k})">{draw()}</g>'
                          f'<g transform="translate(70 {MENU_H - 70 - 100})">{logo(100)}</g>')


def home() -> str:
    """Шапка «Главной» — сам знак «dm»."""
    height = 290
    return svg(W, MENU_H, f'<g transform="translate({(W - height * 2532.64 / 1489.62) / 2:.1f} {(MENU_H - height) / 2})">{logo(height)}</g>')


def cover(draw, height) -> str:
    x, y = (W - WIDTHS.get(draw, SIZE)) / 2, (H - height) / 2
    return svg(W, H, f'<g transform="translate({x} {y})">{draw()}</g><g transform="translate(80 {H - 80 - 126})">{logo(126)}</g>')


def strip() -> str:
    """Полоса между разделами статьи: девять знаков «dm» в ряд."""
    height, gap, count = 76, 46, 9
    width = height * 2532.64 / 1489.62
    left = (W - count * width - (count - 1) * gap) / 2
    return svg(W, LINE, "".join(f'<g transform="translate({left + k * (width + gap):.1f} {(LINE - height) / 2})">{logo(height)}</g>'
                                for k in range(count)))


def svg(w, h, body) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<rect width="{w}" height="{h}" fill="{PINK}"/>{body}</svg>')


# ---------- сайт ----------
WINE, GOLD = "#3D0820", "#FFC94D"
SITE = {"today": (sun, 602), "wardrobe": (jacket, 602), "kitchen": (cutlery, 602), "learning": (bubble, 602),
        "leisure": (screen, 574)}  # разделы: web/public/icons
SKY = {"sun": sun, "cloud": cloud, "rain": rain, "snow": snow, "storm": storm, "fog": fog, "wind": wind, "moon": moon}


def site_icon(draw, height) -> str:
    """Иконка раздела — силуэт с настоящими вырезами: цвет задаёт страница (CSS mask), она встаёт на любой фон."""
    w = WIDTHS.get(draw, SIZE)
    body = draw().replace(PINK, "#000")  # белое в маске видно, чёрное — вырез
    edge = '<style>path[fill="#000"]{stroke:#000;stroke-width:2}</style>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {height}">{edge}<mask id="m">{body}</mask>'
            f'<path mask="url(#m)" d="M0 0H{w}V{height}H0z"/></svg>')


def sky_icon(name) -> str:
    """Значок погоды: солнце жёлтое, остальное тёмное; «partly» — солнце за тучей, между ними та же прорезь."""
    if name == "partly":
        hide = cloud(140, "#000").replace("<path ", f'<path stroke="#000" stroke-width="{GAP * 2}" ')
        body = (f'<mask id="m"><path fill="{WHITE}" d="M-40 -40H700V700H-40z"/>{hide}</mask>'
                f'<g mask="url(#m)">{block(294, 0, 308, 308, 154, 154, 154, 154, GOLD)}</g>{cloud(140, WINE)}')
    else:
        body = (cloud(98) if name == "cloud" else SKY[name]()).replace(WHITE, GOLD if name == "sun" else WINE)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 602 602">{body}</svg>'


def app_icon(size, share=.56) -> str:
    """Значок сайта на экране телефона: белый «dm» на розовом; поля — чтобы круглая маска не срезала знак."""
    width = size * share
    height = width * 1489.62 / 2532.64
    return svg(size, size, f'<g transform="translate({(size - width) / 2:.2f} {(size - height) / 2:.2f})">{logo(height)}</g>')


def site(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for key, icon in SITE.items():
        (folder / f"{key}.svg").write_text(site_icon(*icon), encoding="utf8")
    for key in (*SKY, "partly"):
        (folder / f"sky-{key}.svg").write_text(sky_icon(key), encoding="utf8")
    (folder / "favicon.svg").write_text(app_icon(64, .74), encoding="utf8")
    for size in (180, 192, 512):
        render(folder / f"app-{size}.png", app_icon(size), size, size)


def render(target, source, w, h):
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "page.html"
        page.write_text(f"<style>*{{margin:0}}svg{{display:block}}</style>{source}", encoding="utf8")
        subprocess.run([os.getenv("CHROMIUM", "/opt/pw-browsers/chromium"), "--headless", "--no-sandbox", "--disable-gpu",
                        "--hide-scrollbars", f"--user-data-dir={folder}/profile", f"--window-size={w},{h + 200}",
                        f"--screenshot={target}", page.as_uri()], check=True, capture_output=True, timeout=60)
    from PIL import Image  # два цвета и сглаживание: палитра вместо полного цвета — файл втрое легче
    # Окно выше картинки: видимая часть у Chromium меньше заказанной, и низ оставался белым.
    Image.open(target).convert("RGB").crop((0, 0, w, h)).quantize(16, dither=Image.Dither.NONE).save(target, optimize=True)


def main():
    if sys.argv[1:2] == ["site"]:  # python tools/covers.py site — иконки сайта
        return site(Path("web/public/icons").resolve())
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "assets/articles").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(folder / f"{kind}-{key}.png", cover(*icon), W, H) for kind, icons in COVERS.items() for key, icon in icons.items()]
    jobs += [(folder / f"menu-{key}.png", header(*icon), W, MENU_H) for key, icon in MENU.items()]
    jobs += [(folder / "menu-home.png", home(), W, MENU_H), (folder / "line.png", strip(), W, LINE)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda job: render(*job), jobs))
    print(f"{len(jobs)} → {folder}")


if __name__ == "__main__":
    main()
