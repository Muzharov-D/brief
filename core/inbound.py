# -*- coding: utf-8 -*-
"""Входящие глазами руководителя: просьбы к сроку и один и тот же вопрос от разных людей.

Сроки из входящих: в письмах живых людей и в прочитанных личных чатах Telegram Огонёк ищет просьбу с датой
(«пришлите до пятницы», «нужно подписать к 05.12», «сможете сегодня до 18:00?»), на которую вы ещё не ответили,
и предлагает поставить её в «Я должен» со сроком. Срок переводится в дату от дня письма.

Один и тот же вопрос: вопросы разных людей за неделю, похожие по словам («когда будет счёт за декабрь»), собираются
в одну группу. Можно ответить всем одним письмом (черновик) или поручить вопрос кому-то.

Без модели и без отправки: только то, что дают коннекторы через `brief run`, в Telegram только прочитанное.
"""
import math
import re
from datetime import date, datetime, timedelta

import decisions as D
import leader as L

DAYS = 7            # насколько назад смотреть входящие
MASS = 8            # получателей, при которых письмо похоже на рассылку
AHEAD = 120         # срок дальше этого числа дней от письма скорее дата из текста, а не срок
SAME_MIN = 0.45     # насколько похожими должны быть два вопроса, доля общих слов с учётом их редкости

ROBOT = re.compile(r"no-?reply|do-?not-?reply|notification|notify|newsletter|mailer|digest|bounce|robot|news@|info@"
                   r"|marketing|promo|@email\.|@e\.|@mail\.[a-z]+\.[a-z]+|calendar|feedback@|support@|billing@", re.I)
# Адрес-роль магазина или сервиса: shop@, account@, hello@; и рассылка, где имя ящика это имя сайта (manager360@manager360.pro)
ROLE = re.compile(r"^(shop|store|account|accounts|contact|hello|hi|system|team|sales|edu|help|service|admin|mail|post"
                  r"|orders?|failed-payments|payments?|security|alerts?|updates?|events?|club|community)@", re.I)
UNSUB = re.compile(r"unsubscribe|отписаться|отказаться от рассылки|вы получили это письмо|view in browser", re.I)
# Просьба: то, что L.ASK уже ловит в своих письмах, и повелительное наклонение чужого письма
REQUEST = re.compile(
    L.ASK.pattern + r"|\bнужн[оаы]\b|\bнужен\b|\bнеобходимо\b|\bпросим\b|\bпрошу\b|\bпросьба\b"
    r"|\b(сделай|подготовь|подпиши|проверь|посмотри|заполни|верни|оплати|предоставь|согласуй|заверши|скинь|вышли|загрузи"
    r"|обнови|внеси|забронируй|назначь|позвони|набери|созвонись|напиши)(те)?\b", re.I)
# Своё обещание отправителя, не просьба к вам: «пришлю до пятницы», «сделаем к среде»
OWN_PROMISE = re.compile(r"^\s*(я\s+|мы\s+)?(пришлю|пришлём|пришлем|отправлю|отправим|сделаю|сделаем|подготовлю|подготовим"
                         r"|вернусь|вернёмся|вернемся|напишу|напишем|позвоню|наберу|сообщу|сообщим|постараюсь|постараемся)\b", re.I)

MONTHS = ["январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр"]
WEEKDAYS = [r"понедельник\w*", r"вторник\w*", r"сред[ауы]\b", r"четверг\w*", r"пятниц\w*", r"суббот\w*", r"воскресень\w*"]
NOT_DUE = r"(?<!\bот )(?<!\bза )(?<!\bс )(?<!\bсо )(?<!№)(?<!№ )(?<!\bпосле )"   # «договор от 12.03» не срок

UNITS = r"(?!\s*(млн|млрд|тыс|руб|₽|%|раз|балл|ч\b|час|мин|гб|мб|кг|км|м\b))"
NUM_DATE = re.compile(NOT_DUE + r"(?<![\d.,])\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?\b(?![.,]?\d|%)" + UNITS, re.I)
WORD_DATE = re.compile(NOT_DUE + r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")[а-я]*\b", re.I)
WEEKDAY = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")", re.I)
# Время: «до 18:00», «к 15 часам»; «до 15.00» тоже, но «к 05.12» дата: с точкой время, только если это не месяц
TIME = re.compile(r"\b(?:до|к|ко|в|не позднее|не позже)\s+(\d{1,2})(?::(\d{2})|\.(00|1[3-9]|[2-5]\d))\b"
                  r"|\b(?:до|к)\s+(\d{1,2})\s*(?:час|ч\b)", re.I)
RELATIVE = [
    (re.compile(r"\bпослезавтра\b", re.I), lambda b: b + timedelta(days=2)),
    (re.compile(r"\bзавтра\b", re.I), lambda b: b + timedelta(days=1)),
    (re.compile(r"\bсегодня\b|\bв течение дня\b|\bдо конца дня\b|\bсрочно\b|\basap\b|\bкак можно скорее\b", re.I), lambda b: b),
    (re.compile(r"\b(до|к) конц[ауе] недели\b|\bна этой неделе\b", re.I), lambda b: b + timedelta(days=(4 - b.weekday()) % 7)),
    (re.compile(r"\bна следующей неделе\b|\bдо следующей недели\b", re.I), lambda b: b + timedelta(days=7 - b.weekday())),
    (re.compile(r"\b(до|к) конц[ауе] месяца\b", re.I),
     lambda b: (b.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)),
]

# Глагол просьбы в начале: «Пришлите договор» в задачу «Прислать договор»
INFINITIVE = {"пришли": "прислать", "отправь": "отправить", "направь": "направить", "подтверди": "подтвердить",
              "согласуй": "согласовать", "подготовь": "подготовить", "посмотри": "посмотреть", "сообщи": "сообщить",
              "ответь": "ответить", "подпиши": "подписать", "проверь": "проверить", "заполни": "заполнить",
              "сделай": "сделать", "верни": "вернуть", "оплати": "оплатить", "предоставь": "предоставить",
              "скинь": "скинуть", "вышли": "выслать", "загрузи": "загрузить", "обнови": "обновить", "внеси": "внести",
              "дай знать": "дать знать", "подскажи": "подсказать", "забронируй": "забронировать", "назначь": "назначить",
              "позвони": "позвонить", "набери": "набрать", "напиши": "написать", "заверши": "завершить"}
GREETING = re.compile(r"^((\w+[,!]?\s+)?(добрый (день|вечер)|доброе утро|здравствуйте|привет|коллеги|уважаем\w+ \w+)[,!.]*\s*)+", re.I)
SOFT = re.compile(r",?\s*\b(пожалуйста|просьба|прошу|просим|будьте добры|если не сложно)\b,?", re.I)
MODAL = re.compile(r"^(не могли бы вы|не могли бы|могли бы вы|можете|сможете|можешь|сможешь|получится)\b,?\s*", re.I)
QUESTION = re.compile(r"\?|^(когда|где|кто|как|сколько|почему|зачем|какой|какая|какие|каком|можно ли|есть ли|будет ли)\b", re.I)


# ---------- срок из текста ----------

def candidates(t, base):
    """Все места в тексте, похожие на срок, по порядку надёжности: число, число с месяцем, слово, день недели."""
    for m in NUM_DATE.finditer(t):
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else base.year
        y = y + 2000 if y < 100 else y
        try:
            x = date(y, mo, d)
        except ValueError:
            continue
        if not m.group(3) and x < base - timedelta(days=60):
            x = date(y + 1, mo, d)   # в декабре «до 15.01» уже следующий год
        yield x, m.group(0)
    for m in WORD_DATE.finditer(t):
        mo = next(i for i, s in enumerate(MONTHS, 1) if m.group(2).lower().startswith(s))
        try:
            x = date(base.year, mo, int(m.group(1)))
        except ValueError:
            continue
        yield (x if x >= base - timedelta(days=60) else date(base.year + 1, mo, x.day)), m.group(0)
    for rx, f in RELATIVE:
        m = rx.search(t)
        if m:
            yield f(base), m.group(0)
    for m in WEEKDAY.finditer(t):
        wd = next(i for i, w in enumerate(WEEKDAYS) if re.match(w, m.group(1), re.I))
        yield base + timedelta(days=(wd - base.weekday()) % 7 or 7), m.group(0)   # «до пятницы» в пятницу: следующая


def due_of(text, base):
    """Срок из предложения относительно дня письма base: (дата, время, как сказано) или None.
    Дата раньше дня письма или дальше AHEAD дней не срок, а дата из текста («договор от 12.03»)."""
    t = (text or "").replace("ё", "е")
    tm = TIME.search(t)
    hhmm = ""
    if tm:
        h, mi = int(tm.group(1) or tm.group(4)), int(tm.group(2) or tm.group(3) or 0)
        if 0 <= h <= 23 and 0 <= mi <= 59:
            hhmm = f"{h:02d}:{mi:02d}"
    for d, said in candidates(t, base):
        if base <= d <= base + timedelta(days=AHEAD):
            return d, hhmm, said.strip()
    if hhmm:
        return base, hhmm, tm.group(0).strip()   # «пришлите до 15:00» значит в тот же день
    return None


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?…])\s+|\n+", text or "") if len(s.strip()) > 3]


DEADLINE = re.compile(r"\b(до|к|ко|не позднее|не позже|в течение|срочно|asap)\b", re.I)


def request_with_due(text, base):
    """Первое предложение с просьбой и сроком: (предложение, срок) или None. Своё обещание отправителя не просьба.
    Вопрос без просьбы делом («Ты сегодня в офисе?») просьбой к сроку становится, только если в нём есть «до», «к»."""
    for s in sentences(text):
        if not REQUEST.search(s) or OWN_PROMISE.search(GREETING.sub("", s)):
            continue
        if not REQUEST.search(s.replace("?", "")) and not DEADLINE.search(s):
            continue
        d = due_of(s, base)
        if d:
            return s[:240], d
    return None


def task_title(ask):
    """«Иван, добрый день! Пришлите, пожалуйста, договор до пятницы.» в «Прислать договор до пятницы».
    Вопрос без просьбы делом становится «Ответить: «…»»."""
    t = re.sub(r"\s{2,}", " ", SOFT.sub("", GREETING.sub("", ask))).strip(" ,.!")
    t = re.sub(r"^(и\s+)?(ещё|еще|также|кстати|и)\b[:,]?\s*", "", t, flags=re.I)
    modal = MODAL.match(t)
    t = MODAL.sub("", t).strip(" ,")
    low = t.lower()
    for k in sorted(INFINITIVE, key=len, reverse=True):
        m = re.match(re.escape(k) + r"(те)?\b", low)
        if m:
            t = INFINITIVE[k] + t[m.end():]
            break
    else:
        if t.endswith("?") and not modal:
            return "Ответить: «" + t[:110] + "»"
    t = t.rstrip(" ?")
    return (t[:1].upper() + t[1:])[:120]


# ---------- кто пишет ----------

def robot(m):
    f = L.addr(m.get("from"))
    local, _, dom = f.partition("@")
    brand = bool(local) and local.replace("-", "").replace("_", "") == dom.split(".")[-2:][0].replace("-", "")
    return not f or brand or bool(ROBOT.search(f) or ROLE.search(f)) or bool(UNSUB.search(m.get("body") or "")) \
        or len(m.get("to") or []) + len(m.get("cc") or []) > MASS


def body_filter(letters):
    """Фильтр для скрипта Почты: текст читать только у этих отправителей (адреса через «|»). Пусто, если писем нет."""
    addrs = sorted({L.addr(m.get("from")) for m in letters} - {""})
    return "|".join(re.escape(a) for a in addrs)


def sender_name(m):
    n = re.sub(r"<[^>]*>", "", m.get("from") or "").strip().strip('"').strip()
    return n or L.addr(m.get("from"))


def at_of(s):
    return L.parse_at(s)


class Inbound:
    def __init__(self, book, mine=(), now=None):
        self.book = book
        self.now = now or datetime.now()
        self.mine = {a.lower() for a in mine if a}
        self.by_email = {e.lower(): p for p in book.people for e in p.get("emails") or []}

    def who(self, email, fallback=""):
        p = self.by_email.get(email)
        return (p["name"], p["id"]) if p else (fallback or email, "")

    def who_tg(self, chat):
        p = self.book.find(chat or "")
        return (p[0][1]["name"], p[0][1]["id"]) if len(p) == 1 else (chat, "")

    def answered(self, m, sent):
        """На письмо ответили: флаг Почты или наше письмо этому человеку или с той же темой после него."""
        if m.get("replied"):
            return True
        f, ns, at = L.addr(m.get("from")), L.norm_subject(m.get("subject")), m.get("received") or ""
        return any((f in [L.addr(x) for x in s.get("to") or []] or ns and L.norm_subject(s.get("subject")) == ns)
                   and (s.get("received") or "") > at for s in sent)

    def mail_in(self, inbox, sent):
        """Живые письма за DAYS: отправитель не робот, не мы, письмо адресовано нам (или наших адресов не знаем)."""
        mine = self.mine | {L.addr(s.get("from")) for s in sent} - {""}
        since = (self.now - timedelta(days=DAYS)).isoformat()[:16]
        for m in inbox:
            at = at_of(m.get("received"))
            if not at or (m.get("received") or "")[:16] < since or robot(m) or L.addr(m.get("from")) in mine:
                continue
            if L.SERVICE.search(m.get("subject") or ""):
                continue
            to = {L.addr(x) for x in m.get("to") or []}
            if mine and not to & mine:
                continue   # мы в копии: просьба не к нам
            yield m, at

    # ----- сроки из входящих -----

    def asks(self, inbox, sent, tg_awaiting=()):
        out = []
        for m, at in self.mail_in(inbox, sent):
            if self.answered(m, sent):
                continue
            r = request_with_due(L.own_text(m.get("body")), at.date())
            if not r:
                continue
            f = L.addr(m.get("from"))
            name, pid = self.who(f, sender_name(m))
            out.append(self.item("mail", L.key_of("ask", f, m.get("received", ""), m.get("subject", "")), name, pid, at, r,
                                 subject=m.get("subject", ""), to=[f], account=m.get("account", ""),
                                 known=bool(pid) or any(f in [L.addr(x) for x in s.get("to") or []] for s in sent)))
        for c in tg_awaiting:
            if c.get("type") != "личный" or c.get("unread"):
                continue
            msgs = c.get("messages") or []
            tail = []   # их сообщения после нашего последнего: на них ответа ещё нет
            for x in reversed(msgs):
                if x.get("from") == "я":
                    break
                tail.append(x)
            for x in tail:   # свежие первыми
                at = at_of(x.get("at"))
                r = at and request_with_due(x.get("text"), at.date())
                if r:
                    name, pid = self.who_tg(c.get("chat"))
                    out.append(self.item("tg", L.key_of("ask", str(c.get("chat_id")), x.get("at", "")), name, pid, at, r,
                                         chat_id=c.get("chat_id"), known=True))
                    break
        out.sort(key=lambda x: (not x["known"], x["due"], x["time"] or "99"))
        return out

    def item(self, via, key, name, pid, at, r, **kw):
        ask, (d, hhmm, said) = r
        return {"key": "ask:" + key, "via": via, "who": name, "person": pid, "at": at.isoformat(timespec="minutes"),
                "ask": ask, "due": d.isoformat(), "time": hhmm, "said": said, "title": task_title(ask),
                "left": (d - self.now.date()).days, **{"subject": "", "to": [], "account": "", "chat_id": None, "known": False, **kw}}

    # ----- один и тот же вопрос -----

    def questions(self, inbox, sent, tg_chats=()):
        """Вопросы людей за неделю: из писем и из прочитанных сообщений в чатах (личных и групп)."""
        out = []
        for m, at in self.mail_in(inbox, sent):
            f = L.addr(m.get("from"))
            name, pid = self.who(f, sender_name(m))
            for s in sentences(L.own_text(m.get("body"))):
                if QUESTION.search(GREETING.sub("", s)):
                    out.append({"who": name, "person": pid or f, "via": "mail", "text": s[:240], "at": at.isoformat(timespec="minutes"),
                                "subject": m.get("subject", ""), "email": f, "account": m.get("account", "")})
        since = (self.now - timedelta(days=DAYS)).isoformat()[:16]
        for c in tg_chats:
            for x in c.get("messages") or []:
                if x.get("from") in ("я", None) or (x.get("at") or "")[:16] < since:
                    continue
                for s in sentences(x.get("text")):
                    if QUESTION.search(s):
                        name, pid = self.who_tg(x["from"]) if c.get("type") != "личный" else self.who_tg(c.get("chat"))
                        out.append({"who": name, "person": pid or name, "via": "tg", "text": s[:240], "at": (x.get("at") or "")[:16],
                                    "chat": c.get("chat", ""), "chat_id": c.get("chat_id")})
        return out


def same(questions, hide=(), min_people=2):
    """Похожие вопросы разных людей в группы. Похожесть: общие основы слов, редкие весят больше частых."""
    qs = [q for q in questions if len(D.stems(q["text"])) >= 2]
    st = [D.stems(q["text"]) for q in qs]
    n = len(qs) or 1
    df = {}
    for s in st:
        for w in s:
            df[w] = df.get(w, 0) + 1
    idf = {w: math.log(1 + n / c) for w, c in df.items()}
    parent = list(range(len(qs)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(qs)):
        for j in range(i + 1, len(qs)):
            if qs[i]["person"] == qs[j]["person"]:
                continue
            if qs[i].get("subject") and L.norm_subject(qs[i]["subject"]) == L.norm_subject(qs[j].get("subject")):
                continue   # одна переписка: ответ внутри цитаты повторяет вопрос, это не два вопроса
            common = st[i] & st[j]
            if len(common) < 2:
                continue
            w = sum(idf[x] for x in common)
            score = w / min(sum(idf[x] for x in st[i]), sum(idf[x] for x in st[j]))
            if score >= SAME_MIN:
                parent[root(i)] = root(j)
    groups = {}
    for i, q in enumerate(qs):
        groups.setdefault(root(i), []).append(q)
    out = []
    for g in groups.values():
        people = {q["person"] for q in g}
        if len(people) < min_people:
            continue
        g.sort(key=lambda q: q["at"])
        words = sorted(set.intersection(*[D.stems(q["text"]) for q in g]) or D.stems(g[0]["text"]), key=lambda w: -idf.get(w, 0))
        key = "same:" + L.key_of(*sorted(words[:4]))
        if key in hide:
            continue
        out.append({"key": key, "about": g[-1]["text"], "people": len(people), "asked": g, "last": g[-1]["at"]})
    out.sort(key=lambda x: x["last"], reverse=True)
    out.sort(key=lambda x: -x["people"])   # больше людей спросили первыми, при равенстве свежие
    return out


# ---------- черновики ----------

def answer_all_text(group, owner):
    names = []
    for q in group["asked"]:
        n = L.first_name(q["who"])
        if n and n not in names:
            names.append(n)
    hi = "Коллеги, добрый день!" if len(names) != 1 else L.greet(group["asked"][0]["who"])
    return (f"{hi}\n\nНесколько человек спросили одно и то же: «{group['about'].rstrip()}». Отвечаю всем сразу.\n\n"
            f"[ваш ответ]\n\nСпасибо!\n{L.first_name(owner)}").strip()


def delegate_text(group, person_name, owner):
    lines = "\n".join(f"- {q['who']}: «{q['text'].rstrip()}»" for q in group["asked"])
    return (f"{L.greet(person_name)}\n\nЗа неделю мне несколько раз задали один и тот же вопрос:\n{lines}\n\n"
            f"Возьмите, пожалуйста, его на себя: ответьте людям и дайте мне знать, что ответили.\n\n"
            f"Спасибо!\n{L.first_name(owner)}").strip()


def emails_of(group):
    out = []
    for q in group["asked"]:
        if q.get("email") and q["email"] not in out:
            out.append(q["email"])
    return out
