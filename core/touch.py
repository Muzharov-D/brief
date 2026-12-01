# -*- coding: utf-8 -*-
"""Тишина важных людей: с кем из списка «Люди/_важные.md» дольше заданного срока не было контакта.

Список ведёт владелец, строка: «- Имя Фамилия, кто это, напоминать через N дней» (разделители: тире или запятая
перед числом). Последний контакт берётся из протоколов созвонов, прошедших встреч календаря, строки
«Последний контакт:» в досье и даты последнего сообщения в личном чате Telegram (сами сообщения не читаются).
Ничего не пишет и не отправляет.
"""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

FILE = "Люди/_важные.md"
DEFAULT_DAYS = 21
BACK_DAYS = 60            # насколько назад смотреть календарь
AHEAD_DAYS = 14           # встреча, уже стоящая в календаре, снимает напоминание
EM = "\u2014"


def words(name):
    import people as P
    return {P.skeleton(w) for w in re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", name or "")}


def same(a, b):
    return any(len(w) >= 4 for w in words(a) & words(b))


def key_word(name):
    """Фамилия, по которой человека узнаём в участниках и чатах: имя совпадает у многих («Павел», «Pavel»)."""
    w = re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", name or "")
    return w[-1] if w else ""


def met(names, text):
    """Человек есть в строке участника, теме или имени чата: по фамилии, а если в списке одно имя, то по нему."""
    return any(same(key_word(n), text) for n in names if n)


def read_list(ws):
    """Строки списка важных: имя, кто это, через сколько дней напоминать."""
    f = Path(ws) / FILE
    try:
        text = f.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s+(.+)$", line)
        if not m or "`" in line:
            continue
        s = m.group(1).strip()
        n = re.search(r"(\d{1,3})\s*(дн\w*)?\s*$", s)
        days = int(n.group(1)) if n else DEFAULT_DAYS
        body = s[:n.start()] if n else s
        body = re.sub(r"(напоминать через|через)\s*$", "", body.strip(" ,-" + EM)).strip(" ,-" + EM)
        parts = [x.strip() for x in re.split(rf"\s+[{EM}\-]\s+", body) if x.strip()]
        if len(parts) == 1:  # «Олег Никитин, подрядчик, 7»
            parts = [x.strip() for x in body.split(",", 1) if x.strip()]
        if not parts:
            continue
        out.append({"name": parts[0], "about": ", ".join(parts[1:]), "days": max(1, days)})
    return out


def from_protocols(protos, names):
    for p in protos:
        if any(met(names, x) for x in p.get("people") or []) or met(names, p.get("title", "")):
            yield p["date"], f"созвон «{p['title']}»"


def from_calendar(events, names, now):
    for e in events or []:
        if e.get("canceled") or e.get("all_day") or e.get("my_status") == "отклонил":
            continue
        att = [re.sub(r"\s*\(.*?\)", "", a) for a in e.get("attendees") or []]
        if not any(met(names, a) for a in att) and not met(names, e.get("title", "")):
            continue
        start = (e.get("start") or "")[:16]
        if start and start <= now:
            yield start[:10], f"встреча «{e.get('title', '')}»"


def upcoming(events, names, now):
    for e in sorted(events or [], key=lambda x: x.get("start") or ""):
        if e.get("canceled") or e.get("my_status") == "отклонил" or (e.get("start") or "")[:16] <= now:
            continue
        att = [re.sub(r"\s*\(.*?\)", "", a) for a in e.get("attendees") or []]
        if any(met(names, a) for a in att):
            return {"date": e["start"][:10], "time": e["start"][11:16], "title": e.get("title", "")}
    return None


def from_dossier(ws, rel):
    if not rel:
        return
    try:
        text = (Path(ws) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    m = re.search(r"^Последний контакт:\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*(.*)$", text, re.M)
    if m:
        how = re.sub(r"^[(\s]+|[)\s]+$", "", m.group(4)) or "по досье"
        yield f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}", how


def from_chats(chats, names):
    for c in chats or []:
        if c.get("type") == "личный" and c.get("last_at") and met(names, c.get("chat", "")):
            yield c["last_at"][:10], "Telegram"


def plural(n):
    w = "день" if n % 10 == 1 and n % 100 != 11 else "дня" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "дней"
    return f"{n} {w}"


def check(ws, book, protos, events, chats_by_name, promises=(), today=None, now=None):
    """Каждому важному: последний контакт, сколько дней прошло, пора ли выйти на связь, что открыто между вами."""
    today = today or date.today()
    now = now or datetime.now().isoformat(timespec="minutes")
    out = []
    for x in read_list(ws):
        p, _ = book.who(x["name"])
        if not p and len(x["name"].split()) >= 2:  # «Паша Орлов» в справочнике «Павел Орлов»
            p, _ = book.who(x["name"].split()[-1])
        name = p["name"] if p else x["name"]
        names = [name] if p and len(name.split()) >= 2 else [name, x["name"]]
        seen = list(from_protocols(protos, names)) + list(from_calendar(events, names, now))
        seen += list(from_dossier(ws, (p or {}).get("file", ""))) + list(from_chats(chats_by_name.get(x["name"]), names))
        seen = [s for s in seen if s[0] and s[0] <= today.isoformat()]
        last = max(seen) if seen else None
        since = (today - date.fromisoformat(last[0])).days if last else None
        nxt = upcoming(events, names, now)
        soon = nxt and nxt["date"] <= (today + timedelta(days=AHEAD_DAYS)).isoformat()
        we = [y["what"] for y in promises if y.get("mine") and met(names, y.get("who") or "")]
        they = [y["what"] for y in promises if not y.get("mine") and met(names, y.get("who") or "")]
        due = (since is None or since >= x["days"]) and not soon
        text = ("контакта за два месяца не нашёл" if since is None else "сегодня был контакт" if since == 0
                else "вчера был контакт" if since == 1 else f"нет контакта {plural(since)}")
        out.append({"name": name, "id": (p or {}).get("id", ""), "about": x["about"] or (p or {}).get("role", ""),
                    "days": x["days"], "last": {"date": last[0], "how": last[1]} if last else None, "since": since,
                    "next": nxt, "due": bool(due), "we_owe": we[:3], "they_owe": they[:3], "text": text})
    out.sort(key=lambda y: (not y["due"], -((y["since"] if y["since"] is not None else 999) / y["days"])))
    return out


def tg_chats(sh, items):
    """Даты последних сообщений в личных чатах важных людей: по одному поиску на человека, по фамилии."""
    out = {}
    for x in items:
        q = x["name"].split()[-1]
        r = sh(["run", "tg", "find", q], 120)
        out[x["name"]] = r.get("chats") if isinstance(r, dict) else []
    return out


def scan(sh, ws, book, protos, promises=()):
    """Всё сразу: календарь назад и вперёд, Telegram, протоколы. Для окна (в фоне) и для `brief run touch`."""
    items = read_list(ws)
    if not items:
        return {"at": datetime.now().isoformat(timespec="minutes"), "people": [], "errors": {},
                "hint": f"список важных пуст: {FILE}"}
    cal = sh(["run", "calendar", str(AHEAD_DAYS * 24), str(BACK_DAYS * 24)], 120)
    errors = {}
    if isinstance(cal, dict) and cal.get("error"):
        errors["calendar"] = cal["error"]
    try:
        chats = tg_chats(sh, items)
    except Exception as e:  # Telegram не подключён или сессия занята: считаем по остальному
        chats, errors["tg"] = {}, str(e)[:200]
    events = cal.get("events", []) if isinstance(cal, dict) else []
    return {"at": datetime.now().isoformat(timespec="minutes"), "errors": errors,
            "people": check(ws, book, protos, events, chats, promises)}
