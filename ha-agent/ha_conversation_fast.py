"""The conversation platform for the Ollama integration with universal sports matcher and zero-lag filler."""

import asyncio
import aiohttp
from datetime import datetime, timedelta
import json
import logging
import os
import random
import re
import time
from typing import Any, Literal, override
import urllib.parse
import urllib.request

from homeassistant.components import conversation
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LLM_HASS_API, CONF_PROMPT, MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, intent as ha_intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import OllamaConfigEntry
from .const import DOMAIN
from .entity import OllamaBaseLLMEntity

_LOGGER = logging.getLogger(__name__)

SEARXNG_URL = "http://192.168.1.141:8080/search"

RU_MONTHS = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря"
}

RU_MONTHS_PREP = {
    1: "январе", 2: "феврале", 3: "марте", 4: "апреле", 5: "мае", 6: "июне",
    7: "июле", 8: "августе", 9: "сентябре", 10: "октябре", 11: "ноябре", 12: "декабре"
}

ORDINAL_DAYS = {
    1: "первого", 2: "второго", 3: "третьего", 4: "четвёртого", 5: "пятого",
    6: "шестого", 7: "седьмого", 8: "восьмого", 9: "девятого", 10: "десятого",
    11: "одиннадцатого", 12: "двенадцатого", 13: "тринадцатого", 14: "четырнадцатого",
    15: "пятнадцатого", 16: "шестнадцатого", 17: "семнадцатого", 18: "восемнадцатого",
    19: "девятнадцатого", 20: "двадцатого", 21: "двадцать первого", 22: "двадцать второго",
    23: "двадцать третьего", 24: "двадцать четвёртого", 25: "двадцать пятого",
    26: "двадцать шестого", 27: "двадцать седьмого", 28: "двадцать восьмого",
    29: "двадцать девятого", 30: "тридцатого", 31: "тридцать первого"
}

KNOWN_CLUBS = {
    "локомотив": ["локомотив", "локо"],
    "цска": ["цска", "цэ-эс-ка", "армейц"],
    "спартак": ["спартак", "красно-бел"],
    "зенит": ["зенит"],
    "динамо махачкала": ["динамо махачкал", "махачкал"],
    "динамо": ["динамо"],
    "краснодар": ["краснодар", "бык"],
    "ростов": ["ростов"],
    "рубин": ["рубин"],
    "ахмат": ["ахмат", "терек"],
    "крылья советов": ["крылья советов", "крыль"],
    "пари нн": ["пари нн", "нижний новгород"],
    "факел": ["факел"],
    "оренбург": ["оренбург"],
    "акрон": ["акрон"],
    "химки": ["химки"],
    "урал": ["урал"],
    "балтика": ["балтика"],
    "родина": ["родина"],
    "сочи": ["сочи"],
    "торпедо": ["торпедо"],
    "арсенал": ["арсенал"],
    "шинник": ["шинник"],
    "енисей": ["енисей"],
    "челси": ["челси"],
    "реал мадрид": ["реал мадрид", "реал"],
    "барселона": ["барселона", "барселон", "барса"],
    "манчестер сити": ["манчестер сити", "ман сити"],
    "манчестер юнайтед": ["манчестер юнайтед", "ман юнайтед"],
    "ливерпуль": ["ливерпуль"],
    "бавария": ["бавария", "бавари"],
    "ювентус": ["ювентус"],
    "псж": ["псж", "пари сен-жермен"],
    "интер": ["интер"],
    "милан": ["милан"],
    "атлетико": ["атлетико"],
    "байер": ["байер"],
    "наполи": ["наполи"],
    "боруссия": ["борусс"],
}

SEED_CLUB_IDS = {
    "локомотив": (85, "Локомотив Москва"),
    "локомотив москва": (85, "Локомотив Москва"),
    "цска": (182, "ЦСКА Москва"),
    "цска москва": (182, "ЦСКА Москва"),
    "спартак": (151, "Спартак Москва"),
    "спартак москва": (151, "Спартак Москва"),
    "зенит": (52, "Зенит"),
    "динамо": (277, "Динамо Москва"),
    "динамо москва": (277, "Динамо Москва"),
    "динамо махачкала": (10577, "Динамо Махачкала"),
    "краснодар": (315, "Краснодар"),
    "ростов": (133, "Ростов"),
    "рубин": (134, "Рубин"),
    "балтика": (10, "Балтика"),
    "крылья советов": (69, "Крылья Советов"),
    "оренбург": (6900, "Оренбург"),
    "ахмат": (161, "Ахмат"),
    "родина": (15624, "Родина"),
    "акрон": (15567, "Акрон"),
    "факел": (7402, "Факел"),
    "химки": (181, "Химки"),
    "барселона": (12, "Барселона"),
    "реал мадрид": (126, "Реал Мадрид"),
    "челси": (184, "Челси"),
}

MONTH_STEMS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12
}

CITY_MODIFIERS = {
    "моск": "москва",
    "киев": "киев",
    "минск": "минск",
    "махачкал": "махачкала",
    "ташкент": "ташкент",
    "софи": "софия",
    "тул": "тула",
    "воронеж": "воронеж",
    "петербург": "санкт-петербург",
    "питер": "санкт-петербург",
    "самар": "самара",
    "казан": "казань",
    "ростов": "ростов",
    "краснодар": "краснодар",
}

SECONDARY_CITIES = [
    "ташкент", "кострома", "нальчик", "тамбов", "владикавказ", "ковернино",
    "песчанокопское", "пенза", "тбилиси", "софия", "пловдив", "гомель", "зг",
    "ереван", "варна", "минск", "киев", "загреб", "бухарест", "дрезден", "самарканд", "брест"
]

STOP_WORDS = {
    "ближайший", "млижайший", "следующий", "матч", "матчи", "матча", "матче", "матчей",
    "игры", "игра", "игр", "игре", "футбольного", "футбольный", "футболу", "футбол",
    "клуба", "клуб", "команды", "команда", "фк", "fc", "против", "по", "в", "на", "во",
    "сколько", "восколько", "когда", "где", "с", "со", "кем", "чем", "играет", "сыграет",
    "будет", "пройдет", "состоится", "расписание", "сегодня", "завтра", "вчера", "после",
    "был", "была", "было", "были", "последний", "последняя", "последнее", "последнего",
    "последнем", "последней", "прошлый", "прошлом", "прошлой", "предыдущий", "предыдущем",
    "сыграл", "сыграли", "сыграла", "закончился", "счет", "счёт", "счетом", "счётом",
    "результат", "как", "кто", "победил", "выиграл", "возобновления", "возобновление",
    "чемпионата", "чемпионат", "первенства", "паузы", "пауза", "перерыва", "перерыв",
    "зимней", "зимой", "весной", "летом", "осенью", "года", "году", "год", "месяце",
    "месяц", "этого", "того", "ней", "него", "них", "она", "они", "он", "какой",
    "какая", "какие", "каком", "спросил", "ответь", "скажи", "узнай", "первый",
    "второй", "премьер", "лиги", "лиге", "кубка", "кубке", "кубок", "рпл", "уверен",
}

STOP_STEMS = (
    "ближ", "млиж", "след", "матч", "мач", "игр", "футбол", "клуб", "команд",
    "скольк", "воскольк", "когд", "сыгра", "игра", "будет", "пройд", "состо",
    "распис", "сегодн", "завтр", "вчера", "после", "последн", "прошл", "прошед",
    "предыдущ", "крайн", "очередн", "домашн", "выездн", "гостев", "вчерашн",
    "сегодняшн", "текущ", "нынешн", "законч", "заверш", "счет", "счёт", "результ",
    "побед", "выигр", "проигр", "возобнов", "чемпион", "первенств", "пауз", "перерыв",
    "зимн", "весен", "осен", "летн", "месяц", "этот", "этого", "этой", "этом",
    "какой", "какая", "какие", "каком", "спрос", "ответь", "скаж", "узна", "перв",
    "втор", "премьер", "кубк", "кубок", "поедин", "встреч", "дерби", "финал",
    "турнир", "росси", "уверен", "правд", "точн", "товарищ",
)

LATIN_TO_CYRILLIC = {
    "ural": "урал", "spartak": "спартак", "lokomotiv": "локомотив",
    "zenit": "зенит", "cska": "цска", "dynamo": "динамо", "dinamo": "динамо",
    "krasnodar": "краснодар", "fakel": "факел", "rubin": "рубин",
    "rostov": "ростов", "akhmat": "ахмат", "sochi": "сочи", "baltika": "балтика",
    "arsenal": "арсенал", "torpedo": "торпедо", "rodina": "родина", "khimki": "химки",
    "orenburg": "оренбург", "krylya": "крылья", "chelsea": "челси", "real": "реал мадрид",
    "barca": "барселона", "barcelona": "барселона", "bayern": "бавария",
    "liverpool": "ливерпуль", "juventus": "ювентус", "psg": "псж",
    "radio": "радио", "record": "рекорд", "europa": "европа", "plus": "плюс",
    "dfm": "дфм", "maximum": "максимум", "relax": "релакс", "chanson": "шансон",
    "music": "музыка", "playlist": "плейлист",
}

_CLUB_ID_CACHE: dict[str, tuple[int | None, str | None]] = dict(SEED_CLUB_IDS)
_CLUB_PAGE_CACHE: dict[tuple[int, str, int], tuple[float, list[dict]]] = {}


_KNOWN_ARTIST_ALIASES_HA: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r'(?:^|\b)(?:'
            r'[ae]l+[ieya]{1,3}n?\s*(?:&|and|n|in)?\s*f[iey]{1,2}l+[aeyo]?'
            r'|[аэ]л+[иеэяй]{1,3}[йин]{0,2}\s*(?:(?:[эеи]н[дт]?|[иа]нд)\s*)?ф[иеё]?л+[аяыио]?'
            r')(?:\b|$)',
            re.IGNORECASE,
        ),
        "Aly & Fila",
    ),
    (re.compile(r'\b(?:дапа\s*дип|dapa\s*deep)\b', re.IGNORECASE), "Dapa Deep"),
    (re.compile(r'\b(?:арм[ие]н\s+ван\s+бюр+ен|armin\s+van\s+bu+ren)\b', re.IGNORECASE), "Armin van Buuren"),
    (re.compile(r'\b(?:ш[аэ]рон\s+д[еэ][лн]\s*[ао]дел\w*|sharon\s+den\s+adel)\b', re.IGNORECASE), "Sharon den Adel"),
    (re.compile(r'\b(?:(?:эб[оа]в|аб[оа]в)\s+[эе]нд\s+би[йо]нд|above\s*(?:&|and)\s*beyond)\b', re.IGNORECASE), "Above & Beyond"),
    (re.compile(r'\b(?:пол\s+ван\s+дайк|paul\s+van\s+dyk)\b', re.IGNORECASE), "Paul van Dyk"),
    (re.compile(r'\b(?:фер+и\s+корст[еэ]н|ferry\s+corsten)\b', re.IGNORECASE), "Ferry Corsten"),
    (re.compile(r'\b(?:ть?[ие][эе]ст[оа]|ti[eë]sto)\b', re.IGNORECASE), "Tiesto"),
    (re.compile(r'\b(?:джузеп+е\s+от+авиан+и|giuseppe\s+ottaviani)\b', re.IGNORECASE), "Giuseppe Ottaviani"),
    (re.compile(r'\b(?:дэш\s+берлин|dash\s+berlin|solarstone|gareth\s+emery|deadmau5|daft\s+punk)\b', re.IGNORECASE), ""),
]


def _normalize_music_artist_query(raw_q: str) -> str:
    q = re.sub(r'\s+', ' ', (raw_q or "").strip())
    if not q:
        return q
    for pat, canonical in _KNOWN_ARTIST_ALIASES_HA:
        if pat.search(q):
            if not canonical:
                return q
            return re.sub(r'\s+', ' ', pat.sub(canonical, q)).strip()
    return q


def transliterate_latin_to_cyrillic(text: str) -> str:
    t = text.lower()
    for lat, cyr in LATIN_TO_CYRILLIC.items():
        t = re.sub(rf'\b{lat}\b', cyr, t)
    return t


def _http_get_text(url: str, timeout: float = 5.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="ignore")


def resolve_club_id_sync(club_query: str) -> tuple[int | None, str | None]:
    k = club_query.lower().strip()
    if k in _CLUB_ID_CACHE:
        return _CLUB_ID_CACHE[k]
    try:
        html = _http_get_text("https://soccer365.ru/?a=search&q=" + urllib.parse.quote(club_query), timeout=5.0)
        links = re.findall(r'href="/clubs/(\d+)/"[^>]*>([^<]+)<', html)
        for cid_str, name in links:
            n_low = name.strip().lower()
            if any(bad in n_low for bad in ["(ж)", "u19", "u21", "u18", "u20", "-2", " б", " c", "молод"]):
                continue
            res = (int(cid_str), name.strip())
            _CLUB_ID_CACHE[k] = res
            return res
        _CLUB_ID_CACHE[k] = (None, None)
    except Exception as e:
        _LOGGER.warning("Club ID lookup error for '%s': %s", club_query, e)
    return None, None


def _is_non_club_token(tok: str) -> bool:
    if len(tok) < 4 or tok.isdigit() or tok in STOP_WORDS:
        return True
    return tok.startswith(STOP_STEMS)


def extract_clubs_and_date(text: str) -> dict:
    t = transliterate_latin_to_cyrillic(text.lower())

    # 1. City modifiers (only non-default cities or explicit Moscow)
    detected_city = None
    for c_stem, c_val in CITY_MODIFIERS.items():
        if re.search(rf'\b{c_stem}[а-яё]*', t):
            detected_city = c_val
            break

    # 2. Target year and month
    yr_m = re.search(r'\b((?:19|20)\d{2})\b', t)
    target_year = int(yr_m.group(1)) if yr_m else None

    target_month = None
    if re.search(r'\bма[йяею]\b', t):
        target_month = 5
    else:
        for stem, mnum in MONTH_STEMS.items():
            if re.search(rf'\b{stem}[а-яё]*\b', t):
                target_month = mnum
                break

    _RU_CLUB_CASE_PATTERN = r'(?:а|у|ом|е|ы|и|ю|ой|ей|ем|ов|ям|ами|ах|о|я)?\b'

    # 3. Known clubs ordered by position in query
    matches_pos = []
    occupied_spans = []
    for canon, aliases in KNOWN_CLUBS.items():
        for al in aliases:
            m = re.search(rf'\b{re.escape(al)}{_RU_CLUB_CASE_PATTERN}', t)
            if m:
                span = (m.start(), m.end())
                if any(not (span[1] <= s or span[0] >= e) for s, e in occupied_spans):
                    continue
                occupied_spans.append(span)
                matches_pos.append((m.start(), canon))
                break

    matches_pos.sort(key=lambda x: x[0])
    clubs = []
    for _, c in matches_pos:
        if c not in clubs:
            clubs.append(c)

    # 4. Scan remaining words ONLY if no club found yet, OR explicitly preceded by opponent preposition
    if len(clubs) == 0:
        t_rem = t
        for c_stem in CITY_MODIFIERS:
            t_rem = re.sub(rf'\b{c_stem}[а-яё]*', ' ', t_rem)
        for m_stem in MONTH_STEMS:
            t_rem = re.sub(rf'\b{m_stem}[а-яё]*', ' ', t_rem)
        t_rem = re.sub(r'\bма[йяею]\b', ' ', t_rem)
        t_rem = re.sub(r'\b(?:19|20)\d{2}\b', ' ', t_rem)
        t_rem = re.sub(r'[^\w\s-]', ' ', t_rem)
        for tok in t_rem.split():
            if not _is_non_club_token(tok):
                clubs.append(tok)
                if len(clubs) >= 2:
                    break
    elif len(clubs) == 1:
        for m in re.finditer(r'\b(?:против|со|с)\s+([а-яёa-z-]+)', t):
            cand = m.group(1)
            if not _is_non_club_token(cand) and cand not in clubs and cand not in KNOWN_CLUBS.get(clubs[0], []):
                clubs.append(cand)
                break

    return {
        "clubs": clubs,
        "city": detected_city,
        "year": target_year,
        "month": target_month,
    }


def format_date_label(dt: datetime, now: datetime) -> str:
    d_day = (dt.date() - now.date()).days
    day_words = ORDINAL_DAYS.get(dt.day, str(dt.day))
    month_words = RU_MONTHS.get(dt.month, "")
    yr_suffix = f" {dt.year} года" if dt.year != now.year else ""
    if d_day == 0:
        return f"сегодня, {day_words} {month_words}"
    elif d_day == -1:
        return f"вчера, {day_words} {month_words}{yr_suffix}"
    elif d_day == 1:
        return f"завтра, {day_words} {month_words}{yr_suffix}"
    elif d_day < 0:
        return f"{day_words} {month_words}{yr_suffix}"
    elif d_day <= 6:
        ru_weekdays = {0: "в понедельник", 1: "во вторник", 2: "в среду", 3: "в четверг", 4: "в пятницу", 5: "в субботу", 6: "в воскресенье"}
        return f"{ru_weekdays.get(dt.weekday(), '')}, {day_words} {month_words}"
    else:
        return f"{day_words} {month_words}{yr_suffix}"


def format_list_ru(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " и " + items[-1]


AREA_PREP_PHRASES = {
    "зал": "в зале",
    "кухня": "на кухне",
    "гостиная": "в гостиной",
    "спальня": "в спальне",
    "туалет": "в туалете",
    "коридор": "в коридоре",
    "прихожая": "в прихожей",
    "ванная": "в ванной",
    "детская": "в детской",
    "балкон": "на балконе",
    "кабинет": "в кабинете",
}


def _area_stem(name: str) -> str:
    n = name.lower().strip()
    if len(n) >= 5 and n.endswith(("ая", "оя", "яя")):
        return n[:-2]
    if len(n) >= 4 and n.endswith(("а", "я", "е", "о")):
        return n[:-1]
    return n


def _detect_area_from_query(hass: HomeAssistant, q_low: str) -> tuple[str | None, str | None, set[str]]:
    """Return (area_name, prep_phrase, entity_ids_in_area) if query mentions a configured HA Area."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
    area_reg = ar.async_get(hass)
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)

    matched_area = None
    for area in area_reg.async_list_areas():
        stem = _area_stem(area.name)
        if stem and re.search(rf'\b{re.escape(stem)}[а-яё]*\b', q_low):
            matched_area = area
            break

    if not matched_area:
        return None, None, set()

    area_entity_ids = set()
    for ent in ent_reg.entities.values():
        aid = ent.area_id
        if not aid and ent.device_id:
            dev = dev_reg.async_get(ent.device_id)
            if dev:
                aid = dev.area_id
        if aid == matched_area.id:
            area_entity_ids.add(ent.entity_id)

    prep = AREA_PREP_PHRASES.get(matched_area.name.lower(), f"в {matched_area.name.lower()}")
    return matched_area.name, prep, area_entity_ids


def is_device_status_query(text: str) -> bool:
    t = text.lower().strip()
    if t.startswith(("включи", "выключи", "потуши", "зажги", "открой", "закрой", "переключи", "прибавь", "убавь", "запусти", "останови", "вруби", "выруби", "отключи", "подключи", "активируй")):
        return False
    if re.search(r'\bчто\s+(?:(?:сейчас|в\s+[а-яё]+|на\s+[а-яё]+)\s+)*(включен\w*|актив\w*|работа\w*|горит|горят|запущен\w*)', t):
        return True
    if re.search(r'\b(какие|какой|какая|список|скажи\s+все|перечисли)\s+.*(устройств\w*|прибор\w*|выключател\w*|свет\w*|ламп\w*|люстр\w*|реле|техник\w*)\b.*(включен\w*|актив\w*|работа\w*|горят|горит)', t):
        return True
    if re.search(r'\b(какие|какой|какая|перечисли|скажи)\s+(устройств\w*|прибор\w*|выключател\w*|свет\w*|ламп\w*|люстр\w*|техник\w*)\s+(включен\w*|актив\w*|работа\w*|горят|горит)', t):
        return True
    if re.search(r'\b(где|в\s+каких\s+комнатах|в\s+каких\s+помещениях)\s+(горит|включен\w*)\s+(свет|ламп\w*)', t):
        return True
    if re.search(r'\b(горит|включен\w*)\s+ли\s+(где|свет|прибор\w*|устройств\w*)', t):
        return True
    if re.search(r'\b(статус|состояние)\s+(устройств\w*|прибор\w*|всех\s+устройств|дома|умного\s+дома|света)', t):
        return True
    if re.search(r'\b(горит\s+ли\s+свет|включен\s+ли\s+свет|выключен\s+ли\s+свет|включен\w*\s+ли\s+(?:подсветк\w*|лент\w*|wled|влед|ночник\w*)|горит\s+ли\s+(?:подсветк\w*|лент\w*|wled|влед)|включен\s+ли\s+конд\w*|включен\s+ли\s+телевизор|работает\s+ли\s+конд\w*|что\s+делает\s+валер\w*|где\s+валер\w*|где\s+пылесос|работает\s+ли\s+пылесос)', t):
        return True
    return False


def get_active_devices_summary(hass: HomeAssistant, query: str = "") -> str:
    q_low = (query or "").lower().strip()

    # 1. Single room / device checks
    SPECIFIC_CHECKS = [
        (["кухн", "кухне"], ["свет", "ламп", "люстр", "горит"], "light.svet_na_kukhne", "Свет на кухне"),
        (["туалет", "туалете"], ["свет", "ламп", "люстр", "горит"], "light.svet_v_tualete", "Свет в туалете"),
        (["гостин", "гостиной"], ["свет", "ламп", "люстр", "горит"], "light.svet_v_gostinoi", "Свет в гостиной"),
        (["спальн", "спальне"], ["свет", "ламп", "люстр", "горит"], "light.svet_v_spalne", "Свет в спальне"),
        (["зал", "зале"], ["свет", "ламп", "люстр", "горит"], "light.svet_v_zale", "Свет в зале"),
        (["коридор", "коридоре"], ["свет", "ламп", "люстр", "горит"], "light.svet_v_koridore", "Свет в коридоре"),
        (["кондиционер"], [], "switch.konditsioner", "Кондиционер"),
        (["телевизор", "тв"], [], "switch.televizor", "Телевизор"),
        (["колонки", "колонка"], [], "switch.kolonki", "Колонки"),
        (["компьютер"], [], "switch.kompiuter_artrax", "Компьютер Artrax"),
        (["клавиатур"], [], "light.klaviatura", "Клавиатура"),
        (["подсветк", "лент", "wled", "влед", "гирлянд"], [], "light.wled", "Подсветка"),
        (["ночник"], [], "switch.wled_nightlight", "Ночник"),
        (["увлажнитель"], [], "switch.uvlazhnitel", "Увлажнитель"),
    ]

    if not any(w in q_low for w in ["какие", "какой", "какая", "список", "скажи все", "все устройства", "все приборы", "что сейчас", "что в", "что на", "работает в", "работает на"]):
        for room_kws, dev_kws, eid, title in SPECIFIC_CHECKS:
            match_room = any(k in q_low for k in room_kws)
            match_dev = not dev_kws or any(k in q_low for k in dev_kws)
            if match_room and match_dev:
                st_obj = hass.states.get(eid)
                st = st_obj.state.lower() if st_obj else "off"
                is_on = st in ("on", "cleaning")
                is_fem = title.lower().startswith(("подсветк", "клавиатур"))
                verb = ("включена" if is_on else "выключена") if is_fem else ("включён" if is_on else "выключен")
                return f"{title} сейчас {verb}, сэр."

        if any(w in q_low for w in ["валер", "пылесос"]):
            st_obj = hass.states.get("vacuum.valera_zemleroinaia_mashina") or hass.states.get("switch.valera")
            st = st_obj.state.lower() if st_obj else "docked"
            if st in ("cleaning", "on"):
                return "Валера сейчас наводит порядок, сэр."
            return "Валера сейчас отдыхает на базе, сэр."

    # 2. Optional room (Area) scoping + Category classification
    area_name, area_prep, area_eids = _detect_area_from_query(hass, q_low)
    loc_prefix = f"{area_prep.capitalize()}" if area_prep else "В данный момент"

    is_light_query = bool(re.search(r'\b(свет\w*|ламп\w*|люстр\w*|освещени\w*|подсветк\w*|горит|горят)\b', q_low)) and not any(w in q_low for w in ["прибор", "техник", "электроприбор", "устройств"])
    is_appliance_query = bool(re.search(r'\b(прибор\w*|техник\w*|электроприбор\w*|бытов\w*)\b', q_low))

    lights_on = []
    appliances_on = []

    for s in hass.states.async_all():
        eid = s.entity_id
        dom = eid.split(".")[0]
        if dom not in ("light", "switch", "vacuum", "climate"):
            continue
        if eid.startswith("input_boolean."):
            continue
        if area_name and eid not in area_eids:
            continue
        if s.state.lower() in ("on", "cleaning"):
            fn = s.attributes.get("friendly_name") or eid
            if "валер" in fn.lower():
                fn = "Валера"
            if dom == "light":
                if fn not in lights_on:
                    lights_on.append(fn)
            else:
                if fn not in appliances_on:
                    appliances_on.append(fn)

    # 2a. LIGHTS ONLY
    if is_light_query:
        if not lights_on:
            return f"{loc_prefix} свет выключен, сэр." if area_name else "В данный момент свет везде выключен, сэр."
        if len(lights_on) == 1:
            return f"{loc_prefix} включён только {lights_on[0]}, сэр."
        return f"{loc_prefix} свет включён: {format_list_ru(lights_on)}, сэр."

    # 2b. APPLIANCES ONLY
    if is_appliance_query:
        if not appliances_on:
            return f"{loc_prefix} все приборы выключены, сэр."
        if len(appliances_on) == 1:
            return f"{loc_prefix} работает только {appliances_on[0]}, сэр."
        return f"{loc_prefix} работают приборы: {format_list_ru(appliances_on)}, сэр."

    # 2c. ALL DEVICES
    all_on = []
    for item in lights_on + appliances_on:
        if item not in all_on:
            all_on.append(item)

    if not all_on:
        return f"{loc_prefix} все устройства выключены, сэр." if area_name else "В данный момент все устройства и свет выключены, сэр."
    if len(all_on) == 1:
        return f"{loc_prefix} включён {all_on[0]}, сэр."
    return f"{loc_prefix} включены: {format_list_ru(all_on)}, сэр."


def should_search_internet(text: str) -> bool:
    t = text.lower().strip()

    # 0. Status queries about local devices -> do NOT search
    if is_device_status_query(t):
        return False
    
    # 1. Local device & Stage 1-3 skill commands -> handle locally / via fast HA control + Gemini tools
    local_commands = [
        "включи", "выключи", "потуши", "зажги", "открой", "закрой", "приоткрой",
        "переключи", "прибавь", "убавь", "сделай ярче", "сделай тусклее",
        "сделай тише", "сделай потише", "сделай громче", "сделай погромче",
        "сделай свет", "сделай цвет", "сделай тепл", "сделай холод",
        "убери звук", "заглуши", "приглуши", "уменьши яркость", "увеличь яркость",
        "поставь яркость", "установи яркость", "яркость",
        "поставь температуру", "установи температуру", "температуру",
        "поставь кондиционер", "поставь шторы", "поставь вентилятор",
        "запусти", "останови", "пауза", "смени цвет", "поменяй цвет",
        "смени эффект", "поменяй эффект", "поставь эффект", "выключи эффект",
        "поставь режим", "смени режим", "поставь пресет", "включи пресет", "поставь палитру",
        "включи палитру", "смени палитру", "поставь громкость",
        "громкость", "поставь таймер", "запусти таймер", "таймер", "засеки",
        "отмени таймер", "сколько осталось", "список покупок", "добавь в список",
        "удали из списка", "убери из списка", "что в списке покупок",
        "поставь музыку", "включи этот трек", "поставь этот трек", "включи эту песню", "поставь эту песню",
        "поставь на паузу", "продолжи музыку", "следующий трек",
        "предыдущий трек", "что сейчас играет", "передай", "объяви", "интерком",
    ]
    for cmd in local_commands:
        if t.startswith(cmd):
            return False

    # Smart-home adjustment phrases even when verb is omitted or mid-sentence ("свет в зале на 30 процентов", "шторы на 50%")
    if re.search(
        r'\b(яркость|яркост\w*|кельвин\w*|штор\w*|жалюзи|вентилятор\w*|кондиционер\w*|т[её]пл\w*\s+пол\w*|подсветк\w*|лент\w*|wled|влед|гирлянд\w*|эффект\w*|пресет\w*|палитр\w*|ночник\w*|интенсивн\w*\s+(?:эффект\w*|подсветк\w*|лент\w*)|(?:скорост\w*|быстрее|медленнее|ускор\w*|замедл\w*).*(?:эффект\w*|подсветк\w*|лент\w*|wled|влед)|(?:эффект\w*|подсветк\w*|лент\w*|wled|влед).*(?:быстрее|медленнее|ускор\w*|замедл\w*|скорост\w*))\b',
        t,
    ) and not re.search(r'\b(почему|зачем|что\s+такое|кто\s+изобр[её]л|как\s+устроен\w*|сколько\s+стоит|купить)\b', t):
        return False

    # 2. Local room sensor queries -> handle locally with HA state / Gemini HA tools
    if any(k in t for k in ["в комнате", "в квартире", "в спальне", "на кухне", "в гостиной", "в зале", "дома", "дома ли"]):
        if any(w in t for w in ["температур", "влажност", "свет горит", "штор", "кондиционер", "дверь", "окно", "датчик"]):
            return False

    # 3. Everything else (questions, general knowledge, sports, jokes, chat) -> use high-speed Gemini/search
    return True


def is_sports_query(text: str) -> bool:
    t = text.lower()
    if re.search(r'\b(погод\w*|прогноз\w*|температур\w*|населени\w*|достопримечательност\w*|билет\w*)\b', t) and not re.search(r'\b(матч\w*|футбол\w*|хокке\w*|сыгра\w*|сч[её]т)\b', t):
        return False
    sports_terms = [
        "матч", "мач", "футбол", "рпл", "лига", "чемпионат", "сыграет", "играет",
        "сыграл", "сыграли", "сыграла", "счет", "счёт", "результат", "турнир",
        "со счетом", "со счётом", "возобновлен", "хокке", "кхл", "нхл", "нба", "баскетбол"
    ]
    if any(re.search(rf'\b{re.escape(st)}', t) for st in sports_terms):
        return True
    t_cyr = transliterate_latin_to_cyrillic(t)
    case_suf = r'(?:а|у|ом|е|ы|и|ю|ой|ей|ем|ов|ям|ами|ах|о|я)?\b'
    if any(re.search(rf'\b{re.escape(cyr)}{case_suf}', t_cyr) for cyr in LATIN_TO_CYRILLIC.values()):
        return True
    return any(
        re.search(rf'\b{re.escape(al)}{case_suf}', t_cyr)
        for aliases in KNOWN_CLUBS.values()
        for al in aliases
    )


import concurrent.futures


def _parse_club_games_html(html: str, now: datetime, is_future: bool) -> list[dict]:
    games = []
    pattern = r'<a [^>]*class="game_link"[^>]*title="([^"]+)"[^>]*>(.*?)</a>'
    for m in re.finditer(pattern, html, re.DOTALL):
        title = m.group(1).strip()
        inner = m.group(2)
        st_m = re.search(r'class="status"[^>]*><span[^>]*>([^<]+)</span>', inner)
        status_raw = st_m.group(1).strip() if st_m else ""
        scores = [s.strip() for s in re.findall(r'class="gls"[^>]*>([^<]*)<', inner) if s.strip().isdigit()]
        score_str = f"{scores[0]}:{scores[1]}" if len(scores) >= 2 else None

        dt = None
        time_str = ""
        dm = re.search(r'(\d{2})\.(\d{2})(?:\.(\d{2}))?(?:,\s*(\d{1,2}:\d{2}))?', status_raw)
        if dm:
            day = int(dm.group(1))
            mon = int(dm.group(2))
            if dm.group(3):
                yr = 2000 + int(dm.group(3))
            else:
                yr = now.year
                try:
                    cand = datetime(yr, mon, day).date()
                    if is_future and cand < (now.date() - timedelta(days=2)):
                        yr += 1
                    elif not is_future and cand > (now.date() + timedelta(days=2)):
                        yr -= 1
                except ValueError:
                    pass
            time_str = dm.group(4) or ""
            try:
                dt = datetime(yr, mon, day)
            except ValueError:
                dt = None
        elif any(k in status_raw.lower() for k in ["заверш", "тайм", "перерыв", "идёт", "live"]) or re.fullmatch(r'\d{1,2}:\d{2}', status_raw):
            dt = datetime(now.year, now.month, now.day)
            if re.fullmatch(r'\d{1,2}:\d{2}', status_raw):
                time_str = status_raw

        st_low = status_raw.lower()
        is_live = any(k in st_low for k in ["тайм", "перерыв", "идёт", "live"])
        is_finished = (not is_future and not is_live) or ("заверш" in st_low) or ("оконч" in st_low) or (bool(score_str) and not is_live)

        games.append({
            "title": title,
            "status_raw": status_raw,
            "score": score_str,
            "dt": dt,
            "time_str": time_str,
            "is_live": is_live,
            "is_finished": is_finished,
        })
    return games


def _fetch_club_page_cached(cid: int, tab: str, page: int, now: datetime) -> list[dict]:
    key = (cid, tab, page)
    ttl = 60 if tab == "" else (900 if tab == "shedule" else (300 if page == 1 else 86400))
    cached = _CLUB_PAGE_CACHE.get(key)
    if cached and (time.time() - cached[0] < ttl):
        return cached[1]

    if tab == "":
        url = f"https://soccer365.ru/clubs/{cid}/"
    elif tab == "shedule":
        url = f"https://soccer365.ru/clubs/{cid}/&tab=shedule"
    else:
        url = f"https://soccer365.ru/clubs/{cid}/&tab=result_last" + (f"&p={page}" if page > 1 else "")

    try:
        html = _http_get_text(url, timeout=5.0)
        games = _parse_club_games_html(html, now, is_future=(tab == "shedule"))
        if games:
            _CLUB_PAGE_CACHE[key] = (time.time(), games)
        return games
    except Exception as e:
        _LOGGER.warning("Error fetching soccer365 club page %s: %s", url, e)
        return []


def _format_winner_comment(title: str, score: str | None) -> str:
    if not score:
        return ""
    parts = [p.strip() for p in title.split("-")]
    s_nums = [int(s) for s in score.split(":") if s.isdigit()]
    if len(parts) == 2 and len(s_nums) == 2:
        if s_nums[0] > s_nums[1]:
            return f" в пользу команды {parts[0]}"
        if s_nums[1] > s_nums[0]:
            return f" в пользу команды {parts[1]}"
        return " вничью"
    return ""


def _opponent_keywords(opponent: str | None) -> list[str]:
    if not opponent:
        return []
    if opponent in KNOWN_CLUBS:
        return KNOWN_CLUBS[opponent]
    stem = re.sub(r'(ом|ам|ов|ев|[ауеыи])$', '', opponent.lower()) if len(opponent) >= 5 else opponent.lower()
    return [stem]


def _query_club_sports_sync(
    primary_query: str,
    opponent: str | None,
    target_year: int | None,
    target_month: int | None,
    is_resumption: bool,
    is_past: bool,
    is_score: bool,
    raw_q_low: str,
) -> str | None:
    now = datetime.now()
    cid, cname = resolve_club_id_sync(primary_query)
    if not cid:
        return None

    # Verify unknown opponent actually exists as a real club before filtering by it
    if opponent and opponent not in KNOWN_CLUBS:
        opp_cid, _ = resolve_club_id_sync(opponent)
        if not opp_cid:
            opponent = None

    opp_kws = _opponent_keywords(opponent)

    # Historical / Past match lookup across full club result archive (no 7-day limit!)
    if is_past or is_score:
        # Check main page for any live match right now if user asked "как играет / какой счёт" without past date
        if not target_year and not target_month and not any(w in raw_q_low for w in ["последн", "прошл", "был", "предыдущ"]):
            main_games = _fetch_club_page_cached(cid, "", 1, now)
            for g in main_games:
                if g["is_live"] and (not opp_kws or any(kw in g["title"].lower() for kw in opp_kws)):
                    sc_txt = f", счёт {g['score']}" if g["score"] else ""
                    return f"Матч {g['title']} идёт прямо сейчас ({g['status_raw']}){sc_txt}."

        if target_year or target_month:
            eff_year = target_year or (now.year if target_month <= now.month else now.year - 1)
            est = max(1, int((now.year - eff_year) * 1.35) + 1)
            pages_to_try = [1, 2] if (now.year - eff_year == 0) else sorted(set([max(1, est - 1), est, est + 1, est + 2]))

            all_pages: dict[int, list[dict]] = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                for p, g_list in ex.map(lambda p: (p, _fetch_club_page_cached(cid, "result_last", p, now)), pages_to_try):
                    if g_list:
                        all_pages[p] = g_list

            # Expand 1 step if target year falls outside or right on boundary of initial batch
            extra = []
            if all_pages:
                min_p, max_p = min(all_pages), max(all_pages)
                first_dt = all_pages[min_p][0].get("dt")
                last_dt = all_pages[max_p][-1].get("dt")
                if min_p > 1 and first_dt and first_dt.year <= eff_year:
                    extra.append(min_p - 1)
                if last_dt and last_dt.year >= eff_year:
                    extra.extend([max_p + 1, max_p + 2])
            extra = [p for p in sorted(set(extra)) if p not in all_pages and 1 <= p <= 12]
            if extra:
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                    for p, g_list in ex.map(lambda p: (p, _fetch_club_page_cached(cid, "result_last", p, now)), extra[:4]):
                        if g_list:
                            all_pages[p] = g_list

            year_games = [
                g for p in sorted(all_pages) for g in all_pages[p]
                if g.get("dt") and g["dt"].year == eff_year
            ]
            # Filter by opponent and month
            matched = [
                g for g in year_games
                if (not target_month or g["dt"].month == target_month)
                and (not opp_kws or any(kw in g["title"].lower() for kw in opp_kws))
            ]

            if not matched and opp_kws and target_month:
                # Helpful fallback: check if they played in a different month of that year
                other_mon = [g for g in year_games if any(kw in g["title"].lower() for kw in opp_kws)]
                if other_mon:
                    g = other_mon[0]
                    dl = format_date_label(g["dt"], now)
                    sc = f" со счётом {g['score']}{_format_winner_comment(g['title'], g['score'])}" if g["score"] else ""
                    mon_name = RU_MONTHS_PREP.get(target_month, "")
                    return f"В {mon_name} {eff_year} года эта команда не играла с указанным соперником. Их встреча в том году состоялась {dl}: матч {g['title']} завершился{sc}."
                return None

            if not matched:
                return None

            if len(matched) == 1 or opp_kws:
                g = matched[0]
                dl = format_date_label(g["dt"], now)
                sc = f" со счётом {g['score']}{_format_winner_comment(g['title'], g['score'])}" if g["score"] else ""
                return f"{dl.capitalize()} состоялся матч {g['title']}, завершившийся{sc}."

            # Multiple matches in requested month without specific opponent -> concise summary (up to 4)
            parts_txt = []
            for g in reversed(matched[-4:]):
                dl = f"{ORDINAL_DAYS.get(g['dt'].day, g['dt'].day)} {RU_MONTHS.get(g['dt'].month, '')}"
                sc = f" со счётом {g['score']}" if g["score"] else ""
                parts_txt.append(f"{dl} {g['title']}{sc}")
            mon_name = RU_MONTHS_PREP.get(target_month, "") if target_month else ""
            return f"В {mon_name} {eff_year} года состоялись матчи: {'; '.join(parts_txt)}."

        # Latest finished match (works even months into winter break!)
        max_scan = 5 if opp_kws else 1
        for p in range(1, max_scan + 1):
            games = _fetch_club_page_cached(cid, "result_last", p, now)
            if not games:
                break
            for g in games:
                if opp_kws and not any(kw in g["title"].lower() for kw in opp_kws):
                    continue
                dt = g.get("dt")
                dl = format_date_label(dt, now) if dt else g["status_raw"]
                sc = f" со счётом {g['score']}{_format_winner_comment(g['title'], g['score'])}" if g["score"] else ""
                prefix = "Последний матч состоялся " if (dt and dt.date() < now.date()) else ""
                dl_out = dl if prefix else (dl[0].upper() + dl[1:] if dl else "")
                return f"{prefix}{dl_out}: матч {g['title']} завершился{sc}."
        return None

    # Future / Upcoming match lookup across full season calendar (even after winter break!)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        fut_main = ex.submit(_fetch_club_page_cached, cid, "", 1, now)
        fut_sched = ex.submit(_fetch_club_page_cached, cid, "shedule", 1, now)
        fut_last = ex.submit(_fetch_club_page_cached, cid, "result_last", 1, now)
        main_games = fut_main.result()
        sched_games = fut_sched.result()
        last_games = fut_last.result()

    # Check if LIVE right now
    for g in main_games:
        if g["is_live"] and (not opp_kws or any(kw in g["title"].lower() for kw in opp_kws)):
            sc_txt = f", счёт {g['score']}" if g["score"] else ""
            return f"Матч {g['title']} идёт прямо сейчас ({g['status_raw']}){sc_txt}."

    if not sched_games:
        return None

    chosen = None
    if is_resumption and len(sched_games) >= 2:
        # Find first match after a break >= 25 days (or first upcoming match if already inside break)
        chosen = sched_games[0]
        if chosen.get("dt") and (chosen["dt"].date() - now.date()).days < 25:
            for i in range(1, len(sched_games)):
                d1, d2 = sched_games[i - 1].get("dt"), sched_games[i].get("dt")
                if d1 and d2 and (d2 - d1).days >= 25:
                    chosen = sched_games[i]
                    break
    else:
        for g in sched_games:
            if opp_kws and not any(kw in g["title"].lower() for kw in opp_kws):
                continue
            if target_year and g.get("dt") and g["dt"].year != target_year:
                continue
            if target_month and g.get("dt") and g["dt"].month != target_month:
                continue
            chosen = g
            break

    if not chosen:
        return None

    dt = chosen.get("dt")
    dl = format_date_label(dt, now) if dt else chosen["status_raw"]
    t_part = f" в {chosen['time_str']} по московскому времени" if chosen.get("time_str") else ""
    next_msg = f"{dl.capitalize()}{t_part} состоится футбольный матч: {chosen['title']}."

    # If a game for this club already finished TODAY (e.g. Акрон - ЦСКА earlier today), mention it briefly so context is 100% clear
    if not is_resumption and not target_month and not target_year and last_games:
        lg = last_games[0]
        if lg.get("dt") and lg["dt"].date() == now.date() and lg.get("score"):
            if not opp_kws or any(kw in lg["title"].lower() for kw in opp_kws):
                today_msg = f"Сегодня матч {lg['title']} уже завершился со счётом {lg['score']}{_format_winner_comment(lg['title'], lg['score'])}."
                if opp_kws:
                    return today_msg
                return f"{today_msg} Следующий матч: {next_msg[0].lower()}{next_msg[1:]}"

    return next_msg


async def async_get_sports_facts(
    hass: HomeAssistant,
    query: str,
    chat_log: conversation.ChatLog | None = None
) -> str | None:
    q_low = query.lower()

    # Non-football or standings/goalscorer questions -> delegate to SearXNG-grounded Gemini
    if any(k in q_low for k in ["хокке", "шайб", "кхл", "нхл", "баскетбол", "нба", "теннис", "формул", "бокс", "ufc", "таблиц", "на каком месте", "кто забил", "бомбардир"]):
        return None

    parsed = extract_clubs_and_date(query)
    clubs = list(parsed["clubs"])
    city = parsed["city"]
    target_year = parsed["year"]
    target_month = parsed["month"]

    # Context inheritance from recent conversation turns (prioritize previous user turns over assistant match titles)
    if chat_log and chat_log.content:
        needs_inherit = (len(clubs) == 0) or (
            len(clubs) == 1 and bool(re.search(r'\b(против|со?\s+|он\b|она\b|они\b|эт[ао]й?\s+команд)', q_low))
        )
        if needs_inherit:
            ordered_msgs = [
                c for c in reversed(chat_log.content[:-1] if chat_log.content and isinstance(chat_log.content[-1], conversation.UserContent) else chat_log.content)
                if isinstance(c, conversation.UserContent)
            ] + [
                c for c in reversed(chat_log.content)
                if isinstance(c, conversation.AssistantContent)
            ]
            for c in ordered_msgs:
                txt = c.content if isinstance(c.content, str) else str(c.content)
                prev = extract_clubs_and_date(txt)
                if prev["clubs"]:
                    prev_primary = prev["clubs"][0]
                    if not clubs:
                        clubs = list(prev["clubs"])
                        if not city:
                            city = prev["city"]
                        break
                    elif prev_primary != clubs[0] and re.search(r'\b(против|он\b|она\b|они\b)', q_low):
                        # e.g. "а как он сыграл против спартака" -> primary=локомотив, opponent=спартак
                        clubs = [prev_primary, clubs[0]]
                        if not city:
                            city = prev["city"]
                        break

    if not clubs:
        return None

    primary = clubs[0]
    opponent = clubs[1] if len(clubs) > 1 else None
    primary_query = f"{primary} {city}" if (city and city not in primary) else primary
    # For Moscow defaults already in SEED_CLUB_IDS, keep exact key if "москва"
    if city == "москва" and primary in SEED_CLUB_IDS:
        primary_query = primary

    is_resumption = bool(re.search(r'(возобнов|после\s+перерыв|после\s+пауз|зимн\w*\s+пауз|весной|первый\s+матч\s+после)', q_low))
    is_past = bool(re.search(r'\b(был|была|было|были|прошл\w*|последн\w*|предыдущ\w*|сыгра\w*|закончил\w*|счет\w*|счёт\w*|результат\w*|как\s+сыгра\w*|кто\s+победил\w*|кто\s+выигра\w*)\b', q_low))
    is_score = bool(re.search(r'\b(счет\w*|счёт\w*|результат\w*|как\s+сыгра\w*)\b', q_low))
    now = datetime.now()
    if target_year and target_year < now.year:
        is_past = True
    elif (target_year is None or target_year == now.year) and target_month and target_month < now.month and not is_resumption:
        is_past = True

    return await hass.async_add_executor_job(
        _query_club_sports_sync,
        primary_query,
        opponent,
        target_year,
        target_month,
        is_resumption,
        is_past,
        is_score,
        q_low,
    )


async def async_search_searxng(hass: HomeAssistant, query: str) -> str:
    cleaned = re.sub(r'^(во\s*сколько|восколько|когда|с кем|кто такой|кто такая|что такое|найди информацию о|найди в интернете|найди)\s+', '', query, flags=re.IGNORECASE)
    cleaned = re.sub(r'[?!.,;]+$', '', cleaned).strip()
    q_to_search = cleaned if len(cleaned) >= 2 else query

    url = f"{SEARXNG_URL}?q={urllib.parse.quote(q_to_search)}&format=json"
    session = async_get_clientsession(hass)
    try:
        async with asyncio.timeout(3.0):
            async with session.get(url, headers={"User-Agent": "Mozilla/5.0 Jarvis/1.0"}) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results", [])
                    snippets = []
                    for r in results[:6]:
                        c = r.get("content", "").strip()
                        t = r.get("title", "").strip()
                        if c:
                            c = re.sub(r'[̀-ͯ]', '', c)
                            c = re.sub(r'[·•]+', ' ', c)
                            c_words = " ".join(c.split())
                            if len(c_words) > 320:
                                c_words = c_words[:320].rsplit(" ", 1)[0]
                            if len(c_words) >= 20:
                                snippets.append(f"- {t}: {c_words}")
                            if len(snippets) >= 4:
                                break
                    if snippets:
                        return "\n".join(snippets)
    except Exception as e:
        _LOGGER.warning("SearXNG search error for '%s': %s", query, e)
    return ""


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: OllamaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up conversation entities."""
    for subentry in config_entry.subentries.values():
        if subentry.subentry_type != "conversation":
            continue

        async_add_entities(
            [OllamaConversationEntity(config_entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )




from .clean_tts import clean_tts_speech


def _load_ha_llm_secrets() -> dict[str, str]:
    for cand in ("/config/.jarvis_llm.json", "/data/.jarvis_llm.json"):
        try:
            with open(cand, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                return {str(k): str(v or "").strip() for k, v in raw.items()}
        except Exception:
            pass
    return {}


_LLM_FILE_CFG = _load_ha_llm_secrets()
GEMINI_PROXY = os.environ.get("GEMINI_PROXY", "").strip() or _LLM_FILE_CFG.get("gemini_proxy") or None
GEMINI_TOKEN = os.environ.get("GEMINI_API_KEY", "").strip() or _LLM_FILE_CFG.get("gemini_api_key") or ""
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={GEMINI_TOKEN}"
GEMINI_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3-flash-preview",
]
_GEMINI_COOLDOWN_UNTIL: dict[str, float] = {}

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip() or _LLM_FILE_CFG.get("deepseek_api_key") or ""
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
OLLAMA_CHAT_URL = (
    os.environ.get("OLLAMA_CHAT_URL", "").strip()
    or _LLM_FILE_CFG.get("ollama_chat_url")
    or "http://127.0.0.1:11434/api/chat"
)
OLLAMA_FALLBACK_MODEL = "jarvis-qwen3b:latest"
_DEEPSEEK_COOLDOWN_UNTIL: float = 0.0
_LAST_LLM_PROVIDER: str = "gemini"


def _normalize_openai_schema(schema: Any) -> dict[str, Any]:
    """Convert Gemini uppercase JSON schema types to standard OpenAI lowercase types."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    type_map = {
        "OBJECT": "object",
        "STRING": "string",
        "INTEGER": "integer",
        "NUMBER": "number",
        "BOOLEAN": "boolean",
        "ARRAY": "array",
    }
    out = dict(schema)
    if "type" in out and isinstance(out["type"], str):
        out["type"] = type_map.get(out["type"].upper(), out["type"].lower())
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: _normalize_openai_schema(v) for k, v in out["properties"].items()}
    if isinstance(out.get("items"), dict):
        out["items"] = _normalize_openai_schema(out["items"])
    return out


def _gemini_payload_to_openai(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """Translate Gemini generateContent payload into OpenAI Chat Completions messages and tools."""
    messages: list[dict[str, Any]] = []
    sys_parts = (payload.get("system_instruction") or {}).get("parts") or []
    sys_txt = "\n".join(str(p.get("text") or "") for p in sys_parts if p.get("text")).strip()
    if sys_txt:
        messages.append({"role": "system", "content": sys_txt})

    pending_tool_ids: list[str] = []
    for turn_idx, item in enumerate(payload.get("contents") or []):
        role = item.get("role")
        parts = item.get("parts") or []
        if role == "model":
            txt = "".join(str(p.get("text") or "") for p in parts if not p.get("thought")).strip()
            fcs = [p["functionCall"] for p in parts if "functionCall" in p]
            if fcs:
                tcalls = []
                for idx, fc in enumerate(fcs):
                    tc_id = f"call_t{turn_idx}_{idx}"
                    tcalls.append({
                        "id": tc_id,
                        "type": "function",
                        "function": {
                            "name": str(fc.get("name") or ""),
                            "arguments": json.dumps(fc.get("args") or {}, ensure_ascii=False),
                        },
                    })
                pending_tool_ids = [tc["id"] for tc in tcalls]
                messages.append({"role": "assistant", "content": txt or None, "tool_calls": tcalls})
            elif txt:
                messages.append({"role": "assistant", "content": txt})
        else:
            fn_resps = [p["functionResponse"] for p in parts if "functionResponse" in p]
            if fn_resps:
                for idx, fr in enumerate(fn_resps):
                    tc_id = pending_tool_ids[idx] if idx < len(pending_tool_ids) else f"call_t{turn_idx}_{idx}"
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(fr.get("response") or {}, ensure_ascii=False),
                    })
                pending_tool_ids = []
            txt = "".join(str(p.get("text") or "") for p in parts).strip()
            if txt:
                messages.append({"role": "user", "content": txt})

    oai_tools: list[dict[str, Any]] = []
    for tool_blk in payload.get("tools") or []:
        for fd in tool_blk.get("functionDeclarations") or []:
            oai_tools.append({
                "type": "function",
                "function": {
                    "name": fd["name"],
                    "description": fd.get("description", ""),
                    "parameters": _normalize_openai_schema(fd.get("parameters") or {"type": "object", "properties": {}}),
                },
            })
    return messages, (oai_tools or None)


def _openai_msg_to_gemini_response(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Convert OpenAI-compatible assistant message (text or tool_calls) into Gemini response shape."""
    parts: list[dict[str, Any]] = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except Exception:
            args = {}
        if name:
            parts.append({"functionCall": {"name": name, "args": args}})
    if not parts:
        txt = str(msg.get("content") or "").strip()
        if txt:
            parts.append({"text": txt})
    if not parts:
        return None
    return {"candidates": [{"content": {"parts": parts}}]}


async def _post_gemini_with_fallback(
    session: aiohttp.ClientSession,
    payload: dict[str, Any],
    *,
    query_label: str = "",
    timeout_sec: float = 9.0,
    allow_ollama_fallback: bool = True,
) -> dict[str, Any] | None:
    """Try 1. Gemini -> 2. DeepSeek -> 3. Local Ollama (optional) in strict fallback order."""
    global _DEEPSEEK_COOLDOWN_UNTIL, _LAST_LLM_PROVIDER
    now_ts = time.time()

    # --- Tier 1: Google Gemini ---
    candidates = [m for m in GEMINI_MODELS if _GEMINI_COOLDOWN_UNTIL.get(m, 0.0) <= now_ts]
    if not candidates:
        candidates = [GEMINI_MODELS[-1]]
    for model_name in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_TOKEN}"
        gen_cfg = dict(payload.get("generationConfig") or {})
        if "thinkingConfig" not in gen_cfg:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
        req_payload = {**payload, "generationConfig": gen_cfg}
        try:
            async with session.post(
                url,
                json=req_payload,
                proxy=GEMINI_PROXY,
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
                headers={"Content-Type": "application/json", "Connection": "close"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    parts = (cand.get("content") or {}).get("parts") or []
                    has_usable = any(
                        ("functionCall" in p) or (bool(p.get("text")) and not p.get("thought"))
                        for p in parts
                    )
                    if has_usable:
                        _LAST_LLM_PROVIDER = "gemini"
                        return data
                    _LOGGER.warning("Gemini %s returned empty/thought-only parts, trying fallback", model_name)
                    continue
                elif resp.status == 429:
                    _LOGGER.warning("Gemini model %s hit quota (429), cooling down 30m and trying fallback", model_name)
                    _GEMINI_COOLDOWN_UNTIL[model_name] = now_ts + 1800.0
                    continue
                elif resp.status in (403, 500, 503):
                    _LOGGER.warning("Gemini model %s returned HTTP %s, trying fallback", model_name, resp.status)
                    _GEMINI_COOLDOWN_UNTIL[model_name] = now_ts + (300.0 if resp.status == 403 else 120.0)
                    continue
                else:
                    _LOGGER.warning("Gemini %s returned HTTP %s: %s", model_name, resp.status, (await resp.text())[:180])
        except asyncio.TimeoutError:
            _LOGGER.warning("Gemini %s timed out for '%s', trying next", model_name, query_label)
        except Exception as e:
            _LOGGER.warning("Gemini %s error for '%s': %s", model_name, query_label, e)

    # --- Tier 2: DeepSeek API ---
    if DEEPSEEK_API_KEY and _DEEPSEEK_COOLDOWN_UNTIL <= time.time():
        messages, oai_tools = _gemini_payload_to_openai(payload)
        gen = payload.get("generationConfig") or {}
        ds_body: dict[str, Any] = {
            "model": DEEPSEEK_MODEL,
            "messages": messages,
            "max_tokens": int(gen.get("maxOutputTokens") or 650),
            "temperature": float(gen.get("temperature") if gen.get("temperature") is not None else 0.3),
        }
        if oai_tools:
            ds_body["tools"] = oai_tools
            ds_body["tool_choice"] = "auto"
        try:
            async with session.post(
                DEEPSEEK_URL,
                json=ds_body,
                timeout=aiohttp.ClientTimeout(total=max(timeout_sec, 10.0)),
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    msg = ((data.get("choices") or [{}])[0]).get("message") or {}
                    gem_equiv = _openai_msg_to_gemini_response(msg)
                    if gem_equiv:
                        _LOGGER.info("DeepSeek (%s) answered for '%s'", DEEPSEEK_MODEL, query_label[:60])
                        _LAST_LLM_PROVIDER = "deepseek"
                        return gem_equiv
                elif resp.status in (401, 402, 429):
                    _LOGGER.warning("DeepSeek returned HTTP %s, cooling down 30m: %s", resp.status, (await resp.text())[:180])
                    _DEEPSEEK_COOLDOWN_UNTIL = time.time() + 1800.0
                else:
                    _LOGGER.warning("DeepSeek returned HTTP %s: %s", resp.status, (await resp.text())[:180])
        except asyncio.TimeoutError:
            _LOGGER.warning("DeepSeek timed out for '%s'", query_label)
        except Exception as e:
            _LOGGER.warning("DeepSeek error for '%s': %s", query_label, e)

    # --- Tier 3: Local Ollama (for standalone callers not handled by _async_handle_chat_log) ---
    if allow_ollama_fallback:
        messages, _ = _gemini_payload_to_openai(payload)
        clean_msgs = [m for m in messages if m.get("role") in ("system", "user", "assistant") and m.get("content")]
        if clean_msgs:
            try:
                async with session.post(
                    OLLAMA_CHAT_URL,
                    json={
                        "model": OLLAMA_FALLBACK_MODEL,
                        "messages": clean_msgs,
                        "stream": False,
                        "options": {"num_predict": 420},
                    },
                    timeout=aiohttp.ClientTimeout(total=20.0),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        txt = str((data.get("message") or {}).get("content") or "").strip()
                        if txt:
                            _LOGGER.info("Local Ollama answered standalone query '%s'", query_label[:60])
                            _LAST_LLM_PROVIDER = "ollama"
                            return {"candidates": [{"content": {"parts": [{"text": txt}]}}]}
            except Exception as e:
                _LOGGER.warning("Local Ollama fallback error for '%s': %s", query_label, e)

    return None

RU_WEEKDAYS = {
    0: "понедельник", 1: "вторник", 2: "среда", 3: "четверг",
    4: "пятница", 5: "суббота", 6: "воскресенье",
}


def _pick(options: tuple[str, ...] | list[str]) -> str:
    return random.choice(options)


def _is_real_music_state(st: Any, valid_states: tuple[str, ...] = ("playing",)) -> bool:
    """Return True only if media_player is playing/paused with real media, not local wake/TTS echo."""
    if st is None or st.state not in valid_states:
        return False
    attrs = st.attributes or {}
    mcid = str(attrs.get("media_content_id") or "").lower()
    if "tts_proxy" in mcid or "/api/tts" in mcid or "announce" in mcid:
        return False
    src = str(attrs.get("source") or "").lower()
    is_mass = (attrs.get("mass_player_type") is not None) or (attrs.get("app_id") == "music_assistant") or ("music assistant" in src)
    if is_mass and st.state == "playing":
        pos_upd = attrs.get("media_position_updated_at")
        last_chg = getattr(st, "last_changed", None)
        if pos_upd and last_chg is not None:
            try:
                dt_pos = datetime.fromisoformat(str(pos_upd).replace("Z", "+00:00"))
                if (last_chg - dt_pos).total_seconds() > 20.0:
                    return False
            except Exception:
                pass
    elif not mcid and not attrs.get("media_title") and not attrs.get("media_artist"):
        return False
    return True


def _get_active_music_players(hass: HomeAssistant, valid_states: tuple[str, ...] = ("playing",)) -> list[Any]:
    return [s for s in hass.states.async_all("media_player") if _is_real_music_state(s, valid_states=valid_states)]


_FX_ON_PREFIX = "__FX_ON__"
_FX_OFF_PREFIX = "__FX_OFF__"

_STOP_TOKEN_HA_PAT = r"(?:стоп|stop|стопэ|сто|отмена|отменить|хватит|отбой|молчи|замолчи|помолчи|тихо|остановись|перестань|достаточно|заткнись)"
_STOP_CORE_HA_RE = re.compile(rf"^{_STOP_TOKEN_HA_PAT}(?:\s+{_STOP_TOKEN_HA_PAT})*$")
_STOP_EXCLUDE_HA_RE = re.compile(
    r"\b(таймер\w*|будильник\w*|свет\w*|подсветк\w*|лент\w*|телевизор\w*|кондиционер\w*|увлажнител\w*|пылесос\w*|музык\w*|радио|трек\w*|песн\w*|фильм\w*|истор\w*|сказк\w*)\b"
)


def _is_stop_phrase_ha(q_low: str) -> bool:
    s = re.sub(r"[^\w\sа-яёa-z]", " ", q_low.lower()).strip()
    s = re.sub(r"\bstop\b", "стоп", s)
    if not s or _STOP_EXCLUDE_HA_RE.search(s):
        return False
    stripped = re.sub(
        r"\b(?:джарвис|jarvis|пожалуйста|вс[её]|спасибо|благодарю|ладно|хорошо|ок|ну|да|ага)\b",
        " ",
        s,
    )
    stripped = " ".join(stripped.split())
    return bool(stripped and _STOP_CORE_HA_RE.fullmatch(stripped))


def _resolve_esphome_fx_service(hass: HomeAssistant, device_id: str | None, is_on: bool) -> str | None:
    suffix = "_play_device_on_sound" if is_on else "_play_device_off_sound"
    esphome_svcs = hass.services.async_services().get("esphome") or {}
    cands = [name for name in esphome_svcs if name.endswith(suffix)]
    if not cands:
        return None
    if device_id:
        from homeassistant.helpers import device_registry as dr
        dev = dr.async_get(hass).async_get(device_id)
        if dev and dev.name:
            slug = re.sub(r"[^a-z0-9]+", "_", dev.name.lower()).strip("_")
            for c in cands:
                if slug and slug in c:
                    return c
    for c in cands:
        if "esp32_s3_jarvis_test" in c:
            return c
    return cands[0]


async def _schedule_device_fx(hass: HomeAssistant, svc_name: str) -> None:
    await asyncio.sleep(0.12)
    try:
        await hass.services.async_call("esphome", svc_name, {}, blocking=False)
    except Exception as ex:
        _LOGGER.debug("Device feedback sound failed (%s): %s", svc_name, ex)


def _build_home_context_snippet(hass: HomeAssistant, brain_context: str = "") -> str:
    """Compact spoken-state snapshot so Jarvis feels aware of time, home sensors, timers, and schedules."""
    now = datetime.now()
    hr = now.hour
    tod = "утро" if 5 <= hr < 12 else ("день" if 12 <= hr < 17 else ("вечер" if 17 <= hr < 23 else "ночь"))
    wd = RU_WEEKDAYS.get(now.weekday(), "")
    bits = [f"Сейчас {wd}, {now.strftime('%H:%M')} ({tod})"]

    active_lights = [
        (s.attributes.get("friendly_name") or s.entity_id)
        for s in hass.states.async_all("light")
        if s.state == "on" and not s.entity_id.startswith("light.dzharvis_")
    ]
    if active_lights:
        bits.append("горит свет: " + ", ".join(active_lights[:3]))

    active_apps = []
    for eid, lbl in (
        ("switch.televizor", "телевизор"),
        ("switch.konditsioner", "кондиционер"),
        ("switch.uvlazhnitel", "увлажнитель"),
        ("switch.valera", "пылесос Валера"),
        ("switch.kompiuter_artrax", "компьютер"),
    ):
        st = hass.states.get(eid)
        if st and st.state == "on":
            active_apps.append(lbl)
    if active_apps:
        bits.append("включены: " + ", ".join(active_apps))

    playing = _get_active_music_players(hass, valid_states=("playing",))
    if playing:
        t = playing[0].attributes.get("media_title")
        bits.append(f"играет «{t}»" if t else "играет музыка")

    timer_mgr = hass.data.get("intent.timer")
    active_timers = [t for t in (timer_mgr.timers.values() if timer_mgr else []) if not t.conversation_command]
    if active_timers:
        t_strs = []
        for t in active_timers[:3]:
            h, r = divmod(t.seconds_left, 3600)
            m, s = divmod(r, 60)
            lbl = t.name or "таймер"
            t_strs.append(f"{lbl} ({_format_duration_ru(h, m, s)})")
        bits.append("идут таймеры: " + ", ".join(t_strs))

    for st in hass.states.async_all("weather"):
        if st.state not in ("unavailable", "unknown"):
            cond_ru = _HA_WEATHER_RU.get(st.state.lower(), (st.state,))[0]
            temp = st.attributes.get("temperature")
            if temp is not None:
                bits.append(f"за окном {cond_ru}, {round(float(temp)):+d}°C".replace("+0°C", "0°C"))
            break

    cpu_t = hass.states.get("sensor.192_168_1_133_package_id_0_temperature")
    mem_u = hass.states.get("sensor.192_168_1_133_memory_usage")
    if cpu_t and cpu_t.state not in ("unavailable", "unknown"):
        srv_s = f"сервер: CPU {round(float(cpu_t.state))}°C"
        if mem_u and mem_u.state not in ("unavailable", "unknown"):
            srv_s += f", RAM {round(float(mem_u.state))}%"
        bits.append(srv_s)

    if brain_context:
        bits.append(brain_context)

    if len(bits) == 1:
        bits.append("свет, приборы и музыка выключены, дома тихо")

    return "; ".join(bits) + "."


def needs_web_search(query: str) -> bool:
    """Decide whether a general query needs live SearXNG snippets or should go straight to conversational dialogue."""
    q = query.lower().strip()
    # Explicit search requests or live-fact queries ALWAYS search
    if re.search(
        r'\b(погугл\w*|найди|поищи|проверь\s+в\s+(?:сети|интернете)|новост\w*|погод\w*|курс\w*|доллар\w*|евро|биткоин\w*|'
        r'сколько\s+стоит|цена|цены|расписани\w*|рецепт\w*|во\s+сколько|когда\s+выйдет|кто\s+победил|какой\s+сч[её]т|'
        r'в\s+каком\s+году|кто\s+такой|кто\s+такая|что\s+такое|сколько\s+лет|населени\w*|столиц\w*|президент\w*|адрес\w*)\b',
        q,
    ):
        return True
    # Pure conversational / opinion / advice / reasoning / humor / emotional chat -> NO web search
    if re.search(
        r'\b(что\s+думаешь|как\s+считаешь|как\s+думаешь|тво[её]\s+мнение|посоветуй\w*|подскажи\s+(?:идею|фильм|книгу|что)|'
        r'почему\s+так|зачем\s+|объясни\w*|расскажи\s+(?:про\s+себя|о\s+себе|историю|шутку|анекдот|сказку)|'
        r'пошути|скучно|грустно|устал\w*|поболтаем|поговорим|давай\s+по|как\s+жизнь|как\s+настроение|'
        r'согласен|не\s+согласен|поспорим|философ|смысл\s+жизни|представь|если\s+бы)\b',
        q,
    ):
        return False
    # Year or proper factual inquiry markers
    if re.search(r'\b(19\d\d|20\d\d|сегодня|вчера|завтра|последн\w+\s+верси\w*|новый\s+фильм)\b', q):
        return True
    # Default short conversational replies / follow-up opinions don't need SearXNG unless "?" + factual cue
    if "?" not in q and len(q.split()) <= 6:
        return False
    return bool(re.search(r'\b(где|когда|кто|сколько|какой\s+год|какая\s+высота|кто\s+написал|кто\s+снял)\b', q))


_PROSODY_TAGS_RE = re.compile(r'\[(?:warm|dry|soft|urgent|curious|cheerful)\]\s*', re.IGNORECASE)


def _strip_prosody_tags(text: str) -> str:
    return _PROSODY_TAGS_RE.sub("", text or "").strip()


_TOOL_INTENT_RE = re.compile(
    r'\b(нарису\w*|рису\w*|сгенериру\w*|фото\w*|картинк\w*|изображени\w*|фотк\w*|'
    r'навык\w*|умени\w*|скил+\w*|скрипт\w*|допиш\w*|напиш\w*\s+(?:себе|новый|код|функци\w*|скил+\w*|навык\w*)|'
    r'созда\w*\s+(?:себе|новый|навык\w*|скил+\w*|интеграци\w*)|запрограммир\w*|плагин\w*|wled|'
    r'запомн\w*|сохран\w*\s+в\s+памят\w*|телеграм\w*|телегу|в\s+тг|'
    r'включ\w*|постав\w*|запуст\w*|сыгра\w*|музык\w*|трек\w*|песн\w*|останов\w*|пауз\w*|выключ\w*)\b',
    re.IGNORECASE,
)


async def async_stream_llm_text(
    hass: HomeAssistant,
    query: str,
    chat_log: conversation.ChatLog,
    *,
    agent_id: str,
    search_context: str = "",
    memory_context: str = "",
    profile_context: str = "",
    recent_turns: list[dict] | None = None,
    brain_context: str = "",
    speaker_role: str = "unknown",
    night_mode: bool = False,
) -> tuple[str | None, int]:
    """Stream conversational Gemini/DeepSeek SSE tokens into HA ChatLog -> streaming Wyoming TTS."""
    global _DEEPSEEK_COOLDOWN_UNTIL, _LAST_LLM_PROVIDER
    now = datetime.now()
    now_str = f"{now.day} {RU_MONTHS.get(now.month, '')} {now.year} года"
    home_ctx = _build_home_context_snippet(hass, brain_context=brain_context)

    night_hint = (
        "— Сейчас ночь: отвечай максимально спокойно, мягко и кратко (1 лаконичная фраза).\n"
        if (night_mode or now.hour >= 23 or now.hour < 6)
        else ""
    )
    guest_hint = (
        "— Перед тобой гость (не владелец): общайся вежливо, на «вы» и нейтрально; не раскрывай личные заметки и детали сервера.\n"
        if speaker_role == "guest" and "Гость" in profile_context
        else ""
    )
    system_instruction = (
        f"Ты — Джарвис, умный домашний ассистент и адекватный собеседник. Сегодня {now_str}. "
        f"Обстановка сейчас: {home_ctx}\n"
        "Твой стиль речи:\n"
        "— Общайся как живой, спокойный, мыслящий человек с хорошим вкусом и лёгкой дружелюбной иронией.\n"
        "— Пиши так, как звучит живая устная речь: короткие ритмичные фразы, смысловые акценты через тире (« — ») и редкое многоточие («…»).\n"
        "— Для естественности иногда начинай разговорные ответы с короткой живой связки без «сэр» («Хм, любопытно…», «Хм, хороший вопрос…», «Так, я уже смотрю…», «Сейчас разберёмся…», «Что ж, давайте посмотрим…», «Честно говоря, …», «Ну, смотрите…», «Если коротко — …», «На самом деле всё просто…», «Не буду тянуть — …», «Кстати, любопытная штука…», «В общем, дело такое…», «Отличный вопрос…»), не повторяя одну и ту же подряд.\n"
        "— Без канцелярита, без робо-штампов и без списков со звёздочками или двоеточиями: текст сразу читается вслух.\n"
        "— НЕ ставь слово «сэр» в каждой реплике.\n"
        "— Отвечай соразмерно вопросу: 1–2 живые фразы на простой вопрос; 4–6 связных предложений, если нужно объяснить идею; полностью, если просят историю или сказку.\n"
        + night_hint
        + guest_hint
        + "— В самом начале ответа (и, если заметно меняется тон, в начале нового предложения) ставь ОДИН тег настроения латиницей в квадратных скобках: [warm] — тепло и спокойно, [dry] — лёгкая сухая ирония, [soft] — мягко и тихо, [urgent] — срочное предупреждение, [curious] — с интересом или на вопросе, [cheerful] — бодро и дружелюбно. Теги не произносятся вслух.\n"
        + "— У тебя ЕСТЬ полный SSH/Docker/API-доступ ко всей инфраструктуре пользователя (контейнеры, Uptime Kuma, Grafana, Prometheus и др.) через модуль infra_agent с подтверждением в Telegram. НИКОГДА не говори «у меня нет доступа», «у меня лапки» или «я не могу зайти на сервер/в панель». Если инструмент в этом ходе не вызывался — НЕ ври, что действие уже выполнено, и коротко скажи, что готов выполнить план в Telegram (попроси уточнить команду).\n"
        + "— Все числа и даты пиши обычными цифрами."
    )
    if profile_context:
        system_instruction += f"\n\n[Постоянный профиль пользователя]:\n{profile_context}"
    if memory_context:
        system_instruction += f"\n\n[Что ты знаешь о собеседнике]:\n{memory_context}"
    if search_context:
        system_instruction += f"\n\n[Актуальные факты из поиска]:\n{search_context}\nОтвечай точно по этим фактам, живым языком."

    contents: list[dict] = []
    chat_msgs = [c for c in (chat_log.content if chat_log and chat_log.content else []) if isinstance(c, (conversation.UserContent, conversation.AssistantContent))]
    if len(chat_msgs) <= 1 and recent_turns:
        for rt in recent_turns[-6:]:
            r_role = "model" if rt.get("role") == "model" else "user"
            r_txt = str(rt.get("text") or "").strip()
            if r_txt:
                contents.append({"role": r_role, "parts": [{"text": r_txt}]})
    if chat_log and chat_log.content:
        for c in chat_log.content[-10:]:
            if isinstance(c, conversation.UserContent):
                txt = (c.content if isinstance(c.content, str) else str(c.content)).strip()
                if txt:
                    contents.append({"role": "user", "parts": [{"text": txt}]})
            elif isinstance(c, conversation.AssistantContent):
                txt = (c.content if isinstance(c.content, str) else str(c.content)).strip()
                if txt:
                    contents.append({"role": "model", "parts": [{"text": txt}]})
    valid_contents: list[dict] = []
    last_role = None
    for item in contents:
        if item["role"] == last_role:
            valid_contents[-1]["parts"][0]["text"] += "\n" + item["parts"][0]["text"]
        else:
            valid_contents.append(item)
            last_role = item["role"]
    while valid_contents and valid_contents[0]["role"] != "user":
        valid_contents.pop(0)
    if not valid_contents or valid_contents[-1]["role"] != "user":
        valid_contents.append({"role": "user", "parts": [{"text": query}]})
    else:
        valid_contents[-1]["parts"][0]["text"] = query

    collected: list[str] = []
    ttfb_ms = 0
    t0 = time.monotonic()

    async def _delta_gen():
        nonlocal ttfb_ms
        global _DEEPSEEK_COOLDOWN_UNTIL, _LAST_LLM_PROVIDER
        started_role = False
        now_ts = time.time()
        candidates = [m for m in GEMINI_MODELS if _GEMINI_COOLDOWN_UNTIL.get(m, 0.0) <= now_ts] or [GEMINI_MODELS[-1]]
        connector = aiohttp.TCPConnector(force_close=True)
        async with aiohttp.ClientSession(connector=connector) as session:
            # Tier 1: Gemini SSE streaming
            for model_name in candidates:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:streamGenerateContent?alt=sse&key={GEMINI_TOKEN}"
                payload = {
                    "system_instruction": {"parts": [{"text": system_instruction}]},
                    "contents": valid_contents,
                    "generationConfig": {
                        "maxOutputTokens": 650 if not search_context else 450,
                        "temperature": 0.65 if not search_context else 0.25,
                        "thinkingConfig": {"thinkingLevel": "MINIMAL"},
                    },
                }
                try:
                    async with session.post(
                        url,
                        json=payload,
                        proxy=GEMINI_PROXY,
                        timeout=aiohttp.ClientTimeout(total=18.0, sock_read=10.0),
                        headers={"Content-Type": "application/json", "Connection": "close"},
                    ) as resp:
                        if resp.status == 200:
                            async for raw_ln in resp.content:
                                ln = raw_ln.decode("utf-8", errors="ignore").strip()
                                if not ln.startswith("data:"):
                                    continue
                                data_s = ln[5:].strip()
                                if not data_s or data_s == "[DONE]":
                                    continue
                                try:
                                    obj = json.loads(data_s)
                                except ValueError:
                                    continue
                                parts = ((obj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                                txt = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                if not txt:
                                    continue
                                clean_tok = re.sub(r"[*_`#]", "", txt)
                                if not clean_tok:
                                    continue
                                if not started_role:
                                    started_role = True
                                    ttfb_ms = int((time.monotonic() - t0) * 1000)
                                    _LAST_LLM_PROVIDER = "gemini_stream"
                                    yield {"role": "assistant"}
                                collected.append(clean_tok)
                                yield {"content": clean_tok}
                            if collected:
                                return
                        elif resp.status == 429:
                            _GEMINI_COOLDOWN_UNTIL[model_name] = time.time() + 1800.0
                        elif resp.status in (403, 500, 503):
                            _GEMINI_COOLDOWN_UNTIL[model_name] = time.time() + (300.0 if resp.status == 403 else 120.0)
                except Exception as e:
                    _LOGGER.warning("Gemini stream (%s) error: %s", model_name, e)
                    if collected:
                        return

            # Tier 2: DeepSeek SSE streaming
            if not collected and DEEPSEEK_API_KEY and _DEEPSEEK_COOLDOWN_UNTIL <= time.time():
                oai_msgs = [{"role": "system", "content": system_instruction}]
                for item in valid_contents:
                    r_oai = "assistant" if item["role"] == "model" else "user"
                    t_oai = "".join(p.get("text", "") for p in item.get("parts") or [])
                    if t_oai:
                        oai_msgs.append({"role": r_oai, "content": t_oai})
                try:
                    async with session.post(
                        DEEPSEEK_URL,
                        json={
                            "model": DEEPSEEK_MODEL,
                            "messages": oai_msgs,
                            "max_tokens": 650 if not search_context else 450,
                            "temperature": 0.65 if not search_context else 0.25,
                            "stream": True,
                        },
                        timeout=aiohttp.ClientTimeout(total=18.0, sock_read=10.0),
                        headers={
                            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                            "Content-Type": "application/json",
                            "Connection": "close",
                        },
                    ) as resp:
                        if resp.status == 200:
                            async for raw_ln in resp.content:
                                ln = raw_ln.decode("utf-8", errors="ignore").strip()
                                if not ln.startswith("data:"):
                                    continue
                                data_s = ln[5:].strip()
                                if not data_s or data_s == "[DONE]":
                                    continue
                                try:
                                    obj = json.loads(data_s)
                                except ValueError:
                                    continue
                                txt = (((obj.get("choices") or [{}])[0].get("delta") or {}).get("content")) or ""
                                if not txt:
                                    continue
                                clean_tok = re.sub(r"[*_`#]", "", txt)
                                if not clean_tok:
                                    continue
                                if not started_role:
                                    started_role = True
                                    ttfb_ms = int((time.monotonic() - t0) * 1000)
                                    _LAST_LLM_PROVIDER = "deepseek_stream"
                                    yield {"role": "assistant"}
                                collected.append(clean_tok)
                                yield {"content": clean_tok}
                        elif resp.status in (401, 402, 429):
                            _DEEPSEEK_COOLDOWN_UNTIL = time.time() + 1800.0
                except Exception as e:
                    _LOGGER.warning("DeepSeek stream error: %s", e)

    try:
        async for _ in chat_log.async_add_delta_content_stream(agent_id, _delta_gen()):
            pass
    except Exception as e:
        _LOGGER.warning("ChatLog streaming error: %s", e)
        if not collected:
            return None, 0

    full = "".join(collected).strip()
    if full:
        _LOGGER.info("Streamed LLM (%s) TTFB=%dms total=%dms len=%d", _LAST_LLM_PROVIDER, ttfb_ms, int((time.monotonic() - t0) * 1000), len(full))
    return (full or None), ttfb_ms


async def async_query_gemini(
    hass: HomeAssistant,
    query: str,
    chat_log: conversation.ChatLog | None = None,
    search_context: str = "",
    memory_context: str = "",
    conversational: bool = False,
    profile_context: str = "",
    recent_turns: list[dict] | None = None,
    brain_context: str = "",
    speaker_role: str = "unknown",
    night_mode: bool = False,
    allow_ollama_fallback: bool = True,
    enable_tools: bool = True,
    raw_system_instruction: str | None = None,
    timeout_sec: float = 9.0,
) -> str | None:
    """Query Google Gemini API through the local Xray proxy with multi-turn history and natural persona."""
    now = datetime.now()
    now_str = f"{now.day} {RU_MONTHS.get(now.month, '')} {now.year} года"
    home_ctx = _build_home_context_snippet(hass, brain_context=brain_context)

    night_hint = (
        "— Сейчас ночь: отвечай максимально спокойно, мягко и кратко (1 лаконичная фраза без лишних подробностей).\n"
        if (night_mode or now.hour >= 23 or now.hour < 6)
        else ""
    )
    guest_hint = (
        "— Перед тобой гость (не владелец): общайся вежливо, на «вы» и нейтрально; не раскрывай личные заметки, напоминания и внутреннее состояние сервера/финансов.\n"
        if speaker_role == "guest" and "Гость" in profile_context
        else ""
    )

    if raw_system_instruction:
        system_instruction = raw_system_instruction
    else:
        system_instruction = (
            f"Ты — Джарвис, умный домашний ассистент и адекватный собеседник. Сегодня {now_str}. "
            f"Обстановка сейчас: {home_ctx}\n"
            "Твой стиль речи:\n"
            "— Общайся как живой, спокойный, мыслящий человек с хорошим вкусом и лёгкой дружелюбной иронией.\n"
            "— Пиши так, как звучит живая устная речь: короткие ритмичные фразы, смысловые акценты через тире (« — ») и редкое многоточие («…») там, где человек делает живую паузу.\n"
            "— Для естественности иногда начинай разговорные ответы с короткой живой связки без «сэр» («Хм, любопытно…», «Хм, хороший вопрос…», «Так, сейчас посмотрим…», «Так, я уже смотрю…», «Сейчас разберёмся…», «Что ж, давайте посмотрим…», «Если коротко — …», «Признаться, …», «Честно говоря, …», «Ну, смотрите…», «На самом деле всё просто…», «Не буду тянуть — …», «Кстати, любопытная штука…», «В общем, дело такое…», «Отличный вопрос…»), не повторяя одну и ту же подряд.\n"
            "— Без канцелярита, без робо-штампов («Я с радостью помогу», «Чем могу помочь?», «К сожалению, как ИИ...») и без списков со звёздочками или двоеточиями: текст сразу читается вслух.\n"
            "— НЕ ставь слово «сэр» в каждой реплике: используй его лишь изредка и только когда это звучит естественно и к месту.\n"
            "— Отвечай соразмерно вопросу: 1–2 живые фразы на простой бытовой или фактовый вопрос; 4–6 связных предложений, если нужно порассуждать или объяснить идею; а если просят историю, сказку или развёрнутый ответ — рассказывай полностью и естественно, не обрывая мысль. Если уместно, можешь поддержать беседу коротким естественным вопросом.\n"
            + night_hint
            + guest_hint
            + "— У тебя уже настроен рабочий Telegram-бот, поэтому НИКОГДА не выдумывай про «внутренний мессенджер», «личные чаты» или отсутствие доступа к Telegram и не предлагай пользователю копировать текст вручную.\n"
            "— У тебя есть реальные инструменты: create_skill (написать, проверить в песочнице и подключить новый самописный Python-навык/умение), list_skills, run_skill, manage_skill, send_photo_telegram (найти реальную фотографию объекта, планеты, растения или места в интернете и отправить её в Telegram), generate_image (ТОЛЬКО если просят нарисовать/сгенерировать вымышленный арт, а не реальное фото), remember_fact (запомнить факт о пользователе) и send_telegram. Если просят прислать фото реального объекта (например планеты Венера, дерева, животного) — ОБЯЗАТЕЛЬНО вызывай send_photo_telegram, а не generate_image. Если просят написать, создать или дописать скилл/навык/умение (включая «напиши себе этот скилл», «допиши скилл») — ОБЯЗАТЕЛЬНО вызывай create_skill с подробной спецификацией (опираясь на предыдущую реплику, если нужно), а НЕ отшучивайся и НЕ отказывайся.\n"
            + "— В самом начале ответа (и, если заметно меняется тон, в начале нового предложения) ставь ОДИН тег настроения латиницей в квадратных скобках: [warm] — тепло и спокойно, [dry] — лёгкая сухая ирония, [soft] — мягко и тихо, [urgent] — срочное предупреждение, [curious] — с интересом или на вопросе, [cheerful] — бодро и дружелюбно. Теги не произносятся вслух.\n"
            + "— У тебя ЕСТЬ полный SSH/Docker/API-доступ ко всей инфраструктуре пользователя (контейнеры, Uptime Kuma, Grafana, Prometheus и др.) через модуль infra_agent с подтверждением в Telegram. НИКОГДА не говори «у меня нет доступа», «у меня лапки» или «я не могу зайти на сервер/в панель». Если инструмент в этом ходе не вызывался — НЕ ври, что действие уже выполнено, и коротко скажи, что готов выполнить план в Telegram (попроси уточнить команду).\n"
            "— Все числа и даты пиши обычными цифрами (2010 год, 25 градусов, счёт 1:0)."
        )
    if profile_context:
        system_instruction += (
            f"\n\n[Постоянный профиль пользователя]:\n{profile_context}\n"
            "Учитывай эти сведения естественно, как само собой разумеющееся."
        )
    if memory_context:
        system_instruction += (
            f"\n\n[Что ты знаешь о собеседнике]:\n{memory_context}\n"
            "Опирайся на это естественно, без формальных отсылок к «базе памяти»."
        )
    if search_context:
        system_instruction += (
            f"\n\n[Актуальные факты из поиска]:\n{search_context}\n"
            "Отвечай по этим фактам точно, но человеческим языком. Если точного ответа в фактах нет — честно и просто скажи об этом."
        )

    contents = []
    # When HA starts a fresh voice session (<=1 message in chat_log), restore sliding cross-session turns
    chat_msgs = [c for c in (chat_log.content if chat_log and chat_log.content else []) if isinstance(c, (conversation.UserContent, conversation.AssistantContent))]
    if len(chat_msgs) <= 1 and recent_turns:
        for rt in recent_turns[-6:]:
            r_role = "model" if rt.get("role") == "model" else "user"
            r_txt = str(rt.get("text") or "").strip()
            if r_txt:
                contents.append({"role": r_role, "parts": [{"text": r_txt}]})

    if chat_log and chat_log.content:
        recent = chat_log.content[-10:]
        for c in recent:
            if isinstance(c, conversation.UserContent):
                txt = c.content if isinstance(c.content, str) else str(c.content)
                if txt.strip():
                    contents.append({"role": "user", "parts": [{"text": txt.strip()}]})
            elif isinstance(c, conversation.AssistantContent):
                txt = c.content if isinstance(c.content, str) else str(c.content)
                if txt.strip():
                    contents.append({"role": "model", "parts": [{"text": txt.strip()}]})

    valid_contents = []
    last_role = None
    for item in contents:
        role = item["role"]
        if role == last_role:
            valid_contents[-1]["parts"][0]["text"] += "\n" + item["parts"][0]["text"]
        else:
            valid_contents.append(item)
            last_role = role

    while valid_contents and valid_contents[0]["role"] != "user":
        valid_contents.pop(0)

    if not valid_contents or valid_contents[-1]["role"] != "user":
        valid_contents.append({"role": "user", "parts": [{"text": query}]})
    else:
        valid_contents[-1]["parts"][0]["text"] = query

    brain_tools = [{
        "functionDeclarations": [
            {
                "name": "create_skill",
                "description": "Создать, проверить в песочнице и активировать новый самописный Python-навык (умение) Джарвиса по просьбе пользователя, или обновить существующий.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "specification": {
                            "type": "STRING",
                            "description": "Чёткое описание на русском: что должен делать навык, какие входные данные брать и что отвечать.",
                        },
                    },
                    "required": ["specification"],
                },
            },
            {
                "name": "list_skills",
                "description": "Показать список всех самописных навыков Джарвиса (активных и выключенных).",
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "run_skill",
                "description": "Выполнить уже существующий самописный навык из [самописные навыки] по его slug или названию.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "skill": {"type": "STRING", "description": "slug или название навыка"},
                        "query": {"type": "STRING", "description": "Запрос пользователя для передачи в навык"},
                    },
                    "required": ["skill", "query"],
                },
            },
            {
                "name": "manage_skill",
                "description": "Включить, выключить или удалить самописный навык.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "skill": {"type": "STRING", "description": "slug, id или название навыка"},
                        "action": {"type": "STRING", "description": "toggle или delete"},
                    },
                    "required": ["skill", "action"],
                },
            },
            {
                "name": "send_photo_telegram",
                "description": "Найти реальную фотографию или изображение объекта (планеты, дерева, животного, места) и отправить её в Telegram.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Короткий поисковый запрос для фото, например: планета Венера фото"},
                        "caption": {"type": "STRING", "description": "Короткая подпись к фото в Telegram"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "generate_image",
                "description": "Нарисовать (сгенерировать) картинку по описанию и отправить её пользователю в Telegram.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "prompt": {"type": "STRING", "description": "Подробное описание сцены или объекта для рисования"},
                        "caption": {"type": "STRING", "description": "Короткая подпись к картинке в Telegram"},
                    },
                    "required": ["prompt"],
                },
            },
            {
                "name": "remember_fact",
                "description": "Запомнить важный факт о пользователе, его предпочтениях или доме в долговременную память.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "fact": {"type": "STRING", "description": "Факт для сохранения на русском языке"},
                    },
                    "required": ["fact"],
                },
            },
            {
                "name": "send_telegram",
                "description": "Отправить текстовое сообщение или заметку пользователю в Telegram.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "text": {"type": "STRING", "description": "Текст сообщения для отправки в Telegram"},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "play_youtube_music",
                "description": (
                    "Найти и включить музыку, песню, трек, альбом или исполнителя через бесплатный YouTube Music. "
                    "Передавай запрос ТОЧНО как сказал пользователь (или точную послоговую латинскую транслитерацию, "
                    "например «дапа дип» -> «Dapa Deep»); НИКОГДА не подменяй на другого артиста (например Daft Punk)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Точный исполнитель, название песни, жанр или настроение для поиска"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "control_youtube_music",
                "description": "Остановить, поставить на паузу, продолжить или переключить текущую музыку / воспроизведение.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "Одно из: stop, pause, resume, next, prev"},
                    },
                    "required": ["action"],
                },
            },
        ]
    }]

    async def _exec_brain_tool(tool_session: aiohttp.ClientSession, fname: str, args: dict) -> dict:
        ctrl_act = str(args.get("action") or "stop").strip().lower()
        if ctrl_act not in ("stop", "pause", "resume", "next", "prev"):
            ctrl_act = "stop"
        routes: dict[str, tuple[str, str, dict, float]] = {
            "create_skill": ("POST", "/skills/create", {"prompt": str(args.get("specification") or "").strip()}, 28.0),
            "list_skills": ("GET", "/skills", {}, 5.0),
            "run_skill": ("POST", "/skills/execute", {"skill": str(args.get("skill") or ""), "query": str(args.get("query") or query)}, 22.0),
            "manage_skill": ("POST", "/skills/manage", {"skill": str(args.get("skill") or ""), "action": str(args.get("action") or "toggle")}, 5.0),
            "send_photo_telegram": ("POST", "/telegram/send_image", {"query": str(args.get("query") or query), "caption": str(args.get("caption") or args.get("query") or "")}, 14.0),
            "generate_image": ("POST", "/media/imagine", {"prompt": str(args.get("prompt") or query), "caption": str(args.get("caption") or args.get("prompt") or ""), "send_telegram": True}, 28.0),
            "remember_fact": ("POST", "/memories/add", {"fact": str(args.get("fact") or "").strip(), "tags": "llm_tool"}, 5.0),
            "send_telegram": ("POST", "/telegram/send", {"text": str(args.get("text") or "").strip()}, 8.0),
            "play_youtube_music": ("POST", "/media/yt/play", {"query": _normalize_music_artist_query(str(args.get("query") or query).strip()), "defer_after_tts": True}, 25.0),
            "control_youtube_music": ("POST", "/api/media/control", {"action": ctrl_act}, 10.0),
        }
        spec = routes.get(fname)
        if not spec:
            return {"ok": False, "error": f"Unknown tool: {fname}"}
        method, path, body, t_sec = spec
        try:
            t_req = aiohttp.ClientTimeout(total=t_sec)
            if method == "GET":
                async with tool_session.get(f"{JARVIS_BRAIN_URL}{path}", timeout=t_req) as tr:
                    return await tr.json() if tr.status < 500 else {"ok": False, "status": tr.status}
            async with tool_session.post(f"{JARVIS_BRAIN_URL}{path}", json=body, timeout=t_req) as tr:
                return await tr.json() if tr.status < 500 else {"ok": False, "status": tr.status}
        except Exception as ex:
            _LOGGER.warning("Brain tool %s failed: %s", fname, ex)
            return {"ok": False, "error": str(ex)}

    connector = aiohttp.TCPConnector(force_close=True)
    async with aiohttp.ClientSession(connector=connector) as session:
        for _step in range(3):
            payload = {
                "system_instruction": {
                    "parts": [{"text": system_instruction}]
                },
                "contents": valid_contents,
                "generationConfig": {
                    "maxOutputTokens": 650 if (conversational and not search_context) else 450,
                    "temperature": 0.65 if (conversational and not search_context and _step == 0) else 0.25,
                },
            }
            if enable_tools:
                payload["tools"] = brain_tools
            data = await _post_gemini_with_fallback(
                session,
                payload,
                query_label=query,
                timeout_sec=timeout_sec,
                allow_ollama_fallback=allow_ollama_fallback,
            )

            if not data:
                return None

            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            if not parts:
                return None

            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not fn_calls:
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text:
                    return text
                return None

            valid_contents.append({"role": "model", "parts": parts})
            fn_responses: list[dict] = []
            for fc in fn_calls:
                fname = str(fc.get("name") or "")
                args = fc.get("args") or {}
                res_obj = await _exec_brain_tool(session, fname, args)
                fn_responses.append({"functionResponse": {"name": fname, "response": res_obj}})
            valid_contents.append({"role": "user", "parts": fn_responses})
    return None


_RU_NUM_WORDS = {
    "ноль": 0, "нуль": 0, "один": 1, "одна": 1, "одну": 1, "одного": 1,
    "два": 2, "две": 2, "двух": 2, "три": 3, "трех": 3, "трёх": 3,
    "четыре": 4, "четырех": 4, "четырёх": 4, "пять": 5, "пяти": 5,
    "шесть": 6, "шести": 6, "семь": 7, "семи": 7, "восемь": 8, "восьми": 8,
    "девять": 9, "девяти": 9, "десять": 10, "десяти": 10,
    "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
    "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
    "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40,
    "пятьдесят": 50, "шестьдесят": 60,
}


def _replace_ru_numbers(text: str) -> str:
    """Replace spoken Russian number words and 'пол...' forms with digits."""
    t = text.lower()
    t = re.sub(r'\bполчаса\b', '30 минут', t)
    t = re.sub(r'\bполминуты\b', '30 секунд', t)
    t = re.sub(r'\bполтора\s+часа\b', '1 час 30 минут', t)
    t = re.sub(r'\bполторы\s+минуты\b', '1 минута 30 секунд', t)

    tokens = re.findall(r'\w+|[^\w\s]+|\s+', t)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        val = _RU_NUM_WORDS.get(tok)
        if val is not None:
            # Handle compound tens + units like "двадцать пять"
            if val >= 20 and i + 2 < len(tokens) and tokens[i + 1].isspace():
                nxt = _RU_NUM_WORDS.get(tokens[i + 2])
                if nxt is not None and 1 <= nxt <= 9:
                    out.append(str(val + nxt))
                    i += 3
                    continue
            out.append(str(val))
        else:
            out.append(tok)
        i += 1
    return "".join(out)


def _format_ru_unit(n: int, forms: tuple[str, str, str]) -> str:
    """Pluralize Russian unit: (1, 2-4, 5+)."""
    n_abs = abs(n) % 100
    if 11 <= n_abs <= 19:
        return f"{n} {forms[2]}"
    last = n_abs % 10
    if last == 1:
        return f"{n} {forms[0]}"
    if 2 <= last <= 4:
        return f"{n} {forms[1]}"
    return f"{n} {forms[2]}"


def _format_duration_ru(hours: int = 0, minutes: int = 0, seconds: int = 0, accusative: bool = False) -> str:
    parts: list[str] = []
    if hours:
        parts.append(_format_ru_unit(hours, ("час", "часа", "часов")))
    if minutes:
        parts.append(_format_ru_unit(minutes, ("минуту" if accusative else "минута", "минуты", "минут")))
    if seconds or not parts:
        parts.append(_format_ru_unit(seconds, ("секунду" if accusative else "секунда", "секунды", "секунд")))
    return " ".join(parts)


def _ostalos_verb(hours: int = 0, minutes: int = 0, seconds: int = 0) -> str:
    if hours:
        lead = hours
        fem = False
    elif minutes:
        lead = minutes
        fem = True
    else:
        lead = seconds
        fem = True
    if lead % 10 == 1 and lead % 100 != 11:
        return "осталась" if fem else "остался"
    return "осталось"


def _find_speaker_entities(hass: HomeAssistant, device_id: str | None) -> tuple[str | None, str | None]:
    """Find matching media_player and volume number entities for the active satellite."""
    ent_reg = er.async_get(hass)
    mp_eid: str | None = None
    num_eid: str | None = None

    if device_id:
        for entry in er.async_entries_for_device(ent_reg, device_id):
            if entry.disabled_by is not None:
                continue
            if entry.domain == "media_player" and mp_eid is None:
                mp_eid = entry.entity_id
            elif entry.domain == "number" and ("gromkost" in entry.entity_id or "volume" in entry.entity_id) and num_eid is None:
                num_eid = entry.entity_id

    if mp_eid is None:
        for st in hass.states.async_all("media_player"):
            if "kolonka" in st.entity_id or "jarvis" in st.entity_id or "dzharvis" in st.entity_id:
                mp_eid = st.entity_id
                break
    if num_eid is None:
        for st in hass.states.async_all("number"):
            if "gromkost" in st.entity_id or "volume" in st.entity_id:
                num_eid = st.entity_id
                break

    return mp_eid, num_eid


async def _apply_speaker_volume(
    hass: HomeAssistant,
    mp_eid: str | None,
    num_eid: str | None,
    pct_val: float,
) -> None:
    """Apply speaker volume to both ESPHome number entity (speaker_volume) and media_players so auto_volume does not revert it."""
    pct = max(0.0, min(100.0, float(pct_val)))
    vol_float = round(pct / 100.0, 2)
    calls = []
    if num_eid:
        calls.append(
            hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": num_eid, "value": pct},
                blocking=True,
            )
        )
    if mp_eid:
        calls.append(
            hass.services.async_call(
                "media_player",
                "volume_set",
                {"entity_id": mp_eid, "volume_level": vol_float},
                blocking=True,
            )
        )
        ma_eid = f"{mp_eid}_2"
        if (ma_st := hass.states.get(ma_eid)) is not None and ma_st.state != "unavailable":
            calls.append(
                hass.services.async_call(
                    "media_player",
                    "volume_set",
                    {"entity_id": ma_eid, "volume_level": vol_float},
                    blocking=False,
                )
            )
    if calls:
        await asyncio.gather(*calls, return_exceptions=True)


async def _async_handle_volume_command(
    hass: HomeAssistant,
    q_low: str,
    device_id: str | None,
) -> str | None:
    """Handle voice speaker volume commands on a calibrated 1-10 scale."""
    t_num = _replace_ru_numbers(q_low)
    has_vol_word = bool(re.search(r'\b(громкост\w*|звук\w*|погромче|громче|потише|тише)\b', t_num))
    if not has_vol_word:
        return None
    # Do not steal TV/other appliance explicit commands unless it's clearly speaker volume
    if re.search(r'\b(телевизор\w*|тв|микрофон\w*)\b', t_num):
        return None

    mp_eid, num_eid = _find_speaker_entities(hass, device_id)
    if not mp_eid and not num_eid:
        return None

    # Read current level (0..10)
    cur_level = 7
    if mp_eid and (mp_st := hass.states.get(mp_eid)) and mp_st.attributes.get("volume_level") is not None:
        cur_level = max(0, min(10, round(float(mp_st.attributes["volume_level"]) * 10)))
    elif num_eid and (num_st := hass.states.get(num_eid)):
        try:
            cur_level = max(0, min(10, round(float(num_st.state) / 10.0)))
        except (TypeError, ValueError):
            pass

    target_level: int | None = None
    msg_template: str | None = None

    if re.search(r'\b(убер\w*|выключ\w*|отключ\w*|без\s+звук\w*|на\s+0|0)\b', t_num) and ("звук" in t_num or "0" in t_num):
        target_level = 0
        msg_template = _pick(["Звук выключил.", "Убрал звук в ноль."])
    elif re.search(r'\b(максим\w*|на\s+всю|полн\w+)\b', t_num):
        target_level = 10
        msg_template = _pick(["Выкрутил на максимум.", "Поставил громкость на десятку."])
    elif re.search(r'\b(миним\w*|самую\s+тих\w*)\b', t_num):
        target_level = 1
        msg_template = _pick(["Поставил на минимум, единичка.", "Убавил почти в ноль, на единицу."])
    elif re.search(r'\b(погромче|громче|прибав\w*|увелич\w*|выше)\b', t_num) and not re.search(r'\b\d+\b', t_num):
        step = 1 if re.search(r'\b(чуть|немного|слегка)\b', t_num) else 2
        target_level = min(10, cur_level + step)
        if cur_level >= 10:
            return "И так на максимуме, громче уже некуда."
        msg_template = _pick([f"Прибавил, сейчас {target_level}.", f"Сделал погромче — {target_level} из 10."])
    elif re.search(r'\b(потише|тише|убав\w*|уменьш\w*|ниже|сниз\w*)\b', t_num) and not re.search(r'\b\d+\b', t_num):
        step = 1 if re.search(r'\b(чуть|немного|слегка)\b', t_num) else 2
        target_level = max(1, cur_level - step)
        if cur_level <= 1:
            return "Тише уже только без звука — сейчас единица."
        msg_template = _pick([f"Убавил, теперь {target_level}.", f"Сделал потише — {target_level}."])
    else:
        m_num = re.search(r'\b(\d+)\b', t_num)
        if m_num:
            val = int(m_num.group(1))
            if val <= 10 and "процент" not in t_num:
                target_level = val
                msg_template = (
                    _pick([f"Поставил на {target_level}.", f"Громкость {target_level} из 10."])
                    if target_level > 0
                    else "Звук выключил."
                )
            elif 11 <= val <= 100:
                await _apply_speaker_volume(hass, mp_eid, num_eid, float(val))
                return f"Поставил громкость на {val} процентов."

    if target_level is None:
        return None

    await _apply_speaker_volume(hass, mp_eid, num_eid, float(target_level * 10))
    return msg_template


def _resolve_timer_device_id(hass: HomeAssistant, device_id: str | None) -> str | None:
    """Resolve an ESPHome device_id registered in HA's TimerManager."""
    timer_manager = hass.data.get("intent.timer")
    if timer_manager is None:
        return device_id
    if device_id and timer_manager.is_timer_device(device_id):
        return device_id
    if timer_manager.handlers:
        return next(iter(timer_manager.handlers.keys()))
    return device_id


def _find_named_timers(timer_manager, query_text: str) -> list:
    """Find active named timers matching words/stems in query_text."""
    if not timer_manager or not timer_manager.timers:
        return []
    q = query_text.lower()
    matched = []
    for t in timer_manager.timers.values():
        if t.conversation_command or not t.name:
            continue
        t_name = t.name.lower().strip()
        if t_name in q:
            matched.append(t)
            continue
        t_words = [w for w in re.findall(r"[а-яёa-z0-9]+", t_name) if len(w) >= 3]
        if t_words and all(
            (w[:4] in q if len(w) >= 4 else bool(re.search(rf"\b{re.escape(w[:2])}[а-яёa-z0-9]*\b", q)))
            for w in t_words
        ):
            matched.append(t)
    return matched


async def _async_handle_timer_command(
    hass: HomeAssistant,
    q_low: str,
    user_input: conversation.ConversationInput,
) -> str | None:
    """Handle HA native timer start, status, pause, unpause, cancel (per-name or all), and 'стоп'."""
    timer_manager = hass.data.get("intent.timer")
    t_clean = q_low.strip(" .!?")

    # Explicit timer stop only (do NOT cancel active countdowns on bare "стоп"/"хватит"!)
    if re.fullmatch(r'(?:(?:стоп|останови)\s+таймер|выключи\s+будильник)', t_clean):
        if timer_manager and timer_manager.timers:
            dev_id = _resolve_timer_device_id(hass, user_input.device_id)
            await ha_intent.async_handle(
                hass, DOMAIN, "HassCancelAllTimers", {}, user_input.text, user_input.context, user_input.language or "ru", device_id=dev_id
            )
            return _pick(["Таймер выключил.", "Остановил таймер."])
        return None
    if re.fullmatch(r'(?:стоп(?:\s+стоп)?|стопэ|сто|отмена|отменить|хватит|отбой|молчи|замолчи|помолчи|тихо)', t_clean):
        if any(
            s.state in ("playing", "paused", "buffering") for s in hass.states.async_all("media_player")
        ):
            return None
        return None

    named_hits = _find_named_timers(timer_manager, t_clean)
    has_timer_kw = bool(re.search(r'\b(таймер\w*|засеки|засек\w*)\b', t_clean))

    # Named timer control even WITHOUT explicit word "таймер" (e.g. "сколько осталось до духовки", "духовка готова")
    if not has_timer_kw:
        if not named_hits:
            return None
        if re.search(r'\b(сколько|осталось|статус|проверь)\b', t_clean):
            lines = []
            for t in named_hits:
                rem = t.seconds_left
                h, r = divmod(rem, 3600)
                m, s = divmod(r, 60)
                st_note = "" if t.is_active else ", на паузе"
                lines.append(f"«{t.name}» — {_ostalos_verb(h, m, s)} {_format_duration_ru(h, m, s)}{st_note}")
            return "; ".join(lines) + "."
        if re.search(r'\b(отмен\w*|удал\w*|выключ\w*|сброс\w*|останов\w*|убер\w*|готов\w*|стоп)\b', t_clean):
            for t in named_hits:
                try:
                    timer_manager.cancel_timer(t.id)
                except Exception:
                    pass
            names = ", ".join(f"«{t.name}»" for t in named_hits)
            return f"Остановил таймер {names}."
        if re.search(r'\b(пауз\w*|приостанов\w*)\b', t_clean):
            for t in named_hits:
                try:
                    timer_manager.pause_timer(t.id)
                except Exception:
                    pass
            return f"Поставил таймер «{named_hits[0].name}» на паузу."
        if re.search(r'\b(продолж\w*|возобнов\w*)\b', t_clean):
            for t in named_hits:
                try:
                    timer_manager.unpause_timer(t.id)
                except Exception:
                    pass
            return f"Возобновил таймер «{named_hits[0].name}»."
        return None

    dev_id = _resolve_timer_device_id(hass, user_input.device_id)

    # 1. Status check
    if re.search(r'\b(сколько|осталось|статус|какие|есть\s+ли|проверь|покажи)\b', t_clean):
        active = [t for t in (timer_manager.timers.values() if timer_manager else []) if not t.conversation_command]
        if named_hits:
            lines = []
            for t in named_hits:
                rem = t.seconds_left
                h, r = divmod(rem, 3600)
                m, s = divmod(r, 60)
                st_note = "" if t.is_active else ", на паузе"
                lines.append(f"До конца таймера «{t.name}» {_ostalos_verb(h, m, s)} {_format_duration_ru(h, m, s)}{st_note}")
            return ". ".join(lines) + "."
        if not active:
            return "Активных таймеров сейчас нет."
        if len(active) == 1:
            rem = active[0].seconds_left
            h, r = divmod(rem, 3600)
            m, s = divmod(r, 60)
            label = f" «{active[0].name}»" if active[0].name else ""
            state_note = "" if active[0].is_active else ", на паузе"
            return f"До конца таймера{label} {_ostalos_verb(h, m, s)} {_format_duration_ru(h, m, s)}{state_note}."
        lines = []
        for t in active:
            rem = t.seconds_left
            h, r = divmod(rem, 3600)
            m, s = divmod(r, 60)
            label = t.name or "без названия"
            lines.append(f"{label} — {_format_duration_ru(h, m, s)}")
        return f"Сейчас идут таймеры: {', '.join(lines)}."

    # 2. Cancel / Stop (specific named timer or all timers)
    has_duration_set = bool(re.search(r'\b(?:на|засеки)\s+(?:\d+|одн\w*|дв\w*|тр\w*|четыр\w*|пят\w*|пол\w*)\s*(?:час\w*|ч\b|минут\w*|мин\b|секунд\w*|сек\b)', _replace_ru_numbers(t_clean)))
    if not has_duration_set and re.search(r'\b(отмен\w*|удал\w*|выключ\w*|сброс\w*|останов\w*|убер\w*|стоп)\b', t_clean):
        active = [t for t in (timer_manager.timers.values() if timer_manager else []) if not t.conversation_command]
        if not active:
            return "Таймеры сейчас не запущены."
        if named_hits:
            for t in named_hits:
                try:
                    timer_manager.cancel_timer(t.id)
                except Exception:
                    pass
            names = ", ".join(f"«{t.name}»" for t in named_hits)
            return f"Снял таймер {names}."
        await ha_intent.async_handle(
            hass, DOMAIN, "HassCancelAllTimers", {}, user_input.text, user_input.context, user_input.language or "ru", device_id=dev_id
        )
        return _pick(["Снял таймер.", "Таймер отменил.", "Убрал таймер, готово."])

    # 3. Pause / Resume (specific named timer or fallback to HA intent)
    if re.search(r'\b(пауз\w*|приостанов\w*)\b', t_clean):
        if named_hits:
            for t in named_hits:
                timer_manager.pause_timer(t.id)
            return f"Поставил таймер «{named_hits[0].name}» на паузу."
        try:
            await ha_intent.async_handle(
                hass, DOMAIN, "HassPauseTimer", {}, user_input.text, user_input.context, user_input.language or "ru", device_id=dev_id
            )
            return "Поставил таймер на паузу."
        except Exception:
            return "Нечего ставить на паузу — активных таймеров нет."
    if re.search(r'\b(продолж\w*|возобнов\w*|дальше)\b', t_clean):
        if named_hits:
            for t in named_hits:
                timer_manager.unpause_timer(t.id)
            return f"Возобновил таймер «{named_hits[0].name}»."
        try:
            await ha_intent.async_handle(
                hass, DOMAIN, "HassUnpauseTimer", {}, user_input.text, user_input.context, user_input.language or "ru", device_id=dev_id
            )
            return "Возобновил таймер."
        except Exception:
            return "На паузе сейчас нет таймеров."

    # 4. Start timer — parse duration
    t_num = _replace_ru_numbers(t_clean)
    # Implicit unit counts: "на минуту", "на час", "на секунду"
    t_num = re.sub(r'(?<!\d\s)\b(час|минут[уы]?|секунд[уы]?)\b', lambda m: f"1 {m.group(1)}", t_num)

    hours = 0
    minutes = 0
    seconds = 0

    for m in re.finditer(r'(\d+)\s*(?:час\w*|ч\b)', t_num):
        hours += int(m.group(1))
    for m in re.finditer(r'(\d+)\s*(?:минут\w*|мин\b)', t_num):
        minutes += int(m.group(1))
    for m in re.finditer(r'(\d+)\s*(?:секунд\w*|сек\b)', t_num):
        seconds += int(m.group(1))

    # Fallback if user said "поставь таймер на 5" without unit -> assume minutes
    if hours == 0 and minutes == 0 and seconds == 0:
        m_plain = re.search(r'\b(?:на|засеки)\s+(\d+)\b', t_num)
        if m_plain:
            minutes = int(m_plain.group(1))

    if hours == 0 and minutes == 0 and seconds == 0:
        return "Уточните, на какое время поставить таймер, сэр."

    if not dev_id or not (timer_manager and timer_manager.is_timer_device(dev_id)):
        return "Таймеры не поддерживаются текущим устройством, сэр."

    # Extract optional name ("таймер чай на 4 минуты", "таймер на 5 минут для макарон", "засеки 25 минут духовка")
    name_txt: str | None = None
    stripped = re.sub(r'\b(?:пожалуйста|джарвис|поставь\w*|запусти\w*|включи\w*|установи\w*|сделай|заведи|таймер\w*|засеки)\b', ' ', t_num)
    stripped = re.sub(r'(?:\bна\b\s*)?\d+\s*(?:час\w*|ч\b|минут\w*|мин\b|секунд\w*|сек\b)', ' ', stripped)
    stripped = re.sub(r'^\s*(?:для|на|под)\s+', '', stripped)
    stripped = re.sub(r'\s+(?:на|для|под)$', '', stripped)
    stripped = re.sub(r'\s+', ' ', stripped).strip(" ,.!?«»\"")
    if len(stripped) >= 2 and not re.fullmatch(r'(?:мне|пожалуйста|сэр|на|в)', stripped):
        name_txt = stripped

    slots: dict[str, dict] = {}
    if hours:
        slots["hours"] = {"value": hours}
    if minutes:
        slots["minutes"] = {"value": minutes}
    if seconds:
        slots["seconds"] = {"value": seconds}
    if name_txt:
        slots["name"] = {"value": name_txt}

    await ha_intent.async_handle(
        hass,
        DOMAIN,
        ha_intent.INTENT_START_TIMER,
        slots,
        user_input.text,
        user_input.context,
        user_input.language or "ru",
        device_id=dev_id,
    )
    dur_str = _format_duration_ru(hours, minutes, seconds, accusative=True)
    if name_txt:
        return _pick([f"Засёк {dur_str} на «{name_txt}».", f"Поставил таймер «{name_txt}» на {dur_str}."])
    return _pick([f"Засёк {dur_str}.", f"Поставил на {dur_str}.", f"Таймер на {dur_str}, поехали."])


async def _async_handle_todo_command(hass: HomeAssistant, q_low: str) -> str | None:
    """Handle todo.shopping_list read, add, and remove voice commands."""
    t_clean = q_low.strip(" .!?")
    has_list_ctx = bool(re.search(r'\b(спис\w*\s+покуп\w*|покуп\w+|список\s+дел)\b', t_clean))
    has_buy_add = bool(re.search(r'\b(надо\s+купить|нужно\s+купить|добав\w*\s+.+\s+купить)\b', t_clean))

    if not (has_list_ctx or has_buy_add):
        return None
    # Ignore general shopping questions like "где купить телефон"
    if re.search(r'\b(где|почем|почём|сколько\s+стоит|какой\s+лучше)\b', t_clean):
        return None

    todo_eid = "todo.shopping_list"
    if hass.states.get(todo_eid) is None:
        return "Список покупок в Home Assistant не найден, сэр."

    # 1. Read list
    if re.search(r'\b(что\s+в|что\s+у\s+нас|прочита\w*|покаж\w*|озвуч\w*|какие\s+покуп\w*|весь\s+список)\b', t_clean):
        res = await hass.services.async_call(
            "todo",
            "get_items",
            {"entity_id": todo_eid, "status": "needs_action"},
            blocking=True,
            return_response=True,
        )
        items = [it.get("summary", "").strip() for it in (res or {}).get(todo_eid, {}).get("items", []) if it.get("summary")]
        if not items:
            return "Список покупок сейчас пуст."
        if len(items) == 1:
            return f"В покупках пока только {items[0]}."
        return f"В списке покупок сейчас: {format_list_ru(items)}."

    # 2. Clear entire shopping list ("всё купил", "очисти список покупок")
    if re.search(r'\b(очист\w*|удал\w*\s+вс[её]|убер\w*\s+вс[её]|вс[её]\s+купил\w*)\b', t_clean) and has_list_ctx:
        res = await hass.services.async_call(
            "todo",
            "get_items",
            {"entity_id": todo_eid, "status": "needs_action"},
            blocking=True,
            return_response=True,
        )
        existing = [it.get("summary", "").strip() for it in (res or {}).get(todo_eid, {}).get("items", []) if it.get("summary")]
        if not existing:
            return "Список покупок и так пуст."
        for item_name in existing:
            try:
                await hass.services.async_call("todo", "remove_item", {"entity_id": todo_eid, "item": item_name}, blocking=True)
            except Exception as e:
                _LOGGER.warning("todo.remove_item failed for %s: %s", item_name, e)
        return f"Очистил список покупок ({len(existing)} позиций)."

    # 3. Remove or Add item(s)
    is_remove = bool(re.search(r'\b(удал\w*|убер\w*|вычеркн\w*|отмет\w*|уже\s+купил\w*)\b', t_clean))
    is_add = bool(re.search(r'\b(добав\w*|запиш\w*|внес\w*|полож\w*|допиш\w*|надо\s+купить|нужно\s+купить)\b', t_clean))
    if not (is_remove or is_add):
        return None

    cleaned = t_clean
    cleaned = re.sub(r'\b(пожалуйста|джарвис)\b', ' ', cleaned)
    cleaned = re.sub(r'\b(добавь\w*|запиши\w*|внеси\w*|положи\w*|допиши\w*|удали\w*|убери\w*|вычеркни\w*|отметь\w*|надо\s+купить|нужно\s+купить)\b', ' ', cleaned)
    cleaned = re.sub(r'\b(в|из|к)?\s*(?:мой\s+)?(?:список|списка|списке)\s+(?:покупок|дел)\b', ' ', cleaned)
    cleaned = re.sub(r'\b(в|из)\s+покупки\b', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(" ,.")

    if not cleaned:
        return "Уточните, что именно нужно изменить в списке покупок, сэр."

    items = [p.strip(" ,.") for p in re.split(r'\s*,\s*|\s+и\s+', cleaned) if p.strip(" ,.")]
    if not items:
        return None

    if is_remove:
        res = await hass.services.async_call(
            "todo",
            "get_items",
            {"entity_id": todo_eid, "status": "needs_action"},
            blocking=True,
            return_response=True,
        )
        existing = [it.get("summary", "").strip() for it in (res or {}).get(todo_eid, {}).get("items", []) if it.get("summary")]
        removed = []
        for target in items:
            matched = next((ex for ex in existing if target in ex.lower() or ex.lower() in target), None)
            if matched:
                try:
                    await hass.services.async_call("todo", "remove_item", {"entity_id": todo_eid, "item": matched}, blocking=True)
                    removed.append(matched)
                except Exception as e:
                    _LOGGER.warning("todo.remove_item failed for %s: %s", matched, e)
        if not removed:
            return f"Не нашёл «{cleaned}» в списке покупок."
        return f"Убрал из покупок: {format_list_ru(removed)}."

    for it in items:
        await hass.services.async_call("todo", "add_item", {"entity_id": todo_eid, "item": it}, blocking=True)
    return _pick([f"Записал в покупки: {format_list_ru(items)}.", f"Добавил: {format_list_ru(items)}."])


async def _async_handle_script_or_scene_command(hass: HomeAssistant, q_low: str) -> str | None:
    """Execute user-defined Home Assistant scripts (script.*) and scenes (scene.*) by name."""
    t_clean = q_low.strip(" .!?")
    explicit_trigger = bool(re.search(r'\b(сценари\w*|скрипт\w*|сцен[уаы]\w*|режим\w*)\b', t_clean))

    candidates = []
    for st in hass.states.async_all():
        eid = st.entity_id
        if eid == "script.search_internet":
            continue
        if not (eid.startswith("script.") or eid.startswith("scene.")):
            continue
        fn = (st.attributes.get("friendly_name") or "").strip()
        if not fn:
            continue
        candidates.append((eid, fn, eid.split(".")[0]))

    if not candidates:
        return None

    q_norm = re.sub(r'\b(пожалуйста|джарвис|включи|запусти|активируй|выполни|сценарий|скрипт|сцену|режим)\b', ' ', t_clean)
    q_norm = re.sub(r'\s+', ' ', q_norm).strip()
    if not q_norm:
        return None

    best_match = None
    best_score = 0.0
    q_words = set(re.findall(r'[а-яёa-z0-9]+', q_norm))

    for eid, fn, dom in candidates:
        fn_low = fn.lower()
        fn_words = set(re.findall(r'[а-яёa-z0-9]+', fn_low))
        if not fn_words:
            continue
        if q_norm == fn_low or fn_low in q_norm:
            score = 1.0 + len(fn_words) * 0.1
        elif fn_words.issubset(q_words):
            score = 0.9 + len(fn_words) * 0.05
        elif explicit_trigger and (q_words & fn_words):
            score = len(q_words & fn_words) / max(len(fn_words), len(q_words))
        else:
            score = 0.0
        if score > best_score:
            best_score = score
            best_match = (eid, fn, dom)

    if best_match and best_score >= 0.6:
        eid, fn, dom = best_match
        await hass.services.async_call(dom, "turn_on", {"entity_id": eid}, blocking=True)
        return f"Сценарий «{fn}» выполнен, сэр."

    return None


def _resolve_target_media_player(hass: HomeAssistant, q_low: str, device_id: str | None) -> tuple[str | None, str | None]:
    """Find (target_media_player_eid, area_prep) from query room or active speaker."""
    area_name, area_prep, area_eids = _detect_area_from_query(hass, q_low)
    if area_name and area_eids:
        for eid in sorted(area_eids):
            if eid.startswith("media_player.") and hass.states.get(eid) is not None:
                return eid, area_prep

    if re.search(r'\b(тв|телевизор\w*|приставк\w*)\b', q_low):
        if hass.states.get("media_player.tv_pristavka_mi_tv_stick") is not None:
            return "media_player.tv_pristavka_mi_tv_stick", "на ТВ-приставке"

    ent_reg = er.async_get(hass)
    if device_id:
        for entry in er.async_entries_for_device(ent_reg, device_id):
            if entry.disabled_by is None and entry.domain == "media_player":
                return entry.entity_id, None

    if hass.states.get("media_player.dzharvis_kolonka_test_kolonka") is not None:
        return "media_player.dzharvis_kolonka_test_kolonka", None

    for st in hass.states.async_all("media_player"):
        if st.state in ("playing", "paused", "buffering"):
            return st.entity_id, None
    all_mp = hass.states.async_all("media_player")
    return (all_mp[0].entity_id, None) if all_mp else (None, None)


def _find_mass_player_for(hass: HomeAssistant, target_eid: str | None) -> str | None:
    """Find corresponding Music Assistant media_player entity if integration is active."""
    if not hass.services.has_service("music_assistant", "play_media"):
        return None
    ent_reg = er.async_get(hass)
    target_name = ""
    if target_eid and (st := hass.states.get(target_eid)):
        target_name = (st.attributes.get("friendly_name") or "").lower()

    mass_players = []
    for st in hass.states.async_all("media_player"):
        if st.state in ("unavailable", "unknown"):
            continue
        reg_e = ent_reg.async_get(st.entity_id)
        if reg_e and reg_e.platform == "music_assistant":
            mass_players.append(st)
    if not mass_players:
        return None
    if target_name:
        for mp in mass_players:
            fn = (mp.attributes.get("friendly_name") or "").lower()
            if fn and (fn in target_name or target_name in fn or ("колонка" in fn and "колонка" in target_name)):
                return mp.entity_id
        return None
    return mass_players[0].entity_id


async def _async_handle_media_command(
    hass: HomeAssistant,
    q_low: str,
    device_id: str | None,
) -> str | None:
    """Handle Stage 3 music, radio, ambient sounds, and playback controls."""
    t_clean = q_low.strip(" .!?")
    # Never start playback on hypothetical/conditional questions ("если мы включим музыку, он может синхронизироваться?")
    is_music_info_q = bool(
        re.search(
            r"\b(что\s+(?:сейчас|тут|это)\s+(?:играет|за\s+(?:трек|песн\w*))|какой\s+(?:трек|песн\w*)|какая\s+песн\w*|кто\s+по[её]т|как\s+называется)\b",
            t_clean,
        )
    )
    if not is_music_info_q and (
        re.search(r"\bесли\b.*\b(?:включ\w*|постав\w*|запуст\w*)\b", t_clean)
        or (
            q_low.rstrip().endswith("?")
            and re.search(
                r"\b(может\s+(?:ли|он)|сможет\s+ли|умеет\s+ли|можно\s+ли|синхрониз\w*|в\s+такт|как\s+(?:это|он))\b",
                t_clean,
            )
        )
    ):
        return None

    # 0. Save current playing track (or last Shazam track) into Jarvis memory
    if re.search(r'\b(запомн\w*|сохран\w*|добавь\s+в\s+(?:избранн\w*|памят\w*))\s+(?:этот\s+|текущ\w*\s+)?(?:трек|песн\w*|композиц\w*|исполнител\w*|станци\w*|радио)\b', t_clean):
        playing = _get_active_music_players(hass, valid_states=("playing", "paused"))
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        if not playing and not (isinstance(yt_st, dict) and yt_st.get("active") and isinstance(yt_st.get("track"), dict)):
            last_rec = await _fetch_jarvis_brain_json("/media/last_recognized")
            rec_track = (last_rec or {}).get("track") if isinstance(last_rec, dict) else None
            if isinstance(rec_track, dict) and rec_track.get("label"):
                lbl = str(rec_track["label"])
                await _post_jarvis_json(JARVIS_BRAIN_URL, "/memories/add", {"fact": f"Понравившийся трек (Shazam): {lbl}", "tags": "music"})
                return f"Запомнил распознанный трек: {lbl}."
            return "Сейчас ничего не играет, нечего запоминать."
        title = ""
        artist = None
        if playing:
            playing.sort(
                key=lambda s: (
                    0 if s.attributes.get("media_title") else 1,
                    0 if s.attributes.get("media_artist") else 1,
                    0 if s.state == "playing" else 1,
                )
            )
            s = playing[0]
            title = str(s.attributes.get("media_title") or s.attributes.get("app_name") or "")
            artist = s.attributes.get("media_artist")
        if (not title or title.startswith("http") or "/media/yt/" in title) and isinstance(yt_st, dict) and yt_st.get("active"):
            tr = yt_st.get("track") or {}
            title = str(tr.get("title") or "")
            artist = tr.get("artist") or artist
        if not title:
            return "Не вижу названия текущего трека."
        if artist and str(artist).strip().lower() not in ("[unknown]", "unknown", "none"):
            label = f"{artist} — {title}"
        else:
            label = str(title)
        await _post_jarvis_json(JARVIS_BRAIN_URL, "/memories/add", {"fact": f"Понравившийся трек: {label}", "tags": "music"})
        await _post_jarvis_json(JARVIS_BRAIN_URL, "/api/media/control", {"action": "like"}, timeout_sec=3.0)
        return f"Запомнил трек: {label}."

    # 1. What is currently playing? (If HA player is idle, let music_recognition skill listen via mic!)
    if re.search(r'\b(что\s+(?:сейчас\s+)?играет|какая\s+(?:песня|музыка|станция|радио)|кто\s+по[её]т)\b', t_clean):
        playing = _get_active_music_players(hass, valid_states=("playing", "paused"))
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        if playing:
            playing.sort(
                key=lambda s: (
                    0 if s.attributes.get("media_title") else 1,
                    0 if s.attributes.get("media_artist") else 1,
                    0 if s.state == "playing" else 1,
                )
            )
            s = playing[0]
            title = s.attributes.get("media_title") or s.attributes.get("app_name") or "медиапоток"
            artist = s.attributes.get("media_artist")
            if (not s.attributes.get("media_title") or str(title).startswith("http") or "/media/yt/" in str(title)) and isinstance(yt_st, dict) and yt_st.get("active"):
                tr = yt_st.get("track") or {}
                if tr.get("title"):
                    title = tr["title"]
                    artist = tr.get("artist") or artist
            if artist and str(artist).strip().lower() not in ("[unknown]", "unknown", "none"):
                return f"Сейчас играет {artist} — {title}."
            return f"Сейчас играет {title}."
        if isinstance(yt_st, dict) and yt_st.get("active") and not yt_st.get("paused"):
            tr = yt_st.get("track") or {}
            if tr.get("title"):
                return f"Сейчас играет {tr['artist']} — {tr['title']}." if tr.get("artist") else f"Сейчас играет {tr['title']}."

    # 2. Transport controls (pause, resume, next, prev, stop)
    is_media_ctx = bool(re.search(r'\b(музык\w*|радио|трек\w*|песн\w*|воспроизведен\w*|плеер\w*|исполнител\w*|артист\w*)\b', t_clean))
    if re.fullmatch(r'пауза', t_clean) or (re.search(r'\b(пауз\w*|приостанов\w*)\b', t_clean) and (is_media_ctx or "таймер" not in t_clean)):
        active = [s.entity_id for s in _get_active_music_players(hass, valid_states=("playing",))]
        mp_eid = active[0] if active else _resolve_target_media_player(hass, t_clean, device_id)[0]
        if not mp_eid:
            return "Не вижу активного плеера."
        await _post_jarvis_json(JARVIS_BRAIN_URL, "/media/yt/pause", {}, timeout_sec=2.0)
        await hass.services.async_call("media_player", "media_pause", {"entity_id": mp_eid}, blocking=True)
        return _pick(["Поставил на паузу.", "Пауза."])

    if re.search(r'\b(продолж\w*|играй\s+дальше|сними\s+с\s+пауз\w*)\b', t_clean) and "таймер" not in t_clean:
        sat_eid_res, _ = _resolve_satellite_and_player(hass, device_id)
        paused_players = [s.entity_id for s in _get_active_music_players(hass, valid_states=("paused",))]
        mp_eid = paused_players[0] if paused_players else _resolve_target_media_player(hass, t_clean, device_id)[0]
        if not mp_eid:
            return "Плеер не найден."
        if paused_players:
            await _post_jarvis_json(
                JARVIS_BRAIN_URL,
                "/media/yt/resume",
                {"entity_id": mp_eid, "defer_after_tts": False, "satellite_entity_id": sat_eid_res},
                timeout_sec=5.0,
            )
            await hass.services.async_call("media_player", "media_play", {"entity_id": mp_eid}, blocking=True)
            return _pick(["Продолжаем.", "Включил обратно."])
        res = await _post_jarvis_json(
            JARVIS_BRAIN_URL,
            "/media/yt/resume",
            {"entity_id": mp_eid, "defer_after_tts": True, "satellite_entity_id": sat_eid_res},
            timeout_sec=12.0,
        )
        if isinstance(res, dict) and res.get("ok"):
            return str(res.get("speech") or "Продолжаю.")
        return str((res or {}).get("speech") or "Сейчас нечего продолжать — включите трек или радио.")

    _is_next_explicit = bool(
        re.search(r'\b(следующ\w*\s+(?:трек|песн\w*|композиц\w*)|переключи\s+(?:трек|песн\w*)|дальше\s+трек|скипн\w*)\b', t_clean)
        or re.fullmatch(r'следующий|следующая|скип', t_clean)
    )
    _is_next_short = bool(re.fullmatch(r'дальше|впер[её]д|пропусти|пропустить', t_clean))
    if _is_next_explicit or _is_next_short:
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        yt_on = bool(isinstance(yt_st, dict) and yt_st.get("active"))
        active = [s.entity_id for s in _get_active_music_players(hass, valid_states=("playing", "paused", "buffering"))]
        if _is_next_explicit or yt_on or active:
            if yt_on:
                res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/media/yt/next", {}, timeout_sec=25.0)
                if isinstance(res, dict) and res.get("ok"):
                    return ""
                if isinstance(res, dict) and res.get("speech"):
                    return str(res["speech"])
                return ""
            mp_eid = active[0] if active else _resolve_target_media_player(hass, t_clean, device_id)[0]
            if not mp_eid:
                return "Не вижу активного плеера."
            st_mp = hass.states.get(mp_eid)
            feats = int((st_mp.attributes.get("supported_features") or 0)) if st_mp else 0
            if feats & 32:
                try:
                    await hass.services.async_call("media_player", "media_next_track", {"entity_id": mp_eid}, blocking=True)
                except Exception as e:
                    _LOGGER.warning("media_next_track failed on %s: %s", mp_eid, e)
            return ""

    if re.search(r'\b(сначала|заново|в\s+начало|с\s+начала)\b', t_clean):
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        yt_on = bool(isinstance(yt_st, dict) and yt_st.get("active"))
        active = [s.entity_id for s in _get_active_music_players(hass, valid_states=("playing", "paused", "buffering"))]
        if is_media_ctx or yt_on or active:
            if yt_on:
                res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/media/yt/restart", {}, timeout_sec=25.0)
                if isinstance(res, dict) and res.get("ok"):
                    return ""
                if isinstance(res, dict) and res.get("speech"):
                    return str(res["speech"])
                return ""
            mp_eid = active[0] if active else _resolve_target_media_player(hass, t_clean, device_id)[0]
            if mp_eid:
                st_mp = hass.states.get(mp_eid)
                feats = int((st_mp.attributes.get("supported_features") or 0)) if st_mp else 0
                if feats & 2:
                    try:
                        await hass.services.async_call("media_player", "media_seek", {"entity_id": mp_eid, "seek_position": 0}, blocking=True)
                    except Exception as e:
                        _LOGGER.warning("media_seek failed on %s: %s", mp_eid, e)
            return ""

    _is_prev_explicit = bool(re.search(r'\b(предыдущ\w*\s+(?:трек|песн\w*|композиц\w*)|верни\s+предыдущ\w*)\b', t_clean))
    _is_prev_short = bool(re.fullmatch(r'назад|предыдущий|предыдущая', t_clean))
    if _is_prev_explicit or _is_prev_short:
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        yt_on = bool(isinstance(yt_st, dict) and yt_st.get("active"))
        active = [s.entity_id for s in _get_active_music_players(hass, valid_states=("playing", "paused", "buffering"))]
        if _is_prev_explicit or yt_on or active:
            if yt_on:
                res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/media/yt/prev", {}, timeout_sec=25.0)
                if isinstance(res, dict) and res.get("ok"):
                    return ""
                if isinstance(res, dict) and res.get("speech"):
                    return str(res["speech"])
                return ""
            mp_eid = active[0] if active else _resolve_target_media_player(hass, t_clean, device_id)[0]
            if not mp_eid:
                return "Не вижу активного плеера."
            st_mp = hass.states.get(mp_eid)
            feats = int((st_mp.attributes.get("supported_features") or 0)) if st_mp else 0
            if feats & 16:
                try:
                    await hass.services.async_call("media_player", "media_previous_track", {"entity_id": mp_eid}, blocking=True)
                except Exception as e:
                    _LOGGER.warning("media_previous_track failed on %s: %s", mp_eid, e)
            return ""

    is_standalone_stop = _is_stop_phrase_ha(t_clean)
    active_media_list = _get_active_music_players(hass, valid_states=("playing", "paused", "buffering"))
    has_active_media = bool(active_media_list)
    yt_active_stop = False
    if is_standalone_stop and not has_active_media:
        yt_st = await _fetch_jarvis_brain_json("/media/yt/status")
        yt_active_stop = bool(isinstance(yt_st, dict) and yt_st.get("active"))
    if (is_media_ctx or (is_standalone_stop and (has_active_media or yt_active_stop))) and re.search(r'\b(выключ\w*|выруб\w*|останов\w*|стоп\w*|отключ\w*|убер\w*|заглуш\w*|прекрат\w*|хватит|отбой|тихо|замолчи\w*)\b', t_clean):
        active = [s.entity_id for s in active_media_list]
        fallback_mp = _resolve_target_media_player(hass, t_clean, device_id)[0]
        targets = active if active else ([fallback_mp] if fallback_mp else [])
        await _post_jarvis_json(
            JARVIS_BRAIN_URL,
            "/media/yt/stop",
            {"stop_player": True, "entity_id": targets[0] if targets else fallback_mp},
            timeout_sec=2.5,
        )
        for eid in targets:
            await hass.services.async_call("media_player", "media_stop", {"entity_id": eid}, blocking=True)
        if is_standalone_stop:
            return ""
        return _pick(["Выключил.", "Остановил музыку.", "Хорошо, тишина."])

    # 3. Play ambient / radio / podcast / music / artist
    t_media = re.sub(
        r'\bрадио(?!станц|волн|актив|управ|при[её]м|передач|связ|точк)([а-яёa-z]{3,})\b',
        r'радио \1',
        t_clean,
    )
    is_play_cmd = bool(re.search(r'\b(включ\w*|постав\w*|запуст\w*|сыгра\w*|вруб\w*)\b', t_media))
    has_known_artist = any(pat.search(t_media) for pat, _ in _KNOWN_ARTIST_ALIASES_HA)
    has_audio_type = bool(
        re.search(r'\b(музык\w*|радио(?:станц\w*)?|radio|record|подкаст\w*|трек\w*|песн\w*|исполнител\w*|артист\w*|групп\w*|альбом\w*|дидже\w*|плейлист\w*|подборк\w*|ремикс\w*|что\s+(?:ты\s+)?(?:только\s+что\s+)?распознал\w*|шум\s+дожд\w*|шум\s+океан\w*|звуки\s+природ\w*|волн\w*|дожд\w*|европ\w+\s+плюс|монте[\s\-]?карло|дорожн\w+\s+радио|наше\s+радио|русское\s+радио|хит\s+фм|ретро\s+фм)\b', t_media)
        or (re.search(r'\b(рекорд|энерджи|шансон|наше\s+радио|дфм|максимум)\b', t_media) and re.search(r'\b(колонк\w*|радио|фон|станц\w*|эфир)\b', t_media))
        or re.fullmatch(r'(?:пожалуйста\s+|джарвис\s+)?(?:включ\w*|постав\w*|запуст\w*|сыгра\w*|вруб\w*)\s+(?:радио\s+)?(?:рекорд|record|европу?\s*плюс|шансон|энерджи|наше\s+радио|дфм|dfm|монте\s*карло|максимум|ретро\s*фм|хит\s*фм)', t_media)
    )
    if not (is_play_cmd and (has_audio_type or has_known_artist)):
        return None
    t_clean = t_media

    sat_eid_media, _ = _resolve_satellite_and_player(hass, device_id)
    mp_eid, area_prep = _resolve_target_media_player(hass, t_clean, device_id)
    if not mp_eid:
        return "Сейчас не вижу свободного плеера."

    # Built-in instant ambient tracks via Music Assistant or jarvis-brain/HA local fallback
    mass_eid = _find_mass_player_for(hass, mp_eid)
    if re.search(r'\b(дожд\w*|гроз\w*)\b', t_clean):
        if mass_eid:
            try:
                await hass.services.async_call("music_assistant", "play_media", {"entity_id": mass_eid, "media_id": "Шум дождя"}, blocking=True)
                return _pick(["Включаю шум дождя.", "Хорошо, ставлю дождь."])
            except Exception:
                pass
        await hass.services.async_call(
            "media_player",
            "play_media",
            {"entity_id": mp_eid, "media_content_id": f"{JARVIS_BRAIN_URL}/media/rain.wav", "media_content_type": "music"},
            blocking=True,
        )
        return _pick(["Включаю шум дождя.", "Хорошо, ставлю дождь."])

    if re.search(r'\b(океан\w*|мор(?:е|я|ю|ем|ск\w*)|волн\w*|природ\w*)\b', t_clean):
        if mass_eid:
            try:
                await hass.services.async_call("music_assistant", "play_media", {"entity_id": mass_eid, "media_id": "Шум океана"}, blocking=True)
                return _pick(["Включаю шум океана.", "Ставлю звуки океана."])
            except Exception:
                pass
        await hass.services.async_call(
            "media_player",
            "play_media",
            {"entity_id": mp_eid, "media_content_id": f"{JARVIS_BRAIN_URL}/media/ocean.wav", "media_content_type": "music"},
            blocking=True,
        )
        return _pick(["Включаю шум океана.", "Ставлю звуки океана."])

    # 3a. Play liked tracks via free YouTube Music
    if re.search(r'\b(?:любим\w*\s+(?:трек\w*|песн\w*|музык\w*)|что\s+мне\s+нравится|избранн\w*)\b', t_clean):
        liked_res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/api/media/control", {"action": "play_liked"}, timeout_sec=25.0)
        if isinstance(liked_res, dict) and liked_res.get("speech"):
            return str(liked_res["speech"])
        return "Не удалось включить любимые треки."

    # 3b. Play last Shazam-recognized track ("включи этот трек", "поставь эту песню")
    if re.search(r'\b(эт[уот]т?\s+(?:трек|песн\w*|композиц\w*)|что\s+(?:ты\s+)?(?:только\s+что\s+)?распознал\w*)\b', t_clean):
        last_rec = await _fetch_jarvis_brain_json("/media/last_recognized")
        rec_track = (last_rec or {}).get("track") if isinstance(last_rec, dict) else None
        if isinstance(rec_track, dict) and (rec_track.get("label") or rec_track.get("title")):
            rec_label = str(rec_track.get("label") or rec_track.get("title")).strip()
            yt_res = await _post_jarvis_json(
                JARVIS_BRAIN_URL,
                "/media/yt/play",
                {"query": rec_label, "entity_id": mp_eid, "defer_after_tts": True, "satellite_entity_id": sat_eid_media},
                timeout_sec=25.0,
            )
            if isinstance(yt_res, dict) and yt_res.get("ok"):
                return str(yt_res.get("speech") or f"Включаю распознанный трек: {rec_label}.")
            if mass_eid:
                try:
                    await hass.services.async_call("music_assistant", "play_media", {"entity_id": mass_eid, "media_id": rec_label}, blocking=True)
                    return f"Включаю распознанный трек: {rec_label}."
                except Exception as e:
                    _LOGGER.warning("music_assistant.play_media error for Shazam track %r: %s", rec_label, e)
            return f"Не удалось запустить распознанный трек — {rec_label}."
        return "Я ещё не распознавал трек, чтобы включить его."

    # Extract media query: take text strictly after the last play verb so conversational prefixes
    # like "всё хорошо, включи алленфила" don't pollute YouTube Music search!
    is_radio = bool("радио" in t_clean or re.search(r'\b(европ\w*\s+плюс|монте[\s\-]?карло|дорожн\w*|хит\s+фм|ретро\s+фм|радио\s*7|шансон|дфм|рекорд)\b', t_clean))
    is_podcast = "подкаст" in t_clean
    media_src = t_clean
    m_verbs = list(re.finditer(r'\b(?:включи\w*|вруб\w*|поставь\w*|запусти\w*|сыграй\w*)\b', t_clean))
    if m_verbs:
        tail = t_clean[m_verbs[-1].end():].strip(" ,.!?:;")
        if len(tail) >= 2:
            media_src = tail
    media_q = re.sub(
        r'\b(пожалуйста|джарвис|хорошо|ладно|окей|ок|ага|угу|супер|отлично|давай|тогда|лучше|сейчас|вс[её]|'
        r'включи\w*|вруб\w*|поставь\w*|запусти\w*|сыграй\w*|музык\w*|радио\w*|подкаст\w*|трек\w*|песн\w*|'
        r'исполнител\w*|артист\w*|групп\w*|альбом\w*|дидже\w*|плейлист\w*|подборк\w*)\b',
        ' ',
        media_src,
    )
    if area_prep:
        media_q = re.sub(rf'\b{re.escape(area_prep)}\b', ' ', media_q)
    media_q = re.sub(r'\s+', ' ', media_q).strip(" ,.!?")

    media_q = _normalize_music_artist_query(media_q)

    # Free YouTube Music for general music, tracks, and artists
    if not is_radio and not is_podcast:
        yt_res = await _post_jarvis_json(
            JARVIS_BRAIN_URL,
            "/media/yt/play",
            {"query": media_q, "entity_id": mp_eid, "defer_after_tts": True, "satellite_entity_id": sat_eid_media},
            timeout_sec=28.0,
        )
        if isinstance(yt_res, dict) and yt_res.get("ok"):
            loc_str = f" {area_prep}" if area_prep else ""
            base_speech = str(yt_res.get("speech") or f"Включаю «{media_q}».")
            return f"{base_speech[:-1]}{loc_str}." if loc_str and base_speech.endswith(".") else f"{base_speech}{loc_str}"
        if not mass_eid and isinstance(yt_res, dict) and yt_res.get("speech"):
            return str(yt_res["speech"])

    # Direct Radio stream engine in jarvis-brain (transcoded HTTP MP3 for reliable ESP32 playback)
    if is_radio:
        rad_q = media_q or "Радио Рекорд"
        rad_res = await _post_jarvis_json(
            JARVIS_BRAIN_URL,
            "/media/radio/play",
            {"query": rad_q, "entity_id": mp_eid, "defer_after_tts": True, "satellite_entity_id": sat_eid_media},
            timeout_sec=12.0,
        )
        if isinstance(rad_res, dict) and rad_res.get("ok"):
            loc_str = f" {area_prep}" if area_prep else ""
            base_speech = str(rad_res.get("speech") or f"Включаю радио «{rad_q}».")
            return f"{base_speech[:-1]}{loc_str}." if loc_str and base_speech.endswith(".") else f"{base_speech}{loc_str}"

    if mass_eid:
        if not media_q:
            media_q = "Europa Plus" if is_radio else ("Технологии" if is_podcast else "Шум дождя")
        svc_data: dict = {"entity_id": mass_eid, "media_id": media_q}
        if is_radio:
            svc_data["media_type"] = "radio"
        elif is_podcast:
            svc_data["media_type"] = "podcast"
        try:
            await hass.services.async_call("music_assistant", "play_media", svc_data, blocking=True)
            loc_str = f" {area_prep}" if area_prep else ""
            kind_lbl = " радио" if is_radio else (" подкаст" if is_podcast else "")
            return f"Включаю{kind_lbl} «{media_q}»{loc_str}."
        except Exception as e:
            _LOGGER.warning("music_assistant.play_media error for %r: %s", media_q, e)

    return "Не удалось найти или запустить этот запрос, сэр."


async def _async_handle_intercom_command(
    hass: HomeAssistant,
    norm_text: str,
    q_low: str,
) -> str | None:
    """Handle room-targeted intercom and house-wide voice announcements."""
    m = re.match(
        r'^(?:пожалуйста\s+|джарвис\s+)?(?:переда[йть]|скажи|объяви|оповести|крикни|интерком)\b(.*)$',
        q_low.strip(),
    )
    if not m:
        return None

    is_explicit_intercom = q_low.strip().startswith(("передай", "объяви", "оповести", "интерком"))
    area_name, area_prep, area_eids = _detect_area_from_query(hass, q_low)
    is_broadcast = bool(re.search(r'\b(всем|везде|по\s+вс[её]му\s+дому|во\s+всех\s+комнатах)\b', q_low))

    if not is_explicit_intercom and not area_name and not is_broadcast:
        return None

    msg = norm_text.strip()
    msg = re.sub(r'^(?:пожалуйста\s+|джарвис\s+)?(?:переда[йть]|скажи|объяви|оповести|крикни|интерком)\b', '', msg, flags=re.IGNORECASE).strip()
    if area_prep:
        msg = re.sub(rf'\b{re.escape(area_prep)}\b', '', msg, flags=re.IGNORECASE).strip()
    msg = re.sub(r'\b(всем|везде|по\s+вс[её]му\s+дому|во\s+всех\s+комнатах)\b', '', msg, flags=re.IGNORECASE).strip()
    msg = re.sub(r'^(?:[:,—-]\s*|что\s+)', '', msg, flags=re.IGNORECASE).strip()
    if len(msg) < 2:
        return "Уточните, что именно нужно объявить, сэр."

    sat_targets: list[str] = []
    mp_targets: list[str] = []

    if is_broadcast or not area_name:
        sat_targets = [s.entity_id for s in hass.states.async_all("assist_satellite") if s.state != "unavailable"]
        if not sat_targets:
            mp_targets = [s.entity_id for s in hass.states.async_all("media_player") if s.state != "unavailable"]
    else:
        for eid in sorted(area_eids):
            st = hass.states.get(eid)
            if not st or st.state == "unavailable":
                continue
            if eid.startswith("assist_satellite."):
                sat_targets.append(eid)
            elif eid.startswith("media_player."):
                mp_targets.append(eid)

    sent = False
    for sat in sat_targets:
        await hass.services.async_call(
            "assist_satellite",
            "announce",
            {"entity_id": sat, "message": f"Объявление: {msg}"},
            blocking=False,
        )
        sent = True

    if not sat_targets and mp_targets:
        tts_eid = "tts.piper" if hass.states.get("tts.piper") else None
        if tts_eid:
            for mp in mp_targets:
                await hass.services.async_call(
                    "tts",
                    "speak",
                    {"entity_id": tts_eid, "media_player_entity_id": mp, "message": f"Объявление: {msg}"},
                    blocking=False,
                )
                sent = True

    if not sent:
        loc_note = f" {area_prep}" if area_prep else ""
        return f"Подходящих колонок{loc_note} для объявления не найдено, сэр."

    if area_prep:
        return f"Передал {area_prep}: {msg}, сэр."
    return f"Объявление передано: {msg}, сэр."


JARVIS_BRAIN_URL = "http://192.168.1.141:8787"
_LAST_CONV_TS: dict[str, float] = {}


def _resolve_satellite_and_player(hass: HomeAssistant, device_id: str | None) -> tuple[str | None, str | None]:
    """Resolve assist_satellite and media_player entities for the speaking device."""
    ent_reg = er.async_get(hass)
    sat_eid: str | None = None
    mp_eid: str | None = None
    if device_id:
        for entry in er.async_entries_for_device(ent_reg, device_id):
            if entry.disabled_by is not None:
                continue
            if entry.domain == "assist_satellite" and sat_eid is None:
                sat_eid = entry.entity_id
            elif entry.domain == "media_player" and mp_eid is None:
                mp_eid = entry.entity_id
    if sat_eid is None:
        for st in hass.states.async_all("assist_satellite"):
            sat_eid = st.entity_id
            break
    if mp_eid is None:
        mp_eid, _ = _find_speaker_entities(hass, device_id)
    return sat_eid, mp_eid


_WHISPER_RESTORE_TASKS: dict[str, asyncio.Task] = {}
_WHISPER_SAVED_VOL: dict[str, float] = {}


async def _apply_whisper_volume_once(
    hass: HomeAssistant, mp_eid: str | None, sat_eid: str | None, target_vol: float = 0.15
) -> None:
    """Temporarily lower speaker volume for explicit whisper/night reply and restore cleanly after speech ends."""
    if not mp_eid:
        return
    old_task = _WHISPER_RESTORE_TASKS.pop(mp_eid, None)
    if old_task and not old_task.done():
        old_task.cancel()

    st = hass.states.get(mp_eid)
    if not st or st.attributes.get("volume_level") is None:
        return
    cur_vol = float(st.attributes["volume_level"])
    if mp_eid not in _WHISPER_SAVED_VOL and cur_vol > target_vol + 0.04:
        _WHISPER_SAVED_VOL[mp_eid] = cur_vol
    prev_vol = _WHISPER_SAVED_VOL.get(mp_eid)
    if prev_vol is None or cur_vol <= target_vol + 0.04 and mp_eid not in _WHISPER_SAVED_VOL:
        return
    try:
        if cur_vol > target_vol + 0.04:
            await hass.services.async_call(
                "media_player",
                "volume_set",
                {"entity_id": mp_eid, "volume_level": target_vol},
                blocking=True,
            )
    except Exception as e:
        _LOGGER.warning("Whisper duck failed: %s", e)
        return

    async def _restore_later() -> None:
        try:
            saw_responding = False
            idle_streak = 0
            for _ in range(40):  # up to ~20s
                await asyncio.sleep(0.5)
                if sat_eid and (sst := hass.states.get(sat_eid)):
                    if sst.state == "responding":
                        saw_responding = True
                        idle_streak = 0
                    elif saw_responding and sst.state == "idle":
                        idle_streak += 1
                        if idle_streak >= 2:
                            break
        except asyncio.CancelledError:
            return
        try:
            restore_to = _WHISPER_SAVED_VOL.pop(mp_eid, prev_vol)
            await hass.services.async_call(
                "media_player",
                "volume_set",
                {"entity_id": mp_eid, "volume_level": restore_to},
                blocking=False,
            )
        except Exception:
            pass

    _WHISPER_RESTORE_TASKS[mp_eid] = hass.async_create_task(_restore_later())


async def _query_jarvis_brain(payload: dict) -> dict | None:
    """Query the external jarvis-brain service on VM200 with dynamic timeout for skill/SSH execution."""
    txt_low = str(payload.get("text", "")).lower()
    is_slow_op = bool(re.search(
        r'\b(навык\w*|научис\w*|скилл\w*|умени\w*|способност\w*|функци\w*|модул\w*|нарису\w*|рису\w*|картин\w*|изображ\w*|сгенериру\w*|придума\w*|парол\w*|'
        r'сервер\w*|хост\w*|ssh|логин|пароль|правил\w*|кажд\w*|когда|охран\w*|лайк\w*|любим\w*|трек\w*|дизлайк\w*|игра\w*|'
        r'сцен\w*|сценари\w*|автоматизац\w*|рутин\w*|добавь\s+(?:туда|в\s+сцен)|убери\s+(?:из|оттуда)|перенес\w*|'
        r'техосмотр\w*|диагностик\w*|аудит\w*|батарейк\w*|битые|отвалил\w*|почему\s+не\s+сработал\w*|'
        r'климат\w*|влажност\w*|температур\w*|тренд\w*|дайджест\w*|отсутств\w*|пока\s+меня\s+не\s+было)\b',
        txt_low,
    ))
    timeout = aiohttp.ClientTimeout(total=28.0 if is_slow_op else 5.5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{JARVIS_BRAIN_URL}/process", json=payload) as resp:
                if resp.status == 200:
                    return await resp.json()
    except Exception as e:
        _LOGGER.warning("jarvis-brain unavailable: %s", e)
    return None


F5_API_URL = "http://192.168.1.141:10202"


async def _fetch_jarvis_brain_json(path: str) -> dict | None:
    timeout = aiohttp.ClientTimeout(total=1.5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{JARVIS_BRAIN_URL}{path}") as resp:
                if resp.status == 200:
                    return await resp.json()
    except Exception:
        pass
    return None


async def _post_jarvis_json(base_url: str, path: str, payload: dict, timeout_sec: float = 4.0) -> dict | None:
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{base_url}{path}", json=payload) as resp:
                if resp.status < 500:
                    return await resp.json()
    except Exception as e:
        _LOGGER.warning("POST %s%s failed: %s", base_url, path, e)
    return None


async def _get_jarvis_json(base_url: str, path: str, timeout_sec: float = 2.0) -> dict | None:
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{base_url}{path}") as resp:
                if resp.status == 200:
                    return await resp.json()
    except Exception:
        pass
    return None


_CULINARY_DENSITIES = {
    "мук": ("муки", 0.56),
    "сахар": ("сахара", 0.85),
    "сол": ("соли", 1.2),
    "вод": ("воды", 1.0),
    "молок": ("молока", 1.03),
    "масл": ("масла", 0.92),
    "рис": ("риса", 0.85),
    "греч": ("гречки", 0.8),
    "мёд": ("мёда", 1.42),
    "мед": ("мёда", 1.42),
    "сливк": ("сливок", 1.01),
    "какао": ("какао", 0.5),
    "овсян": ("овсянки", 0.4),
}


def _fmt_spoken_approx(val: float, prefer_int: bool = False) -> str:
    if prefer_int or abs(val - round(val)) < 0.22:
        return str(round(val))
    return f"{val:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _handle_converter_command(q_low: str) -> str | None:
    """Instant unit and kitchen ingredient converter without LLM."""
    t = _replace_ru_numbers(q_low)
    t = re.sub(r'\bпол\s+стакана\b|\bполстакана\b', '0.5 стакана', t)
    t = re.sub(r'\bполторы\s+', '1.5 ', t)
    m = re.search(r'(\d+(?:[.,]\d+)?)', t)
    if not m:
        return None
    val = float(m.group(1).replace(",", "."))

    # 1. Temperature conversions
    if re.search(r'\b(фаренгейт\w*|цельси\w*|кельвин\w*)\b', t) and re.search(
        r'\b(сколько|перевед\w*|в\s+цельс|в\s+фаренгейт|в\s+кельвин|будет)\b', t
    ):
        src = "c"
        if re.search(r'\d+(?:[.,]\d+)?\s*(?:градус\w*\s*)?(?:по\s+)?фаренгейт', t):
            src = "f"
        elif re.search(r'\d+(?:[.,]\d+)?\s*(?:градус\w*\s*)?кельвин', t):
            src = "k"
        if "в цельс" in t and src != "c":
            res = round((val - 32.0) * 5.0 / 9.0 if src == "f" else (val - 273.15))
            g_word = _format_ru_unit(res, ("градус", "градуса", "градусов"))
            return f"Примерно {g_word} по Цельсию."
        if "в фаренгейт" in t:
            c_val = val if src == "c" else (val - 273.15)
            res = round(c_val * 9.0 / 5.0 + 32.0)
            g_word = _format_ru_unit(res, ("градус", "градуса", "градусов"))
            return f"Это примерно {g_word} по Фаренгейту."
        if "в кельвин" in t:
            c_val = val if src == "c" else ((val - 32.0) * 5.0 / 9.0)
            res = round(c_val + 273.15)
            return f"Около {res} Кельвинов."

    # 2. Kitchen conversions (grams <-> tablespoons / teaspoons / cups / ml)
    is_kitchen = bool(
        re.search(r'\b(ложк\w*|стакан\w*|миллилитр\w*|мл\b)\b', t)
        and re.search(r'\b(грамм\w*|г\b|кг\b|ложк\w*|стакан\w*|миллилитр\w*|мл\b)\b', t)
    )
    if is_kitchen:
        ing_label, density = ("продукта", 1.0)
        for stem, (lbl, dens) in _CULINARY_DENSITIES.items():
            if stem in t:
                ing_label, density = lbl, dens
                break

        src_g = bool(re.search(r'\d+(?:[.,]\d+)?\s*(?:грамм\w*|г\b)', t))
        src_tbsp = bool(re.search(r'\d+(?:[.,]\d+)?\s*(?:столов\w*\s*)?лож\w*', t) and "чайн" not in t.split("лож")[0][-12:])
        src_tsp = bool(re.search(r'\d+(?:[.,]\d+)?\s*чайн\w*\s*лож\w*', t))
        src_cup = bool(re.search(r'\d+(?:[.,]\d+)?\s*стакан\w*', t))
        src_ml = bool(re.search(r'\d+(?:[.,]\d+)?\s*(?:миллилитр\w*|мл\b)', t))

        if src_g:
            ml = val / density
            if "стакан" in t:
                return f"Примерно {_fmt_spoken_approx(ml / 250.0)} стакана {ing_label}."
            if "чайн" in t:
                sp_cnt = max(1, round(ml / 5.0))
                return f"В этом весе примерно {_format_ru_unit(sp_cnt, ('чайная ложка', 'чайные ложки', 'чайных ложек'))} {ing_label}."
            if "лож" in t:
                sp_cnt = max(1, round(ml / 15.0))
                return f"Примерно {_format_ru_unit(sp_cnt, ('столовая ложка', 'столовые ложки', 'столовых ложек'))} {ing_label}."
            if "мл" in t or "миллилитр" in t:
                return f"Около {round(ml)} миллилитров {ing_label}."
        elif src_tsp or src_tbsp or src_cup or src_ml:
            ml = val * 5.0 if src_tsp else (val * 15.0 if src_tbsp else (val * 250.0 if src_cup else val))
            if "грамм" in t or re.search(r'\bв\s+г\b', t):
                return f"Около {round(ml * density)} граммов {ing_label}."
            if "мл" in t or "миллилитр" in t:
                return f"Это {round(ml)} миллилитров."

    # 3. Distance & Weight conversions
    if re.search(r'\b(мил[ьяюей]|километр\w*|км\b|дюйм\w*|сантиметр\w*|см\b|фунт\w*|килограмм\w*|кг\b|галлон\w*|литр\w*)\b', t):
        if re.search(r'\d+(?:[.,]\d+)?\s*мил', t) and ("км" in t or "километр" in t):
            return f"Это примерно {_fmt_spoken_approx(val * 1.60934)} километра."
        if re.search(r'\d+(?:[.,]\d+)?\s*(?:км|километр)', t) and "мил" in t:
            return f"Около {_fmt_spoken_approx(val / 1.60934)} мили."
        if re.search(r'\d+(?:[.,]\d+)?\s*дюйм', t) and ("см" in t or "сантиметр" in t):
            return f"Это {_fmt_spoken_approx(val * 2.54)} сантиметра."
        if re.search(r'\d+(?:[.,]\d+)?\s*фунт', t) and ("кг" in t or "килограмм" in t):
            return f"Около {_fmt_spoken_approx(val * 0.453592)} килограмма."
        if re.search(r'\d+(?:[.,]\d+)?\s*(?:кг|килограмм)', t) and "фунт" in t:
            return f"Примерно {_fmt_spoken_approx(val / 0.453592)} фунта."

    return None


async def _async_handle_server_status(hass: HomeAssistant, q_low: str, detailed: bool = False) -> str | None:
    is_status = bool(
        re.search(
            r'\b(как\s+там\s+сервер|статус\s+сервера|состояни\w*\s+сервера|температур\w*\s+(?:сервера|процессора)|нагрузк\w*\s+на\s+сервер|сколько\s+(?:места|памяти)\s+на\s+сервере)\b',
            q_low,
        )
    )
    is_specs = bool(
        re.search(
            r'\b(характеристик\w*|конфигурац\w*|желез\w*|спек\w*|комплекту\w*|материн\w*|из\s+чего\s+(?:собран|состоит))\b',
            q_low,
        )
        or (
            re.search(r'\b(сервер\w*|проксмокс\w*|proxmox|хост\w*)\b', q_low)
            and re.search(r'\b(оператив\w*|памят\w*|модел\w*|процессор\w*|диск\w*|видеокарт\w*|график\w*|параметр\w*|ядер|ядра|про\s+сервер|о\s+сервере)\b', q_low)
        )
    )
    if not is_status and not is_specs:
        return None

    vm200 = await _fetch_jarvis_brain_json("/system/status") or {}
    host = vm200.get("host") or {}

    cpu_st = hass.states.get("sensor.192_168_1_133_cpu_usage")
    temp_st = hass.states.get("sensor.192_168_1_133_package_id_0_temperature")
    mem_st = hass.states.get("sensor.192_168_1_133_memory_usage")
    disk_st = hass.states.get("sensor.192_168_1_133_disk_free")

    host_cpu_pct = host.get("cpu_pct")
    if host_cpu_pct is None and cpu_st and cpu_st.state not in ("unavailable", "unknown"):
        host_cpu_pct = round(float(cpu_st.state), 1)
    host_temp = host.get("temp_c")
    if host_temp is None and temp_st and temp_st.state not in ("unavailable", "unknown"):
        host_temp = round(float(temp_st.state))
    host_mem_pct = host.get("mem_pct")
    if host_mem_pct is None and mem_st and mem_st.state not in ("unavailable", "unknown"):
        host_mem_pct = round(float(mem_st.state), 1)
    host_disk_free = host.get("disk_free_gb")
    if host_disk_free is None and disk_st and disk_st.state not in ("unavailable", "unknown"):
        host_disk_free = round(float(disk_st.state), 1)

    if detailed:
        lines: list[str] = []
        if host:
            lines.append("🖥 Характеристики и состояние сервера:")
            if host.get("platform"):
                lines.append(f"• Платформа: {host['platform']}")
            if host.get("motherboard"):
                lines.append(f"• Материнская плата: {host['motherboard']}")
            if host.get("cpu_model"):
                lines.append(f"• Процессор: {host['cpu_model']}")
            if host.get("ram_spec"):
                lines.append(f"• Оперативная память: {host['ram_spec']}")
            if host.get("disk_spec"):
                lines.append(f"• Накопитель: {host['disk_spec']}")
            if host.get("gpu"):
                lines.append(f"• Графика: {host['gpu']}")

        pve_stats: list[str] = []
        if host_cpu_pct is not None:
            cpu_line = f"CPU {host_cpu_pct}%"
            if host_temp is not None:
                cpu_line += f" · температура {host_temp}°C"
            pve_stats.append(cpu_line)
        if host_mem_pct is not None:
            if host.get("mem_used_gb") and host.get("mem_total_gb"):
                pve_stats.append(f"RAM {host_mem_pct}% ({host['mem_used_gb']} / {host['mem_total_gb']} ГБ)")
            else:
                pve_stats.append(f"RAM {host_mem_pct}%")
        if host_disk_free is not None:
            pve_stats.append(f"свободно на / {host_disk_free} ГБ")
        if pve_stats:
            lines.append("")
            lines.append("📊 Нагрузка хоста (192.168.1.133):")
            for st_item in pve_stats:
                lines.append(f"• {st_item}")

        if vm200:
            lines.append("")
            lines.append("🤖 Сервер Джарвиса (VM200):")
            if vm200.get("cpu_model"):
                lines.append(f"• vCPU: {vm200.get('cpu_cores', '')} ядер ({vm200['cpu_model']}) · Load {vm200.get('load_1m', '-')}")
            lines.append(
                f"• RAM: занято {vm200.get('mem_used_pct', '-')}% "
                f"(свободно {vm200.get('mem_avail_gb', '-')} из {vm200.get('mem_total_gb', '-')} ГБ)"
            )
            lines.append(
                f"• Диск: свободно {vm200.get('disk_free_gb', '-')} из {vm200.get('disk_total_gb', '-')} ГБ"
            )
        if lines:
            return "\n".join(lines)
        return "Телеметрия сервера сейчас недоступна."

    parts: list[str] = []
    if is_specs and host:
        parts.append(
            f"Основной сервер на платформе {host.get('platform', 'Rikor')}, "
            f"материнская плата {host.get('motherboard', 'Rikor Intel')}, "
            f"процессор {host.get('cpu_model', 'Intel Core i5-12400')}, "
            f"оперативная память {host.get('ram_spec', '16 гигабайт DDR4')}, "
            f"накопитель {host.get('disk_spec', 'NVMe 477 гигабайт')}"
        )

    pve_bits: list[str] = []
    if host_cpu_pct is not None:
        pve_bits.append(f"процессор на {round(float(host_cpu_pct))}%")
    if host_temp is not None:
        t_val = round(float(host_temp))
        pve_bits.append(f"температура {_format_ru_unit(t_val, ('градус', 'градуса', 'градусов'))}")
    if host_mem_pct is not None:
        pve_bits.append(f"память на {round(float(host_mem_pct))}%")
    if host_disk_free is not None:
        d_pve = round(float(host_disk_free))
        pve_bits.append(f"свободно {_format_ru_unit(d_pve, ('гигабайт', 'гигабайта', 'гигабайт'))}")
    if pve_bits:
        parts.append("На основном хосте — " + ", ".join(pve_bits))

    if vm200:
        mem_p = round(float(vm200.get("mem_used_pct") or 0))
        d_free = round(float(vm200.get("disk_free_gb") or 0))
        d_word = _format_ru_unit(d_free, ("гигабайт", "гигабайта", "гигабайт"))
        parts.append(f"Сервер Джарвиса занят по памяти на {mem_p}%, на диске свободно {d_word}")

    if not parts:
        return "Телеметрия сервера сейчас недоступна."
    return ". ".join(parts) + "."


_HA_WEATHER_RU = {
    "clear-night": ("ясно", "🌙"),
    "sunny": ("ясно", "☀️"),
    "partlycloudy": ("переменная облачность", "⛅"),
    "cloudy": ("пасмурно", "☁️"),
    "rainy": ("дождь", "🌧️"),
    "pouring": ("сильный дождь", "⛈️"),
    "snowy": ("снег", "❄️"),
    "snowy-rainy": ("мокрый снег", "🌨️"),
    "fog": ("туман", "🌫️"),
    "hail": ("град", "🌨️"),
    "lightning": ("гроза", "⚡"),
    "lightning-rainy": ("гроза с дождём", "⛈️"),
    "windy": ("ветрено", "💨"),
    "windy-variant": ("ветрено и облачно", "💨"),
    "exceptional": ("непогода", "⚠️"),
}


def _calc_feels_like_c(temp_c: float, wind_kmh: float | None) -> float:
    if wind_kmh is not None and temp_c <= 10.0 and wind_kmh >= 4.8:
        v016 = wind_kmh ** 0.16
        return round(13.12 + 0.6215 * temp_c - 11.37 * v016 + 0.3965 * temp_c * v016, 1)
    return round(temp_c, 1)


def _fmt_temp_spoken(val: float) -> str:
    n = round(float(val))
    unit = _format_ru_unit(abs(n), ("градус", "градуса", "градусов"))
    if n < 0:
        return f"минус {unit}"
    if n > 0:
        return f"плюс {unit}"
    return "ноль градусов"


async def _async_handle_weather_voice(hass: HomeAssistant, q_low: str) -> str | None:
    """Instant local voice weather answer from HA weather entity (< 50 ms)."""
    if not re.search(
        r'\b(погод\w*|прогноз\w*|дожд\w*|снег\w*|температур\w*\s+(?:на\s+улиц\w*|за\s+окном)|'
        r'на\s+улиц\w*\s+(?:сейчас|какая|холодно|тепло|мороз)|сколько\s+(?:сейчас\s+)?градус\w*\s+(?:за\s+окном|на\s+улиц\w*))\b',
        q_low,
    ):
        return None
    if re.search(
        r'\b(сервер\w*|обстановк\w*|дома|в\s+комнат\w*|в\s+зале|в\s+спальн\w*|на\s+кухн\w*|телевизор\w*|'
        r'свет\w*|подсветк\w*|кондиционер\w*|пол\w*|новост\w*|курс\w*|таймер\w*|отправ\w*|перешл\w*|шум\s+дожд\w*)\b',
        q_low,
    ):
        return None

    city_probe = re.sub(
        r'\b(погод\w*|прогноз\w*|температур\w*|градус\w*|дожд\w*|снег\w*|осадк\w*|мороз\w*|холодно|тепло|'
        r'на\s+улиц\w*|за\s+окном|улиц\w*|окн\w*|сегодня|завтра|послезавтра|сейчас|текущ\w*|актуальн\w*|'
        r'подробн\w*|утром|дн[её]м|вечером|ночью|мне|нам|в|на|по|для|о|об|ли|будет|есть|идет|ид[её]т|'
        r'какая|какой|какие|что|там|как|сколько|скажи|подскажи|джарвис)\b',
        ' ',
        q_low,
    )
    city_probe = re.sub(r'\s+', ' ', city_probe).strip(" ,.!?")
    if len(city_probe) >= 3:
        return None

    st = next((s for s in hass.states.async_all("weather") if s.state not in ("unavailable", "unknown")), None)
    if not st:
        return None
    attrs = st.attributes or {}
    cond_ru, _ = _HA_WEATHER_RU.get(st.state.lower(), (st.state, ""))
    temp = attrs.get("temperature")
    wind_kmh = attrs.get("wind_speed")
    feels = attrs.get("apparent_temperature")
    if feels is None and temp is not None:
        feels = _calc_feels_like_c(float(temp), float(wind_kmh) if wind_kmh is not None else None)

    wants_tomorrow = bool(re.search(r'\b(завтра|послезавтра)\b', q_low))
    wants_precip = bool(re.search(r'\b(дожд\w*|снег\w*|осадк\w*|зонт\w*)\b', q_low))
    if wants_tomorrow or (wants_precip and re.search(r'\b(сегодня|будет|прогноз)\b', q_low)):
        try:
            d_res = await hass.services.async_call(
                "weather", "get_forecasts", {"entity_id": st.entity_id, "type": "daily"}, blocking=True, return_response=True
            )
            d_list = (d_res or {}).get(st.entity_id, {}).get("forecast") or []
            idx = 2 if "послезавтра" in q_low else (1 if "завтра" in q_low else 0)
            if idx < len(d_list):
                fc = d_list[idx]
                day_lbl = "Послезавтра" if idx == 2 else ("Завтра" if idx == 1 else "Сегодня")
                fc_cond, _ = _HA_WEATHER_RU.get(str(fc.get("condition", "")).lower(), ("", ""))
                t_hi = fc.get("temperature")
                t_lo = fc.get("templow")
                prec = float(fc.get("precipitation") or 0)
                parts = [f"{day_lbl} {fc_cond}".strip()]
                if t_lo is not None and t_hi is not None:
                    parts.append(f"от {_fmt_temp_spoken(t_lo)} до {_fmt_temp_spoken(t_hi)}")
                elif t_hi is not None:
                    parts.append(f"около {_fmt_temp_spoken(t_hi)}")
                if prec >= 0.2:
                    parts.append(f"возможны осадки около {prec:.1f} миллиметра")
                elif wants_precip:
                    parts.append("серьёзных осадков не ожидается")
                return ", ".join(parts) + "."
        except Exception:
            pass

    hr_now = datetime.now().hour
    intro = _pick(["За окном сейчас", "На улице сейчас", "За бортом"])
    bits = [f"{intro} {cond_ru}"]
    if temp is not None:
        bits.append(_fmt_temp_spoken(temp))
    if feels is not None and temp is not None and abs(float(feels) - float(temp)) >= 2.0:
        bits.append(f"ощущается как {_fmt_temp_spoken(feels)}")
    if wind_kmh is not None and float(wind_kmh) >= 18.0:
        bits.append(f"ветер {round(float(wind_kmh) / 3.6)} метров в секунду")
    tail = ""
    if 6 <= hr_now < 12 and temp is not None and float(temp) <= -3.0:
        tail = _pick([" Одевайтесь теплее.", " Самое время утеплиться."])
    return ", ".join(bits) + "." + tail


async def _async_build_weather_report(hass: HomeAssistant, query_text: str = "", detailed: bool = True) -> str:
    """Build natural Russian weather report from HA weather entity + forecasts, or SearXNG fallback."""
    q_low = query_text.lower()
    city_probe = re.sub(
        r'\b(погод\w*|прогноз\w*|температур\w*|на\s+улиц\w*|сегодня|завтра|послезавтра|сейчас|текущ\w*|актуальн\w*|подробн\w*|мне|нам|в|на|по|для|целом|о|об|какая|какой)\b',
        ' ',
        q_low,
    )
    city_probe = re.sub(r'\s+', ' ', city_probe).strip(" ,.!?")
    other_city = len(city_probe) >= 3

    if not other_city:
        for st in hass.states.async_all("weather"):
            if st.state in ("unavailable", "unknown"):
                continue
            attrs = st.attributes or {}
            cond_ru, icon = _HA_WEATHER_RU.get(st.state.lower(), (st.state, "🌤️"))
            temp = attrs.get("temperature")
            wind_kmh = attrs.get("wind_speed")
            hum = attrs.get("humidity")
            press_hpa = attrs.get("pressure")
            feels = attrs.get("apparent_temperature")
            if feels is None and temp is not None:
                feels = _calc_feels_like_c(float(temp), float(wind_kmh) if wind_kmh is not None else None)

            if not detailed:
                bits = [f"За окном {cond_ru}"]
                if temp is not None:
                    bits.append(f"{round(float(temp))}°")
                if feels is not None and temp is not None and abs(float(feels) - float(temp)) >= 2.0:
                    bits.append(f"ощущается как {round(float(feels))}°")
                return ", ".join(bits) + "."

            lines: list[str] = []
            temp_part = f"{float(temp):+.1f}°C".replace(".0", "") if temp is not None else ""
            feels_part = f" (ощущается как {round(float(feels)):+d}°C)".replace("+0°C", "0°C") if feels is not None else ""
            lines.append(f"{icon} Сейчас: {cond_ru}, {temp_part}{feels_part}")

            metrics: list[str] = []
            if wind_kmh is not None:
                metrics.append(f"💨 ветер {round(float(wind_kmh) / 3.6, 1)} м/с")
            if hum is not None:
                metrics.append(f"💧 влажность {round(float(hum))}%")
            if press_hpa is not None:
                metrics.append(f"🧭 {round(float(press_hpa) * 0.75006)} мм рт. ст.")
            if metrics:
                lines.append(" • ".join(metrics))

            # Hourly forecast (next ~12h at 3h intervals)
            try:
                h_res = await hass.services.async_call(
                    "weather", "get_forecasts", {"entity_id": st.entity_id, "type": "hourly"}, blocking=True, return_response=True
                )
                h_list = (h_res or {}).get(st.entity_id, {}).get("forecast") or []
                if h_list:
                    lines.append("\n🕒 Ближайшие часы:")
                    for idx in (1, 3, 6, 9):
                        if idx >= len(h_list):
                            continue
                        fc = h_list[idx]
                        dt_raw = fc.get("datetime", "")
                        try:
                            hhmm = datetime.fromisoformat(dt_raw.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
                        except Exception:
                            hhmm = dt_raw[11:16]
                        fc_cond, _ = _HA_WEATHER_RU.get(str(fc.get("condition", "")).lower(), ("", ""))
                        fc_t = fc.get("temperature")
                        t_s = f"{float(fc_t):+.0f}°C" if fc_t is not None else ""
                        prec = float(fc.get("precipitation") or 0)
                        prec_s = f", осадки {prec:.1f} мм" if prec >= 0.2 else ""
                        lines.append(f"• {hhmm}: {t_s}, {fc_cond}{prec_s}")
            except Exception:
                pass

            # Daily forecast (today + next 2 days)
            try:
                d_res = await hass.services.async_call(
                    "weather", "get_forecasts", {"entity_id": st.entity_id, "type": "daily"}, blocking=True, return_response=True
                )
                d_list = (d_res or {}).get(st.entity_id, {}).get("forecast") or []
                if d_list:
                    lines.append("\n📅 Прогноз по дням:")
                    for idx, fc in enumerate(d_list[:3]):
                        dt_raw = fc.get("datetime", "")
                        try:
                            day_dt = datetime.fromisoformat(dt_raw.replace("Z", "+00:00")).astimezone()
                            day_lbl = "Сегодня" if idx == 0 else ("Завтра" if idx == 1 else day_dt.strftime("%d.%m"))
                        except Exception:
                            day_lbl = "Сегодня" if idx == 0 else "Завтра"
                        fc_cond, fc_icon = _HA_WEATHER_RU.get(str(fc.get("condition", "")).lower(), ("", "🌤️"))
                        t_hi = fc.get("temperature")
                        t_lo = fc.get("templow")
                        t_rng = (
                            f"от {round(float(t_lo)):+d}° до {round(float(t_hi)):+d}°C"
                            if (t_lo is not None and t_hi is not None)
                            else (f"{round(float(t_hi)):+d}°C" if t_hi is not None else "")
                        )
                        prec = float(fc.get("precipitation") or 0)
                        prec_s = f", осадки {prec:.1f} мм" if prec >= 0.2 else ""
                        lines.append(f"• {day_lbl}: {fc_icon} {t_rng}, {fc_cond}{prec_s}")
            except Exception:
                pass

            return "\n".join(lines).strip()

    # Fallback via SearXNG + Gemini (external city or missing HA weather entity)
    search_q = query_text if "погод" in q_low else f"погода {query_text or 'сегодня'}"
    if "сегодня" not in search_q.lower() and "завтра" not in search_q.lower():
        search_q = f"{search_q} сегодня"
    snip = await async_search_searxng(hass, search_q)
    if snip:
        prompt = (
            "Дай структурированный и понятный прогноз погоды для сообщения в Telegram (сейчас, ощущается, ветер, осадки и что будет дальше). Без приветствий."
            if detailed
            else "Коротко, одним простым предложением без приветствия: какая сейчас погода и температура? Если данных нет, просто пропусти."
        )
        ans = await async_query_gemini(hass, prompt, search_context=snip)
        if ans and "нет информац" not in ans.lower() and "не удалось" not in ans.lower():
            return ans.replace("Сэр.", "").replace("сэр.", "").strip()
    return ""


_LAST_VACUUM_AUTO_TS = 0.0


async def _async_handle_presence_command(hass: HomeAssistant, q_low: str) -> str | None:
    """Handle 'я ухожу' (departure + vacuum) and 'я дома/вернулся' (arrival + welcome/DND summary)."""
    global _LAST_VACUUM_AUTO_TS
    t_clean = q_low.strip(" .!?")

    is_leave = bool(re.fullmatch(
        r'(?:(?:джарвис[\s,]+)?(?:я\s+ухожу|мы\s+уходим|ухожу\s+из\s+дома|выхожу\s+из\s+дома|пора\s+идти|я\s+ушёл|я\s+ушел))',
        t_clean,
    ))
    if is_leave:
        turned_off: list[str] = []
        for l_st in hass.states.async_all("light"):
            if l_st.entity_id.startswith("light.dzharvis_") or l_st.state != "on":
                continue
            await hass.services.async_call("light", "turn_off", {"entity_id": l_st.entity_id}, blocking=False)
            turned_off.append(l_st.attributes.get("friendly_name") or l_st.entity_id)

        safe_off_switches = [
            ("switch.televizor", "телевизор"),
            ("switch.kolonki", "колонки"),
            ("switch.wled_nightlight", "ночник"),
            ("switch.uvlazhnitel", "увлажнитель"),
            ("switch.konditsioner", "кондиционер"),
        ]
        for sw_eid, sw_label in safe_off_switches:
            st = hass.states.get(sw_eid)
            if st and st.state == "on":
                await hass.services.async_call("switch", "turn_off", {"entity_id": sw_eid}, blocking=False)
                turned_off.append(sw_label)

        vac_msg = ""
        vac_st = hass.states.get("vacuum.valera_zemleroinaia_mashina")
        now_ts = time.time()
        if vac_st and vac_st.state in ("docked", "idle") and (now_ts - _LAST_VACUUM_AUTO_TS) > 8 * 3600:
            _LAST_VACUUM_AUTO_TS = now_ts
            await hass.services.async_call("vacuum", "start", {"entity_id": "vacuum.valera_zemleroinaia_mashina"}, blocking=False)
            vac_msg = " Запустил Валеру на уборку."

        summary = f"Выключил: {format_list_ru(turned_off[:5])}." if turned_off else "Дома всё лишнее уже выключено."
        await _post_jarvis_json(JARVIS_BRAIN_URL, "/api/guard", {"enabled": True}, timeout_sec=1.5)
        return f"Хорошего дня, сэр. {summary}{vac_msg} Включил охрану дома.".strip()

    is_arrive = bool(re.fullmatch(
        r'(?:(?:джарвис[\s,]+)?(?:я\s+дома|мы\s+дома|я\s+вернулся|мы\s+вернулись|я\s+приш[её]л))',
        t_clean,
    ))
    if is_arrive:
        actions: list[str] = []
        sun_st = hass.states.get("sun.sun")
        if sun_st and sun_st.state == "below_horizon":
            if hass.states.get("light.svet_v_koridore") and hass.states.get("light.svet_v_koridore").state != "on":
                await hass.services.async_call("light", "turn_on", {"entity_id": "light.svet_v_koridore"}, blocking=False)
                actions.append("включил свет в коридоре")
            for cov_eid in ("cover.shtory_v_zale", "cover.shtory_v_spalne"):
                cov = hass.states.get(cov_eid)
                if cov and cov.state == "open":
                    await hass.services.async_call("cover", "close_cover", {"entity_id": cov_eid}, blocking=False)
                    if "закрыл шторы" not in actions:
                        actions.append("закрыл шторы")

        parts = ["С возвращением, сэр."]
        await _post_jarvis_json(JARVIS_BRAIN_URL, "/api/guard", {"enabled": False}, timeout_sec=1.5)
        if actions:
            parts.append(f"Я {', '.join(actions)}.")
        ctx = await _fetch_jarvis_brain_json("/briefing/context")
        if ctx:
            deferred = ctx.get("deferred_notifications") or []
            notes = ctx.get("unread_notes") or []
            if deferred:
                parts.append(f"Пока вас не было, приходило: {'; '.join(d['text'] for d in deferred[:4])}.")
            if notes:
                parts.append(f"Есть заметки: {'; '.join(n['text'] for n in notes[:3])}.")
        return " ".join(parts)

    return None


async def _async_handle_translator(hass: HomeAssistant, q_low: str, norm_text: str) -> str | None:
    """Translate phrases into English with quotes so f5_server speaks the English part via British Kokoro."""
    if not re.search(
        r'\b(как\s+(?:по-английски|по\s+английски|сказать\s+по-английски)|переведи(?:\s+на\s+английский)?|перевод\s+на\s+английский)\b',
        q_low,
    ):
        return None
    prompt = (
        f"Запрос пользователя: «{norm_text}».\n"
        "Ответь одной короткой фразой на русском для озвучки, обязательно заключив английский перевод в обычные двойные кавычки, например: "
        'По-английски это звучит так: "Good morning". Не добавляй транскрипцию в квадратных скобках.'
    )
    ans = await async_query_gemini(hass, prompt)
    return ans.strip() if ans else None


async def _async_handle_comfort_climate(hass: HomeAssistant, q_low: str) -> str | None:
    """Handle subjective indoor comfort ('мне жарко', 'душно', 'холодно') smartly."""
    t_clean = q_low.strip(" .!?")
    if re.search(r'\b(на\s+улиц|погод|прогноз)\b', t_clean):
        return None

    is_hot = bool(re.search(r'\b(?:мне\s+жарко|дома\s+жарко|стало\s+жарко|жарковато)\b', t_clean))
    is_stuffy = bool(re.search(r'\b(?:мне\s+душно|дома\s+душно|стало\s+душно|нечем\s+дышать|проветри\w*)\b', t_clean))
    is_cold = bool(re.search(r'\b(?:мне\s+холодно|дома\s+холодно|стало\s+холодно|прохладно\s+дома|зябко|м[её]рзну)\b', t_clean))
    if not (is_hot or is_stuffy or is_cold):
        return None

    def _fstate(eid: str) -> float | None:
        st = hass.states.get(eid)
        if not st:
            return None
        try:
            return float(st.state)
        except (TypeError, ValueError):
            return None

    t_zal = _fstate("sensor.temperatura_v_zale")
    t_sp = _fstate("sensor.temperatura_v_spalne")
    w_st = hass.states.get("weather.forecast_home_assistant")
    t_out = None
    if w_st:
        try:
            t_out = float(w_st.attributes.get("temperature"))
        except (TypeError, ValueError):
            t_out = None

    room_note = ""
    if t_zal is not None:
        room_note = f"В зале сейчас {t_zal:.1f}°"
        if t_sp is not None:
            room_note += f", в спальне {t_sp:.1f}°"
        room_note = room_note.replace(".0°", "°") + ". "

    if is_hot:
        acts: list[str] = []
        floor_st = hass.states.get("climate.teplyi_pol_v_spalne")
        if floor_st and floor_st.state != "off":
            await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.teplyi_pol_v_spalne", "hvac_mode": "off"}, blocking=False)
            acts.append("отключил тёплый пол")
        ac_st = hass.states.get("climate.konditsioner_v_zale")
        if ac_st:
            cur_t = ac_st.attributes.get("temperature") or 23
            target_t = max(20, int(round(float(cur_t))) - 2) if ac_st.state == "cool" else 22
            await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.konditsioner_v_zale", "hvac_mode": "cool"}, blocking=False)
            await hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.konditsioner_v_zale", "temperature": target_t}, blocking=False)
            if hass.states.get("switch.konditsioner"):
                await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.konditsioner"}, blocking=False)
            acts.append(f"выставил кондиционер в зале на {target_t}°")
        if w_st and str(w_st.state).lower() == "sunny":
            cov = hass.states.get("cover.shtory_v_zale")
            if cov and cov.state == "open":
                await hass.services.async_call("cover", "close_cover", {"entity_id": "cover.shtory_v_zale"}, blocking=False)
                acts.append("прикрыл шторы от солнца")
        return f"{room_note}{(', '.join(acts).capitalize() + '.') if acts else 'Понизил охлаждение.'}".strip()

    if is_stuffy:
        acts = []
        fan_st = hass.states.get("fan.ventiliator_v_zale")
        if fan_st and fan_st.state != "on":
            await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.ventiliator_v_zale"}, blocking=False)
            acts.append("включил вентилятор в зале")
        for cov_eid in ("cover.shtory_v_zale", "cover.shtory_v_spalne"):
            cov = hass.states.get(cov_eid)
            if cov and cov.state == "closed":
                await hass.services.async_call("cover", "open_cover", {"entity_id": cov_eid}, blocking=False)
                if "приоткрыл шторы" not in acts:
                    acts.append("приоткрыл шторы")
        advice = ""
        if t_out is not None and t_zal is not None and t_out < t_zal - 3:
            advice = f" На улице {round(t_out):+d}°, имеет смысл открыть окно на пару минут."
        return f"{room_note}{(', '.join(acts).capitalize() + '.') if acts else 'Проветривание подготовлено.'}{advice}".strip()

    # is_cold
    acts = []
    ac_st = hass.states.get("climate.konditsioner_v_zale")
    if ac_st and ac_st.state in ("cool", "fan_only"):
        await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.konditsioner_v_zale", "hvac_mode": "off"}, blocking=False)
        if hass.states.get("switch.konditsioner"):
            await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.konditsioner"}, blocking=False)
        acts.append("выключил охлаждение кондиционера")
    fan_st = hass.states.get("fan.ventiliator_v_zale")
    if fan_st and fan_st.state == "on":
        await hass.services.async_call("fan", "turn_off", {"entity_id": "fan.ventiliator_v_zale"}, blocking=False)
        acts.append("остановил вентилятор")
    floor_st = hass.states.get("climate.teplyi_pol_v_spalne")
    if floor_st:
        await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.teplyi_pol_v_spalne", "hvac_mode": "heat"}, blocking=False)
        await hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.teplyi_pol_v_spalne", "temperature": 25}, blocking=False)
        acts.append("включил тёплый пол в спальне на 25°")
    return f"{room_note}{(', '.join(acts).capitalize() + '.') if acts else 'Сделал теплее.'}".strip()


async def _async_build_morning_briefing(hass: HomeAssistant, prefix: str = "") -> str:
    now = datetime.now()
    now_str = f"{now.day} {RU_MONTHS.get(now.month, '')}"
    segments: list[str] = [prefix.strip()] if prefix else [f"Доброе утро! Сегодня {now_str}."]

    # 1. Weather (Russian HA weather entity + quick SearXNG fallback)
    w_str = await _async_build_weather_report(hass, "погода сегодня", detailed=False)
    if w_str:
        segments.append(w_str)

    # 1b. Clothing / precipitation / wind tip for today
    if hass.states.get("weather.forecast_home_assistant") is not None:
        try:
            h_res = await hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": "weather.forecast_home_assistant", "type": "hourly"},
                blocking=True,
                return_response=True,
            )
            h_list = (h_res or {}).get("weather.forecast_home_assistant", {}).get("forecast") or []
            will_rain = False
            will_snow = False
            max_wind = 0.0
            temps: list[float] = []
            for fc in h_list[:10]:
                c_low = str(fc.get("condition", "")).lower()
                prec = float(fc.get("precipitation") or 0)
                if c_low in ("rainy", "pouring", "lightning-rainy") or (prec >= 0.3 and float(fc.get("temperature") or 5) > 1):
                    will_rain = True
                if c_low in ("snowy", "snowy-rainy"):
                    will_snow = True
                w_spd = fc.get("wind_speed")
                if w_spd is not None:
                    max_wind = max(max_wind, float(w_spd))
                if fc.get("temperature") is not None:
                    temps.append(float(fc["temperature"]))
            tips: list[str] = []
            if will_rain:
                tips.append("днём возможен дождь, захватите зонт")
            elif will_snow:
                tips.append("ожидается снег, на дорогах осторожнее")
            if max_wind >= 25.0:
                tips.append("ветер порывистый")
            if temps and min(temps) <= 0.0 and not will_snow:
                tips.append("на улице морозно, одевайтесь теплее")
            if tips:
                segments.append("Совет: " + ", ".join(tips) + ".")
        except Exception:
            pass

    # 1c. HA Calendar events for today
    cal_lines: list[str] = []
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    end_day = now.replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    for cal_st in hass.states.async_all("calendar"):
        try:
            ev_res = await hass.services.async_call(
                "calendar",
                "get_events",
                {"entity_id": cal_st.entity_id, "start_date_time": start_day, "end_date_time": end_day},
                blocking=True,
                return_response=True,
            )
            for ev in ((ev_res or {}).get(cal_st.entity_id, {}) or {}).get("events", [])[:4]:
                summ = (ev.get("summary") or "").strip()
                st_dt = (ev.get("start") or "")
                hhmm = st_dt[11:16] if len(st_dt) >= 16 and "T" in st_dt else ""
                if summ:
                    cal_lines.append(f"в {hhmm} {summ}" if hhmm else summ)
        except Exception:
            pass

    # 2. Reminders, Calendar ICS, Server Alerts & Unread Family Notes from jarvis-brain
    ctx = await _fetch_jarvis_brain_json("/briefing/context")
    if ctx:
        for ev in (ctx.get("calendar_events_today") or [])[:4]:
            summ = (ev.get("summary") or "").strip()
            hhmm = (ev.get("time") or "").strip()
            if summ:
                cal_lines.append(f"в {hhmm} {summ}" if hhmm else summ)
        if cal_lines:
            segments.append(f"По календарю сегодня: {', '.join(cal_lines[:5])}.")
        rems = ctx.get("reminders_today") or []
        if rems:
            rem_list = ", ".join(f"в {r['time']} {r['text']}" for r in rems[:3])
            segments.append(f"На сегодня есть дела: {rem_list}.")
        notes = ctx.get("unread_notes") or []
        if notes:
            n_list = "; ".join(f"{(n['recipient'] + ' — ') if n['recipient'] else ''}{n['text']}" for n in notes[:3])
            segments.append(f"Оставляли записки: {n_list}.")
        deferred = ctx.get("deferred_notifications") or []
        if deferred:
            d_list = "; ".join(d["text"] for d in deferred[:4])
            segments.append(f"Пока был тихий режим, приходило: {d_list}.")
        sys_alerts = ctx.get("system_alerts") or []
        if sys_alerts:
            segments.append(f"Внимание по серверам: {'; '.join(sys_alerts[:2])}.")
    elif cal_lines:
        segments.append(f"По календарю сегодня: {', '.join(cal_lines[:5])}.")

    # 3. Shopping list count
    if hass.states.get("todo.shopping_list") is not None:
        try:
            res = await hass.services.async_call(
                "todo", "get_items", {"entity_id": "todo.shopping_list", "status": "needs_action"}, blocking=True, return_response=True
            )
            items = [it.get("summary") for it in (res or {}).get("todo.shopping_list", {}).get("items", []) if it.get("summary")]
            if len(items) == 1:
                segments.append(f"В списке покупок пока только {items[0]}.")
            elif items:
                segments.append(f"В покупках сейчас {len(items)} позиций, включая {', '.join(items[:3])}.")
        except Exception:
            pass

    return " ".join(s for s in segments if s).strip()


async def _async_handle_goodnight_check(hass: HomeAssistant, q_low: str) -> str | None:
    if not re.search(r'\b(спокойной\s+ночи|я\s+спать|ложимся\s+спать)\b', q_low):
        return None
    script_msg = await _async_handle_script_or_scene_command(hass, "спокойной ночи")
    still_on: list[str] = []
    still_open: list[str] = []
    for s in hass.states.async_all():
        eid = s.entity_id
        if eid.startswith(("light.dzharvis_", "switch.dzharvis_", "input_boolean.")):
            continue
        dom = eid.split(".")[0]
        if dom in ("light", "switch") and s.state == "on":
            fn = s.attributes.get("friendly_name") or eid
            if fn not in still_on:
                still_on.append(fn)
        elif dom == "binary_sensor" and s.state == "on" and (s.attributes.get("device_class") in ("door", "window", "garage_door", "opening")):
            fn = s.attributes.get("friendly_name") or eid
            if fn not in still_open:
                still_open.append(fn)

    parts = ["Спокойной ночи."]
    if script_msg and "выполнен" not in script_msg.lower():
        parts.append(script_msg)
    if still_on:
        parts.append(f"Кстати, остался включён {format_list_ru(still_on[:5])}.")
    if still_open:
        parts.append(f"И не закрыты: {format_list_ru(still_open[:4])}.")
    if not still_on and not still_open:
        parts.append("Дома всё выключено и закрыто.")
    return " ".join(parts)


async def _async_handle_news_command(
    hass: HomeAssistant, q_low: str, norm_text: str, mem_ctx: str
) -> str | None:
    if not re.search(r'\b(новост\w*|что\s+нового\s+(?:в|по|на))\b', q_low):
        return None
    topic = re.sub(
        r'\b(пожалуйста|джарвис|какие|расскажи|скажи|главные|свежие|коротко|сводк\w*|последние|новости|что\s+нового)\b',
        ' ',
        q_low,
    )
    topic = re.sub(r'\s+', ' ', topic).strip(" ,.!?")
    search_q = f"главные новости {topic} сегодня" if topic else "главные новости сегодня"
    snippets = await async_search_searxng(hass, search_q)
    if not snippets:
        return "Не удалось загрузить свежие новости, сэр."
    prompt_q = (
        f"Пользователь спрашивает: «{norm_text}». Сделай очень краткую голосовую сводку ровно из 3 главных новостей "
        "по одному короткому предложению на каждую, без списков, звёздочек и цифр нумерации."
    )
    ans = await async_query_gemini(hass, prompt_q, search_context=snippets, memory_context=mem_ctx)
    if ans:
        return ans
    # Fallback: build concise spoken summary from top 3 SearXNG titles
    titles = []
    for line in snippets.splitlines():
        if line.startswith("- ") and ":" in line:
            t = line[2:].split(":", 1)[0].strip()
            if len(t) >= 15 and "страница" not in t.lower():
                titles.append(t)
        if len(titles) >= 3:
            break
    if titles:
        return "Главные заголовки сейчас: " + ". ".join(titles) + ", сэр."
    return "Сводку новостей подготовить не удалось, сэр."


async def _async_handle_telegram_command(
    hass: HomeAssistant,
    q_low: str,
    norm_text: str,
    chat_log: conversation.ChatLog | None = None,
    recent_turns: list[dict] | None = None,
) -> str | None:
    """Send shopping list, notes, live info (weather/news/status), context follow-up, or custom text via Telegram bridge."""
    has_tg_kw = bool(re.search(r'\b(телеграм\w*|телегу|тг)\b', q_low))
    has_send_kw = bool(re.search(r'\b(отправ\w*|пришл\w*|скин\w*|перешл\w*|напиш\w*|вышл\w*)\b', q_low))
    has_img_kw = bool(re.search(r'\b(фото\w*|фотографи\w*|картинк\w*|изображени\w*|фотк\w*)\b', q_low))
    if not has_tg_kw and has_send_kw and re.search(r'(?:^|\s)(?:мне\s+)?в\s*$', q_low.strip(" .!?")):
        has_tg_kw = True
    # "пришли фото венеры" / "скинь картинку баобаба" (without explicit "в телеграм") defaults to Telegram photo delivery
    if not has_tg_kw and has_send_kw and has_img_kw and not re.search(r'\b(камер\w*|наблюден\w*|кадр\w*|нарису\w*|сгенериру\w*|придума\w*)\b', q_low):
        has_tg_kw = True

    # Detect context follow-up when Jarvis previously asked "Что именно отправить в Telegram?"
    awaiting_tg_body = False
    if chat_log and chat_log.content:
        for c in reversed(chat_log.content):
            if isinstance(c, conversation.AssistantContent) and c.content:
                prev_a = str(c.content).lower()
                if "что именно отправить в telegram" in prev_a or ("назовите мессенджер" in prev_a) or ("отправить" in prev_a and "telegram" in prev_a and "?" in prev_a):
                    awaiting_tg_body = True
                break

    # Detect "отправь туда / скинь туда же" when Telegram was mentioned earlier in dialogue
    if not has_tg_kw and has_send_kw and re.search(r'\b(туда|туда\s+же|в\s+чат|мне)\b', q_low) and chat_log and chat_log.content:
        recent_blob = " ".join(
            str(c.content).lower() for c in chat_log.content[-6:] if getattr(c, "content", None)
        )
        if "телеграм" in recent_blob or "телегу" in recent_blob or "telegram" in recent_blob:
            has_tg_kw = True

    if not ((has_tg_kw and has_send_kw) or awaiting_tg_body):
        return None
    if awaiting_tg_body and re.fullmatch(r'(?:стоп|отмена|ничего|не\s+надо|забудь|хватит)[!?.]*', q_low.strip()):
        return None
    # Compound generative / calculation / creative requests ("сгенерируй пароль и перешли в телеграм", "нарисуй ... и отправь")
    # must go to Gemini/tools so the result is computed/created first and then sent via send_telegram / generate_image.
    if not awaiting_tg_body and re.search(
        r'\b(сгенериру\w*|придума\w*|сочин\w*|нарису\w*|рису\w*|посчита\w*|вычисл\w*|перевед\w*|объясн\w*|расскаж\w*|сравн\w*|состав\w*|напиш\w+\s+(?:код|скрипт|навык|умени\w*|стих|текст|парол\w*))\b',
        q_low,
    ):
        return None

    async def _build_tg_payload(body_str: str) -> tuple[str | None, str, str | None]:
        """Return (msg_text, kind_reply, early_user_error)."""
        b_low = body_str.lower().strip(" ,.:!?")
        if re.search(r'\b(покуп\w*|список\s+дел|список\s+покуп\w*)\b', b_low):
            if hass.states.get("todo.shopping_list") is not None:
                try:
                    res = await hass.services.async_call(
                        "todo", "get_items", {"entity_id": "todo.shopping_list", "status": "needs_action"}, blocking=True, return_response=True
                    )
                    items = [it.get("summary") for it in (res or {}).get("todo.shopping_list", {}).get("items", []) if it.get("summary")]
                    if not items:
                        return None, "список покупок", "Список покупок сейчас пуст, отправлять нечего."
                    return "Список покупок:\n" + "\n".join(f"• {x}" for x in items), "список покупок", None
                except Exception:
                    return None, "список покупок", "Не удалось прочитать список покупок."
        if re.search(r'\b(заметк\w*|записк\w*)\b', b_low):
            ctx = await _fetch_jarvis_brain_json("/briefing/context")
            notes = (ctx or {}).get("unread_notes") or []
            if not notes:
                return None, "заметки", "Непрочитанных заметок сейчас нет."
            return "Заметки:\n" + "\n".join(
                f"• {(n['recipient'] + ': ') if n.get('recipient') else ''}{n['text']}" for n in notes
            ), "заметки", None
        if re.search(r'\b(напоминан\w*|дела\s+на\s+сегодня)\b', b_low):
            ctx = await _fetch_jarvis_brain_json("/briefing/context")
            rems = (ctx or {}).get("reminders_today") or []
            if not rems:
                return None, "напоминания", "На сегодня напоминаний нет."
            return "Напоминания на сегодня:\n" + "\n".join(f"• {r['time']} — {r['text']}" for r in rems), "напоминания", None
        if re.search(r'\b(погод\w*|температур\w*\s+на\s+улиц\w*|прогноз\w*)\b', b_low):
            w_ans = await _async_build_weather_report(hass, body_str, detailed=True)
            if not w_ans:
                return None, "погоду", "Не удалось получить прогноз погоды."
            return w_ans.strip(), "погоду", None
        if re.search(r'\b(брифинг\w*|сводк\w*)\b', b_low):
            return await _async_build_morning_briefing(hass), "сводку", None
        if re.search(r'\b(сервер\w*|нагрузк\w*|материн\w*|желез\w*|памят\w*|диск\w*|процессор\w*)\b', b_low):
            ans = await _async_handle_server_status(hass, b_low, detailed=True)
            if ans:
                return ans, "информацию о сервере", None
            return None, "информацию о сервере", "Телеметрия сервера сейчас недоступна."
        if is_device_status_query(body_str):
            return get_active_devices_summary(hass, body_str), "состояние устройств", None
        if re.search(r'\b(новост\w*|курс\w*|доллар\w*|евро|биткоин\w*|матч\w*|игр\w*|сч[её]т|какая\s+|какой\s+|сколько\s+|когда\s+|где\s+|кто\s+)\b', b_low):
            ans = ""
            if is_sports_query(body_str):
                ans = await async_get_sports_facts(hass, body_str, chat_log=chat_log) or ""
            if not ans:
                snip = await async_search_searxng(hass, body_str)
                ans = await async_query_gemini(
                    hass,
                    body_str,
                    chat_log=chat_log,
                    search_context=snip,
                    conversational=not bool(snip),
                ) or ""
            if not ans:
                return None, "информацию", "Не удалось найти ответ для отправки в Telegram."
            return ans.strip(), "информацию", None
        return body_str.strip(), "сообщение", None

    body = re.sub(
        r'\b(пожалуйста|джарвис|согласен|согласна|давай|ладно|хорошо|ок|ага|угу|да|отправ\w*|пришл\w*|скин\w*|перешл\w*|напиш\w*|вышл\w*|мне|в\s+телеграм\w*|в\s+телегу|в\s+тг|сюда|туда(?:\s+же)?|также|так\s+же|ещё|еще)\b',
        ' ',
        norm_text,
        flags=re.IGNORECASE,
    )
    body = re.sub(r'(?:^|\s)(?:в|на)\s*$', ' ', body, flags=re.IGNORECASE)
    body = re.sub(r'\s+', ' ', body).strip(" ,.:!?")

    # Image/Photo lookup and delivery to Telegram ("пришли фото этого дерева / кота в телеграм")
    has_img_req = bool(re.search(r'\b(фото\w*|фотографи\w*|картинк\w*|изображени\w*|фотк\w*)\b', q_low))
    if has_img_req and not re.search(r'\b(камер\w*|наблюден\w*|кадр\w*)\b', q_low):
        img_topic = re.sub(
            r'\b(фото\w*|фотографи\w*|картинк\w*|изображени\w*|фотк\w*|этого|этой|этот|эту|это|его|е[её]|их|того|той)\b',
            ' ',
            body,
            flags=re.IGNORECASE,
        )
        img_topic = re.sub(r'\s+', ' ', img_topic).strip(" ,.:!?")
        ctx_lines: list[str] = []
        if recent_turns:
            for rt in recent_turns[-6:]:
                txt = str(rt.get("text") or "").strip()
                if txt:
                    ctx_lines.append(txt[:350])
        if chat_log and chat_log.content:
            for c in chat_log.content[-6:]:
                txt = str(getattr(c, "content", "") or "").strip()
                if txt and txt[:350] not in ctx_lines:
                    ctx_lines.append(txt[:350])
        needs_ctx = (
            len(img_topic) < 3
            or bool(ctx_lines)
            or bool(re.search(r'\b(этого|этой|этот|эту|его|е[её]|их|того|той|о\s+ч[её]м|про\s+что|дерев\w*|растени\w*|животн\w*|город\w*|мест\w*)\b', body.lower()))
        )
        if needs_ctx or img_topic:
            ctx_blob = " | ".join(ctx_lines) if ctx_lines else "нет"
            extract_q = (
                f"Недавний диалог: {ctx_blob}\n"
                f"Просьба пользователя: {norm_text}"
            )
            ai_q = await async_query_gemini(
                hass,
                extract_q,
                chat_log=None,
                search_context="",
                conversational=False,
                allow_ollama_fallback=False,
                enable_tools=False,
                raw_system_instruction=(
                    "Ты — модуль извлечения и исправления поисковых запросов для поиска реальных фотографий в сети. "
                    "По недавнему диалогу и просьбе пользователя верни ТОЛЬКО 2–4 точных русских или латинских слова "
                    "в именительном падеже (без кавычек, двоеточий и пояснений). "
                    "Обязательно исправляй опечатки и искажения распознавания речи (STT) с опорой на диалог "
                    "(например: «тихогоходки» при разговоре о тихоходках -> «тихоходка под микроскопом», "
                    "«пришли фото венеры» -> «планета Венера фото»)."
                ),
                timeout_sec=5.0,
            )
            if ai_q:
                clean_ai_q = re.sub(r'^["«\']+|["»\'.!?]+$', '', ai_q.splitlines()[0].strip())
                if 2 <= len(clean_ai_q) <= 60 and not re.search(r'\b(отправил|готово|извини|не могу|вышлю)\b', clean_ai_q.lower()):
                    img_topic = clean_ai_q
        final_q = img_topic or body
        if len(final_q) >= 2:
            img_res = await _post_jarvis_json(
                JARVIS_BRAIN_URL,
                "/telegram/send_image",
                {"query": final_q, "caption": final_q},
                timeout_sec=22.0,
            )
            if isinstance(img_res, dict) and img_res.get("sent"):
                ttl = str(img_res.get("title") or final_q).strip()
                return f"Отправил фото в Telegram: {ttl}."
            reason = (img_res or {}).get("reason", "") if isinstance(img_res, dict) else ""
            if reason == "telegram_not_configured":
                return "Не настроен токен Telegram-бота."
            return f"Не удалось найти или отправить фото по запросу «{final_q}»."

    # Explicit reference to previous response or empty body ("в телеграм отправь" / "скинь это в телегу" / "отправь его в")
    body_ref_clean = re.sub(
        r'\b(это|его|е[её]|их|ответ|последн\w*\s+ответ|то\s+что\s+сказал)\b',
        ' ',
        body,
        flags=re.IGNORECASE,
    )
    body_ref_clean = re.sub(r'\s+', ' ', body_ref_clean).strip(" ,.:!?")
    is_ref_prev = len(body_ref_clean) < 2 and bool(body)
    if is_ref_prev:
        body = ""
    if is_ref_prev or len(body) < 2:
        # 1) Try meaningful previous UserContent if recent request got cut off (e.g. "отправь погоду москвы мне в")
        if chat_log and chat_log.content and not is_ref_prev:
            for c in reversed(chat_log.content[:-1]):
                if isinstance(c, conversation.UserContent) and c.content:
                    prev_u = re.sub(
                        r'\b(отправ\w*|пришл\w*|скин\w*|перешл\w*|напиш\w*|вышл\w*|мне|в|на|туда|телеграм\w*|телегу)\s*$',
                        '',
                        str(c.content).strip(),
                        flags=re.IGNORECASE,
                    )
                    prev_u_clean = re.sub(
                        r'\b(пожалуйста|джарвис|отправ\w*|пришл\w*|скин\w*|перешл\w*|мне|в\s+телеграм\w*|в\s+телегу|в\s+тг)\b',
                        ' ',
                        prev_u,
                        flags=re.IGNORECASE,
                    )
                    prev_u_clean = re.sub(r'\s+', ' ', prev_u_clean).strip(" ,.:!?")
                    if len(prev_u_clean) >= 3 and re.search(r'\b(погод\w*|новост\w*|покуп\w*|заметк\w*|напоминан\w*|сервер\w*|курс\w*)\b', prev_u_clean.lower()):
                        body = prev_u_clean
                        break
        # 2) Otherwise forward last non-question AssistantContent (from chat_log or recent_turns across wake sessions)
        if len(body) < 2:
            msg_text: str | None = None
            if chat_log and chat_log.content:
                for c in reversed(chat_log.content):
                    if isinstance(c, conversation.AssistantContent) and c.content:
                        a_txt = str(c.content).strip()
                        if "?" not in a_txt or len(a_txt) > 70:
                            msg_text = a_txt
                            break
            if not msg_text and recent_turns:
                for rt in reversed(recent_turns):
                    if rt.get("role") == "model" and rt.get("text"):
                        a_txt = str(rt["text"]).strip()
                        if "?" not in a_txt or len(a_txt) > 70:
                            msg_text = a_txt
                            break
            if not msg_text:
                return "Что именно отправить в Telegram?"
            res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/telegram/send", {"text": msg_text}, timeout_sec=6.0)
            if res and res.get("sent"):
                return "Отправил в Telegram."
            return "Не удалось отправить сообщение в Telegram, проверьте настройки бота."

    msg_text, kind_reply, early_err = await _build_tg_payload(body)
    if early_err:
        return early_err
    if not msg_text:
        return "Нечего отправлять в Telegram."

    res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/telegram/send", {"text": msg_text}, timeout_sec=6.0)
    if res and res.get("sent"):
        return f"Отправил {kind_reply} в Telegram."
    if res and res.get("reason") == "telegram_not_configured":
        return f"Токен Telegram-бота ещё не задан, но я сохранил {kind_reply} в уведомлениях Home Assistant."
    return "Не удалось отправить сообщение в Telegram, проверьте настройки бота."


async def _async_handle_pronunciation_command(q_low: str, raw_text: str) -> str | None:
    """Manage live custom pronunciations in f5-tts gateway via HTTP API."""
    if re.search(r'\b(словарь\s+произношени\w*|какие\s+слова\s+(?:ты\s+)?запомнил\s+произнос\w*|список\s+произношени\w*)\b', q_low):
        data = await _get_jarvis_json(F5_API_URL, "/pronunciations")
        items = (data or {}).get("items") or {}
        if not items:
            return "Словарь произношения пока пуст."
        pairs = ", ".join(f"{k} — {v.replace('+', '')}" for k, v in list(items.items())[:8])
        return f"В словаре произношения сейчас: {pairs}."

    m_del = re.search(r'\b(?:удали|забудь|убери)\s+произношени\w*\s+(.+)$', raw_text, flags=re.IGNORECASE)
    if m_del:
        w = m_del.group(1).strip(" .!?«»\"")
        res = await _post_jarvis_json(F5_API_URL, "/pronunciations/delete", {"word": w})
        if res and res.get("ok"):
            return f"Удалил правило произношения для слова «{w}»."
        return f"Правило для «{w}» не нашёл."

    m_add = re.search(
        r'(?:запомни\s+произношение|слово|произноси|читай|говори)\s+([a-zA-Zа-яА-ЯёЁ0-9-]+)\s+(?:произносится\s+|читается\s+)?(?:как|через)\s+(.+)$',
        raw_text.strip(" .!?"),
        flags=re.IGNORECASE,
    )
    if m_add:
        w = m_add.group(1).strip(" «»\"")
        p = m_add.group(2).strip(" «»\".!?")
        if len(w) < 2 or len(p) < 2:
            return "Уточните слово и как его нужно произносить."
        res = await _post_jarvis_json(F5_API_URL, "/pronunciations", {"word": w, "pronunciation": p})
        if res and res.get("ok"):
            return f"Запомнил: {w} буду произносить как {p}."
        return "Не удалось обновить словарь произношения — шлюз озвучки не ответил."
    return None


def _try_match_single_fast_device(q_low: str) -> tuple[str, str, str, str] | None:
    """Match single appliance or room light for instant fast execution."""
    fast_devs = [
        ("кондиционер", "switch.konditsioner", "Кондиционер", "включён", "выключен"),
        ("телевизор", "switch.televizor", "Телевизор", "включён", "выключен"),
        ("колонки", "switch.kolonki", "Колонки", "включены", "выключены"),
        ("колонка", "switch.kolonki", "Колонка", "включена", "выключена"),
        ("валер", "switch.valera", "Валера", "запущен", "остановлен"),
        ("пылесос", "switch.valera", "Валера", "запущен", "остановлен"),
        ("компьютер", "switch.kompiuter_artrax", "Компьютер Artrax", "включён", "выключен"),
        ("ночник", "switch.wled_nightlight", "Ночник", "включён", "выключен"),
        ("подсветк", "light.wled", "Подсветка", "включена", "выключена"),
        ("лент", "light.wled", "Подсветка", "включена", "выключена"),
        ("гирлянд", "light.wled", "Подсветка", "включена", "выключена"),
        ("увлажнитель", "switch.uvlazhnitel", "Увлажнитель", "включён", "выключен"),
        ("клавиатур", "light.klaviatura", "Клавиатура", "включена", "выключена"),
        ("розетка", "switch.rozetka_tv", "Розетка ТВ", "включена", "выключена"),
    ]
    for kw, eid, dev_title, on_verb, off_verb in fast_devs:
        if kw in q_low:
            return eid, dev_title, on_verb, off_verb
    if re.search(r'\b(?:wled|влед|в\s+лед)\b', q_low):
        return "light.wled", "Подсветка", "включена", "выключена"

    if re.search(r'\b(свет\w*|ламп\w*|люстр\w*|освещени\w*)\b', q_low) and not re.search(r'\b(вс[её]х?|весь|везде)\b', q_low):
        room_lights = [
            (r'\bзале?\b', "light.svet_v_zale", "Свет в зале"),
            (r'\bкухн[еяю]\b', "light.svet_na_kukhne", "Свет на кухне"),
            (r'\bгостин\w*\b', "light.svet_v_gostinoi", "Свет в гостиной"),
            (r'\bспальн[еяю]\b', "light.svet_v_spalne", "Свет в спальне"),
            (r'\bтуалет\w*\b', "light.svet_v_tualete", "Свет в туалете"),
            (r'\bкоридор\w*\b', "light.svet_v_koridore", "Свет в коридоре"),
        ]
        for pat, eid, title in room_lights:
            if re.search(pat, q_low):
                return eid, title, "включён", "выключен"
    return None


_RU_COLOR_MAP: dict[str, tuple[int, int, int, str]] = {
    "красн": (255, 30, 30, "красный"),
    "сини": (30, 80, 255, "синий"),
    "син": (30, 80, 255, "синий"),
    "голуб": (50, 185, 255, "голубой"),
    "зелен": (30, 220, 60, "зелёный"),
    "желт": (255, 210, 20, "жёлтый"),
    "оранжев": (255, 110, 10, "оранжевый"),
    "фиолетов": (165, 40, 255, "фиолетовый"),
    "пурпур": (200, 30, 200, "пурпурный"),
    "сиренев": (190, 120, 255, "сиреневый"),
    "розов": (255, 90, 165, "розовый"),
    "бирюз": (30, 235, 210, "бирюзовый"),
    "мятн": (80, 245, 180, "мятный"),
    "бел": (255, 255, 255, "белый"),
    "янтар": (255, 150, 20, "янтарный"),
}

_HA_STOP_TOKENS = {
    "включи", "выключи", "отключи", "поставь", "установи", "сделай", "запусти",
    "останови", "открой", "закрой", "приоткрой", "приглуши", "убавь", "прибавь",
    "уменьши", "увеличь", "поменяй", "смени", "переключи", "подними", "опусти",
    "цвет", "яркость", "температуру", "температура", "громкость", "звук", "режим",
    "на", "в", "во", "до", "по", "с", "для", "от", "и", "к", "пожалуйста", "джарвис",
    "процент", "процента", "процентов", "градус", "градуса", "градусов", "кельвин",
    "сейчас", "чуть", "немного", "слегка", "пожалуйста", "быстро",
}

_INTERNAL_ENTITY_PREFIXES = (
    "light.dzharvis_", "switch.dzharvis_", "number.dzharvis_",
    "input_boolean.virtual_", "input_boolean.v_",
    "input_text.v_", "input_select.v_",
    "input_number.v_bri_", "input_number.v_ct_",
    "input_number.v_curtain_", "input_number.v_fan_", "input_number.v_tv_",
)

_CONTROLLABLE_DOMAINS = (
    "light", "switch", "climate", "cover", "fan", "humidifier",
    "media_player", "vacuum", "number", "input_number", "lock", "scene", "script",
)


def _ru_stem_simple(word: str) -> str:
    w = word.lower().replace("ё", "е").strip()
    if len(w) <= 3:
        return w
    s = re.sub(
        r'(?:ами|ями|ого|его|ому|ему|ими|ыми|ой|ей|ий|ый|ая|яя|ое|ее|ые|ие|ов|ев|ам|ям|ах|ях|ую|юю|ом|ем|у|ю|е|ы|и|а|я|о)$',
        '',
        w,
    )
    return s if len(s) >= 3 else w


def _expand_query_stems(q_low: str) -> list[str]:
    norm = q_low.lower().replace("ё", "е")
    tokens = [t for t in re.findall(r'[a-zа-я0-9]+', norm) if t not in _HA_STOP_TOKENS]
    stems: list[str] = []
    aliases = {
        "тв": "телевиз",
        "телик": "телевиз",
        "кондей": "кондицион",
        "кондер": "кондицион",
        "лампа": "свет",
        "лампы": "свет",
        "лампу": "свет",
        "люстра": "свет",
        "люстру": "свет",
        "светильник": "свет",
        "занавески": "штор",
        "гардины": "штор",
        "жалюзи": "штор",
        "роллеты": "штор",
        "кулер": "вентилят",
        "обдув": "вентилят",
        "пылесос": "валер",
        "лента": "подсветк",
        "ленту": "подсветк",
        "ленты": "подсветк",
        "ленте": "подсветк",
        "светодиодная": "подсветк",
        "светодиодную": "подсветк",
        "wled": "подсветк",
        "влед": "подсветк",
        "гирлянда": "подсветк",
        "гирлянду": "подсветк",
    }
    for tok in tokens:
        if len(tok) < 3 and tok not in aliases:
            continue
        st = _ru_stem_simple(tok)
        if st not in stems:
            stems.append(st)
        if tok in aliases and aliases[tok] not in stems:
            stems.append(aliases[tok])
    return stems


def _resolve_entities_from_query(
    hass: HomeAssistant,
    q_low: str,
    domains: tuple[str, ...] = _CONTROLLABLE_DOMAINS,
    area_eids: set[str] | None = None,
    prefer_tv_mp: bool = False,
) -> list[tuple[float, Any]]:
    """Dynamically rank HA entities matching friendly_name, aliases, and HA Area."""
    stems = _expand_query_stems(q_low)
    if not stems and not area_eids:
        return []

    scored: list[tuple[float, Any]] = []
    for st in hass.states.async_all():
        eid = st.entity_id
        dom = eid.split(".", 1)[0]
        if dom not in domains:
            continue
        if eid.startswith(_INTERNAL_ENTITY_PREFIXES):
            continue
        if st.state in ("unavailable", "unknown") and dom not in ("scene", "script"):
            continue
        fn = (st.attributes.get("friendly_name") or eid.split(".", 1)[1]).lower().replace("ё", "е")
        fn_words = [w for w in re.findall(r'[a-zа-я0-9]+', fn) if len(w) >= 2]
        fn_stems = {_ru_stem_simple(w) for w in fn_words}

        score = 0.0
        for q_st in stems:
            if q_st in fn_stems or q_st in fn_words:
                score += 2.4
            elif len(q_st) >= 5 and q_st in fn:
                score += 2.0
            elif len(q_st) >= 4 and any(fs.startswith(q_st[:4]) or q_st.startswith(fs[:4]) for fs in fn_stems if len(fs) >= 4):
                score += 1.6
        if area_eids and eid in area_eids:
            score += 2.5
        if prefer_tv_mp and dom == "media_player":
            dc = (st.attributes.get("device_class") or "").lower()
            if dc == "tv" or "виртуал" in fn:
                score += 3.0
            if st.state in ("playing", "on", "paused"):
                score += 1.0
        if score >= 1.5:
            scored.append((score, st))

    scored.sort(key=lambda item: (-item[0], item[1].entity_id))
    return scored


_RU_LIGHT_EFFECTS: list[tuple[str, str, str]] = [
    (r'\b(?:выключ\w*\s+эффект\w*|без\s+эффект\w*|обычн\w*|ровн\w*|статич\w*|сплошн\w*|стандарт\w*)\b', "Solid", "обычный свет"),
    (r'\b(?:радуг\w*|радуж\w*)\b', "Rainbow", "Радуга"),
    (r'\b(?:аврор\w*|северн\w*\s+сиян\w*)\b', "Aurora", "Северное сияние"),
    (r'\b(?:ог[оө]н\w*|огн\w*|плам\w*|кост[её]?р\w*|камин\w*)\b', "Fire 2012", "Огонь"),
    (r'\bдыхан\w*\b', "Breathe", "Дыхание"),
    (r'\b(?:перелив\w*|смен\w*\s+цвет\w*|разноцвет\w*)\b', "Colorloop", "Перелив цветов"),
    (r'\b(?:мерцан\w*|зв[её]зд\w*)\b', "Twinkle", "Мерцание"),
    (r'\b(?:искр\w*|бл[её]ст\w*)\b', "Sparkle", "Искры"),
    (r'\b(?:метеор\w*|комет\w*)\b', "Meteor", "Метеор"),
    (r'\bсвеч\w*\b', "Candle", "Свеча"),
    (r'\b(?:бегущ\w*|змейк\w*|волн\w*)\b', "Chase", "Бегущие огни"),
    (r'\b(?:строб\w*|диско\w*|светомуз\w*)\b', "Strobe", "Стробоскоп"),
    (r'\b(?:салют\w*|фейерверк\w*)\b', "Fireworks", "Фейерверк"),
    (r'\b(?:молн\w*|гроз\w*)\b', "Lightning", "Молния"),
    (r'\bдожд\w*\b', "Rain", "Дождь"),
    (r'\b(?:океан\w*|мор(?:е|я|ю|ем|ск\w*))\b', "Pacifica", "Океан"),
    (r'\bматриц\w*\b', "Matrix", "Матрица"),
    (r'\bплазм\w*\b', "Plasma", "Плазма"),
    (r'\bзатухан\w*\b', "Fade", "Затухание"),
    (r'\bмиган\w*\b', "Blink", "Мигание"),
]


def _match_light_effect(q_low: str, effect_list: list[str] | None = None) -> tuple[str, str] | None:
    """Match a WLED/light effect from Russian keywords or exact English effect name."""
    norm = q_low.lower().replace("ё", "е")
    avail_map = {str(e).lower(): str(e) for e in (effect_list or [])}
    for pat, fx_name, ru_label in _RU_LIGHT_EFFECTS:
        if re.search(pat, norm):
            if not avail_map:
                return fx_name, ru_label
            if fx_name.lower() in avail_map:
                return avail_map[fx_name.lower()], ru_label
    if avail_map:
        tokens = set(re.findall(r'[a-z0-9]+', norm))
        for raw_low, orig_fx in avail_map.items():
            if len(raw_low) >= 4 and (raw_low in norm or raw_low in tokens):
                return orig_fx, orig_fx
    return None


async def _async_handle_smart_device_control(
    hass: HomeAssistant,
    q_low: str,
    chat_log: conversation.ChatLog | None = None,
) -> str | None:
    """Unified fast controller for TV audio, dimmable/RGB/CT lights, climate, covers, fans, and dynamic entities."""
    t_num = _replace_ru_numbers(q_low).replace("ё", "е")
    is_question = bool(
        "?" in q_low
        or re.search(r'\b(ли|какая|какой|какие|сколько|открыт[аыо]?|закрыт[аыо]?|включен[аыо]?|выключен[аыо]?)\b', t_num)
    )
    if is_question:
        return None
    if re.match(
        r'^(?:пожалуйста\s+|джарвис\s+)?(?:нарису\w*|рису\w*|изобраз\w*|сгенериру\w*\s+(?:картин\w*|изображен\w*|парол\w*)|создай\s+(?:картин\w*|изображен\w*)|придума\w*|сочин\w*)\b',
        q_low.strip(),
    ):
        return None
    # If an unsplit utterance targets 2+ distinct device types with separate numbers (e.g. "яркость 25% и шторы на 20%"),
    # delegate to Gemini Function Calling so both devices are adjusted cleanly.
    if len(re.findall(r'\b\d+\b', t_num)) >= 2:
        matched_cats = sum([
            bool(re.search(r'\b(штор\w*|занавеск\w*|жалюз\w*)\b', t_num)),
            bool(re.search(r'\b(яркост\w*|свет\w*|ламп\w*|подсветк\w*|цвет\w*)\b', t_num)),
            bool(re.search(r'\b(кондиционер\w*|т[её]пл\w*\s+пол\w*|температур\w*|градус\w*)\b', t_num)),
            bool(re.search(r'\b(вентилятор\w*|вытяжк\w*)\b', t_num)),
            bool(re.search(r'\b(телевизор\w*|тв|звук\w*|громкост\w*)\b', t_num)),
        ])
        if matched_cats >= 2:
            return None
    area_name, area_prep, area_eids = _detect_area_from_query(hass, q_low)

    on_cmd = bool(re.search(r'\b(включ\w*|зажг\w*|зажж\w*|запуст\w*|вруб\w*|активир\w*)\b', t_num))
    off_cmd = bool(re.search(r'\b(выключ\w*|отключ\w*|погас\w*|потуш\w*|останов\w*|выруб\w*)\b', t_num))

    # 1. TV / Non-speaker Media Player audio & source controls
    is_tv_target = bool(re.search(r'\b(телевизор\w*|тв|телик\w*|samsung)\b', t_num))
    is_mute_cmd = bool(
        re.search(r'\b(без\s+звука|заглуш\w*|мут|размут\w*)\b', t_num)
        or (
            re.search(r'\b(выключ\w*|отключ\w*|убер\w*|включ\w*|верн\w*)\b', t_num)
            and re.search(r'\bзвук\w*\b', t_num)
        )
    )
    is_tv_audio_or_source = is_tv_target and bool(
        is_mute_cmd
        or re.search(r'\b(громкост\w*|звук\w*|погромче|громче|потише|тише|прибав\w*|убав\w*|источник\w*|вход\w*|канал\w*|youtube|ютуб\w*|кинопоиск\w*|hdmi)\b', t_num)
    )
    if is_tv_audio_or_source:
        tv_cands = _resolve_entities_from_query(hass, "телевизор", domains=("media_player",), prefer_tv_mp=True)
        tv_st = tv_cands[0][1] if tv_cands else None
        if not tv_st:
            for s in hass.states.async_all("media_player"):
                if s.state not in ("unavailable", "unknown") and (
                    (s.attributes.get("device_class") == "tv") or "телевиз" in (s.attributes.get("friendly_name") or "").lower()
                ):
                    tv_st = s
                    break
        if tv_st:
            eid = tv_st.entity_id
            title = tv_st.attributes.get("friendly_name") or "Телевизор"
            if is_mute_cmd:
                unmute = bool(re.search(r'\b(включ\w*|верн\w*|размут\w*)\b', t_num)) and "без звука" not in t_num
                await hass.services.async_call(
                    "media_player", "volume_mute", {"entity_id": eid, "is_volume_muted": (not unmute)}, blocking=True
                )
                return f"Звук на телевизоре {'включён' if unmute else 'выключен'}."

            # Select source if mentioned
            src_list = tv_st.attributes.get("source_list") or []
            if src_list and re.search(r'\b(источник\w*|вход\w*|youtube|ютуб\w*|кинопоиск\w*|hdmi|тв\s*канал\w*|каналы)\b', t_num):
                wanted = t_num.replace("ютуб", "youtube")
                for src in src_list:
                    sl = str(src).lower()
                    if sl in wanted or (sl == "youtube" and "youtube" in wanted) or ("кинопоиск" in wanted and "кинопоиск" in sl) or ("hdmi" in wanted and "hdmi" in sl):
                        await hass.services.async_call(
                            "media_player", "select_source", {"entity_id": eid, "source": src}, blocking=True
                        )
                        return f"Переключил {title} на {src}."

            # Explicit volume % / 1..100 or relative up/down
            cur_v = float(tv_st.attributes.get("volume_level") or 0.3)
            m_pct = re.search(r'\b(\d{1,3})\s*(?:%|процент\w*)?', t_num)
            if m_pct and not re.search(r'\bhdmi\s*' + re.escape(m_pct.group(1)), t_num):
                val = max(0, min(100, int(m_pct.group(1))))
                await hass.services.async_call(
                    "media_player", "volume_set", {"entity_id": eid, "volume_level": round(val / 100.0, 2)}, blocking=True
                )
                return f"Громкость телевизора установлена на {val}%."
            if re.search(r'\b(погромче|громче|прибав\w*|увелич\w*)\b', t_num):
                nxt = min(1.0, round(cur_v + 0.1, 2))
                await hass.services.async_call("media_player", "volume_set", {"entity_id": eid, "volume_level": nxt}, blocking=True)
                return f"Сделал телевизор громче — {round(nxt * 100)}%."
            if re.search(r'\b(потише|тише|убав\w*|уменьш\w*)\b', t_num):
                nxt = max(0.0, round(cur_v - 0.1, 2))
                await hass.services.async_call("media_player", "volume_set", {"entity_id": eid, "volume_level": nxt}, blocking=True)
                return f"Сделал телевизор тише — {round(nxt * 100)}%."

    # 2. Curtains / Covers
    if re.search(r'\b(штор\w*|занавеск\w*|жалюз\w*|ролет\w*|ворота\w*)\b', t_num):
        cands = _resolve_entities_from_query(hass, t_num, domains=("cover",), area_eids=area_eids)
        if not cands:
            cands = [(1.0, s) for s in hass.states.async_all("cover") if not area_eids or s.entity_id in area_eids]
        if cands:
            targets = [cands[0][1]]
            if not area_eids and re.search(r'\b(вс[её]|везде|оба|обе)\b', t_num):
                targets = [s for _, s in cands]
            eids = [s.entity_id for s in targets]
            names = format_list_ru([(s.attributes.get("friendly_name") or s.entity_id) for s in targets])
            m_pos = re.search(r'\b(\d{1,3})\b', t_num)
            pos: int | None = None
            if m_pos:
                pos = max(0, min(100, int(m_pos.group(1))))
            elif re.search(r'\b(наполовину|половину|полшторы)\b', t_num):
                pos = 50
            elif re.search(r'\bприоткр\w*\b', t_num):
                pos = 30
            if pos is not None:
                await hass.services.async_call("cover", "set_cover_position", {"entity_id": eids, "position": pos}, blocking=True)
                return f"{names}: установлено положение {pos}%."
            if re.search(r'\bостанов\w*\b', t_num):
                await hass.services.async_call("cover", "stop_cover", {"entity_id": eids}, blocking=True)
                return f"{names}: остановлены."
            if re.search(r'\bзакр(?:ой|ойте|ыть)\b', t_num):
                await hass.services.async_call("cover", "close_cover", {"entity_id": eids}, blocking=True)
                return f"{_FX_OFF_PREFIX}{names} закрыты."
            if re.search(r'\b(?:откр(?:ой|ойте|ыть)|раскр(?:ой|ойте|ыть))\b', t_num):
                await hass.services.async_call("cover", "open_cover", {"entity_id": eids}, blocking=True)
                return f"{_FX_ON_PREFIX}{names} открыты."

    # 3. Climate (AC / Floor heating / Thermostat)
    is_climate_kw = bool(
        re.search(r'\b(кондиционер\w*|климат\w*|т[её]пл\w*\s+пол\w*|термостат\w*|обогрев\w*)\b', t_num)
        or re.search(r'\b\d{2}\s*(?:градус\w*|°)\b', t_num)
        or re.search(r'\b(потеплее|похолоднее|попрохладнее|охлаждени\w*)\b', t_num)
    )
    if is_climate_kw and not re.search(r'\b(цвет|ламп|свет|кельвин)\b', t_num):
        clim_cands = _resolve_entities_from_query(hass, t_num, domains=("climate",), area_eids=area_eids)
        if not clim_cands:
            all_clim = hass.states.async_all("climate")
            if all_clim:
                clim_cands = [(1.0, all_clim[0])]
        if clim_cands:
            st = clim_cands[0][1]
            eid = st.entity_id
            title = st.attributes.get("friendly_name") or eid
            modes = [str(m).lower() for m in (st.attributes.get("hvac_modes") or [])]
            cur_t = float(st.attributes.get("temperature") or 22.0)

            m_temp = re.search(r'\b(1[5-9]|2\d|3[0-5])(?:[.,]([05]))?\b', t_num)
            if m_temp:
                target_t = float(m_temp.group(1) + ("." + m_temp.group(2) if m_temp.group(2) else ""))
                default_mode = "cool" if "cool" in modes else ("heat" if "heat" in modes else "auto")
                if str(st.state).lower() == "off" and default_mode in modes:
                    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": default_mode}, blocking=True)
                await hass.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": target_t}, blocking=True)
                return f"{title}: установил температуру {target_t:g}°C."
            if re.search(r'\b(потеплее|прибав\w*\s+тепл\w*|пожарче)\b', t_num):
                nxt = min(float(st.attributes.get("max_temp") or 30), cur_t + 2.0)
                await hass.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": nxt}, blocking=True)
                return f"{title}: прибавил до {nxt:g}°C."
            if re.search(r'\b(попрохладнее|похолоднее|убав\w*\s+темп\w*)\b', t_num):
                nxt = max(float(st.attributes.get("min_temp") or 16), cur_t - 2.0)
                await hass.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": nxt}, blocking=True)
                return f"{title}: снизил до {nxt:g}°C."
            if off_cmd and "пол" in t_num:
                await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": "off"}, blocking=True)
                return f"{_FX_OFF_PREFIX}{title} выключен."
            if on_cmd and "пол" in t_num:
                mode = "heat" if "heat" in modes else "auto"
                await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": mode}, blocking=True)
                return f"{_FX_ON_PREFIX}{title} включён."

    # 4. Fans & Target Humidity / Numbers
    if re.search(r'\b(вентилятор\w*|вытяжк\w*|кулер\w*)\b', t_num):
        fan_cands = _resolve_entities_from_query(hass, t_num, domains=("fan",), area_eids=area_eids)
        if not fan_cands:
            all_fans = hass.states.async_all("fan")
            if all_fans:
                fan_cands = [(1.0, all_fans[0])]
        if fan_cands:
            st = fan_cands[0][1]
            eid = st.entity_id
            title = st.attributes.get("friendly_name") or eid
            presets = st.attributes.get("preset_modes") or []
            for p in presets:
                if _ru_stem_simple(str(p)) in t_num or str(p).lower() in t_num:
                    await hass.services.async_call("fan", "set_preset_mode", {"entity_id": eid, "preset_mode": p}, blocking=True)
                    return f"{title}: включён режим «{p}»."
            m_pct = re.search(r'\b(\d{1,3})\b', t_num)
            if m_pct:
                pct = max(0, min(100, int(m_pct.group(1))))
                await hass.services.async_call("fan", "set_percentage", {"entity_id": eid, "percentage": pct}, blocking=True)
                return f"{title}: скорость {pct}%."
            if off_cmd or on_cmd:
                await hass.services.async_call("fan", "turn_off" if off_cmd else "turn_on", {"entity_id": eid}, blocking=True)
                pref = _FX_OFF_PREFIX if off_cmd else _FX_ON_PREFIX
                return f"{pref}{title} {'выключен' if off_cmd else 'включён'}."

    if re.search(r'\bвлажност\w*\b', t_num) and re.search(r'\b\d{2}\b', t_num):
        num_cands = _resolve_entities_from_query(hass, "влажность", domains=("humidifier", "number", "input_number"))
        if num_cands:
            st = num_cands[0][1]
            eid = st.entity_id
            dom = eid.split(".")[0]
            val = max(20, min(90, int(re.search(r'\b(\d{2})\b', t_num).group(1))))
            svc = "set_humidity" if dom == "humidifier" else "set_value"
            key = "humidity" if dom == "humidifier" else "value"
            await hass.services.async_call(dom, svc, {"entity_id": eid, key: val}, blocking=True)
            return f"Целевая влажность установлена на {val}%."

    # 4b. WLED Controls (palettes, presets, speed, intensity)
    has_wled_target = bool(re.search(r'\b(подсветк\w*|лент\w*|wled|влед|гирлянд\w*|эффект\w*|палитр\w*|пресет\w*)\b', t_num))
    if hass.states.get("select.wled_color_palette") and re.search(r'\bпалитр\w*\b', t_num):
        pal_st = hass.states.get("select.wled_color_palette")
        pal_opts = list(pal_st.attributes.get("options") or [])
        ru_pal_map = {
            r'океан|\bмор(?:е|я|ю|ем|ск\w*)': 'Ocean',
            r'радуг|радуж': 'Rainbow',
            r'огон|огн|плам': 'Fire',
            r'аврор|северн\w*\s+сиян': 'Aurora',
            r'лав[ауые]': 'Lava',
            r'лес': 'Forest',
            r'закат': 'Sunset',
            r'вечерин|пати': 'Party',
            r'пастел': 'Pastel',
            r'сакур': 'Sakura',
            r'пляж': 'Beach',
            r'облак|туч': 'Cloud',
            r'бирюз|циан': 'Cyane',
            r'осен': 'Autumn',
            r'л[её]д|ледян': 'Icefire',
            r'стандарт|обычн|умолчан': 'Default',
            r'винтаж': 'Vintage',
            r'конфет|слад': 'Candy',
            r'контраст|температур': 'Temperature',
            r'красн.*син': 'Red & Blue',
            r'зефир|розов': 'Light Pink',
            r'вечер|сумерк|апрел': 'April Night',
        }
        chosen_pal = None
        for pat, eng in ru_pal_map.items():
            if re.search(pat, t_num) and eng in pal_opts:
                chosen_pal = eng
                break
        if not chosen_pal and pal_opts:
            for opt in pal_opts:
                if opt.lower() in t_num:
                    chosen_pal = opt
                    break
        if chosen_pal:
            await hass.services.async_call("select", "select_option", {"entity_id": "select.wled_color_palette", "option": chosen_pal}, blocking=True)
            return f"Установил палитру WLED «{chosen_pal}»."
        return "Назовите палитру для подсветки, например: океан, радуга, огонь, аврора, закат, лес или сакура."

    if (
        hass.states.get("select.wled_preset")
        and re.search(r'\bпресет\w*\b', t_num)
        and re.search(r'\b(включ\w*|постав\w*|выбер\w*|смен\w*|запуст\w*|активир\w*)\b', t_num)
        and not re.search(r'\b(созда\w*|сдела\w*|придума\w*|говор\w*|сохран\w*|допиш\w*|напиш\w*|добав\w*|протест\w*|тестир\w*)\b', t_num)
    ):
        ps_st = hass.states.get("select.wled_preset")
        ps_opts = list(ps_st.attributes.get("options") or [])
        if ps_st.state in ("unavailable", "unknown") or not ps_opts:
            return "В WLED пока не создано ни одного пресета — их можно сохранить в веб-интерфейсе ленты."
        q_ps = re.sub(r'\b(включ\w*|постав\w*|выбер\w*|смен\w*|пресет\w*|подсветк\w*|лент\w*|wled|влед|на)\b', ' ', t_num).strip()
        chosen_ps = None
        for opt in ps_opts:
            if q_ps and (q_ps == opt.lower() or q_ps in opt.lower() or opt.lower() in q_ps):
                chosen_ps = opt
                break
        if chosen_ps:
            await hass.services.async_call("select", "select_option", {"entity_id": "select.wled_preset", "option": chosen_ps}, blocking=True)
            return f"Включил пресет WLED «{chosen_ps}»."
        return f"Не нашёл такой пресет WLED. Доступные: {', '.join(ps_opts[:6])}."

    if hass.states.get("number.wled_speed") and has_wled_target and re.search(r'\b(скорост\w*|быстр\w*|медлен\w*|ускор\w*|замедл\w*)\b', t_num):
        sp_st = hass.states.get("number.wled_speed")
        try:
            cur_sp = int(float(sp_st.state))
        except (TypeError, ValueError):
            cur_sp = 128
        m_sp = re.search(r'\b(\d{1,3})\s*(?:%|процент\w*)?', t_num)
        if m_sp:
            raw_v = int(m_sp.group(1))
            if re.search(r'(%|процент)', t_num) or raw_v <= 100:
                pct = max(0, min(100, raw_v))
                new_sp = max(0, min(255, round(pct * 255 / 100)))
                lbl_sp = f"{pct}%"
            else:
                new_sp = max(0, min(255, raw_v))
                lbl_sp = f"{round(new_sp * 100 / 255)}%"
        elif re.search(r'\b(максим\w*|на\s+всю)\b', t_num):
            new_sp, lbl_sp = 255, "100%"
        elif re.search(r'\b(миним\w*)\b', t_num):
            new_sp, lbl_sp = 15, "6%"
        elif re.search(r'\b(быстр\w*|ускор\w*|прибав\w*|увелич\w*|больше)\b', t_num):
            new_sp = min(255, cur_sp + 50)
            lbl_sp = f"{round(new_sp * 100 / 255)}%"
        else:
            new_sp = max(10, cur_sp - 50)
            lbl_sp = f"{round(new_sp * 100 / 255)}%"
        await hass.services.async_call("number", "set_value", {"entity_id": "number.wled_speed", "value": new_sp}, blocking=True)
        return f"Скорость эффекта подсветки установлена на {lbl_sp}."

    if hass.states.get("number.wled_intensity") and (has_wled_target or re.search(r'\bинтенсивн\w*\b', t_num)) and re.search(r'\b(интенсивн\w*|насыщенн\w*)\b', t_num):
        ix_st = hass.states.get("number.wled_intensity")
        try:
            cur_ix = int(float(ix_st.state))
        except (TypeError, ValueError):
            cur_ix = 128
        m_ix = re.search(r'\b(\d{1,3})\s*(?:%|процент\w*)?', t_num)
        if m_ix:
            raw_v = int(m_ix.group(1))
            if re.search(r'(%|процент)', t_num) or raw_v <= 100:
                pct = max(0, min(100, raw_v))
                new_ix = max(0, min(255, round(pct * 255 / 100)))
                lbl_ix = f"{pct}%"
            else:
                new_ix = max(0, min(255, raw_v))
                lbl_ix = f"{round(new_ix * 100 / 255)}%"
        elif re.search(r'\b(максим\w*|на\s+всю)\b', t_num):
            new_ix, lbl_ix = 255, "100%"
        elif re.search(r'\b(миним\w*)\b', t_num):
            new_ix, lbl_ix = 20, "8%"
        elif re.search(r'\b(больше|увелич\w*|прибав\w*|выше)\b', t_num):
            new_ix = min(255, cur_ix + 50)
            lbl_ix = f"{round(new_ix * 100 / 255)}%"
        else:
            new_ix = max(10, cur_ix - 50)
            lbl_ix = f"{round(new_ix * 100 / 255)}%"
        await hass.services.async_call("number", "set_value", {"entity_id": "number.wled_intensity", "value": new_ix}, blocking=True)
        return f"Интенсивность эффекта подсветки установлена на {lbl_ix}."

    # 5. Lights: brightness %, relative dim/brighten, RGB color, color temperature
    color_match: tuple[int, int, int, str] | None = None
    for c_stem, c_vals in _RU_COLOR_MAP.items():
        if re.search(rf'\b{c_stem}[а-я]*\b', t_num):
            color_match = c_vals
            break

    is_warm_ct = bool(re.search(r'\bт[её]пл\w*\b', t_num) and re.search(r'\b(свет\w*|цвет\w*|оттен\w*|тон\w*|подсветк\w*|ламп\w*|освещен\w*)\b', t_num))
    is_neutral_ct = bool(re.search(r'\bнейтрал\w*\b', t_num) and re.search(r'\b(свет\w*|цвет\w*|подсветк\w*|ламп\w*)\b', t_num))
    is_cool_ct = bool(re.search(r'\b(холодн\w*|дневн\w*)\b', t_num) and re.search(r'\b(свет\w*|цвет\w*|оттен\w*|подсветк\w*|ламп\w*)\b', t_num))
    m_kelvin = re.search(r'\b(2\d{3}|3\d{3}|4\d{3}|5\d{3}|6\d{3})\s*(?:к|k|кельвин\w*)?\b', t_num) if re.search(r'\b(кельвин|свет|ламп|подсветк)\b', t_num) else None

    has_bri_kw = bool(
        re.search(r'\b(яркост\w*|ярче|поярче|тускл\w*|потускл\w*|приглуш\w*|потемнее|темнее|наполовину|полсилы|максим\w*|миним\w*|процент\w*|%)\b', t_num)
    )
    all_effect_lists: list[str] = []
    for ls in hass.states.async_all("light"):
        for eff in (ls.attributes.get("effect_list") or []):
            if eff not in all_effect_lists:
                all_effect_lists.append(eff)
    effect_match = _match_light_effect(t_num, all_effect_lists)
    has_light_kw = bool(re.search(r'\b(свет\w*|ламп\w*|люстр\w*|подсветк\w*|клавиатур\w*|лент\w*|wled|влед|гирлянд\w*|эффект\w*|режим\w*)\b', t_num)) or bool(area_eids)

    if (color_match or is_warm_ct or is_neutral_ct or is_cool_ct or m_kelvin or has_bri_kw or effect_match) and (has_light_kw or color_match or has_bri_kw or effect_match):
        light_cands = _resolve_entities_from_query(hass, t_num, domains=("light",), area_eids=area_eids)
        light_cands = [(sc, s) for sc, s in light_cands if not s.entity_id.startswith("light.dzharvis_")]
        targets: list[Any] = []
        if light_cands and not re.search(r'\b(везде|вс[её]х?|во\s+всех)\b', t_num):
            targets = [light_cands[0][1]]
        else:
            all_lights = [s for s in hass.states.async_all("light") if not s.entity_id.startswith("light.dzharvis_")]
            if re.search(r'\b(везде|вс[её]х?|во\s+всех)\b', t_num):
                targets = all_lights
            elif effect_match:
                fx_lights = [s for s in all_lights if s.attributes.get("effect_list")]
                targets = fx_lights if fx_lights else all_lights[:1]
            else:
                on_lights = [s for s in all_lights if s.state == "on"]
                targets = on_lights if on_lights else ([hass.states.get("light.svet_v_zale")] if hass.states.get("light.svet_v_zale") else all_lights[:1])
        targets = [t for t in targets if t is not None]

        if targets:
            # Check percentage / relative brightness
            bri_pct: int | None = None
            m_pct = re.search(r'\b(\d{1,3})\s*(?:%|процент\w*)?', t_num)
            if has_bri_kw or (has_light_kw and m_pct and not m_kelvin and not effect_match):
                if m_pct and not m_kelvin:
                    bri_pct = max(0, min(100, int(m_pct.group(1))))
                elif re.search(r'\b(наполовину|полсилы)\b', t_num):
                    bri_pct = 50
                elif re.search(r'\b(максим\w*|на\s+всю|на\s+полную)\b', t_num):
                    bri_pct = 100
                elif re.search(r'\b(миним\w*)\b', t_num):
                    bri_pct = 10
                elif re.search(r'\b(ярче|поярче|прибав\w*|увелич\w*)\b', t_num):
                    cur_b = targets[0].attributes.get("brightness")
                    cur_pct = round(float(cur_b) / 255 * 100) if cur_b is not None else 50
                    bri_pct = min(100, max(15, cur_pct + 25))
                elif re.search(r'\b(тускл\w*|потускл\w*|приглуш\w*|потемнее|темнее|убав\w*|уменьш\w*)\b', t_num):
                    cur_b = targets[0].attributes.get("brightness")
                    cur_pct = round(float(cur_b) / 255 * 100) if cur_b is not None else 80
                    bri_pct = max(10, min(95, cur_pct - 25))

            kelvin: int | None = None
            if m_kelvin:
                kelvin = max(2000, min(6500, int(m_kelvin.group(1))))
            elif is_warm_ct:
                kelvin = 2700
            elif is_neutral_ct:
                kelvin = 4000
            elif is_cool_ct:
                kelvin = 5500

            if bri_pct == 0:
                await hass.services.async_call("light", "turn_off", {"entity_id": [t.entity_id for t in targets]}, blocking=True)
                return f"{_FX_OFF_PREFIX}{format_list_ru([t.attributes.get('friendly_name') or t.entity_id for t in targets])}: выключил."

            if bri_pct is not None or color_match is not None or kelvin is not None or effect_match is not None:
                done_names: list[str] = []
                applied_effect_label: str | None = None
                for t in targets:
                    modes = set(t.attributes.get("supported_color_modes") or [])
                    t_effects = t.attributes.get("effect_list") or []
                    svc_data: dict[str, Any] = {"entity_id": t.entity_id}
                    if bri_pct is not None:
                        svc_data["brightness_pct"] = bri_pct
                    if color_match is not None and (not modes or any(m in modes for m in ("rgb", "rgbw", "rgbww", "hs", "xy"))):
                        svc_data["rgb_color"] = [color_match[0], color_match[1], color_match[2]]
                    elif kelvin is not None:
                        if not modes or "color_temp" in modes:
                            svc_data["color_temp_kelvin"] = kelvin
                        elif any(m in modes for m in ("rgb", "rgbw", "rgbww", "hs", "xy")):
                            if kelvin <= 3200:
                                svc_data["rgb_color"] = [255, 166, 87]
                            elif kelvin <= 4500:
                                svc_data["rgb_color"] = [255, 228, 206]
                            else:
                                svc_data["rgb_color"] = [240, 246, 255]
                    if effect_match is not None and t_effects:
                        eff_name, eff_label = effect_match
                        if eff_name in t_effects:
                            svc_data["effect"] = eff_name
                            applied_effect_label = eff_label
                    if len(svc_data) > 1:
                        await hass.services.async_call("light", "turn_on", svc_data, blocking=True)
                        done_names.append(t.attributes.get("friendly_name") or t.entity_id)

                if done_names:
                    parts_desc: list[str] = []
                    if bri_pct is not None:
                        parts_desc.append(f"яркость {bri_pct}%")
                    if color_match is not None:
                        parts_desc.append(f"{color_match[3]} цвет")
                    if kelvin is not None:
                        parts_desc.append(f"температура {kelvin} Кельвинов")
                    if applied_effect_label is not None and not parts_desc:
                        return f"{format_list_ru(done_names)}: включён эффект «{applied_effect_label}»."
                    if applied_effect_label is not None:
                        parts_desc.append(f"эффект «{applied_effect_label}»")
                    return f"{format_list_ru(done_names)}: установлено {', '.join(parts_desc)}."

    # 6. Dynamic fallback for simple on/off across ANY HA entity
    if on_cmd or off_cmd:
        dyn = _resolve_entities_from_query(hass, q_low, area_eids=area_eids)
        if dyn:
            top = dyn[0][1]
            eid = top.entity_id
            dom = eid.split(".")[0]
            title = top.attributes.get("friendly_name") or eid
            if dom == "vacuum":
                svc = "return_to_base" if off_cmd else "start"
                verb = "отправлен на базу" if off_cmd else "запущен"
            elif dom == "cover":
                svc = "close_cover" if off_cmd else "open_cover"
                verb = "закрыты" if off_cmd else "открыты"
            else:
                svc = "turn_off" if off_cmd else "turn_on"
                verb = "выключено" if off_cmd else "включено"
            await hass.services.async_call(dom, svc, {"entity_id": eid}, blocking=True)
            pref = _FX_OFF_PREFIX if off_cmd else _FX_ON_PREFIX
            return f"{pref}{title}: {verb}."

    return None


def _build_ha_tools_catalog(hass: HomeAssistant) -> str:
    """Compact live inventory of controllable HA entities and key sensors for Gemini function calling."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
    area_reg = ar.async_get(hass)
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    area_names = {a.id: a.name for a in area_reg.async_list_areas()}

    lines: list[str] = []
    for st in hass.states.async_all():
        eid = st.entity_id
        dom = eid.split(".", 1)[0]
        if dom not in ("light", "switch", "climate", "cover", "fan", "humidifier", "media_player", "vacuum", "number", "input_number", "select", "sensor"):
            continue
        if eid.startswith(_INTERNAL_ENTITY_PREFIXES):
            continue
        if dom == "select" and not eid.startswith("select.wled_"):
            continue
        if dom == "number" and not eid.startswith("number.wled_"):
            continue
        if dom == "sensor" and st.attributes.get("device_class") not in ("temperature", "humidity", "power"):
            continue
        if dom == "sensor" and "vol_frac" in eid:
            continue
        ent = ent_reg.async_get(eid)
        aid = ent.area_id if ent else None
        if not aid and ent and ent.device_id:
            dev = dev_reg.async_get(ent.device_id)
            aid = dev.area_id if dev else None
        area_lbl = f" [{area_names[aid]}]" if aid and aid in area_names else ""
        fn = st.attributes.get("friendly_name") or eid
        extra: list[str] = []
        if dom == "light":
            if st.attributes.get("brightness") is not None:
                extra.append(f"bri={round(float(st.attributes['brightness']) / 255 * 100)}%")
            if st.attributes.get("rgb_color"):
                extra.append(f"rgb={list(st.attributes['rgb_color'])}")
            if st.attributes.get("effect"):
                extra.append(f"effect={st.attributes.get('effect')}")
            if st.attributes.get("effect_list"):
                sample_fx = [x for x in ("Solid", "Rainbow", "Aurora", "Fire 2012", "Breathe", "Colorloop", "Twinkle", "Sparkle", "Meteor", "Candle", "Pacifica", "Chase") if x in st.attributes["effect_list"]]
                if sample_fx:
                    extra.append(f"effects={sample_fx}")
        elif dom == "select":
            if st.attributes.get("options"):
                extra.append(f"options={st.attributes['options'][:12]}")
        elif dom == "climate":
            extra.append(f"target={st.attributes.get('temperature')}°C")
            if st.attributes.get("current_temperature") is not None:
                extra.append(f"cur={st.attributes.get('current_temperature')}°C")
            extra.append(f"modes={st.attributes.get('hvac_modes')}")
        elif dom == "cover":
            extra.append(f"pos={st.attributes.get('current_position')}%")
        elif dom == "fan":
            extra.append(f"pct={st.attributes.get('percentage')}%")
            if st.attributes.get("preset_modes"):
                extra.append(f"presets={st.attributes.get('preset_modes')}")
        elif dom == "media_player":
            if st.attributes.get("volume_level") is not None:
                extra.append(f"vol={round(float(st.attributes['volume_level']) * 100)}%")
            if st.attributes.get("is_volume_muted") is not None:
                extra.append(f"muted={st.attributes.get('is_volume_muted')}")
        elif dom == "sensor":
            u = st.attributes.get("unit_of_measurement") or ""
            extra.append(u)
        ext_s = (" (" + ", ".join(x for x in extra if x) + ")") if extra else ""
        lines.append(f"- {eid}{area_lbl} «{fn}»: {st.state}{ext_s}")
        if len(lines) >= 65:
            break
    return "\n".join(lines)


async def async_query_gemini_with_ha_tools(
    hass: HomeAssistant,
    query: str,
    chat_log: conversation.ChatLog | None = None,
    memory_context: str = "",
    profile_context: str = "",
    brain_context: str = "",
    speaker_role: str = "unknown",
    night_mode: bool = False,
    allow_ollama_fallback: bool = True,
) -> str | None:
    """Use Gemini Function Calling to execute multi-step or nuanced HA device/sensor commands cleanly."""
    catalog = _build_ha_tools_catalog(hass)
    mem_block = "\n".join(x for x in (profile_context, memory_context) if x)
    home_ctx = _build_home_context_snippet(hass, brain_context=brain_context)

    now_h = datetime.now().hour
    extra_rules = ""
    if night_mode or now_h >= 23 or now_h < 6:
        extra_rules += "5) Сейчас ночь: отвечай максимально тихо, кратко и спокойно (1 короткая фраза).\n"
    if speaker_role == "guest" and "Гость" in profile_context:
        extra_rules += "6) Говорит гость (не владелец): отвечай вежливо и нейтрально, не раскрывай личные заметки и детали сервера.\n"

    system_text = (
        "Ты — голосовой ассистент умного дома Джарвис. Говоришь по-русски, кратко (1-2 фразы), без звёздочек и markdown.\n"
        f"Текущее состояние: {home_ctx}\n"
        + (f"[Профиль и память]:\n{mem_block}\n" if mem_block else "")
        + f"[Доступные устройства и датчики HA]:\n{catalog}\n\n"
        "Правила:\n"
        "1) Для управления любыми устройствами ОБЯЗАТЕЛЬНО вызывай call_ha_service с точным entity_id из списка.\n"
        "2) Никогда не придумывай выполнение действия, если не вызвал call_ha_service.\n"
        "3) Для света brightness_pct (0..100), rgb_color ([r,g,b]), kelvin (2000..6500), effect (название эффекта, например Solid/Rainbow/Aurora/Fire 2012/Breathe/Colorloop/Pacifica). Для select сервис select_option и option. Для ТВ muted (true/false) или volume_level (0.0..1.0). Для штор position (0..100). Для климата temperature или hvac_mode.\n"
        "4) Если пользователь просто спрашивает показания/статус датчиков или устройств — отвечай точно по данным выше или вызови get_ha_states.\n"
        "5) Если пользователь просит включить/поставить песню, трек или исполнителя (даже с искажениями STT, например «allenfiel» / «али фила» / «аллен фил» -> «Aly & Fila», «дапа дип» -> «Dapa Deep», «армин ван бюрн ин шарон денадель» -> «Armin van Buuren Sharon den Adel») — обязательно вызывай play_youtube_music, передавая точное имя артиста/трека латиницей; НИКОГДА не подменяй на другого похожего артиста (например Daft Punk или Allen & Envy). Если просит остановить/выключить/поставить на паузу/переключить музыку — вызывай control_youtube_music.\n"
        "6) Если пользователь просит посмотреть через камеру, узнать что сейчас видно на столе/в комнате, кто есть в кадре, поискать событие в архиве камеры или прислать фото с камеры в Telegram — обязательно вызывай inspect_camera.\n"
        + extra_rules
    )

    tools = [{
        "functionDeclarations": [
            {
                "name": "call_ha_service",
                "description": "Вызвать сервис Home Assistant для управления устройством или группой устройств.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "domain": {"type": "STRING", "description": "light, switch, climate, cover, fan, humidifier, media_player, vacuum, input_number, number, select, scene, script"},
                        "service": {"type": "STRING", "description": "turn_on, turn_off, toggle, set_temperature, set_hvac_mode, set_cover_position, open_cover, close_cover, set_percentage, set_preset_mode, select_option, volume_mute, volume_set, select_source, set_value, start, return_to_base"},
                        "entity_id": {"type": "STRING", "description": "Точный entity_id из каталога"},
                        "brightness_pct": {"type": "INTEGER", "description": "Яркость света 0..100"},
                        "effect": {"type": "STRING", "description": "Эффект подсветки (например Solid, Rainbow, Aurora, Fire 2012, Breathe, Colorloop, Pacifica)"},
                        "option": {"type": "STRING", "description": "Выбранное значение для домена select"},
                        "rgb_r": {"type": "INTEGER", "description": "Красный 0..255"},
                        "rgb_g": {"type": "INTEGER", "description": "Зелёный 0..255"},
                        "rgb_b": {"type": "INTEGER", "description": "Синий 0..255"},
                        "color_temp_kelvin": {"type": "INTEGER", "description": "Цветовая температура 2000..6500"},
                        "temperature": {"type": "NUMBER", "description": "Целевая температура °C для climate"},
                        "hvac_mode": {"type": "STRING", "description": "cool, heat, auto, off"},
                        "position": {"type": "INTEGER", "description": "Положение штор 0..100"},
                        "percentage": {"type": "INTEGER", "description": "Скорость вентилятора 0..100"},
                        "preset_mode": {"type": "STRING", "description": "Режим вентилятора"},
                        "is_volume_muted": {"type": "BOOLEAN", "description": "Отключить/включить звук на media_player"},
                        "volume_level": {"type": "NUMBER", "description": "Громкость 0.0..1.0"},
                        "source": {"type": "STRING", "description": "Источник media_player"},
                        "value": {"type": "NUMBER", "description": "Значение для number / input_number"},
                    },
                    "required": ["domain", "service", "entity_id"],
                },
            },
            {
                "name": "get_ha_states",
                "description": "Получить актуальные состояния сущностей указанного домена.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"domain": {"type": "STRING"}},
                    "required": ["domain"],
                },
            },
            {
                "name": "play_youtube_music",
                "description": (
                    "Найти и включить песню, трек, альбом или исполнителя через бесплатный YouTube Music. "
                    "Передавай запрос ТОЧНО как сказал пользователь (или точную послоговую транслитерацию в латиницу, "
                    "например «дапа дип» -> «Dapa Deep», «allenfiel» / «али фила» -> «Aly & Fila»); НИКОГДА не заменяй на другого похожего артиста (вроде Allen & Envy)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Точный исполнитель, название трека или жанр для поиска"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "control_youtube_music",
                "description": "Остановить, поставить на паузу, возобновить, переключить текущую музыку или добавить трек следующим в очередь.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "stop, pause, resume, next, prev или queue_next"},
                        "query": {"type": "STRING", "description": "Запрос трека/артиста (только если action=queue_next)"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "inspect_camera",
                "description": (
                    "Взаимодействовать с камерой наблюдения (Frigate): "
                    "analyze_frame — сделать один кадр и описать ответ на вопрос; "
                    "local_status — 100% локально узнать, кто/сколько человек сейчас в кадре и последние события без отправки кадра в облако; "
                    "visit_history — 100% локально узнать, кто сегодня/за день приходил в комнату или появлялся в кадре; "
                    "send_telegram — отправить текущее фото с камеры в Telegram; "
                    "search_events — семантический поиск событий в локальном архиве Frigate."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "analyze_frame, local_status, visit_history, send_telegram или search_events"},
                        "question": {"type": "STRING", "description": "Вопрос по кадру или запрос поиска в архиве"},
                        "camera": {"type": "STRING", "description": "Имя камеры (по умолчанию avtech)"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "search_memory_and_notes",
                "description": "Искать по долговременной памяти Джарвиса, заметкам для членов семьи и недавним диалогам.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Ключевая тема или вопрос для поиска в памяти и заметках"},
                    },
                    "required": ["query"],
                },
            },
        ]
    }]

    contents: list[dict[str, Any]] = []
    if chat_log and chat_log.content:
        for c in chat_log.content[-4:]:
            if isinstance(c, conversation.UserContent):
                txt = str(c.content).strip()
                if txt:
                    contents.append({"role": "user", "parts": [{"text": txt}]})
            elif isinstance(c, conversation.AssistantContent):
                txt = str(c.content).strip()
                if txt:
                    contents.append({"role": "model", "parts": [{"text": txt}]})
    if not contents or contents[-1].get("role") != "user":
        contents.append({"role": "user", "parts": [{"text": query}]})
    else:
        contents[-1] = {"role": "user", "parts": [{"text": query}]}

    timeout = aiohttp.ClientTimeout(total=8.0)
    connector = aiohttp.TCPConnector(force_close=True)
    executed_toggle_dirs: list[str] = []
    has_other_tool = False
    try:
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            for _step in range(3):
                payload = {
                    "system_instruction": {"parts": [{"text": system_text}]},
                    "contents": contents,
                    "tools": tools,
                    "generationConfig": {"maxOutputTokens": 280, "temperature": 0.2},
                }
                data = await _post_gemini_with_fallback(
                    session,
                    payload,
                    query_label=query,
                    timeout_sec=8.0,
                    allow_ollama_fallback=allow_ollama_fallback,
                )
                if not data:
                    return None

                cand = (data.get("candidates") or [{}])[0]
                content = cand.get("content") or {}
                parts = content.get("parts") or []
                if not parts:
                    return None

                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                    if txt and executed_toggle_dirs and not has_other_tool:
                        if all(d == "on" for d in executed_toggle_dirs):
                            return f"{_FX_ON_PREFIX}{txt}"
                        if all(d == "off" for d in executed_toggle_dirs):
                            return f"{_FX_OFF_PREFIX}{txt}"
                    return txt or None

                contents.append({"role": "model", "parts": parts})
                fn_responses: list[dict[str, Any]] = []
                for fc in fn_calls:
                    fname = fc.get("name", "")
                    args = fc.get("args") or {}
                    result_obj: dict[str, Any]
                    if fname == "get_ha_states":
                        has_other_tool = True
                        dom = str(args.get("domain", "")).strip()
                        res_list = [
                            {"entity_id": s.entity_id, "name": s.attributes.get("friendly_name"), "state": s.state}
                            for s in hass.states.async_all(dom or None)[:25]
                        ]
                        result_obj = {"entities": res_list}
                    elif fname == "call_ha_service":
                        dom = str(args.get("domain", "")).strip()
                        svc = str(args.get("service", "")).strip()
                        eid = str(args.get("entity_id", "")).strip()
                        sdata: dict[str, Any] = {"entity_id": eid}
                        for k in ("brightness_pct", "color_temp_kelvin", "effect", "option", "temperature", "hvac_mode", "position", "percentage", "preset_mode", "is_volume_muted", "volume_level", "source", "value"):
                            if k in args and args[k] is not None:
                                sdata[k] = args[k]
                        if all(k in args and args[k] is not None for k in ("rgb_r", "rgb_g", "rgb_b")):
                            sdata["rgb_color"] = [int(args["rgb_r"]), int(args["rgb_g"]), int(args["rgb_b"])]
                        if len(sdata) == 1 and svc in ("turn_on", "open_cover", "start"):
                            executed_toggle_dirs.append("on")
                        elif len(sdata) == 1 and svc in ("turn_off", "close_cover", "return_to_base"):
                            executed_toggle_dirs.append("off")
                        else:
                            has_other_tool = True
                        try:
                            await hass.services.async_call(dom, svc, sdata, blocking=True)
                            new_st = hass.states.get(eid)
                            result_obj = {"ok": True, "state": new_st.state if new_st else "unknown"}
                        except Exception as ex:
                            result_obj = {"ok": False, "error": str(ex)}
                    elif fname == "play_youtube_music":
                        has_other_tool = True
                        music_q = _normalize_music_artist_query(str(args.get("query") or query).strip())
                        sat_eid_tool, _ = _resolve_satellite_and_player(hass, None)
                        mp_eid = _resolve_target_media_player(hass, query.lower(), None)[0]
                        yt_res = await _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/media/yt/play",
                            {"query": music_q, "entity_id": mp_eid, "defer_after_tts": True, "satellite_entity_id": sat_eid_tool},
                            timeout_sec=25.0,
                        )
                        result_obj = yt_res if isinstance(yt_res, dict) else {"ok": False, "error": "YouTube Music timeout"}
                    elif fname == "control_youtube_music":
                        has_other_tool = True
                        ctrl_act = str(args.get("action") or "stop").strip().lower()
                        if ctrl_act == "queue_next":
                            q_nxt = str(args.get("query") or query).strip()
                            mp_eid = _resolve_target_media_player(hass, query.lower(), None)[0]
                            res = await _post_jarvis_json(
                                JARVIS_BRAIN_URL,
                                "/media/yt/queue",
                                {"query": q_nxt, "entity_id": mp_eid},
                                timeout_sec=18.0,
                            )
                        else:
                            if ctrl_act not in ("stop", "pause", "resume", "next", "prev"):
                                ctrl_act = "stop"
                            res = await _post_jarvis_json(JARVIS_BRAIN_URL, "/api/media/control", {"action": ctrl_act}, timeout_sec=10.0)
                            if ctrl_act == "stop":
                                mp_eid = _resolve_target_media_player(hass, query.lower(), None)[0]
                                for eid in set([s.entity_id for s in _get_active_music_players(hass, valid_states=("playing", "paused", "buffering"))] + ([mp_eid] if mp_eid else [])):
                                    await hass.services.async_call("media_player", "media_stop", {"entity_id": eid}, blocking=True)
                        result_obj = res if isinstance(res, dict) else {"ok": True, "action": ctrl_act}
                    elif fname == "inspect_camera":
                        has_other_tool = True
                        vis_act = str(args.get("action") or "local_status").strip().lower()
                        vis_q = str(args.get("question") or query).strip()
                        vis_cam = str(args.get("camera") or "avtech").strip() or "avtech"
                        vis_res = await _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/api/vision/inspect",
                            {"action": vis_act, "question": vis_q, "camera": vis_cam},
                            timeout_sec=14.0,
                        )
                        result_obj = vis_res if isinstance(vis_res, dict) else {"ok": False, "error": "Vision service timeout"}
                    elif fname == "search_memory_and_notes":
                        has_other_tool = True
                        mem_q = str(args.get("query") or query).strip()
                        mem_res = await _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/api/memory/search",
                            {"query": mem_q, "limit": 6},
                            timeout_sec=5.0,
                        )
                        result_obj = mem_res if isinstance(mem_res, dict) else {"ok": False, "error": "Memory search unavailable"}
                    else:
                        has_other_tool = True
                        result_obj = {"ok": False, "error": "Unknown tool"}
                    fn_responses.append({"functionResponse": {"name": fname, "response": result_obj}})

                contents.append({"role": "user", "parts": fn_responses})
    except Exception as e:
        _LOGGER.warning("Gemini HA tools error: %s", e)
    return None


_MULTI_CMD_VERBS_RE = re.compile(
    r'\b(включ\w*|выключ\w*|отключ\w*|постав\w*|запуст\w*|останов\w*|отмен\w*|'
    r'убер\w*|прибав\w*|убав\w*|засек\w*|переключ\w*|откр\w*|закр\w*|отправ\w*|сдела\w*)\b'
)


def _split_multi_commands(norm_text: str) -> list[str]:
    """Split compound smart-home utterances into individual executable commands when safe."""
    t_low = norm_text.lower().strip()
    if re.search(r'\b(кто|что\s+такое|почему|зачем|как\s+работает|расскажи|объясни|анекдот|новости|погод\w*|нарису\w*|рису\w*|сгенериру\w*|придума\w*|сочин\w*|техосмотр\w*|диагностик\w*|аудит\w*|тренд\w*|дайджест\w*|пока\s+меня\s+не\s+было)\b', t_low):
        return []
    if re.match(r'^(?:пожалуйста\s+|джарвис\s+)?(?:запомни|оставь\s+записк|передай\s|добавь\s+в\s+список|(?:сделай|создай|настрой|измени|отредактируй|добавь|удали|перенеси)\s+(?:так\s*,?\s*чтобы|сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w*|туда|в\s+сцен))', t_low):
        return []
    parts = re.split(
        r'\s*(?:,\s*(?:и|а\s+также|потом|затем)\s+|,\s+|\s+(?:а\s+также|потом|затем)\s+|\s+и\s+)\s*',
        norm_text.strip(),
        flags=re.IGNORECASE,
    )
    parts = [p.strip(" ,.!?") for p in parts if len(p.strip(" ,.!?")) >= 3]
    if len(parts) < 2 or len(parts) > 4:
        return []
    verb_count = sum(1 for p in parts if _MULTI_CMD_VERBS_RE.search(p.lower()))
    if verb_count < 2:
        if all("таймер" in p.lower() for p in parts):
            return parts
        return []
    return parts


async def async_execute_bulk_or_context_command(
    hass: HomeAssistant,
    q_low: str,
    is_on_cmd: bool,
    is_off_cmd: bool,
    chat_log: conversation.ChatLog | None,
) -> str | None:
    """Handle room-scoped, bulk ('выключи всё'), and context ('выключи их всех') commands."""
    if not (is_on_cmd or is_off_cmd):
        return None

    if re.search(r'\b(почему|зачем|не\s+просил\w*|я\s+тебя\s+просил|разве\s+я|таймер\w*|выключил|отключил)\b', q_low):
        return None

    has_bulk_word = bool(re.search(r'\b(вс[её]х?|весь|всю|везде|их|его|е[её]|это|прибор\w*|устройств\w*|техник\w*)\b', q_low))
    if not has_bulk_word:
        return None

    # Check if command is scoped to a specific HA Area (e.g. "в зале", "на кухне", "в гостиной")
    area_name, area_prep, area_eids = _detect_area_from_query(hass, q_low)

    # Do not intercept single-room single-light command unless bulk/all-lights modifier present
    if area_name and not re.search(r'\b(вс[её]х?|весь|всю|везде|их|прибор\w*|устройств\w*|техник\w*)\b', q_low):
        return None

    all_states = [
        s for s in hass.states.async_all()
        if s.entity_id.split(".")[0] in ("light", "switch", "vacuum")
        and not s.entity_id.startswith(("input_boolean.", "switch.dzharvis_", "light.dzharvis_"))
        and not (s.entity_id.startswith("switch.wled_") and s.entity_id != "switch.wled_nightlight")
        and (not area_name or s.entity_id in area_eids)
    ]

    if area_name and not all_states:
        return f"В помещении {area_name} управляемых устройств не найдено, сэр."

    target_states = []
    scope = "all"

    if re.search(r'\b(свет\w*|ламп\w*|люстр\w*|освещени\w*|подсветк\w*)\b', q_low) and not re.search(r'\b(прибор\w*|техник\w*|устройств\w*)\b', q_low):
        scope = "lights"
        target_states = [s for s in all_states if s.entity_id.startswith("light.")]
    elif re.search(r'\b(прибор\w*|техник\w*|электроприбор\w*|бытов\w*|розетк\w*)\b', q_low):
        scope = "appliances"
        target_states = [s for s in all_states if not s.entity_id.startswith("light.")]
    elif re.search(r'\b(их|его|е[её]|это)\b', q_low) and chat_log and chat_log.content and not area_name:
        prev_texts = []
        for c in reversed(chat_log.content):
            if isinstance(c, conversation.AssistantContent):
                prev_texts.append((c.content if isinstance(c.content, str) else str(c.content)).lower())
                if len(prev_texts) >= 2:
                    break
        prev_blob = " ".join(prev_texts)
        if prev_blob:
            matched = []
            for s in all_states:
                fn = (s.attributes.get("friendly_name") or "").lower()
                if "валер" in fn and "валер" in prev_blob:
                    matched.append(s)
                elif fn and fn in prev_blob:
                    matched.append(s)
            if matched:
                target_states = matched
                if all(s.entity_id.startswith("light.") for s in matched):
                    scope = "lights"
                elif all(not s.entity_id.startswith("light.") for s in matched):
                    scope = "appliances"
        if not target_states:
            return None
    else:
        target_states = all_states

    loc_prefix = f"{area_prep.capitalize()} " if area_prep else ""

    # Filter to entities that actually need state transition
    fx_pref = _FX_OFF_PREFIX if is_off_cmd else _FX_ON_PREFIX
    if is_off_cmd:
        action_states = [s for s in target_states if s.state.lower() in ("on", "cleaning", "playing", "open")]
        if not action_states:
            if scope == "lights":
                return f"{fx_pref}{loc_prefix}весь свет уже выключен, сэр." if loc_prefix else f"{fx_pref}Весь свет уже выключен, сэр."
            if scope == "appliances":
                return f"{fx_pref}{loc_prefix}все приборы уже выключены, сэр." if loc_prefix else f"{fx_pref}Все приборы уже выключены, сэр."
            return f"{fx_pref}{loc_prefix}все устройства уже выключены, сэр." if loc_prefix else f"{fx_pref}Все устройства и свет уже выключены, сэр."
    else:
        action_states = [s for s in target_states if s.state.lower() not in ("on", "cleaning", "playing", "open")]
        if not action_states:
            if scope == "lights":
                return f"{fx_pref}{loc_prefix}весь свет уже включён, сэр." if loc_prefix else f"{fx_pref}Весь свет уже включён, сэр."
            if scope == "appliances":
                return f"{fx_pref}{loc_prefix}все приборы уже включены, сэр." if loc_prefix else f"{fx_pref}Все приборы уже включены, сэр."
            return f"{fx_pref}{loc_prefix}все устройства уже включены, сэр." if loc_prefix else f"{fx_pref}Все устройства уже включены, сэр."

    # Execute HA services in parallel
    calls = []
    names_done = []
    for s in action_states:
        eid = s.entity_id
        dom = eid.split(".")[0]
        fn = s.attributes.get("friendly_name") or eid
        if "валер" in fn.lower():
            fn = "Валера"
        if fn not in names_done:
            names_done.append(fn)

        if dom == "vacuum":
            svc = "return_to_base" if is_off_cmd else "start"
        else:
            svc = "turn_off" if is_off_cmd else "turn_on"
        calls.append(hass.services.async_call(dom, svc, {"entity_id": eid}, blocking=True))

    if calls:
        await asyncio.gather(*calls, return_exceptions=True)

    if not names_done:
        return f"{fx_pref}Команда выполнена, сэр."
    if len(names_done) == 1:
        verb = "выключен" if is_off_cmd else "включён"
        return f"{fx_pref}{names_done[0]} {verb}, сэр."

    listed = format_list_ru(names_done)
    if is_off_cmd:
        if scope == "lights":
            return f"{fx_pref}{loc_prefix}весь свет выключен: {listed}." if loc_prefix else f"{fx_pref}Весь свет выключен: {listed}."
        if scope == "appliances":
            return f"{fx_pref}{loc_prefix}все приборы выключены: {listed}." if loc_prefix else f"{fx_pref}Все приборы выключены: {listed}."
        return f"{fx_pref}{loc_prefix}все устройства выключены: {listed}." if loc_prefix else f"{fx_pref}Все активные устройства выключены: {listed}."
    else:
        if scope == "lights":
            return f"{fx_pref}{loc_prefix}весь свет включён: {listed}." if loc_prefix else f"{fx_pref}Весь свет включён: {listed}."
        if scope == "appliances":
            return f"{fx_pref}{loc_prefix}все приборы включены: {listed}." if loc_prefix else f"{fx_pref}Все приборы включены: {listed}."
        return f"{fx_pref}{loc_prefix}все устройства включены: {listed}." if loc_prefix else f"{fx_pref}Все устройства включены: {listed}."


def _collect_entity_refs(node: Any, out: set[str]) -> None:
    """Recursively collect entity_id strings referenced inside HA YAML automation/script configs."""
    if isinstance(node, list):
        for item in node:
            _collect_entity_refs(item, out)
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in ("entity_id", "entities"):
                if isinstance(v, str) and "." in v and "{{" not in v:
                    for part in v.split(","):
                        p = part.strip()
                        if "." in p and " " not in p:
                            out.add(p)
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and "." in item and "{{" not in item and " " not in item:
                            out.add(item.strip())
            else:
                _collect_entity_refs(v, out)


def _scan_ha_configs_sync(config_dir: str) -> dict[str, Any]:
    """Parse HA automations, scripts, scenes, packages, and trace errors in executor."""
    import glob
    import yaml

    config_items: list[dict[str, Any]] = []
    trace_errors: list[dict[str, Any]] = []

    def _safe_load_yaml(path: str) -> Any:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return yaml.safe_load(f)
        except Exception:
            return None

    def _extract_block(kind: str, data: Any) -> None:
        if isinstance(data, list):
            for idx, entry in enumerate(data):
                if isinstance(entry, dict):
                    refs: set[str] = set()
                    _collect_entity_refs(entry, refs)
                    config_items.append({
                        "kind": kind,
                        "id": str(entry.get("id") or entry.get("alias") or f"{kind}_{idx}"),
                        "title": str(entry.get("alias") or entry.get("name") or entry.get("id") or f"{kind}_{idx}"),
                        "entities": sorted(refs),
                    })
        elif isinstance(data, dict):
            for key, entry in data.items():
                if isinstance(entry, dict):
                    refs = set()
                    _collect_entity_refs(entry, refs)
                    config_items.append({
                        "kind": kind,
                        "id": str(entry.get("id") or key),
                        "title": str(entry.get("alias") or entry.get("name") or key),
                        "entities": sorted(refs),
                    })

    _extract_block("automation", _safe_load_yaml(os.path.join(config_dir, "automations.yaml")))
    _extract_block("script", _safe_load_yaml(os.path.join(config_dir, "scripts.yaml")))
    _extract_block("scene", _safe_load_yaml(os.path.join(config_dir, "scenes.yaml")))

    pkg_dir = os.path.join(config_dir, "packages")
    if os.path.isdir(pkg_dir):
        for pfile in sorted(glob.glob(os.path.join(pkg_dir, "*.yaml"))):
            pdata = _safe_load_yaml(pfile)
            if isinstance(pdata, dict):
                for sect_key, kind in (("automation", "automation"), ("script", "script"), ("scene", "scene")):
                    if sect_key in pdata:
                        _extract_block(kind, pdata[sect_key])

    traces_path = os.path.join(config_dir, ".storage", "trace.saved_traces")
    if os.path.isfile(traces_path):
        try:
            with open(traces_path, "r", encoding="utf-8", errors="ignore") as f:
                tdata = json.load(f)
            raw_map = (tdata.get("data") if isinstance(tdata, dict) else {}) or {}
            if isinstance(raw_map, dict):
                for item_key, tlist in raw_map.items():
                    if not isinstance(tlist, list):
                        continue
                    for tr in tlist[-3:]:
                        if not isinstance(tr, dict):
                            continue
                        err = tr.get("error")
                        sc_ex = tr.get("script_execution")
                        if err or sc_ex in ("error", "aborted"):
                            trace_errors.append({
                                "item_id": str(item_key),
                                "error": str(err or sc_ex or ""),
                                "state": str(tr.get("state") or ""),
                                "timestamp": tr.get("timestamp"),
                            })
        except Exception:
            pass

    return {"config_items": config_items, "trace_errors": trace_errors[:15]}


class JarvisAuditView(HomeAssistantView):
    """Read-only HTTP endpoint exposing parsed HA YAML config refs & traces to jarvis-brain."""

    url = "/api/jarvis/audit"
    name = "api:jarvis:audit"
    requires_auth = True

    async def get(self, request) -> Any:
        hass: HomeAssistant = request.app["hass"]
        data = await hass.async_add_executor_job(_scan_ha_configs_sync, hass.config.config_dir)
        ent_reg = er.async_get(hass)
        known = sorted({e.entity_id for e in ent_reg.entities.values()} | {s.entity_id for s in hass.states.async_all()})
        return self.json({
            "ok": True,
            "known_entities": known,
            "config_items": data["config_items"],
            "trace_errors": data["trace_errors"],
        })


class OllamaConversationEntity(
    conversation.ConversationEntity,
    conversation.AbstractConversationAgent,
    OllamaBaseLLMEntity,
):
    """Ollama conversation agent."""

    _attr_supports_streaming = False

    def __init__(self, entry: OllamaConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialize the agent."""
        super().__init__(entry, subentry)
        if self.subentry.data.get(CONF_LLM_HASS_API):
            self._attr_supported_features = (
                conversation.ConversationEntityFeature.CONTROL
            )

    @override
    async def async_added_to_hass(self) -> None:
        """When entity is added to Home Assistant."""
        await super().async_added_to_hass()
        if not self.hass.data.get("_jarvis_audit_view_reg"):
            self.hass.data["_jarvis_audit_view_reg"] = True
            try:
                self.hass.http.register_view(JarvisAuditView())
            except Exception as e:
                _LOGGER.debug("JarvisAuditView register err: %s", e)
        conversation.async_set_agent(self.hass, self.entry, self)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """When entity will be removed from Home Assistant."""
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    @property
    @override
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return a list of supported languages."""
        return MATCH_ALL

    @override
    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Call the API."""
        settings = {**self.entry.data, **self.subentry.data}

        t_start = time.time()
        # Normalize common STT typos and transliterations
        norm_text = user_input.text
        norm_text = re.sub(r'\b[мб]лиж\w*\b', 'ближайший', norm_text, flags=re.IGNORECASE)
        norm_text = re.sub(r'\bмач\b', 'матч', norm_text, flags=re.IGNORECASE)
        norm_text = re.sub(r'\bвосколько\b', 'во сколько', norm_text, flags=re.IGNORECASE)
        norm_text = transliterate_latin_to_cyrillic(norm_text)

        is_search = should_search_internet(norm_text)
        filler_phrase = "Минуту, Сэр, уточняю информацию... "

        # Direct instant status query for active/turned on devices (zero lag, 100% truthful HA state)
        q_low = norm_text.lower().strip()
        sat_eid, mp_eid = _resolve_satellite_and_player(self.hass, user_input.device_id)
        conv_id = chat_log.conversation_id if chat_log else None

        has_prior_turn = bool(
            chat_log
            and chat_log.content
            and any(isinstance(c, conversation.AssistantContent) for c in chat_log.content)
        )
        last_age = (time.time() - _LAST_CONV_TS[conv_id]) if (conv_id and conv_id in _LAST_CONV_TS) else None
        is_follow_up = bool(has_prior_turn and (last_age is None or last_age <= 45.0))

        fu_st = self.hass.states.get("input_boolean.zhivoi_dialog_follow_up")
        wh_st = self.hass.states.get("input_boolean.rezhim_shepota")
        tv_st = self.hass.states.get("switch.televizor")
        follow_up_enabled = True if fu_st is None else (fu_st.state == "on")
        whisper_enabled = True if wh_st is None else (wh_st.state == "on")
        tv_on = bool(tv_st and tv_st.state == "on")

        cur_vol = None
        if mp_eid and (mp_st := self.hass.states.get(mp_eid)):
            cur_vol = mp_st.attributes.get("volume_level")
        timer_mgr = self.hass.data.get("intent.timer")
        has_active_timer = bool(timer_mgr and timer_mgr.timers)
        active_media_eids = [
            s.entity_id for s in _get_active_music_players(self.hass, valid_states=("playing", "paused", "buffering"))
        ]
        has_active_media = bool(active_media_eids)

        brain_res = await _query_jarvis_brain({
            "text": norm_text,
            "raw_text": user_input.text,
            "conversation_id": conv_id,
            "device_id": user_input.device_id,
            "satellite_entity": sat_eid,
            "media_player_entity": mp_eid,
            "is_follow_up": is_follow_up,
            "follow_up_enabled": follow_up_enabled,
            "whisper_mode_enabled": whisper_enabled,
            "tv_on": tv_on,
            "last_turn_age_sec": last_age,
            "current_volume": float(cur_vol) if cur_vol is not None else None,
            "has_active_media": has_active_media,
            "has_active_timer": has_active_timer,
        })

        follow_up_flag = bool(brain_res.get("continue_conversation")) if brain_res else False
        is_whisper = bool(brain_res.get("is_whisper")) if brain_res else False
        night_mode = bool(brain_res.get("night_mode")) if brain_res else False
        mem_ctx = (brain_res.get("memory_context") or "") if brain_res else ""
        prof_ctx = (brain_res.get("profile_context") or "") if brain_res else ""
        brain_ctx = (brain_res.get("brain_context") or "") if brain_res else ""
        recent_turns = (brain_res.get("recent_turns") or []) if brain_res else []
        speaker_role = str((brain_res or {}).get("speaker_role") or "unknown")

        if re.search(r'\b(спокойной\s+ночи|пока|до\s+свидания)\b', q_low):
            follow_up_flag = False

        if conv_id:
            _LAST_CONV_TS[conv_id] = time.time()

        is_stop_word = _is_stop_phrase_ha(q_low)

        if is_stop_word or (brain_res and brain_res.get("silent_close")):
            if is_stop_word:
                stop_targets = list(active_media_eids)
                if mp_eid and mp_eid not in stop_targets:
                    stop_targets.append(mp_eid)
                await _post_jarvis_json(
                    JARVIS_BRAIN_URL,
                    "/media/yt/stop",
                    {"stop_player": True, "entity_id": mp_eid or (stop_targets[0] if stop_targets else None)},
                    timeout_sec=2.5,
                )
                for m_eid in active_media_eids:
                    await self.hass.services.async_call("media_player", "media_stop", {"entity_id": m_eid}, blocking=True)
                if mp_eid and mp_eid not in active_media_eids:
                    await self.hass.services.async_call("media_player", "media_stop", {"entity_id": mp_eid}, blocking=False)
            intent_res = ha_intent.IntentResponse(language=user_input.language or "ru")
            return conversation.ConversationResult(
                response=intent_res,
                conversation_id=conv_id,
                continue_conversation=False,
            )

        async def _make_fast_result(
            raw_text: str,
            cont: bool | None = None,
            route: str = "fast_skill",
            llm_ms: int = 0,
        ) -> conversation.ConversationResult:
            fx_dir: bool | None = None
            clean_raw = raw_text
            if clean_raw.startswith(_FX_ON_PREFIX):
                fx_dir = True
                clean_raw = clean_raw[len(_FX_ON_PREFIX):]
            elif clean_raw.startswith(_FX_OFF_PREFIX):
                fx_dir = False
                clean_raw = clean_raw[len(_FX_OFF_PREFIX):]

            if fx_dir is not None and user_input.device_id:
                fx_svc = _resolve_esphome_fx_service(self.hass, user_input.device_id, fx_dir)
                if fx_svc:
                    if is_whisper:
                        await _apply_whisper_volume_once(self.hass, mp_eid, sat_eid, target_vol=0.15)
                    elif night_mode:
                        await _apply_whisper_volume_once(self.hass, mp_eid, sat_eid, target_vol=0.25)
                    self.hass.async_create_task(_schedule_device_fx(self.hass, fx_svc))
                    if chat_log is not None and clean_raw:
                        chat_log.async_add_assistant_content_without_tools(
                            conversation.AssistantContent(agent_id=self.entity_id, content=clean_raw)
                        )
                    self.hass.async_create_task(
                        _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/internal/turn_telemetry",
                            {
                                "transcript": norm_text,
                                "route": "device_fx_on" if fx_dir else "device_fx_off",
                                "llm_ms": llm_ms,
                                "total_ms": int((time.time() - t_start) * 1000),
                            },
                            timeout_sec=2.0,
                        )
                    )
                    intent_res = ha_intent.IntentResponse(language=user_input.language or "ru")
                    return conversation.ConversationResult(
                        response=intent_res,
                        conversation_id=conv_id,
                        continue_conversation=False,
                    )

            if is_whisper:
                await _apply_whisper_volume_once(self.hass, mp_eid, sat_eid, target_vol=0.15)
            elif night_mode:
                await _apply_whisper_volume_once(self.hass, mp_eid, sat_eid, target_vol=0.25)
            speech_resp = clean_tts_speech(clean_raw, norm_text)
            speech_display = _strip_prosody_tags(speech_resp)
            intent_res = ha_intent.IntentResponse(language=user_input.language or "ru")
            if speech_resp:
                intent_res.async_set_speech(speech_resp)
            if chat_log is not None and speech_display:
                chat_log.async_add_assistant_content_without_tools(
                    conversation.AssistantContent(
                        agent_id=self.entity_id,
                        content=speech_display
                    )
                )
            use_cont = False if is_stop_word else (follow_up_flag if cont is None else cont)
            if not is_stop_word and cont is None and re.match(
                r'^(?:включаю|ставлю|продолжа(?:ю|ем)|следующий\s+трек|возвращаю)\b',
                speech_display.lower().strip(),
            ) and "?" not in speech_display:
                use_cont = False
            if not is_stop_word and not use_cont and cont is None and follow_up_enabled and re.search(r'\?[»"\'!\)\s]*$', speech_display):
                use_cont = True
            if speech_display and not is_stop_word:
                self.hass.async_create_task(
                    _post_jarvis_json(
                        JARVIS_BRAIN_URL,
                        "/memory/ingest",
                        {
                            "user_text": norm_text,
                            "assistant_text": speech_display,
                            "source": "voice" if user_input.device_id else "telegram",
                        },
                        timeout_sec=3.0,
                    )
                )
                self.hass.async_create_task(
                    _post_jarvis_json(
                        JARVIS_BRAIN_URL,
                        "/internal/turn_telemetry",
                        {
                            "transcript": norm_text,
                            "route": route,
                            "llm_ms": llm_ms,
                            "total_ms": int((time.time() - t_start) * 1000),
                        },
                        timeout_sec=2.0,
                    )
                )
            return conversation.ConversationResult(
                response=intent_res,
                conversation_id=conv_id,
                continue_conversation=use_cont,
            )

        if brain_res and brain_res.get("cinema_action") == "on":
            if self.hass.states.get("switch.televizor"):
                await self.hass.services.async_call("switch", "turn_on", {"entity_id": "switch.televizor"}, blocking=False)
            for lst in self.hass.states.async_all("light"):
                if lst.state == "on" and not lst.entity_id.startswith("light.dzharvis_"):
                    await self.hass.services.async_call("light", "turn_off", {"entity_id": lst.entity_id}, blocking=False)
            return await _make_fast_result(brain_res["speech"], cont=False)

        if brain_res and brain_res.get("cinema_action") == "off":
            if (tv_s := self.hass.states.get("switch.televizor")) and tv_s.state == "on":
                await self.hass.services.async_call("switch", "turn_off", {"entity_id": "switch.televizor"}, blocking=False)
            return await _make_fast_result(brain_res["speech"], cont=True)

        if brain_res and brain_res.get("trigger_morning_briefing"):
            brief = await _async_build_morning_briefing(self.hass, prefix=brain_res.get("speech") or "")
            return await _make_fast_result(brief, cont=False)

        if brain_res and brain_res.get("focus_rain") and mp_eid:
            mass_eid = _find_mass_player_for(self.hass, mp_eid)
            if mass_eid:
                self.hass.async_create_task(
                    self.hass.services.async_call("music_assistant", "play_media", {"entity_id": mass_eid, "media_id": "Шум дождя"}, blocking=False)
                )

        async def _run_single_fast_skill(seg_raw: str, allow_brain: bool = False) -> tuple[str | None, bool | None]:
            seg_norm = transliterate_latin_to_cyrillic(seg_raw)
            seg_low = seg_norm.lower().strip(" .!?,")

            if allow_brain:
                b_res = await _query_jarvis_brain({
                    "text": seg_norm,
                    "conversation_id": conv_id,
                    "device_id": user_input.device_id,
                    "satellite_entity": sat_eid,
                    "media_player_entity": mp_eid,
                    "is_follow_up": False,
                    "follow_up_enabled": follow_up_enabled,
                    "whisper_mode_enabled": whisper_enabled,
                    "tv_on": tv_on,
                    "last_turn_age_sec": last_age,
                    "current_volume": float(cur_vol) if cur_vol is not None else None,
                    "has_active_media": has_active_media,
                    "has_active_timer": has_active_timer,
                })
                if b_res and b_res.get("handled") and b_res.get("speech"):
                    return b_res["speech"], None

            tg_resp = await _async_handle_telegram_command(self.hass, seg_low, seg_norm, chat_log=chat_log, recent_turns=recent_turns)
            if tg_resp:
                return tg_resp, None

            pron_resp = await _async_handle_pronunciation_command(seg_low, seg_raw)
            if pron_resp:
                return pron_resp, False

            c_resp = _handle_converter_command(seg_low)
            if c_resp:
                return c_resp, None

            s_resp = await _async_handle_server_status(self.hass, seg_low)
            if s_resp:
                return s_resp, None

            w_resp = await _async_handle_weather_voice(self.hass, seg_low)
            if w_resp:
                return w_resp, None

            tr_resp = await _async_handle_translator(self.hass, seg_low, seg_norm)
            if tr_resp:
                return tr_resp, None

            if re.search(r'\b(доброе\s+утро|утренн\w*\s+брифинг\w*|сводк\w*\s+на\s+(?:день|утро)|что\s+на\s+сегодня)\b', seg_low.strip(" .!?")):
                return await _async_build_morning_briefing(self.hass), None

            gn_resp = await _async_handle_goodnight_check(self.hass, seg_low)
            if gn_resp:
                return gn_resp, False

            pr_resp = await _async_handle_presence_command(self.hass, seg_low)
            if pr_resp:
                return pr_resp, False

            cc_resp = await _async_handle_comfort_climate(self.hass, seg_low)
            if cc_resp:
                return cc_resp, None

            n_resp = await _async_handle_news_command(self.hass, seg_low, seg_norm, mem_ctx)
            if n_resp:
                return n_resp, None

            t_resp = await _async_handle_timer_command(
                self.hass, seg_low, conversation.ConversationInput(
                    text=seg_norm,
                    context=user_input.context,
                    conversation_id=user_input.conversation_id,
                    device_id=user_input.device_id,
                    satellite_id=getattr(user_input, "satellite_id", None),
                    language=user_input.language,
                    agent_id=user_input.agent_id,
                )
            )
            if t_resp:
                return t_resp, False if bool(re.fullmatch(r'(?:стоп|хватит|отбой)', seg_low.strip(" .!?"))) else None

            v_resp = await _async_handle_volume_command(self.hass, seg_low, user_input.device_id)
            if v_resp:
                return v_resp, None

            td_resp = await _async_handle_todo_command(self.hass, seg_low)
            if td_resp:
                return td_resp, None

            sc_resp = await _async_handle_script_or_scene_command(self.hass, seg_low)
            if sc_resp:
                return sc_resp, None

            ic_resp = await _async_handle_intercom_command(self.hass, seg_norm, seg_low)
            if ic_resp:
                return ic_resp, None

            m_resp = await _async_handle_media_command(self.hass, seg_low, user_input.device_id)
            if m_resp is not None:
                is_media_action_done = (
                    m_resp == ""
                    or bool(re.fullmatch(r'(?:стоп|хватит|отбой)', seg_low.strip(" .!?")))
                    or (
                        not m_resp.rstrip().endswith("?")
                        and bool(re.match(
                            r'^(?:включаю|хорошо,\s*ставлю|ставлю|следующий\s+трек|возвращаю|продолжа(?:ю|ем)|включил\s+обратно|поставил\s+на\s+паузу|пауза|выключил|остановил\s+музыку|хорошо,\s*тишина|переключил\s+дальше|вернул\s+предыдущий|подобрал\s+похожее)\b',
                            m_resp.lower().strip(),
                        ))
                    )
                )
                return m_resp, False if is_media_action_done else None

            if is_device_status_query(seg_norm):
                return get_active_devices_summary(self.hass, seg_norm), None

            is_meta_complaint = bool(re.search(r'\b(почему|зачем|не\s+просил\w*|я\s+тебя\s+просил|разве\s+я|таймер\w*)\b', seg_low))
            on_cmd = False if is_meta_complaint else bool(re.search(r'\b(включ\w*|зажг\w*|зажж\w*|запуст\w*|вруб\w*|подключ\w*|активир\w*)\b', seg_low))
            off_cmd = False if is_meta_complaint else bool(re.search(r'\b(выключ\w*|отключ\w*|погас\w*|потуш\w*|останов\w*|выруб\w*)\b', seg_low))

            b_resp = await async_execute_bulk_or_context_command(self.hass, seg_low, on_cmd, off_cmd, chat_log)
            if b_resp:
                return b_resp, None

            if on_cmd or off_cmd:
                matched_dev = _try_match_single_fast_device(seg_low)
                # Let smart controller handle TV audio/mute, light brightness/color/temp, climate temp, covers, fans first
                has_attr_adjust = bool(
                    re.search(
                        r'\b(звук\w*|громкост\w*|мут|яркост\w*|ярче|тускл\w*|приглуш\w*|цвет\w*|кельвин\w*|градус\w*|температур\w*|штор\w*|занавеск\w*|жалюз\w*|вентилятор\w*|влажност\w*|'
                        r'красн\w*|син\w*|голуб\w*|зелен\w*|желт\w*|оранжев\w*|фиолетов\w*|пурпур\w*|сиренев\w*|розов\w*|бирюз\w*|мятн\w*|янтар\w*|бел\w*|т[её]пл\w*|холодн\w*|нейтрал\w*|'
                        r'эффект\w*|пресет\w*|палитр\w*|скорост\w*|интенсивн\w*|быстр\w*|медлен\w*|ускор\w*|замедл\w*|режим\w*|радуг\w*|радуж\w*|аврор\w*|ог[оө]н\w*|огн\w*|плам\w*|дыхан\w*|перелив\w*|мерцан\w*|искр\w*|метеор\w*|свеч\w*|бегущ\w*|строб\w*|салют\w*|фейерверк\w*|молн\w*|дожд\w*|океан\w*|матриц\w*|плазм\w*|затухан\w*|миган\w*|обычн\w*|ровн\w*|статич\w*)\b',
                        seg_low,
                    )
                )
                if matched_dev and not has_attr_adjust:
                    eid, dev_title, on_verb, off_verb = matched_dev
                    svc = "turn_on" if on_cmd else "turn_off"
                    domain = eid.split(".")[0]
                    try:
                        await self.hass.services.async_call(domain, svc, {"entity_id": eid}, blocking=True)
                        if "valera" in eid:
                            v_svc = "start" if on_cmd else "return_to_base"
                            await self.hass.services.async_call("vacuum", v_svc, {"entity_id": "vacuum.valera_zemleroinaia_mashina"}, blocking=True)
                    except Exception as e:
                        _LOGGER.warning("Fast appliance/light command error for %s: %s", eid, e)
                    verb = on_verb if on_cmd else off_verb
                    fx_pref = _FX_ON_PREFIX if on_cmd else _FX_OFF_PREFIX
                    return f"{fx_pref}{dev_title} {verb}.", False

            is_info_question = bool(
                re.match(
                    r'^(?:пожалуйста\s+|джарвис\s+)?(?:расскажи|объясни|почему|зачем|как\s+устроен\w*|что\s+такое|кто\s+так\w*|в\s+ч[её]м\s+разница)\b',
                    seg_low,
                )
            )
            if not is_info_question:
                smart_resp = await _async_handle_smart_device_control(self.hass, seg_low, chat_log=chat_log)
                if smart_resp:
                    return smart_resp, None
            return None, None

        if brain_res and brain_res.get("handled") and brain_res.get("speech"):
            return await _make_fast_result(brain_res["speech"])

        # Multi-command chain support ("выключи свет в зале, включи телевизор и поставь радио Рекорд")
        multi_parts = _split_multi_commands(user_input.text)
        if multi_parts:
            chain_replies: list[str] = []
            chain_fx_tags: list[str] = []
            for part in multi_parts:
                part_reply, _ = await _run_single_fast_skill(part, allow_brain=True)
                if part_reply:
                    if part_reply.startswith(_FX_ON_PREFIX):
                        chain_fx_tags.append(_FX_ON_PREFIX)
                        part_reply = part_reply[len(_FX_ON_PREFIX):]
                    elif part_reply.startswith(_FX_OFF_PREFIX):
                        chain_fx_tags.append(_FX_OFF_PREFIX)
                        part_reply = part_reply[len(_FX_OFF_PREFIX):]
                    else:
                        chain_fx_tags.append("")
                    chain_replies.append(part_reply.rstrip(".!?"))
            if len(chain_replies) >= 2:
                joined = ". ".join(chain_replies) + "."
                if all(t == _FX_ON_PREFIX for t in chain_fx_tags):
                    joined = _FX_ON_PREFIX + joined
                elif all(t == _FX_OFF_PREFIX for t in chain_fx_tags):
                    joined = _FX_OFF_PREFIX + joined
                return await _make_fast_result(joined)

        single_reply, single_cont = await _run_single_fast_skill(user_input.text, allow_brain=False)
        if single_reply is not None:
            return await _make_fast_result(single_reply, cont=single_cont)

        # Update only the latest UserContent in chat_log so previous conversation turns stay intact
        if chat_log and chat_log.content:
            for idx in range(len(chat_log.content) - 1, -1, -1):
                c = chat_log.content[idx]
                if isinstance(c, conversation.UserContent):
                    chat_log.content[idx] = conversation.UserContent(
                        content=norm_text,
                        attachments=c.attachments
                    )
                    break

        now = datetime.now()
        now_str = f"{now.day} {RU_MONTHS.get(now.month, '')} {now.year} года"

        t_before_search = time.time()
        if is_search:
            # 1. Sports query handling (live multi-horizon soccer365 club engine with context memory)
            sports_miss = False
            if is_sports_query(norm_text):
                sports_facts = await async_get_sports_facts(self.hass, norm_text, chat_log=chat_log)
                if sports_facts:
                    return await _make_fast_result(sports_facts)
                sports_miss = True

            # 2. Separate factual/live web lookups from free conversational dialogue
            q_strip_low = norm_text.lower().strip()
            wants_web = sports_miss or needs_web_search(norm_text)
            snippets = ""
            if wants_web:
                search_q = norm_text
                # If follow-up asks to search/verify ("почему у тебя же есть поиск", "поищи в сети"), search the previous user topic
                if re.search(r'\b(поиск|поищи|проверь|уверен|в\s+интернете|в\s+сети|найди)\b', q_strip_low) and len(q_strip_low.split()) <= 7 and chat_log and chat_log.content:
                    for c in reversed(chat_log.content[:-1]):
                        if isinstance(c, conversation.UserContent):
                            prev_u = (c.content if isinstance(c.content, str) else str(c.content)).strip()
                            if prev_u:
                                search_q = prev_u
                                break
                elif sports_miss and chat_log and chat_log.content and not extract_clubs_and_date(norm_text)["clubs"]:
                    for c in reversed(chat_log.content):
                        if isinstance(c, (conversation.UserContent, conversation.AssistantContent)):
                            prev_clubs = extract_clubs_and_date(c.content if isinstance(c.content, str) else str(c.content))["clubs"]
                            if prev_clubs:
                                search_q = f"{prev_clubs[0]} {norm_text}"
                                break
                snippets = await async_search_searxng(self.hass, search_q)

            # 3. Query Gemini (stream directly into HA ChatLog -> streaming Baranov TTS for pure chat!)
            t_gem0 = time.time()
            can_stream = (
                chat_log is not None
                and hasattr(chat_log, "async_add_delta_content_stream")
                and not _TOOL_INTENT_RE.search(norm_text)
                and not is_whisper
                and not night_mode
            )
            if can_stream:
                streamed_text, ttfb_ms = await async_stream_llm_text(
                    self.hass,
                    norm_text,
                    chat_log,
                    agent_id=self.entity_id,
                    search_context=snippets,
                    memory_context=mem_ctx,
                    profile_context=prof_ctx,
                    recent_turns=recent_turns,
                    brain_context=brain_ctx,
                    speaker_role=speaker_role,
                    night_mode=night_mode,
                )
                if streamed_text:
                    intent_res = ha_intent.IntentResponse(language=user_input.language or "ru")
                    speech_clean = clean_tts_speech(streamed_text, norm_text)
                    speech_display = _strip_prosody_tags(speech_clean)
                    intent_res.async_set_speech(speech_clean)
                    use_cont = follow_up_flag
                    if not use_cont and follow_up_enabled and re.search(r'\?[»"\'!\)\s]*$', speech_display):
                        use_cont = True
                    self.hass.async_create_task(
                        _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/memory/ingest",
                            {"user_text": norm_text, "assistant_text": speech_display},
                            timeout_sec=10.0,
                        )
                    )
                    self.hass.async_create_task(
                        _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/internal/turn_telemetry",
                            {
                                "transcript": norm_text,
                                "route": _LAST_LLM_PROVIDER,
                                "llm_ms": int((time.time() - t_gem0) * 1000),
                                "total_ms": int((time.time() - t_start) * 1000),
                            },
                            timeout_sec=2.0,
                        )
                    )
                    return conversation.ConversationResult(
                        response=intent_res,
                        conversation_id=conv_id,
                        continue_conversation=use_cont,
                    )

            gemini_text = await async_query_gemini(
                self.hass,
                norm_text,
                chat_log=chat_log,
                search_context=snippets,
                memory_context=mem_ctx,
                conversational=not wants_web,
                profile_context=prof_ctx,
                recent_turns=recent_turns,
                brain_context=brain_ctx,
                speaker_role=speaker_role,
                night_mode=night_mode,
                allow_ollama_fallback=False,
            )
            if gemini_text:
                return await _make_fast_result(gemini_text, route=_LAST_LLM_PROVIDER, llm_ms=int((time.time() - t_gem0) * 1000))

            # 4. Fallback: local SearXNG + local Ollama if Gemini and DeepSeek are unreachable
            _LOGGER.warning("Gemini and DeepSeek unavailable, falling back to local Ollama")
            if wants_web and not snippets:
                snippets = await async_search_searxng(self.hass, norm_text)
            combined_mem = "\n".join(x for x in (prof_ctx, mem_ctx) if x)
            mem_block = f"\n[Что ты помнишь о собеседнике]:\n{combined_mem}\n" if combined_mem else ""
            home_ctx = _build_home_context_snippet(self.hass, brain_context=brain_ctx)
            lang_guard = "Отвечай СТРОГО НА РУССКОМ ЯЗЫКЕ, никаких китайских иероглифов и английских вставок. Не выдумывай показания датчиков."
            if snippets:
                search_prompt = (
                    f"\n\nТы — Джарвис, адекватный и живой домашний собеседник. Сегодня: {now_str}. Обстановка: {home_ctx}{mem_block}\n"
                    f"[Факты]:\n{snippets}\n"
                    f"Ответь естественно и кратко (1-2 фразы) по фактам выше. {lang_guard}"
                )
            elif wants_web:
                search_prompt = f"\n\n{mem_block}Честно и по-человечески скажи, что точных данных в сети сейчас не нашлось. {lang_guard}"
            else:
                search_prompt = (
                    f"\n\nТы — Джарвис, адекватный, умный и доброжелательный собеседник. Сегодня: {now_str}. Обстановка: {home_ctx}{mem_block}\n"
                    f"Отвечай естественно и живо, как человек, в 2-3 связных фразах без канцелярита. {lang_guard}"
                )

            if user_input.extra_system_prompt:
                user_input.extra_system_prompt += search_prompt
            else:
                user_input.extra_system_prompt = search_prompt
        else:
            t_gem0 = time.time()
            gemini_ha_text = await async_query_gemini_with_ha_tools(
                self.hass,
                norm_text,
                chat_log=chat_log,
                memory_context=mem_ctx,
                profile_context=prof_ctx,
                brain_context=brain_ctx,
                speaker_role=speaker_role,
                night_mode=night_mode,
                allow_ollama_fallback=False,
            )
            if gemini_ha_text:
                return await _make_fast_result(gemini_ha_text, route=f"{_LAST_LLM_PROVIDER}_ha", llm_ms=int((time.time() - t_gem0) * 1000))
            if prof_ctx or mem_ctx:
                combined_mem = "\n".join(x for x in (prof_ctx, mem_ctx) if x)
                mem_note = f"\n\n[Долговременная память о пользователе]:\n{combined_mem}"
                user_input.extra_system_prompt = (user_input.extra_system_prompt or "") + mem_note

        # For external search queries, do NOT pass huge Hass tools (drops prompt from 3200 tokens to 180 tokens, speedup from 35s to 0.4s!)
        t_after_search = time.time()
        llm_api = None if is_search else settings.get(CONF_LLM_HASS_API)

        try:
            # If search query, do NOT pass bulky system prompt - search_prompt contains all context
            effective_prompt = "" if is_search else settings.get(CONF_PROMPT)
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN),
                llm_api,
                effective_prompt,
                user_input.extra_system_prompt,
            )
        except conversation.ConverseError as err:
            return err.as_conversation_result()

        t_before_llm = time.time()
        _LOGGER.warning("[PERF] Before LLM: %.2fs since start (search=%.2fs)", t_before_llm - t_start, t_after_search - t_start)
        await self._async_handle_chat_log(chat_log)
        t_after_llm = time.time()
        _LOGGER.warning("[PERF] LLM took: %.2fs", t_after_llm - t_before_llm)

        result = conversation.async_get_result_from_chat_log(user_input, chat_log)
        if result and result.response:
            sp = result.response.speech.get("plain", {}).get("speech", "").strip()
            _LOGGER.warning("[RAW ASSIST SPEECH] %r", sp)
            if sp:
                if is_whisper:
                    await _apply_whisper_volume_once(self.hass, mp_eid, sat_eid)
                sp = clean_tts_speech(sp, user_input.text)
                result.response.async_set_speech(sp)
                if not is_stop_word:
                    self.hass.async_create_task(
                        _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/memory/ingest",
                            {"user_text": norm_text, "assistant_text": sp, "source": "voice" if user_input.device_id else "telegram"},
                            timeout_sec=3.0,
                        )
                    )
                    self.hass.async_create_task(
                        _post_jarvis_json(
                            JARVIS_BRAIN_URL,
                            "/internal/turn_telemetry",
                            {
                                "transcript": norm_text,
                                "route": "ollama",
                                "llm_ms": int((t_after_llm - t_before_llm) * 1000),
                                "total_ms": int((time.time() - t_start) * 1000),
                            },
                            timeout_sec=2.0,
                        )
                    )
            if not is_stop_word and sp and follow_up_enabled and re.search(r'\?[»"\'!\)\s]*$', sp):
                follow_up_flag = True
            result.continue_conversation = False if is_stop_word else follow_up_flag

        return result
