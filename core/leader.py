# -*- coding: utf-8 -*-
"""Инструменты руководителя для окна Огонька: кто молчит, напомнить, поручить, попросить перенести встречу.

Ничего не отправляет. Напоминание и поручение готовятся черновиком письма в Почте или ссылкой t.me с готовым
текстом: отправляет сам владелец. Читает только то, что дают коннекторы через `brief run` (в Telegram только
прочитанное владельцем), поэтому политика компании и журнал аудита действуют так же, как для агентов.
"""
import hashlib
import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

WAIT_DAYS = 3        # сколько дней без ответа считается «молчит»
SCAN_DAYS = 14       # насколько назад смотреть свои вопросы
FRESH_MIN = 30       # сколько минут держать найденное, прежде чем искать заново

# Просьба или вопрос в своём сообщении. «Жду», «хотелось бы» тоже просьбы: «ждём счёт» ждёт ответа делом.
ASK = re.compile(
    r"\?|\bпрошу\b|\bпросьб\w*|\bпришл(и|ите)\b|\bотправ(ь|ьте)\b|\bнаправ(ь|ьте)\b|\bподскаж\w*|\bсообщ(и|ите)\b"
    r"|\bдай(те)? знать|\bответь(те)?\b|\bподтверд(и|ите)\b|\bсоглас(уй|уйте)\b|\bсможе(шь|те)\b|\bможе(шь|те)\b"
    r"|\bжд(у|ём|ем)\b|\bхотелось бы\b|\bкогда будет\b|\bнапомина\w*|\bplease\b|\bcould you\b|\blet me know\b|\bcan you\b",
    re.I)
# Начало цитаты в письме: дальше текст чужой
QUOTE = re.compile(r"(-{3,}\s*(Forwarded|Original|Пересылаем|Исходное)|\bОт:\s|\bFrom:\s|Начало переадресованного|"
                   r"Получить Outlook для|Отправлено с iPhone|Sent from my|\bпишет:|\bwrote:)", re.I)
# Служебные письма календаря и рассылки, на которые ответа не ждут
SERVICE = re.compile(r"^(accepted|declined|tentative|принято|отклонено|под вопросом|приглашение|invitation|updated invitation)\b"
                     r"|конференци\w* zoom|^automatic reply|^автоответ", re.I)
PREFIX = re.compile(r"^\s*((re|fw|fwd|ответ|пересл|отв|aw|wg)\s*(\[\d+\])?\s*:\s*|\[ext\]\s*)+", re.I)


def addr(s):
    m = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", s or "")
    return m.group(0).lower() if m else ""


def norm_subject(s):
    return re.sub(r"\s+", " ", PREFIX.sub("", s or "")).strip().lower()


def own_text(body):
    """Своя часть письма без цитаты и подписи клиента."""
    m = QUOTE.search(body or "")
    return (body[:m.start()] if m else body or "").strip()


def asks(text):
    """Первое предложение с вопросом или просьбой, пусто если просьбы нет."""
    for sent in re.split(r"(?<=[.!?…])\s+|\n+", text or ""):
        sent = sent.strip()
        if len(sent) > 3 and ASK.search(sent):
            return sent[:240]
    return ""


def days_between(a, b):
    return (b.date() - a.date()).days


def parse_at(s):
    s = (s or "")[:16].replace(" ", "T")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def key_of(*parts):
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


def first_name(name):
    w = (name or "").split()
    return w[0] if w and re.match(r"^[А-ЯЁ][а-яё]+$", w[0]) else ""


def surname(name):
    w = (name or "").split()
    return w[-1] if len(w) >= 2 else (w[0] if w else "")


def greet(name):
    n = first_name(name)
    return f"{n}, добрый день!" if n else "Добрый день!"


def fmt_day(d):
    return f"{d.day:02d}.{d.month:02d}"


class Silence:
    """Кто не ответил на мои вопросы и просьбы: почта и личные чаты Telegram."""

    def __init__(self, book, now=None):
        self.book = book
        self.now = now or datetime.now()
        self.by_email = {e.lower(): p for p in book.people for e in p.get("emails") or []}

    def who(self, email, fallback=""):
        p = self.by_email.get(email)
        return (p["name"], p["id"]) if p else (fallback or email, "")

    def mail(self, sent, inbox):
        mine = {addr(m.get("from")) for m in sent} - {""}
        threads = {}
        for s in sent:
            subj = s.get("subject") or ""
            if not subj.strip() or SERVICE.search(subj):
                continue
            to = [a for a in (addr(x) for x in s.get("to") or []) if a and a not in mine]
            if not to:
                continue
            k = norm_subject(subj) + "|" + ",".join(sorted(to))
            if k not in threads or s["received"] > threads[k]["received"]:
                threads[k] = s
        out = []
        for k, s in threads.items():
            at = parse_at(s["received"])
            ask = asks(own_text(s.get("body")))
            if not at or not ask:
                continue
            days = days_between(at, self.now)
            if days < WAIT_DAYS or days > SCAN_DAYS:
                continue
            to = [a for a in (addr(x) for x in s.get("to") or []) if a and a not in mine]
            ns = norm_subject(s.get("subject"))
            answered = any((addr(m.get("from")) in to or (ns and norm_subject(m.get("subject")) == ns))
                           and (m.get("received") or "") > s["received"] for m in inbox)
            if answered:
                continue
            name, pid = self.who(to[0])
            out.append({"key": "mail:" + key_of(k), "via": "mail", "who": name, "person": pid, "to": to,
                        "account": s.get("account", ""), "subject": s.get("subject", ""), "sent": s["received"][:16],
                        "days": days, "ask": ask})
        return out

    def telegram(self, chats):
        out = []
        for c in chats:
            if c.get("type") != "личный" or c.get("unread"):
                continue  # непрочитанные ответы есть: собеседник ответил, просто владелец ещё не открыл
            msgs = c.get("messages") or []
            if not msgs or msgs[-1].get("from") != "я":
                continue
            tail = []  # мои последние сообщения подряд, после последнего ответа собеседника
            for m in reversed(msgs):
                if m.get("from") != "я":
                    break
                tail.append(m)
            tail.reverse()
            ask = next((a for a in (asks(m.get("text")) for m in reversed(tail)) if a), "")
            at = parse_at(tail[-1].get("at"))
            if not ask or not at:
                continue
            days = days_between(at, self.now)
            if days < WAIT_DAYS or days > SCAN_DAYS:
                continue
            p = self.book.find(c.get("chat", ""))
            name = p[0][1]["name"] if len(p) == 1 else c.get("chat", "")
            out.append({"key": "tg:" + key_of(str(c.get("chat_id")), tail[-1].get("at", "")), "via": "tg", "who": name,
                        "person": p[0][1]["id"] if len(p) == 1 else "", "chat_id": c.get("chat_id"),
                        "subject": "", "sent": tail[-1]["at"][:16], "days": days, "ask": ask})
        return out


def scan(sh, book):
    """Ищет молчащих по почте и Telegram. Долго (почта за две недели), поэтому окно зовёт его в фоне."""
    jobs = {"sent": lambda: sh(["run", "mail", str(SCAN_DAYS * 24 + 24), "600", "sent"], 600),
            "inbox": lambda: sh(["run", "mail", str(SCAN_DAYS * 24 + 24), "0"], 600),
            "tg": lambda: sh(["run", "tg", "sent", str(SCAN_DAYS * 24 + 24)], 600)}
    import ui
    r = ui.run_parallel(jobs)
    s = Silence(book)
    items, errors = [], {}
    lst = lambda v: v if isinstance(v, list) else []  # noqa: E731
    if isinstance(r.get("sent"), dict) and r["sent"].get("error"):
        errors["mail"] = r["sent"]["error"]
    elif "sent" in r:
        items += s.mail(lst(r.get("sent")), lst(r.get("inbox")))
    tg = r.get("tg") if isinstance(r.get("tg"), dict) else {}
    if tg.get("error"):
        errors["tg"] = tg["error"]
    else:
        items += s.telegram(tg.get("chats_with_my_messages") or [])
    items.sort(key=lambda x: -x["days"])
    return {"at": datetime.now().isoformat(timespec="minutes"), "items": items, "errors": errors}


# ---------- черновики ----------

def nudge_text(item, owner):
    d = parse_at(item.get("sent"))
    when = f" от {fmt_day(d)}" if d else ""
    what = "письмо" if item.get("via") == "mail" else "сообщение"
    ask = item.get("ask", "").rstrip()
    return (f"{greet(item.get('who'))}\n\nНапоминаю про моё {what}{when}: «{ask}»\n"
            f"Когда сможете ответить?\n\nСпасибо!\n{first_name(owner)}").strip()


def delegate_text(title, person_name, due, note, owner):
    t = title.strip()
    t = t[:1].lower() + t[1:] if t[:2] != t[:2].upper() else t  # «Подготовить смету» в «подготовить смету», «КП» не трогаем
    d = date.fromisoformat(due) if due else None
    body = f"{greet(person_name)}\n\nПрошу {t}" + (f" до {fmt_day(d)}" if d else "") + "."
    if note.strip():
        body += "\n" + note.strip()
    return body + f"\n\nСпасибо!\n{first_name(owner)}"


def move_text(ev, owner):
    st = parse_at(ev.get("start"))
    when = f"{fmt_day(st)} в {st:%H:%M}" if st else ""
    return (f"{greet(ev.get('organizer'))}\n\nНа «{ev.get('title', '')}» {when} у меня не получается. "
            f"Можем перенести? Предложите, пожалуйста, удобное время.\n\nСпасибо!\n{first_name(owner)}")
