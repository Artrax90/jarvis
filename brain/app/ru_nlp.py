"""Russian natural-language parsers for alarms, reminders, numbers, and durations."""

from datetime import datetime, timedelta
import re

RU_NUM_WORDS = {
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

HALF_HOUR_WORDS = {
    "первого": 0, "второго": 1, "третьего": 2, "четвертого": 3, "четвёртого": 3,
    "пятого": 4, "шестого": 5, "седьмого": 6, "восьмого": 7, "девятого": 8,
    "десятого": 9, "одиннадцатого": 10, "двенадцатого": 11,
}

WEEKDAY_NAMES = {
    0: "пн", 1: "вт", 2: "ср", 3: "чт", 4: "пт", 5: "сб", 6: "вс",
}


def replace_ru_numbers(text: str) -> str:
    t = text.lower()
    t = re.sub(r"\bполчаса\b", "30 минут", t)
    t = re.sub(r"\bполминуты\b", "30 секунд", t)
    t = re.sub(r"\bполтора\s+часа\b", "1 час 30 минут", t)
    t = re.sub(r"\bполторы\s+минуты\b", "1 минута 30 секунд", t)

    def _half_repl(m: re.Match) -> str:
        hr = HALF_HOUR_WORDS.get(m.group(1))
        if hr is None:
            return m.group(0)
        return f"{hr}:30"

    t = re.sub(r"\b(?:пол|половина)\s+([а-яё]+)\b", _half_repl, t)
    for stem, hr in HALF_HOUR_WORDS.items():
        t = re.sub(rf"\bпол{stem}\b", f"{hr}:30", t)

    tokens = re.findall(r"\w+|[^\w\s]+|\s+", t)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        val = RU_NUM_WORDS.get(tok)
        if val is not None:
            if val >= 20 and i + 2 < len(tokens) and tokens[i + 1].isspace():
                nxt = RU_NUM_WORDS.get(tokens[i + 2])
                if nxt is not None and 1 <= nxt <= 9:
                    out.append(str(val + nxt))
                    i += 3
                    continue
            out.append(str(val))
        else:
            out.append(tok)
        i += 1
    return "".join(out)


def _apply_ampm(hour: int, text_low: str) -> int:
    if re.search(r"\b(вечера|дня|после\s+обеда)\b", text_low) and 1 <= hour <= 11:
        return hour + 12
    if re.search(r"\bночи\b", text_low) and hour == 12:
        return 0
    return hour


def extract_hhmm(text: str) -> tuple[int, int, str] | None:
    """Extract (hour, minute, matched_span_text) from text."""
    t = replace_ru_numbers(text)
    # 1. HH:MM or HH.MM
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", t)
    if m:
        h, mn = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mn <= 59:
            h = _apply_ampm(h, t)
            return h, mn, m.group(0)

    # 2. "7 часов 30 минут" / "7 часов утра" / "8 утра" / "на 7 30"
    m = re.search(
        r"\b(\d{1,2})\s*(?:час\w*\s*(\d{1,2})?\s*(?:минут\w*)?|(?:\s+(\d{2}))?(?:\s*(?:утра|вечера|дня|ночи)))\b",
        t,
    )
    if m:
        h = int(m.group(1))
        mn = int(m.group(2) or m.group(3) or 0)
        if 0 <= h <= 23 and 0 <= mn <= 59:
            h = _apply_ampm(h, t)
            return h, mn, m.group(0)

    # 3. Bare "на 7" or "в 7" (ignore physical units like "на 21 градус", "на 30 процентов", "в 5 раз")
    m = re.search(
        r"\b(?:на|в)\s+(\d{1,2})(?:\s+(\d{1,2}))?(?!\s*(?:%|процент\w*|градус\w*|кельвин\w*|шаг\w*|единиц\w*|раз\w*|см|мм|кг|дб|канал\w*|сек\w*|мин\w*))\b",
        t,
    )
    if m:
        h = int(m.group(1))
        mn = int(m.group(2) or 0)
        if 0 <= h <= 23 and 0 <= mn <= 59:
            h = _apply_ampm(h, t)
            return h, mn, m.group(0)

    return None


def parse_weekdays(text_low: str) -> str:
    if re.search(r"\b(будн\w*|рабоч\w*\s+дн\w*)\b", text_low):
        return "0,1,2,3,4"
    if re.search(r"\bвыходн\w*\b", text_low):
        return "5,6"
    if re.search(r"\b(каждый\s+день|ежедневно)\b", text_low):
        return "0,1,2,3,4,5,6"
    day_map = {
        r"\bпонедельник\w*\b": "0",
        r"\bвторник\w*\b": "1",
        r"\bсред\w*\b": "2",
        r"\bчетверг\w*\b": "3",
        r"\bпятниц\w*\b": "4",
        r"\bсуббот\w*\b": "5",
        r"\bвоскресен\w*\b": "6",
    }
    found = [code for pat, code in day_map.items() if re.search(pat, text_low)]
    return ",".join(found)


def format_weekdays_ru(weekdays: str) -> str:
    if not weekdays:
        return "однократно"
    if weekdays == "0,1,2,3,4":
        return "по будням"
    if weekdays == "5,6":
        return "по выходным"
    if weekdays == "0,1,2,3,4,5,6":
        return "каждый день"
    return ", ".join(WEEKDAY_NAMES.get(int(x), x) for x in weekdays.split(",") if x.isdigit())


def parse_alarm_spec(text: str, now: datetime | None = None) -> dict | None:
    now = now or datetime.now()
    t_low = text.lower()
    # If user corrected themselves ("не в 2:22, а через 2:22" / "не на 02:22, а на 08:00"),
    # keep ONLY the positive clause after "а " so the negated time never hijacks parsing.
    m_corr = re.search(r"\bне\s+(?:в|на|через)\s+.+?,\s*а\s+(.+)$", t_low)
    if not m_corr:
        m_corr = re.search(r"\bне\s+(?:в|на|через)\s+[^,;]+?\s+а\s+((?:в|на|через)\s+.+)$", t_low)
    if m_corr:
        t_low = m_corr.group(1).strip()

    rel_delay_sec: int | None = None
    h: int | None = None
    m: int | None = None

    # 1. Relative "через H:MM" / "через H.MM" (e.g. "разбуди через 2:22" = in 2h 22m, NOT 02:22 AM!)
    m_rel_hm = re.search(r"\bчерез\s+(\d{1,2})\s*[:.]\s*(\d{2})\b", t_low)
    if m_rel_hm:
        dh, dm = int(m_rel_hm.group(1)), int(m_rel_hm.group(2))
        if 0 <= dh <= 23 and 0 <= dm <= 59 and (dh > 0 or dm > 0):
            rel_delay_sec = dh * 3600 + dm * 60
    # 2. Relative "через <duration words>" (e.g. "через 2 часа 22 минуты", "через полтора часа")
    if rel_delay_sec is None and re.search(r"\bчерез\b", t_low):
        dur = parse_duration_seconds(t_low)
        if dur:
            rel_delay_sec = dur

    if rel_delay_sec is not None:
        # Alarms check HH:MM at :00 seconds, so round to nearest minute (>= +1 min)
        target_dt = now + timedelta(seconds=rel_delay_sec + (29 if rel_delay_sec >= 60 else 0))
        if target_dt.strftime("%H:%M") == now.strftime("%H:%M"):
            target_dt = now + timedelta(minutes=1)
        h, m = target_dt.hour, target_dt.minute
    else:
        hhmm = extract_hhmm(t_low)
        if hhmm:
            h, m, _ = hhmm
        elif re.search(r"\bразбуд\w*\b", t_low):
            dur = parse_duration_seconds(t_low)
            if not dur:
                return None
            rel_delay_sec = dur
            target_dt = now + timedelta(seconds=dur + (29 if dur >= 60 else 0))
            if target_dt.strftime("%H:%M") == now.strftime("%H:%M"):
                target_dt = now + timedelta(minutes=1)
            h, m = target_dt.hour, target_dt.minute
        else:
            return None

    weekdays = parse_weekdays(t_low)

    media_query = ""
    media_type = ""
    m_media = re.search(
        r"(?:с|под)\s+(радио(?:\s+станци\w*)?|музык\w*|трек\w*|песн\w*|шум\w*\s+(?:дожд\w*|океан\w*))\s*(.*)$",
        t_low,
    )
    if not m_media:
        m_media = re.search(r"\b(радио)\s+([а-яa-z0-9][а-яa-z0-9\s\-+]{1,40})$", t_low)
    if m_media:
        kind = m_media.group(1)
        tail = (m_media.group(2) or "").strip(" .!?«»\"")
        tail = re.sub(
            r"\b(?:по\s+будням|по\s+выходным|каждый\s+день|ежедневно|в\s+будни|в\s+выходные)\b",
            " ",
            tail,
        ).strip(" .!?«»\"")
        if "дожд" in kind or "дожд" in tail:
            media_query = "Шум дождя"
            media_type = "music"
        elif "океан" in kind or "океан" in tail:
            media_query = "Шум океана"
            media_type = "music"
        elif "радио" in kind:
            media_query = tail or "Европа Плюс"
            media_type = "radio"
        else:
            media_query = tail
            media_type = "music" if tail else ""

    label = ""
    if not media_query:
        m_lbl = re.search(r"(?:подпис\w*|названи\w*|для)\s+(.+)$", t_low)
        if m_lbl:
            label = m_lbl.group(1).strip(" .!?")

    return {
        "time_hhmm": f"{h:02d}:{m:02d}",
        "weekdays": weekdays,
        "label": label,
        "media_query": media_query,
        "media_type": media_type,
        "relative_sec": rel_delay_sec,
    }


def parse_delayed_action_spec(text: str, now: datetime | None = None) -> dict | None:
    """Parse delayed HA/device actions like 'выключи увлажнитель через 40 минут' or 'через 10 минут включи свет'."""
    now = now or datetime.now()
    t_num = replace_ru_numbers(text)
    t_num = re.sub(r"(?<!\d\s)\b(час|минут[уы]?|секунд[уы]?)\b", lambda m: f"1 {m.group(1)}", t_num)

    # Ignore reminders, alarms, timers, sleep timers
    if re.search(r"\b(напомни\w*|будильник\w*|таймер\w*|засеки)\b", t_num):
        return None

    action_verbs = (
        r"(?:включ\w*|выключ\w*|отключ\w*|запуст\w*|останов\w*|постав\w*|"
        r"убер\w*|откр\w*|закр\w*|сдела\w*|прибав\w*|убав\w*|переключ\w*|активир\w*)"
    )

    trigger_dt: datetime | None = None
    cmd_raw = ""

    # 1. Relative delay: "через <duration>"
    m_rel = re.search(r"\bчерез\s+((?:\d+\s*(?:час\w*|ч\b|минут\w*|мин\b|секунд\w*|сек\b)\s*)+)", t_num)
    if m_rel:
        span = m_rel.group(1)
        hrs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:час\w*|ч\b)", span))
        mins = sum(int(x) for x in re.findall(r"(\d+)\s*(?:минут\w*|мин\b)", span))
        secs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:секунд\w*|сек\b)", span))
        if hrs or mins or secs:
            trigger_dt = now + timedelta(hours=hrs, minutes=mins, seconds=secs)
            cmd_raw = (t_num[: m_rel.start()] + " " + t_num[m_rel.end() :]).strip()
    else:
        # 2. Explicit clock time for action: "включи обогреватель в 7 утра"
        # Require explicit clock indicator ("в HH", ":MM", or час/утра/вечера/дня/ночи) so "поставь ... на 21" is never hijacked as 21:00
        hhmm = extract_hhmm(t_num)
        has_clock_marker = bool(
            hhmm
            and (
                re.search(r"[:.]", hhmm[2])
                or re.match(r"^\s*в\s+\d", hhmm[2])
                or re.search(r"\b(час\w*|утра|вечера|дня|ночи)\b", t_num)
            )
        )
        if hhmm and has_clock_marker and re.search(rf"\b{action_verbs}\b", t_num):
            h, mn, span = hhmm
            day_offset = 2 if re.search(r"\bпослезавтра\b", t_num) else (1 if re.search(r"\bзавтра\b", t_num) else 0)
            cand = (now + timedelta(days=day_offset)).replace(hour=h, minute=mn, second=0, microsecond=0)
            if day_offset == 0 and cand <= now:
                cand += timedelta(days=1)
            trigger_dt = cand
            cmd_raw = t_num.replace(span, " ", 1)
            cmd_raw = re.sub(r"\b(сегодня|завтра|послезавтра|утра|вечера|дня|ночи|ровно)\b", " ", cmd_raw)
            cmd_raw = re.sub(r"\s+\b(?:в|на)\b\s*$", "", cmd_raw)

    if trigger_dt is None:
        return None

    cmd_clean = re.sub(r"\b(пожалуйста|джарвис)\b", " ", cmd_raw)
    cmd_clean = re.sub(r"^\s*(?:и|а|,)\s*", "", cmd_clean)
    cmd_clean = re.sub(r"\s+", " ", cmd_clean).strip(" ,.!?")
    if not re.search(rf"\b{action_verbs}\b", cmd_clean) or len(cmd_clean.split()) < 2:
        return None

    return {
        "trigger_at": trigger_dt.timestamp(),
        "trigger_dt": trigger_dt,
        "command_text": cmd_clean,
        "delay_sec": max(1, int(trigger_dt.timestamp() - now.timestamp())),
    }


def parse_reminder_spec(text: str, now: datetime | None = None) -> dict | None:
    now = now or datetime.now()
    t_num = replace_ru_numbers(text)
    t_num = re.sub(r"(?<!\d\s)\b(час|минут[уы]?|секунд[уы]?)\b", lambda m: f"1 {m.group(1)}", t_num)

    trigger_dt: datetime | None = None
    cleaned = t_num

    # 1. Relative: "через ..."
    m_rel = re.search(r"\bчерез\s+((?:\d+\s*(?:час\w*|ч\b|минут\w*|мин\b|секунд\w*|сек\b)\s*)+)", t_num)
    if m_rel:
        span = m_rel.group(1)
        hrs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:час\w*|ч\b)", span))
        mins = sum(int(x) for x in re.findall(r"(\d+)\s*(?:минут\w*|мин\b)", span))
        secs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:секунд\w*|сек\b)", span))
        if hrs or mins or secs:
            trigger_dt = now + timedelta(hours=hrs, minutes=mins, seconds=secs)
            cleaned = (t_num[: m_rel.start()] + " " + t_num[m_rel.end() :]).strip()
    else:
        # 2. Absolute: "(сегодня|завтра|послезавтра)? в HH:MM"
        day_offset = 0
        if re.search(r"\bпослезавтра\b", t_num):
            day_offset = 2
        elif re.search(r"\bзавтра\b", t_num):
            day_offset = 1

        hhmm = extract_hhmm(t_num)
        if hhmm:
            h, mn, span = hhmm
            cand = (now + timedelta(days=day_offset)).replace(hour=h, minute=mn, second=0, microsecond=0)
            if day_offset == 0 and cand <= now:
                cand += timedelta(days=1)
            trigger_dt = cand
            cleaned = t_num.replace(span, " ", 1)
            cleaned = re.sub(r"\b(сегодня|завтра|послезавтра|утра|вечера|дня|ночи)\b", " ", cleaned)

    if trigger_dt is None:
        return None

    # Clean leading command words to keep crisp reminder text
    cleaned = re.sub(r"\b(пожалуйста|джарвис|напомни\w*|напоминани\w*|мне|поставь|создай|сделай|о\s+том|что|чтобы)\b", " ", cleaned)
    cleaned = re.sub(r"^\s*(?:в|на)\s+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.!?")
    if not cleaned:
        cleaned = "пора заняться делом"

    return {
        "trigger_at": trigger_dt.timestamp(),
        "trigger_dt": trigger_dt,
        "text": cleaned,
    }


def format_plural_ru(n: int, forms: tuple[str, str, str]) -> str:
    n_abs = abs(n) % 100
    if 11 <= n_abs <= 19:
        return f"{n} {forms[2]}"
    last = n_abs % 10
    if last == 1:
        return f"{n} {forms[0]}"
    if 2 <= last <= 4:
        return f"{n} {forms[1]}"
    return f"{n} {forms[2]}"


def parse_duration_seconds(text: str) -> int | None:
    """Parse durations like '30 минут', 'час', 'полтора часа', '45 секунд' -> seconds."""
    t_num = replace_ru_numbers(text)
    t_num = re.sub(r"(?<!\d\s)\b(час|минут[уы]?|секунд[уы]?)\b", lambda m: f"1 {m.group(1)}", t_num)
    hrs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:час\w*|ч\b)", t_num))
    mins = sum(int(x) for x in re.findall(r"(\d+)\s*(?:минут\w*|мин\b)", t_num))
    secs = sum(int(x) for x in re.findall(r"(\d+)\s*(?:секунд\w*|сек\b)", t_num))
    total = hrs * 3600 + mins * 60 + secs
    return total if total > 0 else None


def format_duration_ru(total_sec: int) -> str:
    total_sec = max(0, int(total_sec))
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    parts: list[str] = []
    if h:
        parts.append(format_plural_ru(h, ("час", "часа", "часов")))
    if m:
        parts.append(format_plural_ru(m, ("минуту", "минуты", "минут")))
    if s and not h:
        parts.append(format_plural_ru(s, ("секунду", "секунды", "секунд")))
    return " ".join(parts) if parts else "меньше минуты"
