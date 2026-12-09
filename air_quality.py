"""Воздух и пыльца — Open-Meteo Air Quality (данные CAMS, без ключа): европейский индекс качества воздуха и пыльца по
видам (ольха, берёза, трава, полынь, амброзия; пыльца — только Европа). «Мой день» читает кэш; ночной прогрев и
утреннее предупреждение — с сетью. Сбой — пусто: блок дополнительный и просто не показывается."""
import logging
from datetime import date

import requests

import api_usage
import store
import util

_log = logging.getLogger(__name__)

_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
_TTL = 3600
_TIMEOUT = 8
ALLERGY_KEY = "pollen_allergy"  # настройки: виды пыльцы, на которые аллергия
# вид → (подпись в кнопке, родительный падеж — «пыльца берёзы», пороги средней и высокой концентрации, зёрен/м³)
SPECIES = {
    "alder": ("Ольха", "ольхи", (10, 100)),
    "birch": ("Берёза", "берёзы", (10, 100)),
    "grass": ("Трава", "травы", (10, 50)),
    "mugwort": ("Полынь", "полыни", (10, 50)),
    "ragweed": ("Амброзия", "амброзии", (5, 20)),
}
# Европейский индекс (EAQI): 60–80 — ещё не повод тревожить (по US AQI это Moderate), о воздухе говорим только от 80 —
# «очень плохой»: в «Моём дне» — в строке погоды, утром — в погодном предупреждении.
VERY_BAD_AIR = 80
_AQI_WORDS = ((100, "опасный"), (80, "очень плохой"), (40, "умеренный"), (20, "нормальный"), (0, "хороший"))


def fetch(lat, lon, network=True) -> dict | None:
    """Почасовой прогноз воздуха и пыльцы на два дня (кэш на час); network=False — только кэш; сбой — None."""
    if lat is None or lon is None:
        return None
    key = f"{float(lat):.2f},{float(lon):.2f}"
    cached = util.ttl_get("air_quality", key, _TTL)
    if cached is not None or not network or util.failed_recently("air_quality", key):
        return cached
    params = {"latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
              "hourly": ",".join(["european_aqi", *(f"{species}_pollen" for species in SPECIES)])}
    try:
        response = requests.get(_URL, params=params, timeout=_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        api_usage.record_request("open_meteo_air", ok=True)
    except Exception as error:
        api_usage.record_request("open_meteo_air", ok=False, error=type(error).__name__)
        _log.warning("air quality unavailable: %r", error)
        util.mark_failed("air_quality", key)
        return None
    return util.ttl_set("air_quality", key, data)


def day_values(data, day: date, start=7, end=22) -> dict:
    """{"aqi": максимум индекса за start–end или None, "pollen": {вид: максимум или None}} — None, где данных нет
    (пыльца вне Европы — null, а не ноль)."""
    hourly = (data or {}).get("hourly") or {}
    times = hourly.get("time") or []
    prefix = day.isoformat()
    rows = [index for index, moment in enumerate(times)
            if str(moment).startswith(prefix) and start <= int(str(moment)[11:13] or 0) <= end]

    def peak(field):
        values = [hourly.get(field, [])[index] for index in rows if index < len(hourly.get(field, []))]
        values = [value for value in values if isinstance(value, (int, float))]
        return max(values) if values else None

    return {"aqi": peak("european_aqi"), "pollen": {species: peak(f"{species}_pollen") for species in SPECIES}}


def aqi_word(value) -> str:
    return next(word for limit, word in _AQI_WORDS if value >= limit) if value is not None else ""


def pollen_level(species, value) -> str:
    """«высокая» / «средняя» / «низкая» по порогам вида; нет данных — ""."""
    if value is None or species not in SPECIES:
        return ""
    middle, high = SPECIES[species][2]
    return "высокая" if value >= high else "средняя" if value >= middle else "низкая"


def allergy(settings_data) -> list:
    return [species for species in (settings_data or {}).get(ALLERGY_KEY) or () if species in SPECIES]


def air_note(values) -> str:
    """Хвост строки погоды «Моего дня»: «очень плохой воздух» (от VERY_BAD_AIR, от 100 — «опасный воздух»); иначе ""."""
    aqi = (values or {}).get("aqi")
    return f"{aqi_word(aqi)} воздух" if aqi is not None and aqi >= VERY_BAD_AIR else ""


def summary(values, allergies) -> tuple | None:
    """Строка «Моего дня» о пыльце: (эмодзи, подпись, текст) — только виды из аллергии со средней или высокой
    концентрацией: «🌿 Пыльца · берёза — высокая, трава — средняя». Воздух здесь не пишется — он в строке погоды
    (`air_note`). Нечего — None."""
    values = values or {}
    pollen = [(species, pollen_level(species, (values.get("pollen") or {}).get(species))) for species in allergies]
    pollen = [(species, level) for species, level in pollen if level in ("средняя", "высокая")]
    if pollen:
        return "🌿", "Пыльца", ", ".join(f"{SPECIES[species][0].lower()} — {level}" for species, level in pollen)
    return None


def warning_events(settings_data, day: date, network=True) -> list:
    """События утреннего предупреждения: очень плохой воздух (от VERY_BAD_AIR) — для всех, высокая пыльца — только видов
    из аллергии. [(значок, текст)]; данных нет — []."""
    settings_data = settings_data or {}
    values = day_values(fetch(settings_data.get("lat"), settings_data.get("lon"), network), day)
    events = []
    if values["aqi"] is not None and values["aqi"] >= VERY_BAD_AIR:
        events.append(("😷", f"Очень плохой воздух — индекс {round(values['aqi'])}, лучше без пробежки."))
    for species in allergy(settings_data):
        if pollen_level(species, values["pollen"].get(species)) == "высокая":
            events.append(("🌿", f"Высокая концентрация пыльцы {SPECIES[species][1]}."))
    return events


def toggle_allergy(cid, species) -> list:
    """Вид пыльцы в «Аллергия на пыльцу»: добавить или убрать; новый список."""
    import settings
    current = allergy(store.get_settings(cid))
    if species in SPECIES:
        current = [item for item in current if item != species] if species in current else [*current, species]
        settings.set_(cid, ALLERGY_KEY, current)
    return current
