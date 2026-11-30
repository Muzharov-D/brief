# -*- coding: utf-8 -*-
"""Обезличивание: что уходит во внешнюю модель, идёт с метками вместо имён, адресов, телефонов и номеров.

Метки постоянные: «Анна Смирнова» всегда [Ч3], её адрес всегда [почта2], так модель видит, что это один человек,
и не знает, кто он. Таблица меток лежит только на этом компьютере (~/.brief/data/mask.json, доступ только владельцу).
Ответ модели (сообщение в бота, задачи, черновики, файлы в рабочей папке) возвращается с настоящими значениями.

Ограничение: метка возвращается в именительном падеже («встреча с [Ч3]» станет «встреча с Анна Смирнова»).
"""
import json
import os
import re
from pathlib import Path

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
TOKEN = re.compile(r"\[(Ч|почта|тел|номер|скрыто)(\d+)\]")
ENDING = r"[а-яёa-z]{0,3}"


def stem(word):
    """Основа имени для поиска в падежах: «Смирнова» найдёт «Смирновой», «Смирнову»."""
    w = word.strip()
    return w[:-1] if len(w) > 3 and w[-1].lower() in "аяйьео" else w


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
        if book is not None and self.cfg.get("names", True):
            self.build_names(book)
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

    def build_names(self, book):
        """Шаблоны имён из справочника людей: полное имя в любом порядке и падеже, фамилия отдельно."""
        pats = []
        for p in book.people:
            names = [p["name"], *p.get("aliases", [])]
            tok = None
            for n in names:
                words = re.findall(r"[^\W\d_]{2,}", P.clean_name(n))
                if not words:
                    continue
                tok = tok or self.token("Ч", p["name"], key=f"person:{p['id']}")
                if len(words) >= 2:
                    a, b = re.escape(stem(words[0])) + ENDING, re.escape(stem(words[-1])) + ENDING
                    pats.append((rf"(?<![\w]){a}\s+{b}(?![\w])", tok, 3))
                    pats.append((rf"(?<![\w]){b}\s+{a}(?![\w])", tok, 3))
                    if len(words[-1]) >= 5:
                        pats.append((rf"(?<![\w]){b}(?:\s+[А-ЯA-Z]\.\s?(?:[А-ЯA-Z]\.)?)?(?![\w])", tok, 2))
                elif len(words[0]) >= 5 and n != p["name"]:
                    pats.append((rf"(?<![\w]){re.escape(words[0])}(?![\w])", tok, 1))  # псевдоним одним словом
        pats.sort(key=lambda x: -x[2])
        self.names = [(re.compile(rx, re.I), t) for rx, t, _ in pats]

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
        return TOKEN.sub(lambda m: self.v["tokens"].get(m.group(0), m.group(0)), text)

    def mask_file(self, src, dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(self.mask(src.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")

    def save(self):
        if not self.changed:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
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
