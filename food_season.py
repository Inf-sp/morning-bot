"""«Местная кухня» в статье «Куда сходить»: что пробуют в стране именно сейчас. Нидерланды — выверенный календарь
сезонной еды (без ИИ и сети), раз в неделю другой набор; в отпуске — знаковые блюда страны поездки из её гида."""
import logging

import store

_log = logging.getLogger(__name__)
_LIMIT = 3

# (с (месяц, день), по (месяц, день), название, что это и где искать). Сезон может переходить через Новый год.
_NL_SEASON = (
    ((12, 1), (1, 6), "Oliebollen", "пончики из дрожжевого теста с изюмом и сахарной пудрой; горячими из уличного киоска"),
    ((12, 10), (1, 6), "Appelbeignets", "кольца яблока в хрустящем тесте с корицей; в тех же киосках, что и oliebollen"),
    ((11, 1), (12, 5), "Kruidnoten и pepernoten", "пряное печенье к Синтерклаасу; в пекарнях и на рынке"),
    ((11, 10), (12, 26), "Banketstaaf", "слоёный рулет с миндальной начинкой; в пекарнях до Рождества"),
    ((11, 1), (3, 15), "Erwtensoep", "густой гороховый суп с копчёной колбасой и ржаным хлебом; в коричневых кафе"),
    ((10, 15), (3, 15), "Boerenkoolstamppot", "пюре с кудрявой капустой и копчёной колбасой; зимнее блюдо кафе"),
    ((9, 15), (2, 28), "Hachee", "говядина, долго тушённая с луком и лавровым листом; в кафе голландской кухни"),
    ((4, 15), (6, 24), "Witte asperges", "белая спаржа с ветчиной, яйцом и маслом; сезон кончается 24 июня"),
    ((6, 15), (8, 31), "Hollandse Nieuwe", "молодая сельдь нового улова с луком; в рыбных киосках"),
    ((7, 10), (3, 31), "Zeeuwse mosselen", "зеландские мидии с овощами и картошкой фри; в рыбных ресторанах"),
    ((6, 1), (8, 15), "Hollandse aardbeien", "местная клубника; на рынке и у фермеров, часто с взбитыми сливками"),
    ((4, 20), (4, 30), "Oranje tompouce", "слойка с кремом под оранжевой глазурью ко Дню короля; в пекарнях"),
    ((9, 1), (11, 30), "Zuurkoolstamppot", "пюре с квашеной капустой и беконом; осеннее меню кафе"),
)
_NL_ALWAYS = (
    ("Kibbeling", "кусочки белой рыбы в кляре с чесночным соусом; на рынке и в рыбных киосках"),
    ("Bitterballen", "хрустящие шарики с мясным рагу и горчицей; закуска в любом коричневом кафе"),
    ("Stroopwafel", "тонкие вафли с карамельным сиропом; вкуснее всего тёплыми с рынка"),
    ("Rijsttafel", "рис и дюжина маленьких индонезийских блюд; в индонезийских ресторанах"),
    ("Poffertjes", "маленькие пышные оладьи с маслом и пудрой; на рынках и в блинных"),
    ("Appeltaart", "высокий яблочный пирог с корицей и сливками; в кафе и пекарнях"),
    ("Oude kaas", "выдержанный сыр с солёными кристаллами; в сырных лавках дают попробовать"),
    ("Broodje kroket", "булочка с горячим крокетом и горчицей; быстрый обед в кафе"),
    ("Pannenkoek", "большой тонкий блин с беконом и сиропом или яблоком; в блинных"),
)
# Своё у города: сезон, название, пояснение.
_CITY_SEASON = {"alkmaar": (((4, 1), (9, 25), "Kaasmarkt",
                            "сырный рынок на Waagplein утром по пятницам; рядом продают и дают попробовать сыр"),)}


def _in_season(start, end, day) -> bool:
    today = (day.month, day.day)
    return start <= today <= end if start <= end else today >= start or today <= end


def _rotate(rows, week, count) -> list:
    return [rows[(week * count + index) % len(rows)] for index in range(min(count, len(rows)))] if rows else []


def dutch(city, day) -> list:
    """Три пункта недели для Нидерландов: своё у города, два сезонных, остальное — круглый год; каждую неделю другие."""
    week = (day.toordinal() - day.weekday()) // 7
    local = [(name, about) for start, end, name, about in _CITY_SEASON.get(str(city or "").casefold(), ())
             if _in_season(start, end, day)][:1]
    season = [(name, about) for start, end, name, about in _NL_SEASON if _in_season(start, end, day)]
    found = local + _rotate(season, week, 2)
    found += _rotate(_NL_ALWAYS, week, _LIMIT)
    return [{"name": name, "about": about} for name, about in dict.fromkeys(found)][:_LIMIT]


def dishes(cid, day) -> list:
    """[{name, about}] — что попробовать в стране города из Настроек; не знаем — []."""
    place = store.get_settings(cid) or {}
    if str(place.get("cc") or "").upper() == "NL":
        return dutch(place.get("city"), day)
    try:
        import vacation
        if not vacation.active(cid):
            return []
        return [{"name": str(item.get("original") or item.get("name")), "about": str(item.get("note") or "")}
                for item in vacation.trip_dishes(cid)[:_LIMIT] if item.get("original") or item.get("name")]
    except Exception:
        _log.warning("food season: trip dishes unavailable", exc_info=True)
        return []
