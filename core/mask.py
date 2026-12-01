# -*- coding: utf-8 -*-
"""Обезличивание: что уходит во внешнюю модель, идёт с метками вместо имён, адресов, телефонов и номеров.

Метки постоянные: «Анна Смирнова» всегда [Ч3], её адрес всегда [почта2], так модель видит, что это один человек,
и не знает, кто он. Таблица меток лежит только на этом компьютере (~/.brief/data/mask.json, доступ только владельцу).
Ответ модели (сообщение в бота, задачи, черновики, файлы в рабочей папке) возвращается с настоящими значениями.

Падеж: модель пишет [Ч3|р] или ставит метку после предлога («у [Ч3]», «с [Ч3]»), и имя возвращается
в этом падеже («у Анны Смирновой»), см. declension.py.
"""
import json
import os
import re
import threading
from pathlib import Path

import declension as D
import people as P

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w\d])(?:\+7|8|\+\d{1,3})[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?![\d])")
NUMBERS = [
    re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)"),         # карта
    re.compile(r"(?<!\d)\d{3}-\d{3}-\d{3}[ -]\d{2}(?!\d)"),                  # СНИЛС
    re.compile(r"(?<!\d)\d{2}\s?\d{2}\s\d{6}(?!\d)"),                        # паспорт
    re.compile(r"(?i)(?<=инн)[\s:№]*\d{10,12}(?!\d)"),                       # ИНН с подписью
    re.compile(r"(?<![\d.,])\d{20}(?![\d.,])"),                               # расчётный счёт
]
# в ответе модели у метки может стоять падеж: [Ч3|р]
TOKEN_CASE = re.compile(r"\[(Ч|почта|тел|номер|скрыто)(\d+)(?:\|([рдвтп]))?\]")
# падеж по предлогу перед меткой, если модель его не указала
PREP = {**dict.fromkeys(("у", "от", "до", "для", "без", "из", "около", "возле", "после", "кроме", "среди", "вместо",
                         "против", "насчёт", "насчет", "мимо", "из-за", "из-под"), "р"),
        **dict.fromkeys(("к", "ко", "по", "благодаря", "согласно", "навстречу"), "д"),
        **dict.fromkeys(("про", "через", "сквозь"), "в"),
        **dict.fromkeys(("с", "со", "над", "надо", "под", "подо", "перед", "передо", "между"), "т"),
        **dict.fromkeys(("о", "об", "обо", "при"), "п")}
LAST_WORD = re.compile(r"([а-яё-]+)[\s\u00a0]*$", re.I)
# «у [Ч3] и [Ч4]»: падеж переходит на следующую метку через «и», «или», запятую
JOINT = re.compile(r"^[\s\u00a0]*(?:,|и|или|а также)?[\s\u00a0]*$", re.I)
# поля ответов источников, где стоят люди: отправитель, получатели, участники, исполнитель, собеседник
PERSON_KEYS = {"from", "to", "cc", "bcc", "sender", "chat", "responsible", "assignee", "creator", "organizer",
               "attendees", "participants", "speakers", "speaker", "author", "forwarded_from", "user_name", "me",
               "owner_name", "to_name", "person_name"}
NAME_RX = re.compile(r"^[A-ZА-ЯЁ][a-zа-яё'’-]+(?:\s+[A-ZА-ЯЁ][a-zа-яё'’-]+){1,2}$")
ENDING = r"[а-яёa-z]{0,3}"
# уменьшительные: «Паша Легирус» закрывается целиком, а не «Паша [Ч3]». Основы, окончание любое
DIMINUTIVE = {
    "александр": "саш шур алекс сан", "алексей": "лёш леш алёш алеш", "андрей": "андрюш дрон", "анатолий": "толь толик",
    "борис": "бор", "вадим": "вадик вадь", "валентин": "валь", "валерий": "валер", "василий": "вась",
    "виктор": "вить витьк", "виталий": "витал вить", "владимир": "вов володь", "владислав": "влад слав",
    "вячеслав": "слав", "геннадий": "ген", "георгий": "жор гош", "григорий": "гриш", "дмитрий": "дим мить",
    "денис": "ден", "евгений": "жен", "егор": "егорк", "иван": "ван ванюш", "игорь": "игорёк игорек", "илья": "иль илюш",
    "кирилл": "кирюш кир", "константин": "кост", "максим": "макс", "михаил": "миш", "николай": "кол колян",
    "олег": "олежк", "павел": "паш павлик", "пётр": "пет", "роман": "ром", "сергей": "серёж сереж серг",
    "станислав": "стас", "степан": "стёп степ", "юрий": "юр", "ярослав": "ярик слав", "артём": "тём тем",
    "тимофей": "тим", "фёдор": "фед", "семён": "сён сень", "яков": "яш", "эдуард": "эдик", "леонид": "лён лень",
    "анастасия": "наст ась", "анна": "ань анют", "александра": "саш", "валентина": "валь", "виктория": "вик",
    "галина": "гал", "дарья": "даш", "евгения": "жен", "екатерина": "кат", "елена": "лен", "елизавета": "лиз",
    "ирина": "ир", "ксения": "ксюш", "людмила": "люд мил", "мария": "маш", "наталья": "наташ нат", "наталия": "наташ нат",
    "надежда": "над", "ольга": "оль", "светлана": "свет", "софья": "соф сонь", "софия": "соф сонь",
    "татьяна": "тан тань", "юлия": "юл", "любовь": "люб", "полина": "пол",
}


def dimin(words):
    """Основы уменьшительных для имени: «Павел Легирус» даёт паш, павлик."""
    out = []
    for w in words:
        low = w.lower()
        out += (DIMINUTIVE.get(low) or DIMINUTIVE.get(low.replace("е", "ё"), "")).split()  # Петр, Семен, Артем
    return out


def stem(word):
    """Основа имени для поиска в падежах: «Смирнова» найдёт «Смирновой», «Смирнову»."""
    w = word.strip()
    return w[:-1] if len(w) > 3 and w[-1].lower() in "аяйьео" else w


def yo(word):
    """«Пётр» и «Петр» одно и то же: в шаблоне е и ё взаимозаменяемы."""
    return re.sub(r"[её]", "[её]", re.escape(word), flags=re.I)


class Masker:
    def __init__(self, vault_path, book=None, cfg=None):
        self.path = Path(vault_path)
        self.cfg = cfg or {"names": True, "contacts": True, "numbers": True, "words": []}
        try:
            self.v = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.v = {}
        self.v.setdefault("tokens", {})
        self.v.setdefault("next", {})
        self.changed = False
        self.names = []  # (регулярное выражение, метка)
        self.pats = []   # (выражение, метка, приоритет): из них собирается self.names
        self.known = {}  # набор слов имени (в общем виде) и его метка: «Anna Smirnova» = «Смирнова Анна»
        if book is not None and self.cfg.get("names", True):
            self.build_names(book)
        if self.cfg.get("names", True):
            for name, tok in self.v.get("learned", {}).items():  # имена, найденные в прошлые запуски
                self.add_patterns(name, tok)
            self.compile()
        self.words = [(re.compile(re.escape(w), re.I), w) for w in self.cfg.get("words", [])]
        self.count = 0

    def token(self, kind, value, key=None):
        key = key or f"{kind}:{value.lower()}"
        rev = self.v.setdefault("by_value", {})
        if key in rev:
            return rev[key]
        n = self.v["next"].get(kind, 0) + 1
        self.v["next"][kind] = n
        t = f"[{kind}{n}]"
        rev[key] = t
        self.v["tokens"][t] = value
        self.changed = True
        return t

    @staticmethod
    def name_words(name):
        return re.findall(r"[^\W\d_]{2,}", P.clean_name(name))

    def add_patterns(self, name, tok, alias=False):
        """Полное имя в любом порядке слов и падеже, фамилия отдельно (от 5 букв), псевдоним одним словом."""
        words = self.name_words(name)
        if not words:
            return
        if len(words) >= 2:
            self.known.setdefault(frozenset(P.skeleton(w) for w in words), tok)
            a, b = yo(stem(words[0])) + ENDING, yo(stem(words[-1])) + ENDING
            self.pats.append((rf"(?<![\w]){a}\s+{b}(?![\w])", tok, 3))
            self.pats.append((rf"(?<![\w]){b}\s+{a}(?![\w])", tok, 3))
            if len(words[-1]) >= 5:
                d = dimin(words[:-1])
                pre = rf"(?:(?:{'|'.join(yo(x) for x in d)})[а-яё]{{0,4}}\s+)?" if d else ""
                self.pats.append((rf"(?<![\w]){pre}{b}(?:\s+[А-ЯA-Z]\.\s?(?:[А-ЯA-Z]\.)?)?(?![\w])", tok, 2))
        elif alias and len(words[0]) >= 5:
            self.pats.append((rf"(?<![\w]){yo(words[0])}(?![\w])", tok, 1))

    def compile(self):
        self.pats.sort(key=lambda x: -x[2])
        self.names = [(re.compile(rx, re.I), t) for rx, t, _ in self.pats]

    def build_names(self, book):
        """Шаблоны имён из справочника людей."""
        for p in book.people:
            tok = None
            for n in [p["name"], *p.get("aliases", [])]:
                if not self.name_words(n):
                    continue
                tok = tok or self.token("Ч", p["name"], key=f"person:{p['id']}")
                self.add_patterns(n, tok, alias=n != p["name"])
        self.compile()

    def learn(self, out):
        """Люди, которых нет в справочнике: имена из полей «от кого», «кому», «участники», «исполнитель»
        в ответе источника. Им тоже даётся постоянная метка, иначе новый отправитель ушёл бы в модель как есть."""
        if not self.cfg.get("names", True) or not out or not out.lstrip().startswith(("{", "[")):
            return 0
        try:
            data = json.loads(out)
        except ValueError:
            return 0
        found = []

        def names(v):
            if isinstance(v, str):
                n = re.sub(r"\s+", " ", P.clean_name(v)).strip()
                if NAME_RX.match(n):
                    found.append(n)
            elif isinstance(v, dict):
                names(v.get("name") or "")
            elif isinstance(v, list):
                for x in v:
                    names(x)

        def walk(v):
            if isinstance(v, dict):
                for k, x in v.items():
                    if k in PERSON_KEYS:
                        names(x)
                    else:
                        walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)

        walk(data)
        learned = self.v.setdefault("learned", {})
        new = 0
        for n in found:
            if n in learned:
                continue
            sk = frozenset(P.skeleton(w) for w in self.name_words(n))
            tok = self.known.get(sk) or self.token("Ч", n, key="name:" + "|".join(sorted(sk)))
            learned[n] = tok
            self.add_patterns(n, tok)
            self.changed, new = True, new + 1
        if new:
            self.compile()
        return new

    def mask(self, text):
        if not text:
            return text
        s = text
        if self.cfg.get("contacts", True):
            s = EMAIL.sub(lambda m: self.hit(self.token("почта", m.group(0))), s)
            s = PHONE.sub(lambda m: self.hit(self.token("тел", re.sub(r"\D", "", m.group(0)))), s)
        if self.cfg.get("numbers", True):
            for rx in NUMBERS:
                s = rx.sub(lambda m: self.hit(self.token("номер", m.group(0).strip())), s)
        for rx, w in self.words:
            s = rx.sub(lambda m, w=w: self.hit(self.token("скрыто", w)), s)
        for rx, t in self.names:
            s = rx.sub(lambda m, t=t: self.hit(t), s)
        return s

    def hit(self, t):
        self.count += 1
        return t

    def unmask(self, text):
        if not text or "[" not in text:
            return text
        out, pos, prev = [], 0, None  # prev: падеж предыдущей метки-человека, если между ними только «и» или запятая
        for m in TOKEN_CASE.finditer(text):
            before = text[pos:m.start()]
            out.append(before)
            kind, num, case = m.groups()
            key = f"[{kind}{num}]"
            val = self.v["tokens"].get(key)
            if val is None:
                out.append(m.group(0))
                prev = None
            elif kind != "Ч":
                out.append(val)
                prev = None
            else:
                if not case:
                    w = LAST_WORD.search(text[max(0, m.start() - 30):m.start()])
                    if w and w.group(1).lower() in PREP:
                        case = PREP[w.group(1).lower()]
                    elif prev and JOINT.match(before):
                        case = prev
                out.append(D.inflect(val, case) if case else val)
                prev = case
            pos = m.end()
        out.append(text[pos:])
        return "".join(out)

    def mask_file(self, src, dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(self.mask(src.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")

    def save(self):
        if not self.changed:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(self.v, ensure_ascii=False, indent=1), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
        self.changed = False


TEXT = {".md", ".txt", ".json", ".jsonl", ".csv"}
# файлы ядра: их ведут справочник и реестр по настоящим данным, обратно из копии с метками не переносятся
CORE_OWNED = {"Люди/справочник.json", "Обязательства/реестр.json", "Обязательства/Открытые.md"}
SKIP_DIRS = {"Журнал", ".tmp", "Записи"}


def mirror(real, dst, masker):
    """Копия рабочей папки с метками: в ней работает внешняя модель. Двоичные и большие файлы не копируются."""
    snap = {}
    for f in real.rglob("*"):
        rel = f.relative_to(real)
        if not f.is_file() or rel.parts[0] in SKIP_DIRS or f.suffix.lower() not in TEXT or f.stat().st_size > 3_000_000:
            continue
        masker.mask_file(f, dst / rel)
        snap[str(rel)] = (dst / rel).stat().st_mtime
    (dst / ".tmp").mkdir(parents=True, exist_ok=True)
    return snap


def write_back(dst, real, masker, snap):
    """Что модель записала или изменила в копии, переносится в настоящую папку уже с настоящими значениями."""
    moved = []
    for f in dst.rglob("*"):
        rel = f.relative_to(dst)
        if not f.is_file() or rel.parts[0] in SKIP_DIRS or str(rel) in CORE_OWNED or f.suffix.lower() not in TEXT:
            continue
        if str(rel) in snap and f.stat().st_mtime <= snap[str(rel)]:
            continue
        target = real / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(masker.unmask(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
        moved.append(str(rel))
    return moved
