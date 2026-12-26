import re

ORDINAL_DAYS_GEN = {
    1: "первого", 2: "второго", 3: "третьего", 4: "четвёртого", 5: "пятого",
    6: "шестого", 7: "седьмого", 8: "восьмого", 9: "девятого", 10: "десятого",
    11: "одиннадцатого", 12: "двенадцатого", 13: "тринадцатого", 14: "четырнадцатого",
    15: "пятнадцатого", 16: "шестнадцатого", 17: "семнадцатого", 18: "восемнадцатого",
    19: "девятнадцатого", 20: "двадцатого", 21: "двадцать первого", 22: "двадцать второго",
    23: "двадцать третьего", 24: "двадцать четвёртого", 25: "двадцать пятого",
    26: "двадцать шестого", 27: "двадцать седьмого", 28: "двадцать восьмого",
    29: "двадцать девятого", 30: "тридцатого", 31: "тридцать первого"
}
RU_MONTHS_GEN = r'(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)'

UNITS_NOM = {
    0: "ноль", 1: "один", 2: "два", 3: "три", 4: "четыре", 5: "пять",
    6: "шесть", 7: "семь", 8: "восемь", 9: "девять", 10: "десять",
    11: "одиннадцать", 12: "двенадцать", 13: "тринадцать", 14: "четырнадцать",
    15: "пятнадцать", 16: "шестнадцать", 17: "семнадцать", 18: "восемнадцать", 19: "девятнадцать"
}
TENS_NOM = {
    20: "двадцать", 30: "тридцать", 40: "сорок", 50: "пятьдесят",
    60: "шестьдесят", 70: "семьдесят", 80: "восемьдесят", 90: "девяносто"
}
HUNDREDS_NOM = {
    100: "сто", 200: "двести", 300: "триста", 400: "четыреста", 500: "пятьсот",
    600: "шестьсот", 700: "семьсот", 800: "восемьсот", 900: "девятьсот"
}

LATIN_CYR_LOOKALIKES = {
    'A': 'А', 'B': 'В', 'C': 'С', 'E': 'Е', 'H': 'Н', 'K': 'К',
    'M': 'М', 'O': 'О', 'P': 'Р', 'T': 'Т', 'X': 'Х', 'S': 'С',
    'a': 'а', 'c': 'с', 'e': 'е', 'o': 'о', 'p': 'р', 'x': 'х', 's': 'с'
}

def fix_mixed_cyrillic(text: str) -> str:
    """Fix common Latin characters accidentally mixed into Cyrillic words (e.g. Sвет -> Свет, разгарe -> разгаре)."""
    def _rep_lead(m):
        ch = m.group(1)
        rest = m.group(2)
        return LATIN_CYR_LOOKALIKES.get(ch, ch) + rest

    def _rep_word(m):
        w = m.group(0)
        if re.search(r"[а-яА-ЯёЁ]", w) and re.search(r"[A-Za-z]", w):
            return "".join(LATIN_CYR_LOOKALIKES.get(c, c) for c in w)
        return w

    out = re.sub(r'\b([ABCEHKMOPTXSabceopxs])([а-яА-ЯёЁ]+)\b', _rep_lead, text)
    return re.sub(r'\b[а-яА-ЯёЁA-Za-z]+\b', _rep_word, out)

def num_to_words(n: int, gender: str = "m", acc_fem: bool = False) -> str:
    """Convert 0..999 integer to Russian words with optional feminine/accusative unit agreement."""
    if n < 0 or n >= 1000:
        return str(n)
    parts: list[str] = []
    h = (n // 100) * 100
    if h:
        parts.append(HUNDREDS_NOM[h])
    rem = n % 100
    if rem == 0 and h:
        return " ".join(parts)
    if rem >= 20:
        t = (rem // 10) * 10
        parts.append(TENS_NOM[t])
        u = rem % 10
        if u > 0:
            if gender == "f" and u == 1:
                parts.append("одну" if acc_fem else "одна")
            elif gender == "f" and u == 2:
                parts.append("две")
            elif gender == "n" and u == 1:
                parts.append("одно")
            else:
                parts.append(UNITS_NOM[u])
    else:
        if gender == "f" and rem == 1:
            parts.append("одну" if acc_fem else "одна")
        elif gender == "f" and rem == 2:
            parts.append("две")
        elif gender == "n" and rem == 1:
            parts.append("одно")
        else:
            parts.append(UNITS_NOM[rem])
    return " ".join(parts)

def _plural_ru_word(n: int, forms: tuple[str, str, str]) -> str:
    n_abs = abs(n) % 100
    if 11 <= n_abs <= 19:
        return forms[2]
    last = n_abs % 10
    if last == 1:
        return forms[0]
    if 2 <= last <= 4:
        return forms[1]
    return forms[2]

def format_year_words(yr: int, is_prep: bool) -> str:
    if yr == 2000:
        return "двухтысячном" if is_prep else "двухтысячного"
    units_gen = {0: "", 1: "первого", 2: "второго", 3: "третьего", 4: "четвёртого", 5: "пятого", 6: "шестого", 7: "седьмого", 8: "восьмого", 9: "девятого", 10: "десятого", 11: "одиннадцатого", 12: "двенадцатого", 13: "тринадцатого", 14: "четырнадцатого", 15: "пятнадцатого", 16: "шестнадцатого", 17: "семнадцатого", 18: "восемнадцатого", 19: "девятнадцатого"}
    units_prep = {0: "", 1: "первом", 2: "втором", 3: "третьем", 4: "четвёртом", 5: "пятом", 6: "шестом", 7: "седьмом", 8: "восьмом", 9: "девятом", 10: "десятом", 11: "одиннадцатом", 12: "двенадцатом", 13: "тринадцатом", 14: "четырнадцатом", 15: "пятнадцатом", 16: "шестнадцатом", 17: "семнадцатом", 18: "восемнадцатом", 19: "девятнадцатом"}
    tens = {20: "двадцать", 30: "тридцать", 40: "сорок", 50: "пятьдесят", 60: "шестьдесят", 70: "семьдесят", 80: "восемьдесят", 90: "девяносто"}
    tens_exact_gen = {20: "двадцатого", 30: "тридцатого", 40: "сорокового", 50: "пятидесятого", 60: "шестидесятого", 70: "семидесятого", 80: "восьмидесятого", 90: "девяностого"}
    tens_exact_prep = {20: "двадцатом", 30: "тридцатом", 40: "сороковом", 50: "пятидесятом", 60: "шестидесятом", 70: "семидесятом", 80: "восьмидесятом", 90: "девяностом"}
    prefix = "две тысячи " if yr >= 2000 else "тысяча девятьсот "
    rem = yr % 100
    if rem == 0:
        return prefix.strip() + ("ом" if is_prep else "ого")
    if rem < 20:
        return prefix + (units_prep[rem] if is_prep else units_gen[rem])
    t = (rem // 10) * 10
    u = rem % 10
    if u == 0:
        return prefix + (tens_exact_prep[t] if is_prep else tens_exact_gen[t])
    return f"{prefix}{tens[t]} {units_prep[u] if is_prep else units_gen[u]}"

def clean_tts_speech(sp: str, user_query: str = "") -> str:
    if not sp:
        return sp

    # Preserve intentional final punctuation (? / ! / ...) so TTS uses natural intonation
    sp_raw_strip = sp.strip()
    end_punct = "?" if sp_raw_strip.endswith("?") else ("!" if sp_raw_strip.endswith("!") else ".")

    # 1. Clean raw intent function call patterns, prosody tags, CJK glitches & markdown artifacts
    _saved_mood_tags = []
    def _keep_mood(mm):
        idx = len(_saved_mood_tags)
        _saved_mood_tags.append(f'[{mm.group(1).lower()}]')
        return f' XMOODTAG{chr(65+idx)}X '
    sp = re.sub(r'\[(warm|dry|soft|urgent|curious|cheerful)\]\s*', _keep_mood, sp, flags=re.IGNORECASE)
    sp = re.sub(r'intent__\w+\s*\(?', ' ', sp, flags=re.IGNORECASE)
    sp = re.sub(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+', ' ', sp)
    sp = re.sub(r'[\(\)\[\]\{\}\<\>·•*~_`#]+', ' ', sp)
    sp = re.sub(r'(?<=\s)ё(?=\s|[.,!?])', '', sp)

    # 2. Clean domain prefixes (e.g. light: or light. or switch: )
    sp = re.sub(r'(?i)\b(?:light|switch|sensor|binary_sensor|cover|climate|fan|media_player)\s*[:.]\s*', ' ', sp)

    # 3. Clean stray trailing punctuation while keeping internal structure
    sp = sp.strip().rstrip('.,!?:;')

    # Fix mixed Cyrillic/Latin letters (e.g. Sвет -> Свет)
    sp = fix_mixed_cyrillic(sp)

    # Normalize raw tool dict string results (e.g. "area: Кухня, domain: light")
    if "area:" in sp.lower() or "domain:" in sp.lower() or "device_class:" in sp.lower():
        sp_low = sp.lower()
        if "кухн" in sp_low:
            sp = "Свет на кухне"
        elif "гостин" in sp_low:
            sp = "Свет в гостиной"
        elif "спальн" in sp_low:
            sp = "Свет в спальне"
        else:
            sp = "Команда выполнена"

    # 4. If it starts with preposition for a specific room like 'в гостиной', 'на кухне' (bare HA template), prepend 'Свет'
    room_prep = r'^(?:в|на)\s+(?:гостин\w*|кухн\w*|спальн\w*|ванн\w*|детск\w*|коридор\w*|прихож\w*|туалет\w*|зал\w*|балкон\w*|кабинет\w*)\b'
    if re.match(room_prep, sp.strip(), re.I) and not re.search(
        r'\b(свет\w*|ламп\w*|устройств\w*|прибор\w*|вс[её]|весь|работа\w*|сейчас|уже|включён\w*\s+только|включены|выключены|колонк\w*|телевизор\w*|радио\w*|музык\w*|подсветк\w*|ночник\w*)\b',
        sp,
        re.I,
    ):
        sp = f"Свет {sp.strip()}"

    # 4b. Normalize bare room names from HA intent templates (e.g. "Гостиной выключен" -> "Свет в гостиной выключен")
    room_bare = [
        (r'^гостин(?:ой|ная)\s+', 'Свет в гостиной '),
        (r'^зал(?:е|а)?\s+', 'Свет в зале '),
        (r'^кухн(?:е|я)\s+', 'Свет на кухне '),
        (r'^спальн(?:е|я)\s+', 'Свет в спальне '),
        (r'^детск(?:ой|ая)\s+', 'Свет в детской '),
        (r'^ванн(?:ой|ая)\s+', 'Свет в ванной '),
        (r'^прихож(?:ей|ая)\s+', 'Свет в прихожей '),
        (r'^коридор(?:е)?\s+', 'Свет в коридоре '),
        (r'^туалет(?:е)?\s+', 'Свет в туалете '),
        (r'^балкон(?:е)?\s+', 'Свет на балконе '),
        (r'^кабинет(?:е)?\s+', 'Свет в кабинете '),
    ]
    for pat, rep in room_bare:
        if re.search(pat, sp, re.I):
            sp = re.sub(pat, rep, sp, flags=re.I)
            break

    # If bare "Включено" or "Выключено" and user query specifies a device or room
    if sp.strip().lower() in ("включено", "выключено", "включен", "выключен", "включён"):
        is_on = "включ" in sp.lower()
        q_low = (user_query or "").lower()
        
        # Specific devices from user's real home
        if "кондиционер" in q_low or "конд" in q_low:
            sp = f"Кондиционер {'включён' if is_on else 'выключен'}"
        elif "увлажнител" in q_low:
            sp = f"Увлажнитель {'включён' if is_on else 'выключен'}"
        elif "телевизор" in q_low or "тв" in q_low:
            sp = f"Телевизор {'включён' if is_on else 'выключен'}"
        elif "колонк" in q_low:
            sp = f"Колонки {'включены' if is_on else 'выключены'}"
        elif "розетк" in q_low:
            sp = f"Розетка {'включена' if is_on else 'выключена'}"
        elif "подсветк" in q_low or "лент" in q_low:
            sp = f"Подсветка {'включена' if is_on else 'выключена'}"
        elif "клавиатур" in q_low:
            sp = f"Клавиатура {'включена' if is_on else 'выключена'}"
        elif "ночник" in q_low:
            sp = f"Ночник {'включён' if is_on else 'выключен'}"
        elif "валер" in q_low:
            sp = f"Валера {'запущен' if is_on else 'остановлен'}"
        elif "пылесос" in q_low:
            sp = f"Пылесос {'запущен' if is_on else 'остановлен'}"
        elif "жалюзи" in q_low or "штор" in q_low:
            sp = f"Шторы {'открыты' if is_on else 'закрыты'}"
        # Rooms for light
        elif "зал" in q_low:
            sp = f"Свет в зале {'включён' if is_on else 'выключен'}"
        elif "кухн" in q_low:
            sp = f"Свет на кухне {'включён' if is_on else 'выключен'}"
        elif "гостин" in q_low:
            sp = f"Свет в гостиной {'включён' if is_on else 'выключен'}"
        elif "спальн" in q_low:
            sp = f"Свет в спальне {'включён' if is_on else 'выключен'}"
        elif "ванн" in q_low:
            sp = f"Свет в ванной {'включён' if is_on else 'выключен'}"
        elif "детск" in q_low:
            sp = f"Свет в детской {'включён' if is_on else 'выключен'}"
        elif "коридор" in q_low:
            sp = f"Свет в коридоре {'включён' if is_on else 'выключен'}"
        elif "прихож" in q_low:
            sp = f"Свет в прихожей {'включён' if is_on else 'выключен'}"
        elif "туалет" in q_low:
            sp = f"Свет в туалете {'включён' if is_on else 'выключен'}"
        elif "свет" in q_low:
            sp = f"Свет {'включён' if is_on else 'выключен'}"

    # 4. If the response is an entity name without an action verb, infer verb from user query
    has_verb = bool(
        re.search(
            r'\b(включ\w*|выключ\w*|отключ\w*|потуш\w*|зажж\w*|запущ\w*|останов\w*|открыт\w*|закр\w*|готов\w*|сделан\w*|выполнен\w*|активир\w*|'
            r'ставл\w*|постав\w*|засёк|засек\w*|убав\w*|прибав\w*|отмен\w*|добав\w*|убрал\w*|записал\w*|играет|тишина|пауза|понял\w*|принял\w*)\b',
            sp,
            flags=re.IGNORECASE,
        )
    )
    if not has_verb and "," not in sp and len(sp.split()) <= 5:
        q_low = user_query.lower() if user_query else ""
        if re.search(r'\b(выключ\w*|отключ\w*|погас\w*|потуш\w*|выруб\w*|затуш\w*|останов\w*)', q_low):
            sp = f"{sp} выключен"
        elif re.search(r'\b(запуст\w*|убира\w*|пылесос\w*)', q_low):
            sp = f"{sp} запущен"
        elif re.search(r'\b(включ\w*|зажг\w*|зажж\w*|вруб\w*|подключ\w*|активир\w*)', q_low):
            sp = f"{sp} включён"

    # Fix English words like Televison
    sp = re.sub(r'\b(?:televison|television|tv)\b', 'Телевизор', sp, flags=re.IGNORECASE)

    # 5. General gender agreement for all smart home entities and devices
    GENDER_RULES = [
        (["колонк", "штор", "жалюзи", "ворот", "светильник", "огн", "розетки"], "pl"),
        (["розетк", "подсветк", "лент", "ламп", "люстр", "вытяжк", "клавиатур", "двер", "кофемашин", "камер", "приставк", "сигнализаци"], "f"),
        (["окно", "реле", "бра", "освещени"], "n"),
        (["свет", "ночник", "чайник", "телевизор", "кондиционер", "увлажнитель", "компьютер", "пылесос", "валер", "замок", "будильник", "обогреватель", "вентилятор", "монитор"], "m"),
    ]
    combined_ctx = (sp + " " + user_query).lower()
    sp_low = sp.lower()
    detected_g = None
    # Preserve correct singular/plural agreement for enumerations, multi-sentence chains, and plural/group subjects
    has_list = ("," in sp or ":" in sp) and bool(re.search(r'\b(включен|выключен|работа|активир)', sp_low))
    has_multi_sent = ". " in sp.strip(" .!?")
    has_plural_subject = bool(re.search(r'\b(приборы|устройства|выключатели|лампы|все\s+приборы|все\s+устройства|все\s+актив\w*|всех)\b', sp_low))
    if has_multi_sent:
        detected_g = None
    elif re.search(r'\b(?:весь\s+(?:включён\w*\s+)?свет|свет\s+включ|свет\s+выключ|свет\s+везде)\b', sp_low):
        detected_g = "m"
    elif has_list or has_plural_subject:
        sp = re.sub(r'\bВ данный момент включен[аоы]?\s*:', 'В данный момент включены:', sp, flags=re.IGNORECASE)
        detected_g = "pl"
    else:
        for kw_list, g in GENDER_RULES:
            if any(kw in combined_ctx for kw in kw_list):
                detected_g = g
                break

        if any(r in combined_ctx for r in ["кухн", "гостин", "спальн", "ванн", "детск", "коридор", "туалет", "зал", "балкон", "кабинет"]):
            if not detected_g or detected_g == "m":
                detected_g = "m"

    if detected_g == "f":
        sp = re.sub(r'\bвключен[оы]?\b', 'включена', sp, flags=re.IGNORECASE)
        sp = re.sub(r'\bвыключен[оы]?\b', 'выключена', sp, flags=re.IGNORECASE)
    elif detected_g == "pl":
        sp = re.sub(r'\bвключен[оа]?\b', 'включены', sp, flags=re.IGNORECASE)
        sp = re.sub(r'\bвыключен[оа]?\b', 'выключены', sp, flags=re.IGNORECASE)
    elif detected_g == "n":
        sp = re.sub(r'\bвключен[аы]?\b', 'включено', sp, flags=re.IGNORECASE)
        sp = re.sub(r'\bвыключен[аы]?\b', 'выключено', sp, flags=re.IGNORECASE)
    elif detected_g == "m":
        sp = re.sub(r'\bвключен[оаы]?\b', 'включён', sp, flags=re.IGNORECASE)
        sp = re.sub(r'\bвыключен[оаы]?\b', 'выключен', sp, flags=re.IGNORECASE)
    else:
        sp = re.sub(r'\bвключен\b', 'включён', sp, flags=re.IGNORECASE)

    # 6. Phonetic abbreviations
    replacements = [
        (r'\bЦСКА\b', 'Цэ-эс-ка'),
        (r'\bСКА\b', 'Сэ-ка'),
        (r'\bМФЦ\b', 'Эм-эф-цэ'),
        (r'\bМВД\b', 'Эм-вэ-дэ'),
        (r'\bМЧС\b', 'Эм-чэ-эс'),
        (r'\bДПС\b', 'Дэ-пэ-эс'),
        (r'\bГИБДД\b', 'Ги-бэ-дэ-дэ'),
        (r'\bРПЛ\b', 'Эр-пэ-эл'),
        (r'\bКХЛ\b', 'Ка-ха-эл'),
        (r'\bНХЛ\b', 'Эн-ха-эл'),
        (r'\bНБА\b', 'Эн-бэ-а'),
        (r'\b(МСК|мск)\b', 'по московскому времени'),
        # Smart home pronunciation and stress overrides
        (r'\bжалюзи\b', 'жалюзи'),
        (r'\bвключит\b', 'включит'),
        (r'\bвключишь\b', 'включишь'),
        (r'\bвключите\b', 'включите'),
        (r'\bзвонит\b', 'звонит'),
        (r'\bзвонят\b', 'звонят'),
        (r'\bкрасивее\b', 'красивее'),
        (r'\bдоговор\b', 'договор'),
        (r'\bкаталог\b', 'каталог'),
        (r'\bсв[ее]кла\b', 'свёкла'),
        (r'\bсо счетом\b', 'со счётом'),
        (r'\bв зале\b', 'в зале'),
        (r'\bв туалете\b', 'в туалете'),
        (r'\bв коридоре\b', 'в коридоре'),
        (r'\bна кухне\b', 'на кухне'),
        (r'\bв гостиной\b', 'в гостиной'),
        (r'\bв спальне\b', 'в спальне'),
        (r'\bВалера\b', 'Валера'),
        (r'\bВалеру\b', 'Валеру'),
        (r'\bВалеры\b', 'Валеры'),
        (r'\bWLED\b', 'Дабл-ю-лед'),
        (r'\bAqara\b', 'Акара'),
        (r'\bTuya\b', 'Туя'),
        (r'\bSonoff\b', 'Сонофф'),
        (r'\bYeelight\b', 'Илайт'),
        (r'\bXiaomi\b', 'Сяоми'),
        (r'\bZigbee\b', 'Зигби'),
    ]
    for pat, rep in replacements:
        sp = re.sub(pat, rep, sp)

    # 7. Weather & Temperatures
    def temp_replace(m):
        sign = m.group(1)
        num = int(m.group(2))
        sign_str = "плюс " if sign == "+" else "минус " if sign in ("-", "−", "–") else ""
        last_d = num % 10
        last_two = num % 100
        if 11 <= last_two <= 14:
            g_str = "градусов"
        elif last_d == 1:
            g_str = "градус"
        elif 2 <= last_d <= 4:
            g_str = "градуса"
        else:
            g_str = "градусов"
        return f"{sign_str}{num_to_words(num)} {g_str}"

    # 9a. Decimal numbers before integer/percent conversion (e.g. "59.1" / "59,1" -> "пятьдесят девять и один")
    def decimal_replace(m):
        return f"{num_to_words(int(m.group(1)))} и {num_to_words(int(m.group(2)))}"
    sp = re.sub(r'(?<![.\d])\b(\d{1,3})[.,](\d{1,2})\b(?![.\d])', decimal_replace, sp)

    sp = re.sub(r'([+−–-])\s*(\d+)\s*°[CС]?', temp_replace, sp)
    sp = re.sub(r'(?<=\s)(\d+)\s*°[CС]?', lambda m: temp_replace(re.match(r'()(\d+)', m.group(0))), sp)
    sp = re.sub(
        r'(\d+)\s*%',
        lambda m: f"{num_to_words(int(m.group(1)))} {_plural_ru_word(int(m.group(1)), ('процент', 'процента', 'процентов'))}",
        sp,
    )

    # 7b. Sports match scores (e.g. "со счётом 0:1" -> "со счётом ноль один", "счёт 2:1" -> "счёт два один")
    def score_replace(m):
        prefix = m.group(1)
        s1 = int(m.group(2))
        s2 = int(m.group(3))
        return f"{prefix}{num_to_words(s1)} {num_to_words(s2)}"
    sp = re.sub(r'(\bсо\s+счётом\s+|\bсо\s+счетом\s+|\bсчёт\s+|\bсчет\s+)(\d{1,2}):(\d{1,2})\b', score_replace, sp, flags=re.IGNORECASE)

    # 8. Calendar dates & years
    def replace_date(m):
        d = int(m.group(1))
        mon = m.group(2)
        return f"{ORDINAL_DAYS_GEN.get(d, str(d))} {mon}"
    sp = re.sub(rf'\b([1-9]|[12]\d|3[01])\s+({RU_MONTHS_GEN})(?![а-яА-ЯёЁ])', replace_date, sp, flags=re.IGNORECASE)

    # If year follows a month without "года" (e.g. "июля 2010"), append "года"
    sp = re.sub(rf'({RU_MONTHS_GEN})\s+(19\d\d|20\d\d)\b(?!\s*(?:года|году))', r'\1 \2 года', sp, flags=re.IGNORECASE)

    def replace_year(m):
        yr = int(m.group(1))
        suff = m.group(2)
        is_p = suff in ("году", "годе")
        return f"{format_year_words(yr, is_p)} {suff}"
    sp = re.sub(r'\b(19\d\d|20\d\d)\s*(году|года|годе)(?![а-яА-ЯёЁ])', replace_year, sp, flags=re.IGNORECASE)

    # 9b. Fix genitive case after "из" (e.g. "5 из 10" -> "пять из десяти") and feminine/neuter agreement
    sp = re.sub(r'\bиз\s+10\b', 'из десяти', sp, flags=re.IGNORECASE)
    fem_acc_nouns = r'(?:минуту|секунду|ложку|позицию|записку|заметку|таблетку|чашку|кружку|книгу|песню|станцию|строчку|штуку|тысячу)'
    fem_nom_nouns = r'(?:минута|минуты|минут|секунда|секунды|секунд|ложка|ложки|ложек|позиция|позиции|позиций|записка|записки|записок|таблетка|таблетки|таблеток|чашка|чашки|чашек|штука|штуки|штук|тысяча|тысячи|тысяч)'
    neu_nouns = r'(?:окно|окна|окон|уведомление|уведомления|сообщение|сообщения|напоминание|напоминания|слово|слова|число|числа|место|места)'

    sp = re.sub(
        rf'(?<![:\d])\b(\d{{1,3}})\s+({fem_acc_nouns})\b',
        lambda m: f"{num_to_words(int(m.group(1)), gender='f', acc_fem=True)} {m.group(2)}",
        sp,
        flags=re.IGNORECASE,
    )
    sp = re.sub(
        rf'(?<![:\d])\b(\d{{1,3}})\s+({fem_nom_nouns})\b',
        lambda m: f"{num_to_words(int(m.group(1)), gender='f', acc_fem=False)} {m.group(2)}",
        sp,
        flags=re.IGNORECASE,
    )
    sp = re.sub(
        rf'(?<![:\d])\b(\d{{1,3}})\s+({neu_nouns})\b',
        lambda m: f"{num_to_words(int(m.group(1)), gender='n')} {m.group(2)}",
        sp,
        flags=re.IGNORECASE,
    )

    # 9. Fallback for remaining bare numbers 0..999 (not part of time like 19:00)
    def word_number(m):
        return num_to_words(int(m.group(1)))
    sp = re.sub(r'(?<![:\d])\b(\d{1,3})\b(?![:\d])', word_number, sp)

    # 10. Prosodic breathing punctuation
    sp = re.sub(r'(?<=[а-яА-ЯёЁ0-9])\s+(но|а|однако|кстати|к сожалению|впрочем)\s+', r', \1 ', sp)
    sp = re.sub(r'\s*—\s*', ' — ', sp)
    sp = re.sub(r'(?<!\d):(?!\d)\s*', ': ', sp)
    sp = re.sub(r',\s*,', ',', sp)
    sp = re.sub(r'\s+', ' ', sp).strip()

    # 11. Preserve natural speech ending without forcing repetitive ", сэр." onto every reply
    sp = re.sub(r',\s*сэр\s*,\s*сэр\b', ', сэр', sp, flags=re.IGNORECASE)
    sp = re.sub(r'\s+([.,!?])', r'\1', sp).strip()
    if sp and sp[-1] not in ".!?":
        sp = sp.rstrip(',:;') + end_punct

    # Strip any literal pluses so Piper TTS never pronounces the word "плюс"
    sp = re.sub(r'\+', '', sp)

    for _mi, _mt in enumerate(_saved_mood_tags):
        sp = re.sub(rf'\s*XMOODTAG{chr(65+_mi)}X\s*', f' {_mt} ', sp)
    sp = re.sub(r'\s+', ' ', sp).strip()
    return sp
