# -*- coding: utf-8 -*-
"""Решения из протоколов созвонов: журнал с поиском («почему мы решили …») и договорённости без хозяина или срока.

Протоколы пишет агент после созвона в «Созвоны/<дата время> <тема>.md». Разделы «Решения», «Договорённости»
или «Итоги» идут в журнал; задачи, у которых нет исполнителя, исполнитель под вопросом или не назван срок,
и открытые вопросы «кто …» подсвечиваются, пока по ним не появится задача или владелец не решит сам.
Ничего не пишет: только читает протоколы и доску задач.
"""
import hashlib
import math
import re
from datetime import date, timedelta
from pathlib import Path

DIR = "Созвоны"
FRESH_DAYS = 14          # договорённости без хозяина ищем в протоколах за две недели
EM = "\u2014"            # длинное тире: им агент разделяет «что, кто, срок»
DECISION = re.compile(r"^(решени|договор[её]нност|итог)", re.I)
TASKS = re.compile(r"^задачи", re.I)
OPEN = re.compile(r"^открытые вопросы", re.I)
SHORT = re.compile(r"^(коротко|контекст)", re.I)
NO_DECISION = re.compile(r"^(решений не|нет решений|ничего не решили)", re.I)
NO_DUE = re.compile(r"срок не назван|без срока|не назван|^\(?\?\)?$", re.I)
VAGUE = re.compile(r"^(команда|все|мы|кто|кто-то|кто-нибудь|никто|не назван\w*|не определ\w*)$", re.I)
DATE = re.compile(r"\d{1,2}\.\d{1,2}|сегодня|завтра|понедельн|вторник|сред[уа]\b|четверг|пятниц|суббот|воскресен", re.I)
WHO_Q = re.compile(r"(^|[\s:(])кто\s", re.I)
STOP = {"почему", "зачем", "решили", "решение", "решения", "решать", "как", "что", "это", "про", "для", "когда",
        "где", "кто", "был", "было", "были", "или", "мы", "нас", "наш", "так", "там", "тот", "эту", "этот", "его",
        "она", "они", "после", "чтобы", "надо", "нужно", "будет", "можно", "который", "которые", "договорились"}


def stems(text):
    """Основы слов для поиска: «стадионах» и «стадион» совпадают по первым пяти буквам."""
    out = set()
    for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9]{3,}", (text or "").lower().replace("ё", "е")):
        if w not in STOP:
            out.add(w[:5] if len(w) >= 6 else w[:-1] if len(w) >= 4 else w)
    return out


def key_of(path, raw):
    return hashlib.sha1(f"{path}|{raw}".encode("utf-8")).hexdigest()[:12]


def people_of(line):
    """«Участники: Ирина Седова (Склад), Илья Владельцев» в имена без скобок."""
    line = re.split(r";|\.\s", re.sub(r"\s*\([^)]*\)", "", line))[0]  # дальше пояснения агента о голосах
    return [x.strip().rstrip(".") for x in line.split(",") if x.strip() and len(x.strip()) < 60]


def split_task(text, mine):
    """Строка задачи: что, кто, срок. Форматы агента: «что, тире, кто, тире, срок», «что, кто, срок», «Кто: что, до 20.11»."""
    t = re.sub(r"\s*\((в напоминаниях|в задачах)[^)]*\)\s*$", "", text, flags=re.I).strip()
    parts = [x.strip() for x in t.split(f" {EM} ")]
    if len(parts) >= 3:
        return f" {EM} ".join(parts[:-2]), parts[-2], parts[-1]
    if len(parts) == 2 and (NO_DUE.search(parts[1]) or DATE.search(parts[1])):
        t, due = parts[0], parts[1]
        m = re.match(r"^([А-ЯЁA-Z][^:]{1,40}):\s+(.+)$", t)
        return (m.group(2), m.group(1), due) if m else (t, "", due)
    if len(parts) == 2:
        return parts[0], ("" if mine else parts[1]), ""
    m = re.match(r"^([А-ЯЁA-Z][^:]{1,40}):\s+(.+)$", t)
    if m:
        what, rest = m.group(2), m.group(1)
        d = re.search(r",\s*((до|к|не позже)\s.+|срок не назван|сегодня|завтра)$", what, re.I)
        return (what[:d.start()] if d else what), rest, (d.group(1) if d else "")
    c = [x.strip() for x in t.split(",")]
    if len(c) >= 3 and (NO_DUE.search(c[-1]) or re.search(r"\d|сегодня|завтра|недел|пятниц|понедельн", c[-1], re.I)):
        return ", ".join(c[:-2]), c[-2], c[-1]
    return t, "", ""


def is_me(text, owner):
    """«Задачи Ильи», «Илья: …», «я»: задача владельца. Имя из профиля, «Илюша» узнаётся и как «Илья»."""
    import people as P
    t = (text or "").lower()
    if re.search(r"(^|\s)(я|мои|мне|мой)(\s|$)", t):
        return True
    stem = lambda f: f[:4] if len(f) >= 6 else f[:3]  # noqa: E731  «Александра», «Ильи», «Анны»
    return any(len(f) >= 3 and re.search(rf"(^|\s){re.escape(stem(f))}", t) for f in P.first_forms(owner))


def parse(path, rel, owner=""):
    """Протокол в словарь: тема, дата, участники, «коротко», решения, задачи, открытые вопросы."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?: (\d{2})-(\d{2}))?", Path(path).name)
    out = {"path": rel, "date": m.group(1) if m else "", "time": f"{m.group(2)}:{m.group(3)}" if m and m.group(2) else "",
           "title": Path(path).stem[17:] if m and m.group(2) else Path(path).stem, "people": [], "short": "",
           "decisions": [], "tasks": [], "open": []}
    sec, short = "", []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("# ") and not out.get("_h"):
            out["title"] = re.sub(r",\s*\d{1,2}\.\d{1,2}\.\d{4}\s*$", "", s[2:]).strip() or out["title"]
            out["_h"] = True
            continue
        if s.lower().startswith("участники:"):
            out["people"] = people_of(s.split(":", 1)[1])
            continue
        if s.startswith("## "):
            sec = s[3:].strip()
            continue
        if SHORT.match(sec) and s and not s.startswith("- "):
            short.append(s)
            continue
        if not s.startswith("- "):
            continue
        item = s[2:].strip()
        if DECISION.match(sec):
            if not NO_DECISION.match(item):
                out["decisions"].append({"text": item, "key": key_of(rel, item)})
        elif TASKS.match(sec):
            done = bool(re.match(r"^\[[xх]\]", item, re.I))
            body = re.sub(r"^\[[ xх]?\]\s*", "", item, flags=re.I)
            mine = is_me(sec[6:], owner)
            what, who, due = split_task(body, mine)
            if not mine and who and is_me(who.split()[0], owner):
                mine = True
            out["tasks"].append({"text": body, "what": what, "who": who, "due": due, "mine": mine, "done": done,
                                 "key": key_of(rel, body)})
        elif OPEN.match(sec):
            out["open"].append({"text": item, "key": key_of(rel, item)})
        elif SHORT.match(sec):
            short.append(item)
    out.pop("_h", None)
    out["short"] = " ".join(short)[:900]
    return out


def protocols(ws, owner=""):
    d = Path(ws) / DIR
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.md"), reverse=True):
        if f.name.startswith("_") or f.name in ("пропущено.md",):
            continue
        try:
            out.append(parse(f, f"{DIR}/{f.name}", owner))
        except OSError:
            continue
    return out


# ---------- без хозяина ----------

def no_due(due):
    return not due or bool(NO_DUE.search(due)) and not DATE.search(due)


def why_unowned(t):
    """Почему задача из протокола может потеряться, пусто если всё названо. Свои задачи владельца проверяются
    отдельно: подсвечиваются, только если не попали в задачи вовсе."""
    who = re.sub(r"\s*\(\?\)", "", t["who"]).strip()
    if t["mine"]:
        return "ваша, нет в задачах"
    if re.match(r"^speaker\b", who, re.I):
        return "исполнитель не определён" if "?" not in who else "исполнитель под вопросом"
    if not who or VAGUE.match(who):
        return "нет исполнителя" if not who or who.lower() != "команда" else "исполнитель: «команда»"
    if "?" in t["who"]:
        return "исполнитель под вопросом"
    if re.search(r"\sили\s", who):
        return f"двое: {who}"
    if no_due(t["due"]):
        return "без срока"
    return ""


RANK = {"нет исполнителя": 0, "исполнитель: «команда»": 0, "исполнитель не определён": 0, "вопрос без хозяина": 1,
        "исполнитель под вопросом": 1, "ваша, нет в задачах": 2, "без срока": 3}


def covered(item, tasks):
    """По договорённости уже есть задача: похожий заголовок, без «(?)», а для пункта без срока задача со сроком.
    Закрытая похожая задача тоже снимает пункт."""
    a = stems(item["what"])
    if len(a) < 2:
        return False
    need_due = item["why"] == "без срока"
    for t in tasks:
        b = stems(t.get("title"))
        if len(a & b) < max(2, (min(len(a), len(b)) + 1) // 2):
            continue
        if t.get("done"):
            return True
        if item["mine"] or not ("?" in (t.get("title") or "") or need_due and not t.get("due")):
            return True
    return False


def unowned(protos, tasks=(), hide=(), today=None, days=FRESH_DAYS):
    """Договорённости из свежих протоколов без исполнителя или срока, по которым нет задачи и которые не скрыты."""
    today = today or date.today()
    since = (today - timedelta(days=days)).isoformat()
    out = []
    for p in protos:
        if p["date"] and p["date"] < since:
            continue
        cands = [{**t, "why": why_unowned(t)} for t in p["tasks"] if not t["done"]]
        cands += [{"text": q["text"], "what": q["text"], "who": "", "due": "", "mine": False, "key": q["key"],
                   "why": "вопрос без хозяина"} for q in p["open"] if WHO_Q.search(q["text"])]
        for c in cands:
            if not c["why"] or c["key"] in hide or covered(c, tasks):
                continue
            out.append({"key": c["key"], "what": c["what"], "who": c["who"], "due": c["due"], "why": c["why"],
                        "mine": c["mine"], "text": c["text"], "meeting": p["title"], "date": p["date"],
                        "time": p["time"], "path": p["path"], "people": p["people"]})
    out.sort(key=lambda x: (RANK.get(x["why"], 2), -int(x["date"].replace("-", "") or 0)))
    return out


# ---------- журнал ----------

def journal(protos):
    """Все решения подряд, свежие сверху: текст, дата, встреча, участники, основание («коротко» протокола)."""
    out = []
    for p in protos:
        for d in p["decisions"]:
            out.append({"key": d["key"], "text": d["text"], "date": p["date"], "time": p["time"], "meeting": p["title"],
                        "people": p["people"], "path": p["path"], "why": p["short"]})
    return out


def search(items, query, limit=10):
    """«Почему мы решили брать SQL-базу»: совпадения по словам в решении, теме встречи и основании.
    Редкое слово весит больше частого: «SQL» важнее «встречи»."""
    q = stems(query)
    if not q:
        return items[:limit]
    docs = [(x, stems(x["text"]), stems(x["meeting"] + " " + " ".join(x["people"])), stems(x["why"])) for x in items]
    n = len(docs) or 1
    idf = {w: math.log(1 + n / (1 + sum(w in own or w in meet for _, own, meet, _ in docs))) for w in q}
    scored = []
    for x, own, meet, why in docs:
        if not (q & own or q & meet):
            continue
        s = sum(2 * idf[w] for w in q & own) + sum(idf[w] for w in q & meet) + sum(0.5 * idf[w] for w in q & why)
        scored.append((s, x))
    scored.sort(key=lambda z: (-z[0], -int(z[1]["date"].replace("-", "") or 0)))
    top = scored[0][0] if scored else 0
    return [x for s, x in scored[:limit] if s >= 0.4 * top]  # случайные совпадения по одному частому слову не нужны


def command(args, ws, owner="", tasks=(), hide=()):
    """brief run decisions [запрос…] | unowned"""
    protos = protocols(ws, owner)
    if args[:1] == ["unowned"]:
        return {"unowned": unowned(protos, tasks, hide)}
    items = journal(protos)
    q = " ".join(args).strip()
    if q:
        return {"query": q, "decisions": search(items, q)}
    return {"decisions": items[:30], "unowned": unowned(protos, tasks, hide)}
