"""Обложки и полосы статей: сетка 8×5, где одна клетка не такая, как все, — «выбор для тебя».

У раздела своя палитра и свой предмет: мода — ткани, еда — тарелки сверху, премьеры — кинозал, язык — дельфтская
плитка, чтение — страницы. У темы недели — свой модуль. Запуск: python tools/covers.py [куда] [шрифт Unbounded .ttf];
рисует Chromium (CHROMIUM или /opt/pw-browsers/chromium). Готовые файлы — assets/covers, бот отдаёт на них ссылки
(config.COVERS_URL, ui/article.cover); новая картинка — новое имя: Telegram помнит старую по ссылке."""
import base64
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

W, H, S = 1600, 1000, 200
# фон, основной, светлый, акцент
PALETTE = {
    "fashion": ("#FFB1CE", "#6A0D2E", "#FFF1F6", "#00A37A"),
    "food": ("#FFC928", "#123F31", "#FFFFFF", "#F0432F"),
    "premieres": ("#2C0F4A", "#8A5CFF", "#E7DBFF", "#FFE04A"),
    "language": ("#E3ECFF", "#1D3FA6", "#FFFFFF", "#FF6B0A"),
    "reads": ("#00805C", "#00382A", "#E6F6DE", "#FF93BC"),
}


def rect(x, y, w, h, fill, rx=0, extra=""):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" {extra}/>'


def circ(x, y, r, fill, extra=""):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" {extra}/>'


def path(d, fill="none", stroke="none", width=0, extra=""):
    return f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" {extra}/>'


def turn(body, angle):
    return f'<g transform="rotate({angle} 100 100)">{body}</g>'


def text(value, fill, size=150, y=0):
    return (f'<text x="100" y="{y or 100 + size * .36:.0f}" text-anchor="middle" font-family="Unbounded" '
            f'font-weight="800" font-size="{size}" fill="{fill}">{value}</text>')


# ---------- мода: ткани ----------
def houndstooth(c, r, on, g, i, light, a):
    f = a if on else i
    twill = path("M0 0h50L0 50zM100 0v50L50 100H0z", f)  # саржевые полосы — «зубцы» между клетками
    return (rect(0, 0, 100, 100, f) + f'<g transform="translate(100 0)">{twill}</g>'
            + f'<g transform="translate(0 100)">{twill}</g>')


def argyle(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else light)
    return (path("M100 0l100 100-100 100L0 100z", f)
            + path("M0 0l200 200M200 0L0 200", stroke=g if on else (light if (c + r) % 2 else i), width=5,
                   extra='stroke-dasharray="16 12"'))


def lacing(c, r, on, g, i, light, a):
    f = a if on else light
    return (path("M20 180L180 20", stroke=i, width=34, extra='stroke-linecap="round"')
            + path("M20 20l160 160", stroke=g, width=54) + path("M20 20l160 160", stroke=f, width=34,
                                                                extra='stroke-linecap="round"')
            + "".join(circ(x, y, 9, g if f != light else i) for x, y in ((20, 20), (180, 180))))


def stitches(c, r, on, g, i, light, a):
    f = a if on else i
    body = "".join(rect(16, 14 + n * 36, 72, 18, f, 9) + rect(112, 14 + n * 36, 72, 18, f, 9) for n in range(5))
    return (rect(0, 0, 200, 200, light) if on else "") + turn(body, 90 if (c + r) % 2 else 0)


def blocks(c, r, on, g, i, light, a):
    k = (c * 3 + r * 5) % 4
    f = a if on else (i if k % 2 else light)
    shape = (path("M0 200A200 200 0 0 1 200 0V200z", f), circ(100, 100, 100, f),
             path("M0 0h200L0 200z", f), path("M0 100a100 100 0 0 1 200 0zM0 200a100 100 0 0 1 200 0z", f))[k]
    return turn(shape, ((c + r * 2) % 4) * 90)


def rings(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else light)
    return circ(100, 100, 92, "none", f'stroke="{f}" stroke-width="34"') + (circ(100, 100, 34, f) if on else "")


def ripstop(c, r, on, g, i, light, a):
    f = a if on else i
    return "".join(path(f"M0 {y + 50}l50-50 50 50 50-50 50 50v22l-50-50-50 50-50-50-50 50z", f if n % 2 == 0 else light)
                   for n, y in enumerate((10, 60, 110)))


def gems(c, r, on, g, i, light, a):
    f, line = (a, light) if on else ((i, g) if (c + r) % 2 else (light, i))
    return (path("M60 14h80l46 46v80l-46 46H60l-46-46V60z", f)
            + path("M70 60h60l10 10v60l-10 10H70l-10-10V70zM60 14l10 46M140 14l-10 46M186 60l-46 10M186 140l-46-10"
                   "M140 186l-10-46M60 186l10-46M14 140l46-10M14 60l46 10", stroke=line, width=6))


# ---------- еда: стол сверху ----------
def plates(c, r, on, g, i, light, a):
    f = a if on else light
    cutlery = rect(4, 40, 9, 120, i, 4) + rect(187, 40, 9, 120, i, 4)
    return cutlery + circ(100, 100, 78, f) + circ(100, 100, 52, "none", f'stroke="{light if on else g}" stroke-width="7"')


def cups(c, r, on, g, i, light, a):
    handle = turn(rect(150, 86, 44, 28, a if on else light, 14), (c * 90 + r * 45) % 360)
    top = path("M100 134c-46-28-42-62-20-62 12 0 20 12 20 12s8-12 20-12c22 0 26 34-20 62z", light) if on else ""
    return handle + circ(100, 100, 74, a if on else light) + circ(100, 100, 56, i) + top


def maki(c, r, on, g, i, light, a):
    fill = (rect(68, 68, 64, 64, i, 14) if on else rect(76, 76, 48, 48, a if (c + r) % 3 == 0 else "#FF9C7A", 12))
    return circ(100, 100, 84, a if on else i) + circ(100, 100, 66, light) + fill


def eggs(c, r, on, g, i, light, a):
    blob = "M104 14c40-4 70 24 78 58s-4 50-14 76-44 42-78 34-66-24-72-62 8-46 26-70 34-34 60-36z"
    return turn(path(blob, i if on else light), (c * 70 + r * 130) % 360) + circ(100, 104, 36, a if on else "#FF9D0A") \
        + circ(88, 92, 9, light)


def pizza(c, r, on, g, i, light, a):
    base = path("M8 8h184A184 184 0 0 1 8 192z", i if on else a) + path("M8 8h152A152 152 0 0 1 8 160z",
                                                                       light if on else "#FFE9A8")
    dots = "".join(circ(x, y, 15, a) for x, y in ((48, 50), (108, 42), (46, 112), (100, 92)))
    return turn(base + dots, ((c % 2) * 90 + (r % 2) * (270 if c % 2 == 0 else 90)) % 360)


def citrus(c, r, on, g, i, light, a):
    rind = a if on else ("#FF9D0A" if (c + r) % 2 else i)
    seg = "".join(turn(path("M100 92L78 38a58 58 0 0 1 44 0z", rind), k * 45) for k in range(8))
    return circ(100, 100, 88, rind) + circ(100, 100, 74, light) + seg


def burgers(c, r, on, g, i, light, a):
    bun = light if on else "#E07A12"
    return (path("M22 82a78 62 0 0 1 156 0z", bun) + rect(14, 90, 172, 18, "#2E9E5B" if not on else i, 9)
            + rect(22, 114, 156, 26, i if not on else a, 13) + path("M22 148h156v10a22 22 0 0 1-22 22H44a22 22 0 0 1-22-22z", bun)
            + "".join(circ(x, y, 5, light if not on else a) for x, y in ((70, 56), (100, 44), (130, 56), (100, 66))))


def fish(c, r, on, g, i, light, a):
    f = a if on else (i if r % 2 else light)
    eye = light if f != light else i
    body = (path("M12 100C44 48 104 44 140 100 104 156 44 152 12 100z", f) + path("M126 100l62-46v92z", f)
            + circ(48, 92, 9, eye) + path("M78 72q22 28 0 56M100 74q20 26 0 52", stroke=eye, width=6))
    return f'<g transform="translate({"200 -30) scale(-1 1.3" if on else "0 -30) scale(1 1.3"})">{body}</g>'


def leaves(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else "#2E9E5B")
    body = path("M14 186V100A86 86 0 0 1 100 14h86v86a86 86 0 0 1-86 86z", f) + path(
        "M14 186L142 58M66 134V84M66 134h50M102 98V60M102 98h38", stroke=g, width=8)
    return turn(body, 90 if (c + r) % 2 else 0)


# ---------- премьеры: кинозал ----------
def seats(c, r, on, g, i, light, a):
    f = a if on else i
    return (rect(24, 20, 152, 104, f, 30) + rect(12, 76, 34, 92, f, 17) + rect(154, 76, 34, 92, f, 17)
            + rect(52, 112, 96, 64, g, 16) + rect(56, 116, 88, 56, f, 14))


def tickets(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else light)
    body = path("M10 50h180v30a20 20 0 0 0 0 40v30H10v-30a20 20 0 0 0 0-40z", f) + path(
        "M136 56v88", stroke=g, width=6, extra='stroke-dasharray="9 9"') + rect(34, 78, 74, 12, g) + rect(34, 104, 48, 12, g)
    return turn(body, -14 if on else 0)


def reels(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else light)
    holes = "".join(turn(circ(100, 48, 22, g), k * 72) for k in range(5))
    return circ(100, 100, 90, f) + holes + circ(100, 100, 12, g)


def play(c, r, on, g, i, light, a):
    f = a if on else (i if (c + r) % 2 else light)
    return turn(path("M22 18l166 82-166 82z", f, f, 14, 'stroke-linejoin="round"'), 0 if on else 180 if (c + r) % 2 else 90)


# ---------- язык: дельфтская плитка ----------
_CORNER = "M5 5h34q-2 14-14 20-6 12-20 14z"  # уголок плитки: вместе четыре складываются в цветок


def tile(c, r, on, g, i, light, a, value, size):
    ground, ink = (a, light) if on else (light, i)
    corner = path(_CORNER, ink)
    return (rect(5, 5, 190, 190, ground, 6) + "".join(turn(corner, k * 90) for k in range(4)) + text(value, ink, size))


def letters(*values, size=96):
    def draw(c, r, on, g, i, light, a):
        return tile(c, r, on, g, i, light, a, values[(c + r * 8) % len(values)], size)
    return draw


def dehet(c, r, on, g, i, light, a):
    return tile(c, r, on, g, i, light, a, "het" if on else "de", 62 if on else 84)


def shape(make):
    """Плитка с рисунком вместо букв."""
    def draw(c, r, on, g, i, light, a):
        ground, ink = (a, light) if on else (light, i)
        corner = path(_CORNER, ink)
        return rect(5, 5, 190, 190, ground, 6) + "".join(turn(corner, k * 90) for k in range(4)) + make(c, r, on, ink, ground)
    return draw


def _bubble(c, r, on, ink, ground):
    body = path("M56 62h88a18 18 0 0 1 18 18v34a18 18 0 0 1-18 18H96l-26 24v-24H56a18 18 0 0 1-18-18V80a18 18 0 0 1 18-18z", ink)
    return body + "".join(circ(x, 97, 8, ground) for x in ((70, 100, 130) if on else ()))


def _waves(c, r, on, ink, ground):
    heights = (26, 58, 92, 58, 26) if not on else (92, 40, 74, 40, 92)
    return "".join(rect(48 + n * 23, 100 - h / 2, 13, h, ink, 6) for n, h in enumerate(heights))


def _mill(c, r, on, ink, ground):
    """Мельница: каждый день чуть повернулась."""
    blade = path("M94 96V34h28v50z", ink)
    return turn("".join(turn(blade, k * 90) for k in range(4)) + circ(100, 100, 11, ink), (c + r * 8) * 11 % 90)


# ---------- чтение: страницы ----------
def books(c, r, on, g, i, light, a):
    f, line = (a, i) if on else (light, g)
    left = path("M96 44C70 26 40 26 12 36v128c28-10 58-10 84 8z", f)
    lines = path("M28 66c18-5 34-5 50 2M28 94c18-5 34-5 50 2M28 122c18-5 34-5 50 2", stroke=line, width=8)
    half = left + lines
    return half + f'<g transform="translate(200 0) scale(-1 1)">{half}</g>'


def papers(c, r, on, g, i, light, a):
    f, ink = (a, i) if on else (light, g)
    body = rect(24, 12, 152, 176, f) + rect(38, 28, 124, 22, ink) + rect(38, 62, 58, 50, ink) + "".join(
        rect(108, 62 + n * 18, 54, 9, ink) for n in range(3)) + "".join(rect(38, 126 + n * 18, 124, 9, ink) for n in range(3))
    return turn(body, 9 if on else 0)


def glasses(c, r, on, g, i, light, a):
    f = a if on else (i if r % 2 else light)
    ring = f'stroke="{f}" stroke-width="18"'
    return (circ(56, 104, 32, f if on else "none", ring) + circ(144, 104, 32, f if on else "none", ring)
            + path("M88 98q12-14 24 0", stroke=f, width=14))


def spines(c, r, on, g, i, light, a):
    sizes = ((44, 160), (34, 186), (52, 140), (30, 172)) if (c + r) % 2 else ((36, 180), (50, 150), (30, 190), (44, 166))
    out, x = "", 14
    for n, (w, h) in enumerate(sizes):
        f = a if on and n == 1 else (i if (n + c + r) % 3 == 0 else light)
        lift = 26 if on and n == 1 else 0
        out += rect(x, 192 - h - lift * 0, w - 4, h, f, 3) + rect(x, 192 - h + 22, w - 4, 8, g)
        x += w + 1
    return out + rect(0, 192, 200, 8, i)


COVERS = {
    "fashion": {"boutiques": houndstooth, "vintage": argyle, "shoes": lacing, "repair": stitches, "design": blocks,
                "accessories": rings, "outdoor": ripstop, "jewelry": gems},
    "food": {"best": plates, "cafes": cups, "asian": maki, "breakfast": eggs, "italian": pizza,
             "mediterranean": citrus, "burgers": burgers, "seafood": fish, "vegetarian": leaves},
    "premieres": {"1": seats, "2": tickets, "3": reels, "4": play},
    "language": {"words": letters("w", "o", "o", "r", "d", size=104), "speaking": shape(_bubble),
                 "reading": letters("a", "a", "a", size=112), "listening": shape(_waves),
                 "grammar": letters("?", "!", ";", ":", size=104), "articles": dehet, "habit": shape(_mill),
                 "sounds": letters("ui", "eu", "ij", "oe", size=76)},
    "reads": {"1": books, "2": papers, "3": glasses, "4": spines},
}
# Клетка «не такая»: у каждой обложки своя, ближе к золотому сечению, не в углу.
SPOTS = ((5, 1), (2, 3), (5, 3), (2, 1), (4, 2), (6, 2), (1, 2), (3, 3), (5, 2))


def cover(kind, draw, spot) -> str:
    ground, *_ = colors = PALETTE[kind]
    cells = "".join(f'<g transform="translate({c * S} {r * S})">{draw(c, r, (c, r) == spot, *colors)}</g>'
                    for r in range(H // S) for c in range(W // S))
    return svg(W, H, rect(0, 0, W, H, ground) + cells)


def strip(kind) -> str:
    """Полоса между разделами статьи — тот же мотив одной строкой, одна клетка не такая."""
    ground, ink, light, accent = PALETTE[kind]
    n, size = 20, 80
    cells = ""
    for k in range(n):
        on, x = k == 13, k * size
        f = accent if on else ink
        cells += f'<g transform="translate({x} 0)">' + {
            "fashion": path("M0 80L40 0l40 80z", f),
            "food": circ(40, 40, 30, accent if on else light) + circ(40, 40, 17, ground),
            "premieres": rect(14, 18, 52, 44, accent if on else ink, 12),
            "language": rect(3, 3, 74, 74, accent if on else light, 3) + path("M40 14l26 26-26 26-26-26z", light if on else ink),
            "reads": rect(8, 16, 64 if k % 3 else 34, 12, accent if on else light) + rect(8, 40, 34 if k % 4 == 1 else 64, 12,
                                                                                         accent if on else light),
        }[kind] + "</g>"
    return svg(n * size, size, rect(0, 0, n * size, size, ground) + cells)


FONT = ""


def svg(w, h, body) -> str:
    font = (f'<style>@font-face{{font-family:Unbounded;font-weight:800;src:url(data:font/ttf;base64,{FONT})}}</style>'
            if FONT and "<text" in body else "")
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{font}{body}</svg>'


def render(target, source, w, h):
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "page.html"
        page.write_text(f"<style>*{{margin:0}}svg{{display:block}}</style>{source}", encoding="utf8")
        subprocess.run([os.getenv("CHROMIUM", "/opt/pw-browsers/chromium"), "--headless", "--no-sandbox", "--disable-gpu",
                        "--hide-scrollbars", f"--user-data-dir={folder}/profile", "--virtual-time-budget=3000",
                        f"--window-size={w},{h}", f"--screenshot={target}", page.as_uri()],
                       check=True, capture_output=True, timeout=60)
    from PIL import Image  # плоские цвета: палитра вместо полного цвета — файл втрое легче
    Image.open(target).convert("RGB").quantize(48, dither=Image.Dither.NONE).save(target, optimize=True)


def main():
    global FONT
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "assets/covers").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 2:
        FONT = base64.b64encode(Path(sys.argv[2]).read_bytes()).decode()
    jobs = [(folder / f"{kind}-{key}.png", cover(kind, draw, SPOTS[index % len(SPOTS)]), W, H)
            for kind, themes in COVERS.items() for index, (key, draw) in enumerate(themes.items())]
    jobs += [(folder / f"{kind}-strip.png", strip(kind), 1600, 80) for kind in PALETTE]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda job: render(*job), jobs))
    print(f"{len(jobs)} → {folder}")


if __name__ == "__main__":
    main()
