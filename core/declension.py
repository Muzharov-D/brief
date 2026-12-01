# -*- coding: utf-8 -*-
"""Склонение русских имён, фамилий и отчеств: «у Сергей Лабутин» становится «у Сергея Лабутина».

Нужно обезличиванию: модель пишет метку [Ч3], а Огонёк при возврате ставит настоящее имя в нужный падеж.
Правила без словарей и сторонних библиотек: окончания имён, фамилий на -ов/-ин/-ский, отчеств.
Латиницу и несклоняемые фамилии (Дурново, Черных, женские на согласную) не трогает.
Падежи: р родительный, д дательный, в винительный, т творительный, п предложный.
"""
import re

CASES = "рдвтп"
CYR = re.compile(r"^[А-ЯЁа-яё-]+$")
SIB = "жшчщц"
VELAR = "гкхжшчщ"

# имена на -ин и -ина, которые не фамилии
MALE_FIRST_IN = {"валентин", "константин", "вениамин", "мартин", "устин", "антонин", "филарет"}
FEM_FIRST_INA = {"марина", "галина", "алина", "полина", "кристина", "ирина", "карина", "арина", "регина", "нина",
                 "ангелина", "анжелина", "валентина", "дина", "зарина", "эвелина", "альбина", "сабина", "мальвина",
                 "магдалина", "каролина", "калина", "эльвина", "ина", "марьина"}
# мужские имена на -а и -я; Саша, Женя, Валя по фамилии или отчеству могут оказаться женскими
MALE_A = {"никита", "илья", "фома", "кузьма", "лука", "савва", "данила", "гаврила", "паша", "саша", "миша", "гоша",
          "лёша", "леша", "алёша", "алеша", "дима", "женя", "ваня", "петя", "вася", "коля", "толя", "слава", "вова",
          "серёжа", "сережа", "гриша", "костя", "федя", "митя", "юра", "боря", "лёва", "лева", "тёма", "тема",
          "стёпа", "степа", "володя", "андрюша", "валера", "витя", "гена", "жора", "кирюша", "макс", "сеня",
          "яша", "эдик", "рома", "игорёк", "миля", "ярик", "вадик"}
# имена на -ий склоняются как существительные (Евгения), фамилии на -кий как прилагательные (Горького)
FIRST_IY = {"евгений", "василий", "юрий", "дмитрий", "анатолий", "валерий", "виталий", "геннадий", "григорий",
            "аркадий", "георгий", "иннокентий", "афанасий", "арсений", "леонтий", "савелий", "викентий",
            "порфирий", "мефодий", "кирилл", "игнатий", "вилий", "эмилий", "емилий", "аполлинарий", "евстафий",
            "онуфрий", "никифорий", "харитоний", "ананий", "серафий", "дорофей"}
FLEETING = {"павел": "Павл", "лев": "Льв", "пётр": "Петр", "петр": "Петр"}
SPECIAL_F = {"любовь": ["Любови", "Любови", "Любовь", "Любовью", "Любови"]}

FEM_SURNAME = ("ова", "ева", "ёва", "ина", "ына", "ская", "цкая", "ая", "яя")
MALE_SURNAME = ("ов", "ев", "ёв", "ин", "ын", "ский", "цкий", "ой", "ый")


def _patronymic(words):
    """Отчество бывает только в имени из трёх слов, вторым или третьим."""
    if len(words) != 3:
        return None
    for i in (1, 2):
        w = words[i].lower()
        if w.endswith(("вна", "чна", "вич", "ьич", "ич")) and len(w) > 4:
            return i
    return None


def gender(words, pat=None):
    low = [w.lower() for w in words]
    if pat is not None:
        return "ж" if low[pat].endswith("на") else "м"
    for w in low:
        if w.endswith(FEM_SURNAME) and w not in FEM_FIRST_INA and len(w) > 4:
            return "ж"
    for w in low:
        if w.endswith(MALE_SURNAME) and len(w) > 3 and w not in FIRST_IY:
            return "м"
    for w in low:
        if w in MALE_A or w in FLEETING or w.endswith(("ей", "ай", "ий")):
            return "м"  # Сергей Шарга: мужское имя важнее фамилии на -а
        if w in SPECIAL_F:
            return "ж"
    for w in low:
        if w in FEM_FIRST_INA or (w.endswith(("а", "я")) and len(w) > 2):
            return "ж"
    return "м"


def _a_decl(w, c, soft_instr=False):
    """Слова на -а, -я: Елена, Ольга, Никита, Паша, Анастасия, Дарья, Таня."""
    s, last = w[:-1], w[-1].lower()
    if last == "я":
        if s.lower().endswith("и"):  # Анастасия
            return s + {"р": "и", "д": "и", "в": "ю", "т": "ей", "п": "и"}[c]
        if s.lower().endswith("ь") and c == "т" and soft_instr:
            return s + "ёй"  # Ильёй
        return s + {"р": "и", "д": "е", "в": "ю", "т": "ей", "п": "е"}[c]
    tail = s[-1:].lower()
    if c == "р":
        return s + ("и" if tail in VELAR else "ы")
    if c == "т":
        return s + ("ей" if tail in SIB else "ой")
    return s + {"д": "е", "в": "у", "п": "е"}[c]


def _adj(w, c, g):
    if g == "ж":
        s = w[:-2]
        return s + {"р": "ой", "д": "ой", "в": "ую", "т": "ой", "п": "ой"}[c]
    s = w[:-2]
    soft = s[-1:].lower() in "гкхжшчщ"
    return s + {"р": "ого", "д": "ому", "в": "ого", "т": "им" if soft else "ым", "п": "ом"}[c]


def word(w, c, g, role="name"):
    """Одно слово имени в падеже c. role: name, surname, patronymic."""
    if c not in CASES or not CYR.match(w) or len(w) < 2:
        return w
    if "-" in w:
        return "-".join(word(p, c, g, role) for p in w.split("-"))
    low = w.lower()
    if g == "ж":
        if low in SPECIAL_F:
            return SPECIAL_F[low][CASES.index(c)]
        if low.endswith(("ская", "цкая", "ая", "яя")) and len(low) > 4:
            return _adj(w, c, g)
        if low.endswith(("ова", "ева", "ёва", "ина", "ына")) and role == "surname":
            return w[:-1] + {"р": "ой", "д": "ой", "в": "у", "т": "ой", "п": "ой"}[c]
        if low.endswith(("а", "я")):
            return _a_decl(w, c)
        if low.endswith("ь") and role != "surname":  # Нинель
            return w[:-1] + {"р": "и", "д": "и", "в": "ь", "т": "ью", "п": "и"}[c]
        return w  # женские на согласную и на -о, -и, -у не склоняются
    # мужской род
    if low.endswith(("ский", "цкий", "ской", "цкой", "ый")) or \
            (low.endswith(("кий", "гий", "хий", "жий", "чий", "ший", "щий")) and low not in FIRST_IY) or \
            (low.endswith("ой") and len(low) > 3):
        return _adj(w, c, g)
    if low.endswith("ий"):
        return w[:-1] + {"р": "я", "д": "ю", "в": "я", "т": "ем", "п": "и"}[c]
    if low.endswith(("ей", "ай", "уй", "яй", "ой")):
        return w[:-1] + {"р": "я", "д": "ю", "в": "я", "т": "ем", "п": "е"}[c]
    if low.endswith("ь"):
        return w[:-1] + {"р": "я", "д": "ю", "в": "я", "т": "ем", "п": "е"}[c]
    if low.endswith(("а", "я")):
        return _a_decl(w, c, soft_instr=True)
    if low[-1] in "оеиуюыэё" or low.endswith(("ых", "их")):
        return w  # Дурново, Гёте, Черных
    stem = FLEETING.get(low, w) if role == "name" else w
    if low.endswith(("ов", "ев", "ёв", "ин", "ын")) and role == "surname":
        return w + {"р": "а", "д": "у", "в": "а", "т": "ым", "п": "е"}[c]
    instr = "ем" if low[-1] in SIB else "ом"
    return stem + {"р": "а", "д": "у", "в": "а", "т": instr, "п": "е"}[c]


def inflect(name, c):
    """Полное имя «Имя Фамилия», «Фамилия Имя» или «Фамилия Имя Отчество» в падеже c (р, д, в, т, п)."""
    if c not in CASES or not name:
        return name
    words = name.split()
    if not words or not all(CYR.match(w) for w in words):
        return name  # латиница, инициалы, «M K»: как есть
    pat = _patronymic(words)
    g = gender(words, pat)
    out = []
    for i, w in enumerate(words):
        low = w.lower()
        if i == pat:
            role = "patronymic"
        elif (low in FIRST_IY or low in MALE_A or low in FEM_FIRST_INA or low in MALE_FIRST_IN or low in FLEETING
              or low in SPECIAL_F):
            role = "name"
        elif low.endswith(FEM_SURNAME + MALE_SURNAME):
            role = "surname"
        elif len(words) > 1 and i == len(words) - 1 and pat is None and not low.endswith(("а", "я")):
            role = "surname"  # «Сергей Лабутин»: последнее слово без признаков считаем фамилией
        else:
            role = "name"
        out.append(word(w, c, g, role))
    return " ".join(out)
