# -*- coding: utf-8 -*-
"""Фокус дня: три главных дела на сегодня и карточка за пять минут до встречи.

Три дела выбираются из той же доски, что видит окно (ui.board): сначала просроченные обещания людям, потом дела
для тех, с кем сегодня встреча, потом сроки сегодня. Остальное остаётся в списке, но фоном.

Карточка перед встречей собирается без модели: кто будет, что вы обещали друг другу (реестр обязательств и задачи),
последнее письмо или сообщение от них и вопрос, который остался без ответа. В Telegram читается только то, что
владелец уже прочитал. Карточка приходит владельцу через его бота (`brief run tg notify`), никому другому.
"""
import html
import json
import re
from datetime import date, datetime, timedelta

import declension as D
import leader as L
import people as P

N = 3                 # сколько главных дел
PER_PERSON = 2        # дел одного человека среди трёх не больше: иначе один просроченный человек занимает весь день
CARD_FROM, CARD_TO = 3, 8   # карточка уходит, когда до начала от 3 до 8 минут (tick каждые 5 минут попадает один раз)
SOON_MIN = 15         # в окне карточка встречи появляется за 15 минут до начала
MAIL_DAYS = 14
BIG = 6               # больше участников: показываем первых, остальных числом
LINES = 4             # пунктов в разделе карточки для бота, остальные числом


# ---------- люди ----------

def words(name):
    """Слова имени в общем виде: «Labutin» и «Лабутин» одно и то же."""
    return {P.skeleton(w) for w in re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", name or "")}


def same_person(a, b):
    """«Седова» и «Ирина Седова», «Sedova Irina» и «Ирина Седова»: общее слово имени длиной от 4 букв."""
    return any(len(w) >= 4 for w in words(a) & words(b))


def as_in(name, people):
    """Имя так, как оно в участниках встречи (из справочника), а не как в письме или чате."""
    return next((p for p in people if same_person(name, p)), name)


def meets_today(board):
    """Встречи сегодня, которые ещё не закончились, с людьми."""
    now = L.parse_at(board.get("now")) or datetime.now()
    out = []
    for m in board.get("meetings") or []:
        st, en = L.parse_at(m.get("start")), L.parse_at(m.get("end"))
        if not st or m.get("all_day") or st.date() != now.date() or (en or st) <= now or declined(m):
            continue
        out.append(m)
    return sorted(out, key=lambda m: m["start"])


def declined(m):
    return str(m.get("my_status") or "").lower() in ("declined", "отклонено", "отклонил")


def meeting_with(who, meets):
    """Сегодняшняя встреча с этим человеком: он среди участников или его фамилия в теме встречи."""
    import ui
    for m in meets:
        if any(same_person(who, p) for p in m.get("people") or []):
            return m
        if len(who.split()) >= 2 and ui.by_surname(m.get("title"), [who]):
            return m
    return None


# ---------- три главных дела ----------

def plural(n, a, b, c):
    m, h = n % 10, n % 100
    return a if m == 1 and h != 11 else b if 2 <= m <= 4 and not 12 <= h <= 14 else c


def days(n):
    return f"{n} {plural(n, 'день', 'дня', 'дней')}"


def rank(board):
    """Все мои дела на сегодня с баллом и причиной, главные сверху. Чужие («Мне должны») не берём."""
    today = board.get("today") or date.today().isoformat()
    meets = meets_today(board)
    out = []
    for t in board.get("tasks") or []:
        if t.get("waiting") or not t.get("id"):
            continue
        due, who = t.get("due") or "", t.get("who") or ""
        late = (date.fromisoformat(today) - date.fromisoformat(due)).days if due and due < today else 0
        why, score = [], 0
        if late and who:
            promised = (t.get("promise") or {}).get("mine")
            why.append(f"обещали {D.inflect(who, 'д')}, просрочено на {days(late)}" if promised
                       else f"для {D.inflect(who, 'р')}, просрочено на {days(late)}")
            score = 300 + min(late, 30)
        m = meeting_with(who, meets) if who else None
        if m:
            why.append(f"встреча с {D.inflect(who, 'т')} в {m['start'][11:16]}")
            score = score + 60 if score else 250
        if due == today:
            why.append(f"срок сегодня в {t['time']}" if t.get("time") else "срок сегодня")
            score = max(score, 200 if t.get("time") else 150) + (20 if score else 0)
        elif late and not who:
            why.append(f"просрочено на {days(late)}")
            score = max(score, 100 + min(late, 30))
        if not score:
            continue
        if str(t.get("priority") or "").lower() in ("high", "высокий", "1"):
            score += 15
        out.append({"id": t["id"], "title": t.get("title", ""), "who": who, "due": due, "time": t.get("time", ""),
                    "late": late, "why": "; ".join(why), "score": score})
    out.sort(key=lambda x: (-x["score"], x["time"] or "99", x["due"] or "9999", x["title"]))
    return out


def pick(board, skip=()):
    """Три главных дела и сколько ещё дел на сегодня остаётся фоном."""
    ranked = [x for x in rank(board) if x["id"] not in set(skip)]
    three = top(ranked)
    return {"date": board.get("today"), "three": three, "rest": len(ranked) - len(three)}


def top(ranked, n=N):
    """Первые n по баллу, но не больше PER_PERSON дел одного человека."""
    out, per = [], {}
    for x in ranked:
        k = L.surname(x["who"]).lower()
        if k and per.get(k, 0) >= PER_PERSON:
            continue
        out.append(x)
        per[k] = per.get(k, 0) + 1 if k else 0
        if len(out) == n:
            break
    return out


# ---------- пересечения ----------

def busy(m):
    """Встреча, которая занимает время: не весь день, не отклонена, с людьми или ссылкой на созвон."""
    return not m.get("all_day") and not declined(m) and (m.get("people") or m.get("links")) and L.parse_at(m.get("start"))


def clashes(board, days=3):
    """Где одно время обещано дважды: встречи внахлёст, дело со временем внутри встречи, два дела людям на одно время.
    Смотрит от текущей минуты на days дней вперёд."""
    now = L.parse_at(board.get("now")) or datetime.now()
    till = now.replace(hour=0, minute=0) + timedelta(days=days)
    ms = []
    for m in board.get("meetings") or []:
        if busy(m):
            st = L.parse_at(m["start"])
            en = L.parse_at(m.get("end")) or st + timedelta(minutes=30)
            if en > now and st < till:
                ms.append((st, en, m))
    ms.sort(key=lambda x: x[0])
    out = []
    for i, (a0, a1, a) in enumerate(ms):
        for b0, b1, b in ms[i + 1:]:
            if b0 >= a1:
                break
            out.append({"at": max(a0, b0).isoformat(timespec="minutes"), "kind": "встречи",
                        "items": [a["title"], b["title"]], "text": f"встречи внахлёст: «{a['title']}» {a0:%H:%M}-{a1:%H:%M} "
                                                                  f"и «{b['title']}» {b0:%H:%M}-{b1:%H:%M}"})
    slots = {}
    for t in board.get("tasks") or []:
        if t.get("waiting") or not t.get("due") or not t.get("time"):
            continue
        at = L.parse_at(f"{t['due']}T{t['time']}")
        if not at or not now <= at < till:
            continue
        inside = next((m for st, en, m in ms if st <= at < en), None)
        if inside and not (t.get("who") and any(same_person(t["who"], p) for p in inside.get("people") or [])):
            out.append({"at": at.isoformat(timespec="minutes"), "kind": "дело и встреча", "items": [t["title"], inside["title"]],
                        "text": f"«{t['title']}» в {at:%H:%M} попадает на встречу «{inside['title']}»"})
        if t.get("who"):
            slots.setdefault(at, []).append(t)
    for at, ts in sorted(slots.items()):
        whos = {L.surname(t["who"]).lower() for t in ts}
        if len(ts) > 1 and len(whos) > 1:
            out.append({"at": at.isoformat(timespec="minutes"), "kind": "обещания", "items": [t["title"] for t in ts],
                        "text": f"на {at:%H:%M} обещано и {D.inflect(ts[0]['who'], 'д')}, и {D.inflect(ts[1]['who'], 'д')}"})
    out.sort(key=lambda x: x["at"])
    return out


# ---------- надёжность команды ----------

def team(board, registry=None):
    """Кто выполняет обещания вам в срок: реестр обязательств (registry: Registry.reliability) и задачи
    «Мне должны» со сроком: закрытые (в срок или позже) и открытые с прошедшим сроком. Задача, за которой стоит
    обещание из реестра, второй раз не считается."""
    today = date.fromisoformat(board.get("today") or date.today().isoformat())
    rows = {}

    def row(name, pid=""):
        for k, r in rows.items():
            if same_person(name, r["name"]) or (pid and r["person"] == pid):
                return r
        return rows.setdefault(name, {"name": name, "person": pid, "on_time": 0, "late": 0, "overdue": 0})
    for r in (registry or {}).values():
        x = row(r["name"], r["person"])
        for k in ("on_time", "late", "overdue"):
            x[k] += r[k]
    for t in (board.get("tasks") or []) + (board.get("done") or []):
        if not t.get("waiting") or not t.get("who") or not t.get("due") or t.get("promise"):
            continue
        due = date.fromisoformat(t["due"][:10])
        x = row(t["who"])
        if t.get("done"):
            x["on_time" if date.fromisoformat(t["done"][:10]) <= due else "late"] += 1
        elif due < today:
            x["overdue"] += 1
    out = []
    for r in rows.values():
        r["total"] = r["on_time"] + r["late"] + r["overdue"]
        if not r["total"]:
            continue
        r["text"] = f"в срок {r['on_time']} из {r['total']}" + (f", сейчас просрочено {r['overdue']}" if r["overdue"] else "")
        book = next((p for p in board.get("people") or [] if same_person(p["name"], r["name"])), None)
        if book:
            r["person"], r["name"] = book["id"], book["name"]
        out.append(r)
    return sorted(out, key=lambda r: (r["on_time"] / r["total"], -r["overdue"], r["name"]))


# ---------- карточка перед встречей ----------

def soon(board, sent=(), lo=None, hi=None):
    """Встречи, до которых от lo до hi минут (по умолчанию CARD_FROM и CARD_TO), по которым карточки ещё не было."""
    lo, hi = CARD_FROM if lo is None else lo, CARD_TO if hi is None else hi
    now = L.parse_at(board.get("now")) or datetime.now()
    out = []
    for m in meets_today(board):
        st = L.parse_at(m["start"])
        if lo * 60 <= (st - now).total_seconds() < hi * 60 and key(m) not in set(sent) and (m.get("people") or m.get("links")):
            out.append(m)
    return out


def key(m):
    return f"{m.get('start', '')[:16]}|{m.get('title', '')}"


def status(p, today):
    if p.get("status") == "check":
        return "проверить: задачи нет"
    d = p.get("due") or ""
    if d and d < today:
        return f"просрочено на {days((date.fromisoformat(today) - date.fromisoformat(d)).days)}"
    return f"до {L.fmt_day(date.fromisoformat(d))}" if d else ""


def owe(board, people):
    """Что мы обещали друг другу: обязательства из реестра и задачи, где в заголовке или заметках этот человек."""
    today = board.get("today") or date.today().isoformat()
    we, they, seen = [], [], set()
    for p in board.get("promises") or []:
        if not any(same_person(p.get("who"), n) for n in people):
            continue
        (we if p.get("mine") else they).append({"what": p.get("what", ""), "who": p.get("who", ""), "status": status(p, today)})
        seen.add(str((p.get("task") or {}).get("id") or ""))
    for t in board.get("tasks") or []:
        if t.get("id") in seen or not t.get("who") or not any(same_person(t["who"], n) for n in people):
            continue
        late = t.get("due") and t["due"] < today
        st = status({"due": t.get("due")}, today) if t.get("due") else ""
        (they if t.get("waiting") else we).append({"what": L.PREFIX.sub("", bare(t)), "who": t["who"], "status": st, "late": bool(late)})
    return we[:6], they[:6]


def bare(t):
    """«Седова: серия встреч» читается как «серия встреч», когда человек и так виден."""
    m = re.match(r"^([^:]{2,40}):\s+(.+)$", t.get("title", ""))
    return m.group(2) if m and same_person(m.group(1), t.get("who")) else t.get("title", "")


def last_mail(inbox, emails):
    """Последнее письмо от участников: от кого, тема, когда, первая фраза и вопрос, если на письмо не ответили."""
    emails = {e.lower() for e in emails}
    for m in sorted(inbox or [], key=lambda x: x.get("received") or "", reverse=True):
        if L.addr(m.get("from")) not in emails:
            continue
        text = L.own_text(m.get("body") or "")
        ask = "" if m.get("replied") else L.asks(text)
        name = re.sub(r"\s*<.*?>", "", m.get("from") or "").strip().strip('"') or L.addr(m.get("from"))
        return {"via": "mail", "who": name, "at": (m.get("received") or "")[:16], "subject": m.get("subject", ""),
                "text": first_sentence(text), "ask": ask}
    return None


def last_chat(chats, people):
    """Последнее прочитанное сообщение в личном чате с участником. Чаты с непрочитанным не трогаем."""
    best = None
    for c in chats or []:
        if c.get("type") != "личный" or c.get("unread") or not any(same_person(c.get("chat"), n) for n in people):
            continue
        msgs = c.get("messages") or []
        if not msgs:
            continue
        m = msgs[-1]
        theirs = m.get("from") != "я"
        x = {"via": "tg", "who": c.get("chat", ""), "at": (m.get("at") or "")[:16], "subject": "",
             "text": first_sentence(m.get("text")), "mine": not theirs, "ask": L.asks(m.get("text")) if theirs else ""}
        if not best or x["at"] > best["at"]:
            best = x
    return best


def first_sentence(text, n=160):
    s = re.split(r"(?<=[.!?…])\s+|\n+", (text or "").strip())[0] if text else ""
    s = re.sub(r"^(добрый (день|вечер)|здравствуйте|привет)[^,.!]*[,.!]\s*", "", s, flags=re.I) or s
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def question(mail, chat, silent, people):
    """Что осталось открытым: их вопрос без ответа (письмо или чат) или мой вопрос, на который они молчат."""
    for x in (mail, chat):
        if x and x.get("ask"):
            return {"text": x["ask"], "who": x["who"], "at": x["at"], "via": x["via"], "mine": False}
    for s in silent or []:
        if any(same_person(s.get("who"), n) for n in people):
            return {"text": s.get("ask", ""), "who": as_in(s.get("who", ""), people), "at": s.get("sent", ""), "via": s.get("via"), "mine": True,
                    "days": s.get("days")}
    return None


def card(board, m, inbox=None, chats=None, silent=None, emails=()):
    """Всё для карточки одной встречи: окно показывает её как есть, бот получает текст из text_of."""
    people = [p for p in m.get("people") or [] if p]
    we, they = owe(board, people)
    mail = last_mail(inbox, emails)
    chat = last_chat(chats, people)
    for x in (mail, chat):
        if x:
            x["who"] = as_in(x["who"], people)
    last = max([x for x in (mail, chat) if x], key=lambda x: x["at"], default=None)
    now = L.parse_at(board.get("now")) or datetime.now()
    st = L.parse_at(m.get("start"))
    link = next((u for u in m.get("links") or [] if str(u).startswith("https://")), "")
    agenda = [{"person": p["id"], "who": p["name"], "n": a["n"], "text": a["text"]}
              for p in board.get("people") or [] if any(same_person(p["name"], n) for n in people) for a in p.get("agenda") or []]
    return {"key": key(m), "title": m.get("title", ""), "start": m.get("start", ""), "end": m.get("end", ""), "agenda": agenda,
            "minutes": max(0, int((st - now).total_seconds() // 60)) if st else None, "people": people,
            "organizer": m.get("organizer", ""), "link": link, "location": m.get("location", ""),
            "we": we, "they": they, "last": last, "question": question(mail, chat, silent, people)}


def link_name(url):
    u = url.lower()
    return ("Teams" if "teams." in u else "Zoom" if "zoom." in u else "Телемост" if "telemost" in u
            else "Meet" if "meet.google" in u else "ссылка")


def when(at):
    d = L.parse_at(at)
    return f"{L.fmt_day(d)} {d:%H:%M}" if d else ""


def text_of(c):
    """Текст для бота: разметка HTML Telegram, без длинного тире и эмодзи."""
    e = html.escape
    lead = f"Через {c['minutes']} мин" if c.get("minutes") is not None else "Скоро"
    out = [f"<b>{lead}, {c['start'][11:16]}: {e(c['title'])}</b>"]
    ppl = c["people"]
    if ppl:
        more = f" и ещё {len(ppl) - BIG}" if len(ppl) > BIG else ""
        out.append("С кем: " + e(", ".join(ppl[:BIG])) + more)
    if c.get("agenda"):
        out += ["", "<b>К разговору</b>"] + [f"• {e(a['text'])}" + (f" ({e(L.surname(a['who']))})" if len(ppl) > 1 else "")
                                             for a in c["agenda"]]
    for head, xs in (("Вы обещали", c["we"]), ("Вам обещали", c["they"])):
        if not xs:
            continue
        out += ["", f"<b>{head}</b>"] + [f"• {e(x['what'])}" + (f": {e(x['status'])}" if x["status"] else "")
                                         + (f" ({e(L.surname(x['who']))})" if len(ppl) > 1 else "") for x in xs[:LINES]]
        if len(xs) > LINES:
            out.append(f"• и ещё {len(xs) - LINES}")
    x = c.get("last")
    if x:
        head = "Последнее письмо" if x["via"] == "mail" else "Последнее в Telegram"
        who = "вы" if x.get("mine") else x["who"]
        subj = f" «{e(x['subject'])}»" if x.get("subject") else ""
        out += ["", f"<b>{head}</b>", f"{when(x['at'])}, {e(who)}{subj}" + (f": {e(x['text'])}" if x.get("text") else "")]
    q = c.get("question")
    if q:
        src = "письмо" if q["via"] == "mail" else "Telegram"
        tail = f"вы спросили {when(q['at'])}, ответа нет" if q["mine"] else f"{e(q['who'])}, {src} {when(q['at'])}, без ответа"
        out += ["", "<b>Открытый вопрос</b>", f"«{e(q['text'])}» ({tail})"]
    if not (c["we"] or c["they"] or x or q or c.get("agenda")):
        out += ["", "Обещаний, писем и вопросов по участникам не нашёл."]
    if c.get("link"):
        out += ["", f'<a href="{e(c["link"], quote=True)}">{link_name(c["link"])}</a>']
    elif c.get("location"):
        out += ["", "Где: " + e(c["location"])]
    return "\n".join(out)


def strip_html(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def gather(sh, board, m, book):
    """Почта и Telegram для карточки одной встречи. sh: команда brief run, ответ JSON."""
    import ui
    emails = list(m.get("emails") or [])
    for n in m.get("people") or []:
        hits = book.find(n)
        if len(hits) == 1:
            emails += hits[0][1].get("emails") or []
    emails = sorted({x.lower() for x in emails if "@" in x})
    jobs = {"tg": lambda: sh(["run", "tg", "sent", str(MAIL_DAYS * 24)], 300)}
    if emails:
        rx = "|".join(re.escape(x) for x in emails)
        jobs["mail"] = lambda: sh(["run", "mail", str(MAIL_DAYS * 24), "600", "inbox", rx], 300)
    r = ui.run_parallel(jobs)
    inbox = r.get("mail") if isinstance(r.get("mail"), list) else []
    tg = r.get("tg") if isinstance(r.get("tg"), dict) else {}
    try:
        silent = json.loads((ui.brief.STATE / ui.SILENT).read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError):
        silent = []
    c = card(board, m, inbox, tg.get("chats_with_my_messages") or [], silent, emails)
    errors = {k: v["error"] for k, v in r.items() if isinstance(v, dict) and v.get("error")}
    if errors:
        c["errors"] = errors
    return c

