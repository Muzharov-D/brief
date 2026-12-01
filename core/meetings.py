# -*- coding: utf-8 -*-
"""Встречи без смысла: приглашения на неделю вперёд без повестки, большие встречи, где вы один из многих,
и серии, которые прошли несколько раз, а в протоколах для вас ни одной задачи и ни одного решения.

К каждой предлагается черновик организатору: попросить повестку, прислать вместо себя заместителя
или вежливо отказаться. Ничего не отправляет и не отвечает на приглашения: черновик отправляет владелец.
"""
import re
from datetime import datetime, timedelta

AHEAD_DAYS = 7
BACK_DAYS = 60
BIG = 10              # участников, при которых вы один из многих
SERIES_MIN = 3        # сколько раз серия должна пройти, чтобы судить о пользе
AGENDA_MIN = 40       # столько букв своего текста в описании уже похоже на повестку

BOILER = re.compile(r"https?://|zoom|идентификатор|код доступа|meeting id|passcode|пароль|password|join|подключ|присоедин"
                    r"|teams|телемост|dial|набрать|tel:|одним касанием|one tap|конференци|microsoft|google meet|webex|ktalk"
                    r"|^[\s\d+()\-_.:#*=]+$|^[-_─=]{3,}", re.I)
SERIES_NOISE = re.compile(r"^(canceled|cancelled|отменено|fw|fwd|re|перенос)\s*:\s*|\(бронь\)|\bвстреча\s*\d+\b|\d+", re.I)


def plain(a):
    return re.sub(r"\s*\(.*?\)", "", a or "").strip()


def series_of(title):
    """«AI First: встреча 10» и «AI First: встреча 11» одна серия; «Canceled:» и номера не мешают."""
    t = SERIES_NOISE.sub(" ", (title or "").lower().replace("ё", "е"))
    t = SERIES_NOISE.sub(" ", t)
    return re.sub(r"[^\w]+", " ", t).strip()


def agenda_text(notes):
    """Своё в описании встречи без ссылок и служебных строк созвона."""
    keep = [x.strip() for x in (notes or "").splitlines() if x.strip() and not BOILER.search(x)]
    return " ".join(keep)


def mine_out(e):
    """Встреча, где вас пригласили, а не вы собрали; без отклонённых, отменённых и событий на весь день."""
    if e.get("canceled") or e.get("all_day") or e.get("my_status") == "отклонил":
        return False
    att = [plain(a) for a in e.get("attendees") or []]
    me, org = plain(e.get("me")), plain(e.get("organizer"))
    return bool(att) and not (org and me and org == me)


def organizer_email(e):
    att, mails, org = [plain(a) for a in e.get("attendees") or []], e.get("attendee_emails") or [], plain(e.get("organizer"))
    if org in att and att.index(org) < len(mails):
        return mails[att.index(org)]
    return org if "@" in org else ""


def series_stats(events, protos, now):
    """По каждой серии: сколько раз прошла за два месяца с вами и что дали протоколы (решения, ваши задачи)."""
    import decisions as D
    out = {}
    for e in events:
        st = (e.get("start") or "")[:16]
        if not st or st > now or e.get("canceled") or e.get("all_day") or e.get("my_status") == "отклонил":
            continue
        s = series_of(e.get("title"))
        if s:
            out.setdefault(s, {"held": 0, "protocols": 0, "decisions": 0, "my_tasks": 0, "last": ""})
            out[s]["held"] += 1
            out[s]["last"] = max(out[s]["last"], st[:10])
    for s, x in out.items():
        a = D.stems(s)
        if not a:
            continue
        for p in protos:
            b = D.stems(p.get("title"))
            if len(a & b) >= max(1, (len(a) + 1) // 2):
                x["protocols"] += 1
                x["decisions"] += len(p.get("decisions") or [])
                x["my_tasks"] += sum(1 for t in p.get("tasks") or [] if t.get("mine"))
    return out


def plural(n, one, few, many):
    return one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def check(events, protos, hide=(), now=None):
    """Встречи на неделю вперёд, к которым стоит присмотреться: почему и что предложить организатору."""
    now = now or datetime.now().isoformat(timespec="minutes")
    until = (datetime.fromisoformat(now) + timedelta(days=AHEAD_DAYS)).isoformat(timespec="minutes")
    stats = series_stats(events, protos, now)
    out = []
    for e in sorted(events or [], key=lambda x: x.get("start") or ""):
        st = (e.get("start") or "")[:16]
        if not st or st <= now or st > until or not mine_out(e):
            continue
        s = series_of(e.get("title"))
        key = f"{st}|{e.get('title', '')}"
        if key in hide or "series:" + s in hide:
            continue
        reasons, offer = [], ""
        n = len([a for a in e.get("attendees") or [] if plain(a) != plain(e.get("me"))])
        x = stats.get(s) or {}
        if x.get("held", 0) >= SERIES_MIN and x.get("protocols") and not x.get("my_tasks"):
            reasons.append(f"прошла {x['held']} {plural(x['held'], 'раз', 'раза', 'раз')} за два месяца, в протоколах для вас ни одной задачи")
            offer = "decline"
        if n >= BIG:
            reasons.append(f"вас {n + 1}, можно прислать заместителя или прочитать протокол")
            offer = offer or "deputy"
        if len(agenda_text(e.get("notes"))) < AGENDA_MIN:
            reasons.append("нет повестки")
            offer = offer or "agenda"
        if not reasons or reasons == ["нет повестки"] and n <= 2:  # разговор вдвоём без повестки нормален
            continue
        out.append({"key": key, "series": s, "title": e.get("title", ""), "start": st, "end": (e.get("end") or "")[:16],
                    "organizer": plain(e.get("organizer")), "organizer_email": organizer_email(e), "people": n + 1,
                    "my_status": e.get("my_status") or "", "reasons": reasons, "offer": offer,
                    "history": x})
    return out


# ---------- черновики организатору ----------

def when(st):
    d = datetime.fromisoformat(st[:16])
    return f"{d.day:02d}.{d.month:02d} в {d:%H:%M}"


def draft_text(kind, m, owner, deputy=""):
    import leader as L
    hi, me = L.greet(m.get("organizer")), L.first_name(owner)
    t = f"«{m.get('title', '')}» {when(m['start'])}"
    if kind == "agenda":
        body = f"Хочу подготовиться к встрече {t}: пришлите, пожалуйста, повестку и что нужно от меня."
    elif kind == "deputy":
        body = (f"На встречу {t} вместо меня придёт {deputy}." if deputy else f"На встречу {t} пришлю коллегу вместо себя.") \
            + " Если нужен именно я, напишите, по какому вопросу."
    else:
        body = f"На встрече {t} меня не будет. Если по моей части появятся вопросы, пришлите, пожалуйста, итоги: отвечу письменно."
    return f"{hi}\n\n{body}\n\nСпасибо!\n{me}".strip()


def subject(kind, m):
    return {"agenda": "Повестка: ", "deputy": "Вместо меня: ", "decline": "Не смогу: "}.get(kind, "") + m.get("title", "")
